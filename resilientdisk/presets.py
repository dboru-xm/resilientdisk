"""V1.3.0 模式预设：CLI 与 Tkinter GUI 共用的唯一参数来源。

这里只放纯数据与无副作用的参数拼装函数，不导入 CLI、GUI 或任何设备 IO，
以便单元测试和打包环境都能安全复用。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModePreset:
    """一档用户可选的检查/扫描模式。"""

    key: str
    label: str
    command: str
    block_size: int
    timeout_s: float
    slow_ms: int
    cooldown_s: float
    retries: int = 0
    quick: bool = False
    conservative: bool = False
    gentle: bool = False
    image_default: bool = False
    image_locked: bool = False
    image_optional: bool = False
    extra_scan_args: tuple[str, ...] = ()

    @property
    def is_check(self) -> bool:
        return self.command == "check"

    @property
    def is_rescue(self) -> bool:
        return self.image_locked

    def to_cli_args(self, target: str, image_path: str | None = None) -> list[str]:
        """返回该预设的等价 CLI 参数（不含 --yes/--no-open 等执行上下文）。"""
        target = str(target)
        if self.is_check:
            args = ["check", target]
            if self.quick:
                args.append("--quick")
            if image_path:
                args.extend(["--create-image", str(image_path)])
            return args

        args = ["scan", "--volume", target]
        if self.conservative:
            args.append("--conservative")
        if self.gentle:
            args.append("--gentle")
        args.extend(self.extra_scan_args)
        if image_path:
            args.extend(["--make-image", str(image_path)])
        return args

    def parameter_summary(self) -> str:
        from .util import human_size

        return (
            f"块 {human_size(self.block_size)} / 超时 {self.timeout_s:g}s / "
            f"慢块阈值 {self.slow_ms}ms / 冷却 {self.cooldown_s:g}s / "
            f"重试 {self.retries} 次；"
            f"镜像默认{'创建' if self.image_default else '不创建'}"
            + ("（抢救模式必须创建，不可取消）" if self.image_locked else "（可勾选）")
        )


QUICK_CHECK = ModePreset(
    key="quick-check",
    label="快速体检",
    command="check",
    block_size=1 << 20,
    timeout_s=10.0,
    slow_ms=500,
    cooldown_s=0.0,
    quick=True,
    image_optional=True,
)

STANDARD_CHECK = ModePreset(
    key="standard-check",
    label="标准体检",
    command="check",
    block_size=512 << 10,
    timeout_s=10.0,
    slow_ms=1000,
    cooldown_s=0.0,
    image_optional=True,
)

CONSERVATIVE_SCAN = ModePreset(
    key="conservative-scan",
    label="保守扫描",
    command="scan",
    block_size=64 << 10,
    timeout_s=10.0,
    slow_ms=1500,
    cooldown_s=1.0,
    conservative=True,
    image_optional=True,
)

GENTLE_RESCUE = ModePreset(
    key="gentle-rescue",
    label="温柔抢救",
    command="scan",
    block_size=512 << 10,
    timeout_s=3.0,
    slow_ms=1500,
    cooldown_s=1.5,
    gentle=True,
    image_default=True,
    image_locked=True,
    # 新抢救预设：先当场 4K 内联降级，扫描/Pass 2 后再做一次残余 4K 确认。
    # 旧 `scan --gentle --make-image` 不带这些显式参数，默认行为保持不变。
    extra_scan_args=(
        "--inline-surgical",
        "--inline-surgical-pause-every", "64",
        "--inline-surgical-pause-seconds", "0.5",
        "--final-surgical",
        "--final-surgical-pause-every", "64",
        "--final-surgical-pause-seconds", "1.0",
    ),
)

VERY_SLOW_RESCUE = ModePreset(
    key="very-slow-rescue",
    label="极慢抢救（4K 起步）",
    command="scan",
    block_size=4096,
    timeout_s=3.0,
    slow_ms=1500,
    cooldown_s=1.5,
    gentle=True,
    image_default=True,
    image_locked=True,
    extra_scan_args=(
        "--block-size", "4K",
        "--final-surgical",
        "--final-surgical-pause-every", "64",
        "--final-surgical-pause-seconds", "1.0",
    ),
)

MODE_PRESETS: tuple[ModePreset, ...] = (
    QUICK_CHECK,
    STANDARD_CHECK,
    CONSERVATIVE_SCAN,
    GENTLE_RESCUE,
    VERY_SLOW_RESCUE,
)

PRESETS_BY_KEY = {preset.key: preset for preset in MODE_PRESETS}


def get_preset(key: str) -> ModePreset:
    try:
        return PRESETS_BY_KEY[key]
    except KeyError as exc:
        raise KeyError(f"未知模式预设: {key}") from exc


def check_preset(quick: bool = False) -> ModePreset:
    return QUICK_CHECK if quick else STANDARD_CHECK


__all__ = [
    "ModePreset",
    "MODE_PRESETS",
    "PRESETS_BY_KEY",
    "QUICK_CHECK",
    "STANDARD_CHECK",
    "CONSERVATIVE_SCAN",
    "GENTLE_RESCUE",
    "VERY_SLOW_RESCUE",
    "get_preset",
    "check_preset",
]
