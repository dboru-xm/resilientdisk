"""V1.3.4 最小试点：effective config 的字段级合并。

优先级固定为 **CLI 显式 > 预设 / 抢救默认 > 内置默认**。
本模块只做纯数据合并：不解析 argv、不访问文件/设备/数据库、不导入 cli/gui；
``cli._scan_config`` / ``cli._check_config`` 继续负责校验与错误文案。
V1.3.4 只把既有合并逻辑原样搬出，不改变任何 CLI 行为。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import presets as mode_presets
from .scan import ScanConfig
from .util import parse_size


@dataclass(frozen=True)
class EffectiveConfig:
    """一次命令解析得到的有效配置快照（含不影响 ScanConfig 的 CLI 开关）。"""

    command: str
    config: ScanConfig
    image_enabled: bool = False
    image_path: str | None = None
    final_surgical: bool = False

    def to_dict(self) -> dict:
        """稳定的 JSON 可序列化快照；golden test 逐字段比较此结构。"""
        return {
            "command": self.command,
            "flags": {
                "image_enabled": self.image_enabled,
                "image_path": self.image_path,
                "final_surgical": self.final_surgical,
            },
            "config": self.config.to_dict(),
        }


def _resolve_scan(args) -> EffectiveConfig:
    """scan 命令：显式参数 > 抢救/保守预设 > 普通内置默认。

    保留 V1.0-V1.3 的全部细节：--make-image 触发抢救默认，--no-image 与之
    同给时取消镜像默认，--conservative 使用保守预设，--gentle / --cooldown /
    --slow-ms 的缺省联动，以及 inline/final 开关的透传。
    """
    raw_make_image = getattr(args, "make_image", None)
    make_image = bool(raw_make_image) and not bool(
        getattr(args, "no_image", False)
    )
    conservative = bool(getattr(args, "conservative", False))

    def pick(value, rescue_default, normal_default):
        if value is not None:
            return value
        return rescue_default if make_image else normal_default

    if conservative:
        preset = mode_presets.CONSERVATIVE_SCAN
        base_block = "64K"
        base_timeout = float(preset.timeout_s)
        base_retries = preset.retries if make_image else 3
        base_escape_max = "4M" if make_image else "32M"
    else:
        base_block = "512K" if make_image else "1M"
        base_timeout = 3.0 if make_image else 30.0
        base_retries = 0 if make_image else 3
        base_escape_max = "4M" if make_image else "32M"

    block_size = getattr(args, "block_size", None)
    timeout = getattr(args, "timeout", None)
    retries = getattr(args, "retries", None)
    block_size_text = block_size if block_size is not None else base_block
    timeout_s = float(timeout if timeout is not None else base_timeout)
    retries_value = int(retries if retries is not None else base_retries)
    escape_after = int(pick(getattr(args, "escape_after", None), 2, 2))
    escape_max_step = int(
        parse_size(
            pick(
                getattr(args, "escape_max_step", None),
                base_escape_max,
                base_escape_max,
            ),
            32 << 20,
        )
    )
    gentle = getattr(args, "gentle", None)
    if gentle is None:
        gentle = make_image
    cooldown_s = getattr(args, "cooldown", None)
    if cooldown_s is None:
        if conservative:
            cooldown_s = mode_presets.CONSERVATIVE_SCAN.cooldown_s
        else:
            cooldown_s = 1.5 if gentle else 0.0
    slow_ms = getattr(args, "slow_ms", None)
    if slow_ms is None:
        # v1.0：温柔模式面向濒死设备，512K 读 0.5s 属于正常状态；
        # 用普通模式的 300ms 阈值会把健康块全标成 slow。冷却时间另由引擎
        # 记账并从 elapsed/吞吐中扣除，绝不参与慢块判定。
        if conservative:
            slow_ms = mode_presets.CONSERVATIVE_SCAN.slow_ms
        else:
            slow_ms = 1500 if gentle else 300

    config = ScanConfig(
        block_size=int(parse_size(block_size_text, 1 << 20)),
        rate_bps=int(parse_size(getattr(args, "rate", "0"), 0) or 0),
        timeout_s=timeout_s,
        retries=retries_value,
        retry_delay_s=float(getattr(args, "retry_delay", 1.0)),
        slow_ms=int(slow_ms),
        skip_free=bool(getattr(args, "skip_free", False)),
        skip_bad_files=not bool(getattr(args, "no_skip_bad_files", False)),
        max_bytes=int(parse_size(getattr(args, "max_bytes", "0"), 0) or 0),
        start_offset=int(parse_size(getattr(args, "start", "0"), 0) or 0),
        end_offset=int(parse_size(getattr(args, "end", "0"), 0) or 0),
        escape_after=escape_after,
        escape_step=int(parse_size(getattr(args, "escape_step", "1M"), 1 << 20)),
        escape_max_step=escape_max_step,
        probe_size=int(parse_size(getattr(args, "probe_size", "4K"), 4096)),
        forced_escape_step=int(
            parse_size(getattr(args, "forced_escape_step", "4M"), 4 << 20)
        ),
        lost_after=int(getattr(args, "lost_after", 3)),
        probe_timeout_s=float(getattr(args, "probe_timeout", 5.0)),
        gentle=bool(gentle),
        cooldown_s=float(cooldown_s),
        rescan_enabled=not bool(getattr(args, "no_rescan", False)),
        # P2：rescan_* 的 argparse 默认改为 None，以便检测"CLI 是否显式给出"；
        # 未显式给出时这里恢复既有默认值（4096 / 2.0 / 0），默认行为逐字段不变。
        rescan_step=int(parse_size(getattr(args, "rescan_step", None), 4096)),
        rescan_timeout_s=_optional_float(getattr(args, "rescan_timeout", None), 2.0),
        rescan_retries=_optional_int(getattr(args, "rescan_retries", None), 0),
        inline_surgical=bool(getattr(args, "inline_surgical", False)),
        inline_surgical_step=int(
            parse_size(getattr(args, "inline_surgical_step", "4K"), 4096)
        ),
        inline_surgical_max_bytes=int(
            parse_size(getattr(args, "inline_surgical_max_bytes", "1M"), 1 << 20) or 0
        ),
        inline_surgical_escape_after=int(
            getattr(args, "inline_surgical_escape_after", 8)
        ),
        inline_surgical_fail_stop=int(
            getattr(args, "inline_surgical_fail_stop", 16)
        ),
        inline_surgical_pause_every=int(
            getattr(args, "inline_surgical_pause_every", 0) or 0
        ),
        inline_surgical_pause_seconds=float(
            getattr(args, "inline_surgical_pause_seconds", 0.5)
        ),
    )
    return EffectiveConfig(
        command="scan",
        config=config,
        image_enabled=make_image,
        image_path=str(raw_make_image) if raw_make_image else None,
        final_surgical=bool(getattr(args, "final_surgical", False)),
    )


def _optional_float(value, default: float) -> float:
    return default if value is None else float(value)


def _optional_int(value, default: int) -> int:
    return default if value is None else int(value)


def _resolve_check(args) -> EffectiveConfig:
    """check 命令：显式覆盖项 > 快速/标准体检预设 > 固定单遍默认。

    Pass 2、inline surgical、surgical 始终关闭；不使用历史黑名单。
    """
    quick = bool(getattr(args, "quick", False))
    preset = mode_presets.check_preset(quick)
    block_size_override = getattr(args, "block_size", None)
    block_size = (
        int(parse_size(block_size_override, preset.block_size))
        if block_size_override is not None
        else preset.block_size
    )
    timeout_override = getattr(args, "timeout", None)
    timeout_s = float(
        timeout_override if timeout_override is not None else preset.timeout_s
    )
    retries_override = getattr(args, "retries", None)
    retries = int(
        retries_override if retries_override is not None else preset.retries
    )
    slow_override = getattr(args, "slow_ms", None)
    slow_ms = int(slow_override if slow_override is not None else preset.slow_ms)
    cooldown_override = getattr(args, "cooldown", None)
    cooldown_s = float(
        cooldown_override if cooldown_override is not None else preset.cooldown_s
    )
    config = ScanConfig(
        block_size=block_size,
        rate_bps=0,
        timeout_s=timeout_s,
        retries=retries,
        retry_delay_s=0.0,
        slow_ms=slow_ms,
        skip_free=False,
        skip_bad_files=False,
        max_bytes=int(
            parse_size(getattr(args, "max_bytes", "0"), 0) or 0
        ),
        start_offset=0,
        end_offset=0,
        escape_after=2,
        escape_step=1 << 20,
        escape_max_step=32 << 20,
        probe_size=4096,
        forced_escape_step=4 << 20,
        lost_after=3,
        probe_timeout_s=5.0,
        gentle=False,
        cooldown_s=cooldown_s,
        rescan_enabled=False,
        rescan_step=4096,
        rescan_timeout_s=2.0,
        rescan_retries=0,
        inline_surgical=False,
        inline_surgical_step=4096,
        inline_surgical_max_bytes=1 << 20,
        inline_surgical_escape_after=8,
        inline_surgical_fail_stop=16,
        inline_surgical_pause_every=0,
        inline_surgical_pause_seconds=0.5,
    )
    raw_create_image = getattr(args, "create_image", None)
    return EffectiveConfig(
        command="check",
        config=config,
        image_enabled=bool(raw_create_image),
        image_path=str(raw_create_image) if raw_create_image else None,
        final_surgical=False,
    )


def resolve_effective_config(args, command: str | None = None) -> EffectiveConfig:
    """解析为 :class:`EffectiveConfig`（不校验数值范围，校验由 CLI 负责）。

    ``command`` 可显式传 ``"scan"`` / ``"check"``；省略时按 argparse Namespace
    是否含 check 专属的 ``quick`` 字段自动判定。
    """
    if command is None:
        command = "check" if hasattr(args, "quick") else "scan"
    if command == "check":
        return _resolve_check(args)
    if command == "scan":
        return _resolve_scan(args)
    raise ValueError(f"未知命令: {command!r}（只支持 'scan' / 'check'）")


def resolve_scan_effective_config(args) -> EffectiveConfig:
    return _resolve_scan(args)


def resolve_check_effective_config(args) -> EffectiveConfig:
    return _resolve_check(args)


__all__ = [
    "EffectiveConfig",
    "resolve_effective_config",
    "resolve_scan_effective_config",
    "resolve_check_effective_config",
]
