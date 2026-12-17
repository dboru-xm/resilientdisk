"""P2 参数目录（ParameterSpec）：配置 schema、白名单校验与参数文档的唯一来源。

本模块只含纯数据与纯函数，**不导入 CLI / GUI / 设备 IO**。

三级分类（与 ``docs/HANDOFF_NEXT_SESSION.md`` 的 P2 设计一致）：

* ``exposure="config"``：可外置白名单。可出现在 JSON 配置文件的
  ``options`` / ``overrides`` / ``custom_presets[*].options`` 中；
* ``exposure="cli-only"``：仅允许 CLI 显式指定（安全护栏 / 会影响范围或
  复位行为的调优项）。配置文件中出现 → 校验失败（退出 2，并提示改用哪个 CLI 参数）；
* ``exposure="fixed"``：硬编码不变量 / 模式能力，配置文件与 CLI 都不能改。

风险级别：``low``（可外置的一般调优）、``medium``（改变范围/阶段/输出行为的
CLI-only 调优）、``high``（健康检查/逃逸/熔断/复位/inline-final 4K 等安全护栏）、
``invariant``（硬编码不变量）。

``commands`` 是"用户可通过 CLI 或配置指定该参数的命令集合"；硬编码不变量为空集。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .util import human_size, parse_size


COMMANDS: tuple[str, ...] = ("scan", "check")
EXPOSURE_CONFIG = "config"
EXPOSURE_CLI = "cli-only"
EXPOSURE_FIXED = "fixed"
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
RISK_INVARIANT = "invariant"

_SCAN = frozenset({"scan"})
_CHECK = frozenset({"check"})
_BOTH = frozenset({"scan", "check"})
_NONE: frozenset[str] = frozenset()


def _format_bound(value: float | int, value_type: str) -> str:
    if value_type == "size" and isinstance(value, int) and not isinstance(value, bool):
        return human_size(value)
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


@dataclass(frozen=True)
class ParameterSpec:
    """一个可调参数的完整元数据（含是否可外置与风险级别）。"""

    name: str
    type: str  # "int" | "float" | "size" | "bool"
    default: Any
    min_value: float | None = None
    max_value: float | None = None
    min_inclusive: bool = True
    max_inclusive: bool = True
    commands: frozenset[str] = _NONE
    cli_flags: tuple[str, ...] = ()
    cli_dest: str | None = None
    exposure: str = EXPOSURE_FIXED
    risk_level: str = RISK_INVARIANT
    description: str = ""

    @property
    def externalizable(self) -> bool:
        """是否属于可外置白名单（= 可写进配置文件）。"""
        return self.exposure == EXPOSURE_CONFIG

    @property
    def range(self) -> str:
        """人类可读的取值范围文本（由边界字段派生，不手写第二份）。"""
        low = self.min_value
        high = self.max_value
        parts: list[str] = []
        if low is not None:
            op = "≥" if self.min_inclusive else ">"
            parts.append(f"{op} {_format_bound(low, self.type)}")
        if high is not None:
            op = "≤" if self.max_inclusive else "<"
            parts.append(f"{op} {_format_bound(high, self.type)}")
        return " 且 ".join(parts) if parts else "无额外限制"

    def cli_hint(self) -> str:
        return " / ".join(self.cli_flags) if self.cli_flags else "（无 CLI 参数）"


def _validate_bounds(spec: ParameterSpec, value: Any) -> None:
    if spec.min_value is not None:
        if spec.min_inclusive:
            if value < spec.min_value:
                raise ValueError(f"必须在范围内：{spec.range}（当前 {value!r}）")
        elif value <= spec.min_value:
            raise ValueError(f"必须在范围内：{spec.range}（当前 {value!r}）")
    if spec.max_value is not None:
        if spec.max_inclusive:
            if value > spec.max_value:
                raise ValueError(f"必须在范围内：{spec.range}（当前 {value!r}）")
        elif value >= spec.max_value:
            raise ValueError(f"必须在范围内：{spec.range}（当前 {value!r}）")


def normalize_config_value(spec: ParameterSpec, value: Any) -> Any:
    """按参数目录把 JSON 配置值规范化为 ScanConfig 使用的 Python 值。

    只处理可外置参数；类型/范围错误抛出 ``ValueError``（由 config_schema 加字段路径）。
    """
    if not spec.externalizable:
        raise ValueError(f"参数 {spec.name} 不允许写入配置文件")

    if spec.type == "size":
        if isinstance(value, bool):
            raise ValueError("容量值必须是整数或容量字符串（如 \"512K\"），不能是布尔值")
        if isinstance(value, int):
            number = value
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                raise ValueError("容量字符串不能为空")
            try:
                parsed = parse_size(text, None)
            except ValueError as exc:
                raise ValueError(str(exc)) from None
            if parsed is None:
                raise ValueError("无法解析容量值")
            number = int(parsed)
        else:
            raise ValueError("容量值必须是整数（字节）或容量字符串（如 \"512K\"）")
    elif spec.type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("必须是数值")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("必须是有限数值")
    elif spec.type == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("必须是整数")
        number = int(value)
    elif spec.type == "bool":
        if not isinstance(value, bool):
            raise ValueError("必须是 true / false")
        number = value
    else:  # pragma: no cover - 目录自检保护
        raise ValueError(f"未知的参数类型: {spec.type!r}")

    _validate_bounds(spec, number)
    return number


def _p(**kwargs: Any) -> ParameterSpec:
    return ParameterSpec(**kwargs)


# ---------------------------------------------------------------------------
# 参数目录（顺序与 ScanConfig.to_dict() 的字段顺序一致，后接非 ScanConfig 的 CLI 护栏）
# ---------------------------------------------------------------------------
PARAMETERS: tuple[ParameterSpec, ...] = (
    _p(
        name="block_size", type="size", default=1 << 20,
        min_value=1, max_value=64 << 20,
        commands=_BOTH, cli_flags=("--block-size",), cli_dest="block_size",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="读取块大小；scan 默认 1M（--make-image 默认 512K），check 标准 512K / 快速 1M",
    ),
    _p(
        name="rate_bps", type="size", default=0, min_value=0,
        commands=_SCAN, cli_flags=("--rate",), cli_dest="rate",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="限速字节/秒（--rate 接受 8M 形式；0 不限速）；仅 scan",
    ),
    _p(
        name="timeout_s", type="float", default=30.0, min_value=0, min_inclusive=False,
        commands=_BOTH, cli_flags=("--timeout",), cli_dest="timeout",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="单次读取超时秒数；scan 默认 30（--make-image 默认 3），check 默认 10",
    ),
    _p(
        name="retries", type="int", default=3, min_value=0,
        commands=_BOTH, cli_flags=("--retries",), cli_dest="retries",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="失败重试次数；scan 默认 3（--make-image 默认 0），check 默认 0",
    ),
    _p(
        name="retry_delay_s", type="float", default=1.0, min_value=0,
        commands=_SCAN, cli_flags=("--retry-delay",), cli_dest="retry_delay",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="重试冷却秒数（仅 scan，默认 1.0）",
    ),
    _p(
        name="slow_ms", type="int", default=300, min_value=1,
        commands=_BOTH, cli_flags=("--slow-ms",), cli_dest="slow_ms",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="慢块阈值毫秒；scan 普通 300 / --gentle 或 --make-image 1500；check 标准 1000 / 快速 500",
    ),
    _p(
        name="skip_free", type="bool", default=False,
        commands=_SCAN, cli_flags=("--skip-free",), cli_dest="skip_free",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="不扫描无文件归属区域（仅 scan）",
    ),
    _p(
        name="skip_bad_files", type="bool", default=True,
        commands=_SCAN, cli_flags=("--no-skip-bad-files",), cli_dest="no_skip_bad_files",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="跳过历史坏块命中的文件（--no-skip-bad-files 关闭；仅 scan）",
    ),
    _p(
        name="max_bytes", type="size", default=0, min_value=0,
        commands=_BOTH, cli_flags=("--max-bytes",), cli_dest="max_bytes",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="本次最多读取/检查字节数（0 = 不限；抽样用）",
    ),
    _p(
        name="start_offset", type="size", default=0, min_value=0,
        commands=_SCAN, cli_flags=("--start",), cli_dest="start",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="扫描起始偏移（仅 scan）",
    ),
    _p(
        name="end_offset", type="size", default=0, min_value=0,
        commands=_SCAN, cli_flags=("--end",), cli_dest="end",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="扫描结束偏移（0 = 到结尾；仅 scan）",
    ),
    _p(
        name="checkpoint_s", type="float", default=1.0, min_value=0,
        commands=_NONE, exposure=EXPOSURE_FIXED, risk_level=RISK_INVARIANT,
        description="断点检查间隔（硬编码不变量）",
    ),
    _p(
        name="escape_after", type="int", default=2, min_value=1,
        commands=_SCAN, cli_flags=("--escape-after",), cli_dest="escape_after",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="连续 N 块失败后进入逃逸（默认 2；安全护栏，仅 CLI）",
    ),
    _p(
        name="escape_step", type="size", default=1 << 20, min_value=1, max_value=256 << 20,
        commands=_SCAN, cli_flags=("--escape-step",), cli_dest="escape_step",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="逃逸初始跳跃步长（默认 1M，指数增长；安全护栏，仅 CLI）",
    ),
    _p(
        name="escape_max_step", type="size", default=32 << 20, min_value=1,
        commands=_SCAN, cli_flags=("--escape-max-step",), cli_dest="escape_max_step",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="逃逸最大步长（默认 32M；须 >= escape_step；--make-image 默认 4M；仅 CLI）",
    ),
    _p(
        name="probe_size", type="size", default=4096, min_value=512,
        commands=_SCAN, cli_flags=("--probe-size",), cli_dest="probe_size",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="逃逸/健康试探块大小（默认 4K；仅 CLI）",
    ),
    _p(
        name="forced_escape_step", type="size", default=4 << 20, min_value=4096,
        commands=_SCAN, cli_flags=("--forced-escape-step",), cli_dest="forced_escape_step",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="确认设备在线后强制逃逸的起始跳跃步长（默认 4M；仅 CLI）",
    ),
    _p(
        name="lost_after", type="int", default=3, min_value=1,
        commands=_SCAN, cli_flags=("--lost-after",), cli_dest="lost_after",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="连续 N 次失败后强制健康检查（默认 3；安全护栏，仅 CLI）",
    ),
    _p(
        name="probe_timeout_s", type="float", default=5.0, min_value=0, min_inclusive=False,
        commands=_SCAN, cli_flags=("--probe-timeout",), cli_dest="probe_timeout",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="健康/逃逸试探超时上限（默认 5s；仅 CLI）",
    ),
    _p(
        name="health_min_interval_s", type="float", default=5.0, min_value=0,
        commands=_NONE, exposure=EXPOSURE_FIXED, risk_level=RISK_INVARIANT,
        description="两次健康检查最小间隔（硬编码不变量，当前无 CLI 参数）",
    ),
    _p(
        name="gentle", type="bool", default=False,
        commands=_SCAN, cli_flags=("--gentle", "--no-gentle"), cli_dest="gentle",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="极限温柔模式（--gentle / --no-gentle；仅 CLI）",
    ),
    _p(
        name="cooldown_s", type="float", default=0.0, min_value=0,
        commands=_BOTH, cli_flags=("--cooldown",), cli_dest="cooldown",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="失败/逃逸跳跃后的强制冷却秒数；scan 默认 0（--gentle/--make-image 默认 1.5），check 默认 0",
    ),
    _p(
        name="rescan_enabled", type="bool", default=True,
        commands=_SCAN, cli_flags=("--no-rescan",), cli_dest="no_rescan",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="第二轮回头补扫开关（--no-rescan 关闭；仅 scan）",
    ),
    _p(
        name="rescan_step", type="size", default=4096, min_value=512,
        commands=_SCAN, cli_flags=("--rescan-step",), cli_dest="rescan_step",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="第二轮回头补扫步长（默认 4K；仅 scan）",
    ),
    _p(
        name="rescan_timeout_s", type="float", default=2.0, min_value=0, min_inclusive=False,
        commands=_SCAN, cli_flags=("--rescan-timeout",), cli_dest="rescan_timeout",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="第二轮回头补扫单次读取超时秒数（默认 2.0；仅 scan）",
    ),
    _p(
        name="rescan_retries", type="int", default=0, min_value=0,
        commands=_SCAN, cli_flags=("--rescan-retries",), cli_dest="rescan_retries",
        exposure=EXPOSURE_CONFIG, risk_level=RISK_LOW,
        description="第二轮回头补扫重试次数（默认 0；仅 scan）",
    ),
    _p(
        name="inline_surgical", type="bool", default=False,
        commands=_SCAN, cli_flags=("--inline-surgical",), cli_dest="inline_surgical",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="块内失败时临时降级 4K 重读（仅 scan；保护参数均仅 CLI）",
    ),
    _p(
        name="inline_surgical_step", type="size", default=4096, min_value=512,
        commands=_SCAN, cli_flags=("--inline-surgical-step",), cli_dest="inline_surgical_step",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="内联 4K 降级步长（默认 4K；仅 CLI）",
    ),
    _p(
        name="inline_surgical_max_bytes", type="size", default=1 << 20, min_value=0,
        commands=_SCAN,
        cli_flags=("--inline-surgical-max-bytes",), cli_dest="inline_surgical_max_bytes",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="单个块最多内联降级扫描的字节数（默认 1M；仅 CLI）",
    ),
    _p(
        name="inline_surgical_escape_after", type="int", default=8, min_value=0,
        commands=_SCAN,
        cli_flags=("--inline-surgical-escape-after",), cli_dest="inline_surgical_escape_after",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="连续 N 块内联降级后强制逃逸（默认 8；仅 CLI）",
    ),
    _p(
        name="inline_surgical_fail_stop", type="int", default=16, min_value=0,
        commands=_SCAN,
        cli_flags=("--inline-surgical-fail-stop",), cli_dest="inline_surgical_fail_stop",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="块内连续 N 个 4K 失败提前终止降级（默认 16；仅 CLI）",
    ),
    _p(
        name="inline_surgical_pause_every", type="int", default=0, min_value=0,
        commands=_SCAN,
        cli_flags=("--inline-surgical-pause-every",), cli_dest="inline_surgical_pause_every",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="内联降级每成功 N 个 4K 主动暂停（默认 0 = 不启用；仅 CLI）",
    ),
    _p(
        name="inline_surgical_pause_seconds", type="float", default=0.5, min_value=0,
        commands=_SCAN,
        cli_flags=("--inline-surgical-pause-seconds",), cli_dest="inline_surgical_pause_seconds",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="内联降级主动暂停秒数（默认 0.5；仅 CLI）",
    ),
    _p(
        name="final_surgical", type="bool", default=False,
        commands=_SCAN, cli_flags=("--final-surgical",), cli_dest="final_surgical",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="扫描/Pass 2 后对残余坏块做 4K 确认回扫（需同时建镜像；仅 CLI）",
    ),
    _p(
        name="final_surgical_pause_every", type="int", default=64, min_value=0,
        commands=_SCAN,
        cli_flags=("--final-surgical-pause-every",), cli_dest="final_surgical_pause_every",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="最终 4K 确认每成功 N 块暂停（默认 64；仅 CLI）",
    ),
    _p(
        name="final_surgical_pause_seconds", type="float", default=1.0, min_value=0,
        commands=_SCAN,
        cli_flags=("--final-surgical-pause-seconds",), cli_dest="final_surgical_pause_seconds",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="最终 4K 确认主动暂停秒数（默认 1.0；仅 CLI）",
    ),
    # ---- 非 ScanConfig 的 CLI 参数（同样是参数目录的一部分） ----
    _p(
        name="max_files", type="int", default=300_000, min_value=1,
        commands=_SCAN, cli_flags=("--max-files",), cli_dest="max_files",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="文件映射上限（默认 30 万；仅 scan）",
    ),
    _p(
        name="allow_large", type="bool", default=False,
        commands=_BOTH, cli_flags=("--allow-large",), cli_dest="allow_large",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="目标 >128GB 时不再询问确认（安全护栏，仅 CLI；不可外置）",
    ),
    _p(
        name="overwrite_image", type="bool", default=False,
        commands=_BOTH, cli_flags=("--overwrite-image",), cli_dest="overwrite_image",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="允许覆盖已存在且非空的镜像（安全护栏，仅 CLI）",
    ),
    _p(
        name="no_fs", type="bool", default=False,
        commands=_BOTH, cli_flags=("--no-fs",), cli_dest="no_fs",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="跳过文件系统解析，纯扇区扫描/体检（仅 CLI）",
    ),
    _p(
        name="no_open", type="bool", default=False,
        commands=_BOTH, cli_flags=("--no-open",), cli_dest="no_open",
        exposure=EXPOSURE_CLI, risk_level=RISK_MEDIUM,
        description="完成后不自动打开报告文件夹（仅 CLI；布尔反向覆盖未纳入本轮 P2）",
    ),
    _p(
        name="auto_reset", type="bool", default=True,
        commands=_SCAN, cli_flags=("--auto-reset", "--no-auto-reset"), cli_dest="auto_reset",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="掉盘后自动尝试 USB 软复位（默认开启；仅 CLI）",
    ),
    _p(
        name="reset_wait", type="float", default=15.0, min_value=0,
        commands=_SCAN, cli_flags=("--reset-wait",), cli_dest="reset_wait",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="软复位后等待重新枚举的超时秒数（默认 15；兼容别名 --auto-reset-wait 仍是独立 argparse 属性；仅 CLI）",
    ),
    _p(
        name="auto_reset_attempts", type="int", default=1, min_value=0,
        commands=_SCAN, cli_flags=("--auto-reset-attempts",), cli_dest="auto_reset_attempts",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="软复位尝试次数（默认 1；仅 CLI）",
    ),
    _p(
        name="reset_fail_limit", type="int", default=1, min_value=0,
        commands=_SCAN, cli_flags=("--reset-fail-limit",), cli_dest="reset_fail_limit",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="软复位连续失败 N 次熔断（默认 1；0 = 不熔断；安全护栏，仅 CLI）",
    ),
    _p(
        name="mountvol_reset", type="bool", default=False,
        commands=_SCAN, cli_flags=("--mountvol-reset",), cli_dest="mountvol_reset",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="ACCESS_DENIED 连续时移除盘符挂载点（默认关闭；仅 CLI）",
    ),
    _p(
        name="mountvol_scrub", type="bool", default=False,
        commands=_SCAN, cli_flags=("--mountvol-scrub",), cli_dest="mountvol_scrub",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="掉盘降级人工前执行 mountvol /R（仅 CLI）",
    ),
    _p(
        name="manual_wait", type="float", default=600.0, min_value=0,
        commands=_SCAN, cli_flags=("--manual-wait",), cli_dest="manual_wait",
        exposure=EXPOSURE_CLI, risk_level=RISK_HIGH,
        description="人工拔插提示最长等待秒数（默认 600；0 = 永久；仅 CLI）",
    ),
)

PARAMETERS_BY_NAME: dict[str, ParameterSpec] = {spec.name: spec for spec in PARAMETERS}

CONFIG_PARAMETER_NAMES: tuple[str, ...] = tuple(
    spec.name for spec in PARAMETERS if spec.externalizable
)

EXTERNALIZABLE_PARAMETERS: tuple[ParameterSpec, ...] = tuple(
    spec for spec in PARAMETERS if spec.externalizable
)


def get_parameter(name: str) -> ParameterSpec:
    return PARAMETERS_BY_NAME[name]


_RISK_TEXT = {
    RISK_LOW: "低（可外置调优）",
    RISK_MEDIUM: "中（仅 CLI）",
    RISK_HIGH: "高（安全护栏，仅 CLI）",
    RISK_INVARIANT: "不变量（硬编码）",
}
_EXPOSURE_TEXT = {
    EXPOSURE_CONFIG: "是（config 白名单）",
    EXPOSURE_CLI: "否（仅 CLI 显式）",
    EXPOSURE_FIXED: "否（硬编码不变量）",
}


def render_markdown() -> str:
    """由参数目录生成 ``docs/PARAMETERS.md``（测试会校验文档与目录一致）。"""
    lines: list[str] = []
    lines.append("# ResilientDisk 参数目录（ParameterSpec，自动生成）")
    lines.append("")
    lines.append(
        "> 本文件由 `resilientdisk/parameters.py` 的 `render_markdown()` 生成；"
        "请勿手工修改。参数目录是 JSON 配置 schema、白名单校验与本文档的唯一来源。"
    )
    lines.append("")
    lines.append("## 可外置白名单（配置文件里只能写这 8 个参数）")
    lines.append("")
    lines.append("| 参数名（配置/ScanConfig 规范名） | 类型 | 默认值 | 范围 | 适用命令 | CLI 参数 | 风险级别 | 说明 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for spec in PARAMETERS:
        if not spec.externalizable:
            continue
        commands = " / ".join(sorted(spec.commands)) or "-"
        lines.append(
            f"| `{spec.name}` | {spec.type} | {spec.default!r} | {spec.range} | "
            f"{commands} | {spec.cli_hint()} | {_RISK_TEXT[spec.risk_level]} | {spec.description} |"
        )
    lines.append("")
    lines.append("## 完整参数目录（可外置白名单 + 仅 CLI 护栏 + 硬编码不变量）")
    lines.append("")
    lines.append("| 参数名 | 类型 | 默认值 | 范围 | 适用命令 | CLI 参数 | 可外置 | 风险级别 | 说明 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for spec in PARAMETERS:
        commands = " / ".join(sorted(spec.commands)) or "-"
        lines.append(
            f"| `{spec.name}` | {spec.type} | {spec.default!r} | {spec.range} | {commands} | "
            f"{spec.cli_hint()} | {_EXPOSURE_TEXT[spec.exposure]} | {_RISK_TEXT[spec.risk_level]} | "
            f"{spec.description} |"
        )
    lines.append("")
    lines.append("## 分类口径")
    lines.append("")
    lines.append("- **可外置白名单 `config`**：可出现在 JSON 配置文件的 `options`、`overrides.<preset>`、`custom_presets.<key>.options` 中。")
    lines.append("- **仅 CLI 显式 `cli-only`**：有实际 CLI 参数；写入配置文件（任何位置）都会校验失败、退出 2，并提示“请改用 CLI 显式参数”（附实际 CLI 参数）。")
    lines.append("- **硬编码不变量 `fixed`**：没有任何 CLI 参数（也不能通过配置修改）；写入配置文件会校验失败、退出 2，并提示“该参数为硬编码不变量，不可配置”。")
    lines.append("- `commands` 表示用户可以通过 CLI 或配置指定该参数的命令；`-` 表示不可设置。")
    lines.append("")
    lines.append("## 护栏参数 CLI 可用性核对（逐个核对现有 argparse）")
    lines.append("")
    lines.append("### 有 CLI 参数 → 仅 CLI 显式（配置出现退出 2，提示“请改用 CLI 显式参数”）")
    lines.append("")
    lines.append("| 参数名 | 实际 CLI 参数 | 适用命令 | 风险级别 |")
    lines.append("|---|---|---|---|")
    for spec in PARAMETERS:
        if spec.exposure != EXPOSURE_CLI:
            continue
        commands = " / ".join(sorted(spec.commands)) or "-"
        lines.append(
            f"| `{spec.name}` | {spec.cli_hint()} | {commands} | {_RISK_TEXT[spec.risk_level]} |"
        )
    lines.append("")
    lines.append("### 无 CLI 参数 → 硬编码不变量（配置出现退出 2，提示“该参数为硬编码不变量，不可配置”）")
    lines.append("")
    lines.append("| 参数名 | 实际 CLI 参数 | 适用命令 | 说明 |")
    lines.append("|---|---|---|---|")
    for spec in PARAMETERS:
        if spec.exposure != EXPOSURE_FIXED:
            continue
        lines.append(f"| `{spec.name}` | 无 | 不可设置 | {spec.description} |")
    lines.append("")
    lines.append(
        "> 核对结论：`lost_after`、`escape_*`、`probe_*`、`inline_surgical_*`、`final_surgical_*`、"
        "`reset_fail_limit`、`manual_wait`、`allow_large` 等均有真实 CLI 参数（`cli-only`）；"
        "`health_min_interval_s` 与 `checkpoint_s` 在 argparse 中没有任何 CLI 参数，只能归为硬编码不变量（`fixed`）。"
    )
    lines.append("")
    lines.append("## JSON 配置结构（schema_version = 1）")
    lines.append("")
    lines.append("| 顶层字段 | 必填 | 含义 |")
    lines.append("|---|---|---|")
    lines.append("| `schema_version` | 是 | 只能是整数 `1`；其他值/缺失退出 2 |")
    lines.append("| `preset` | 否 | 默认选中的预设名（官方 5 档或 `custom_presets` 中定义的名称）；CLI `--preset KEY` 优先 |")
    lines.append("| `options` | 否 | 全局数值覆盖对象：对任何命令/预设生效，但**只能包含对当前命令适用的白名单参数**；是最高配置层 |")
    lines.append("| `overrides` | 否 | 对象：预设名 → 数值覆盖对象；只在**选中该预设**时生效（低于 `options`） |")
    lines.append("| `custom_presets` | 否 | 对象：自定义预设名 → 定义（`command` 必填，`extends`/`label`/`options` 可选，不得冒用官方名） |")
    lines.append("")
    lines.append("### 优先级（高 → 低）")
    lines.append("")
    lines.append("1. **CLI 显式**（例如 `--block-size 128K`；只对显式给出的字段生效）")
    lines.append("2. **配置 `options`**（全局层）")
    lines.append("3. **配置 `overrides[选中预设]`**（按预设定向层）")
    lines.append("4. **选中预设**：官方 5 档（`presets.py` 为唯一权威）或 custom 预设（`extends` 链 + 自身 `options`）")
    lines.append("5. **内置默认**（与 V1.4.1 完全一致）")
    lines.append("")
    lines.append("- `--config PATH` **默认不加载任何文件**（不读 CWD、不读环境变量），仅显式传入才读取；只对 `scan` / `check` 生效。")
    lines.append("- `resume` 不读取配置文件，沿用 DB 中保存的 config。")
    lines.append("- `--preset KEY` 只对 `scan` / `check` 生效。官方预设等价于把 `ModePreset.to_cli_args()`（不含镜像路径）放到用户参数之前；抢救预设仍需要用户显式 `--make-image PATH`（`check` 用 `--create-image/--make-image PATH`），`final-surgical` 没有镜像时仍按既有规则退出 2。")
    lines.append("- `overrides[选中预设]` 的\"选中\"来源：CLI `--preset` > 配置 `preset` > 传统开关推断（`check --quick` → quick-check，否则 standard-check；`scan --conservative` → conservative-scan）。普通 `scan` 的临时 `--gentle/--inline-surgical/...` 组合不视为选中命名预设。")
    lines.append("- 配置文件里**任何位置**（`options`、`overrides.<preset>`、`custom_presets.<key>.options`）都只能写可外置白名单的 8 个数值参数；写入有 CLI 参数的护栏（`lost_after`、`allow_large`、`escape_*`、`probe_*`、inline/final surgical 保护参数、`reset_fail_limit`、`manual_wait` 等）→ 退出 2 并报字段路径，提示“请改用 CLI 显式参数”；写入无 CLI 参数的不变量（`health_min_interval_s`、`checkpoint_s`）→ 退出 2，提示“该参数为硬编码不变量，不可配置”。")
    lines.append("- `custom_presets` 的 `extends` 省略时：`check` 以标准体检为基线，`scan` 以普通 scan 内置默认（非抢救）为基线；`extends` 可指向官方预设或另一个 custom 预设，必须同命令且不能形成循环。")
    lines.append("- 相对路径：当前最小白名单全部是数值参数，不涉及路径；本轮的配置不开放路径/布尔参数。非法配置的报错形如 `options.timeout_s: ...`、`custom_presets.my.extends: ...`。")
    lines.append("- 重复 JSON key（任意层级）一律拒绝：`object_pairs_hook` 检测后按字段路径退出 2。")
    lines.append("")
    lines.append("## JSON 配置示例")
    lines.append("")
    lines.append("```json")
    lines.append("{")
    lines.append('  "schema_version": 1,')
    lines.append('  "preset": "gentle-rescue",')
    lines.append('  "options": { "cooldown_s": 2.0 },')
    lines.append('  "overrides": { "gentle-rescue": { "timeout_s": 4.0 } },')
    lines.append('  "custom_presets": {')
    lines.append('    "my-slow-scan": {')
    lines.append('      "label": "我的慢速扫描",')
    lines.append('      "command": "scan",')
    lines.append('      "extends": "gentle-rescue",')
    lines.append('      "options": { "block_size": "256K", "retries": 1 }')
    lines.append("    }")
    lines.append("  }")
    lines.append("}")
    lines.append("```")
    lines.append("")
    lines.append("用法：`resilientdisk scan --volume E: --make-image D:/rescue.img --config D:/resilientdisk.json [--preset my-slow-scan]`。")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "COMMANDS",
    "ParameterSpec",
    "PARAMETERS",
    "PARAMETERS_BY_NAME",
    "CONFIG_PARAMETER_NAMES",
    "EXTERNALIZABLE_PARAMETERS",
    "EXPOSURE_CONFIG",
    "EXPOSURE_CLI",
    "EXPOSURE_FIXED",
    "RISK_LOW",
    "RISK_MEDIUM",
    "RISK_HIGH",
    "RISK_INVARIANT",
    "get_parameter",
    "normalize_config_value",
    "render_markdown",
]
