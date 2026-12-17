"""P2 可选 JSON 配置文件：schema 校验、预设展开与配置层取值。

依赖方向：本模块只依赖 ``parameters`` / ``presets`` 与标准库，**不导入 CLI / GUI**。
CLI 层（``cli_config.prepare_args``）负责调用 ``load_config`` / ``preset_option_tokens`` /
``merged_config_values``，并用解析器重放预设参数。

JSON 结构（schema_version = 1）::

    {
      "schema_version": 1,
      "preset": "gentle-rescue",                 // 可选：默认选中预设（官方或 custom）
      "options": { "cooldown_s": 2.0 },           // 可选：全局数值覆盖（最高配置层）
      "overrides": {                              // 可选：按预设定向覆盖（仅选中该预设时生效）
        "gentle-rescue": { "timeout_s": 4.0 }
      },
      "custom_presets": {                         // 可选：自定义预设（不得冒用官方名）
        "my-slow-scan": {
          "label": "我的慢速扫描",                 // 可选
          "command": "scan",                      // 必填：scan | check
          "extends": "gentle-rescue",             // 可选：官方或另一个自定义预设
          "options": { "block_size": "256K" }     // 可选：相对 extends 基线的数值
        }
      }
    }

优先级：CLI 显式 > 配置 ``options`` > 配置 ``overrides[选中预设]`` > 选中预设（custom 的
extends 链 + 自身 options）> 内置默认。配置文件里任何位置都只能写可外置白名单参数。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import presets as mode_presets
from .parameters import (
    COMMANDS,
    PARAMETERS_BY_NAME,
    normalize_config_value,
)


SCHEMA_VERSION = 1
PRESET_TARGET_PLACEHOLDER = "__RESILIENTDISK_PRESET_TARGET__"
TOP_LEVEL_KEYS: tuple[str, ...] = (
    "schema_version",
    "preset",
    "options",
    "overrides",
    "custom_presets",
)
CUSTOM_PRESET_KEYS: tuple[str, ...] = ("label", "command", "extends", "options")
_CUSTOM_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")


class ConfigError(ValueError):
    """配置文件/预设参数错误；始终带字段路径 ``path``（JSON 点号路径）。"""

    def __init__(self, path: str, message: str, source: str | None = None):
        self.path = path
        self.message = message
        self.source = source
        super().__init__(self.format())

    def format(self) -> str:
        location = f"{self.path}: " if self.path else ""
        if self.source:
            return f"配置文件 {self.source} 校验失败: {location}{self.message}"
        return f"{location}{self.message}"

    __str__ = format


class _PairsDict(dict):
    """保留重复 key 信息的 dict（仅用于 json.loads 的 object_pairs_hook）。"""

    __slots__ = ("duplicates",)

    def __init__(self, pairs):
        super().__init__()
        self.duplicates: list[str] = []
        for key, value in pairs:
            if key in self:
                self.duplicates.append(key)
            self[key] = value


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _reject_constant(name: str):
    raise ValueError(f"不支持的 JSON 数值常量: {name}（只接受有限数字）")


def _reject_duplicates(node: Any, path: str, err) -> None:
    if isinstance(node, _PairsDict):
        if node.duplicates:
            # 报告第一个重复 key；同一对象里的重复 key 路径相同
            duplicate = node.duplicates[0]
            raise err(_join(path, duplicate), "重复的键（同一对象内不允许重复 key）")
        for key, value in node.items():
            _reject_duplicates(value, _join(path, key), err)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _reject_duplicates(value, f"{path}[{index}]" if path else f"[{index}]", err)


@dataclass(frozen=True)
class CustomPreset:
    """配置文件中的一档自定义预设（只允许调整可外置白名单参数）。"""

    key: str
    label: str
    command: str
    extends: str | None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LoadedConfig:
    """已通过结构/类型/范围/预设引用校验的配置文件快照。"""

    path: str
    schema_version: int
    preset: str | None
    options: dict[str, Any]
    overrides: dict[str, dict[str, Any]]
    custom_presets: dict[str, CustomPreset]


def _validate_options(mapping: Any, path: str, command: str | None, err) -> dict[str, Any]:
    """校验 options / overrides.<preset> / custom_presets.<key>.options。"""
    if not isinstance(mapping, dict):
        raise err(path, "必须是对象（参数名 → 值）")
    result: dict[str, Any] = {}
    for name, value in mapping.items():
        field_path = _join(path, str(name))
        spec = PARAMETERS_BY_NAME.get(name)
        if spec is None:
            raise err(
                field_path,
                "未知参数（可外置白名单: block_size、timeout_s、slow_ms、cooldown_s、"
                "retries、rescan_step、rescan_timeout_s、rescan_retries；详见 docs/PARAMETERS.md）",
            )
        if not spec.externalizable:
            if spec.exposure == "cli-only":
                raise err(
                    field_path,
                    f"参数 {name} 仅允许通过 CLI 显式指定（{spec.cli_hint()}），不能写入配置文件；"
                    "该参数属于仅 CLI 可改的安全护栏，请改用 CLI 显式参数",
                )
            raise err(
                field_path,
                f"该参数为硬编码不变量，不可配置（{name} 当前没有 CLI 参数；"
                "配置文件与命令行都不能修改它）",
            )
        if command is not None and command not in spec.commands:
            allowed = " / ".join(sorted(spec.commands)) or "无"
            raise err(
                field_path,
                f"参数 {name} 仅适用于 {allowed}，不适用于 {command}",
            )
        try:
            result[name] = normalize_config_value(spec, value)
        except ValueError as exc:
            raise err(field_path, str(exc)) from None
    return result


def _official_command(key: str) -> str:
    return mode_presets.PRESETS_BY_KEY[key].command


def load_config(path: str | Path) -> LoadedConfig:
    """读取并完整校验 JSON 配置文件；任何问题都抛 :class:`ConfigError`（带字段路径）。"""
    source = str(path)
    file_path = Path(path).expanduser()

    def err(field_path: str, message: str) -> ConfigError:
        return ConfigError(field_path, message, source=source)

    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ConfigError("$", f"配置文件不存在: {file_path}", source=source) from None
    except OSError as exc:
        raise ConfigError("$", f"无法读取配置文件: {exc}", source=source) from None
    except UnicodeDecodeError as exc:
        raise ConfigError("$", f"配置文件不是有效的 UTF-8 文本: {exc}", source=source) from None

    try:
        raw = json.loads(
            text,
            object_pairs_hook=_PairsDict,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise err("$", f"不是合法 JSON：{exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）") from None
    except ValueError as exc:
        raise err("$", f"不是合法 JSON：{exc}") from None

    _reject_duplicates(raw, "", err)

    if not isinstance(raw, dict):
        raise err("$", "配置文件顶层必须是 JSON 对象（{...}）")
    for key in raw:
        if key not in TOP_LEVEL_KEYS:
            raise err(
                str(key),
                "未知的顶层字段（允许: schema_version、preset、options、overrides、custom_presets）",
            )
    if "schema_version" not in raw:
        raise err("schema_version", f"缺少必填字段（当前仅支持 schema_version = {SCHEMA_VERSION}）")
    schema_version = raw["schema_version"]
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version != SCHEMA_VERSION:
        raise err(
            "schema_version",
            f"不支持的 schema_version: {schema_version!r}（仅支持整数 {SCHEMA_VERSION}）",
        )

    # ---- custom_presets（先解析，overrides / preset 可能引用它们） ----
    custom_raw = raw.get("custom_presets", {})
    if not isinstance(custom_raw, dict):
        raise err("custom_presets", "必须是对象（预设名 → 定义）")
    pending: dict[str, CustomPreset] = {}
    for key, definition in custom_raw.items():
        base_path = f"custom_presets.{key}"
        if not isinstance(key, str) or not _CUSTOM_KEY_RE.match(key):
            raise err(
                base_path,
                "自定义预设名只能由字母/数字/下划线/连字符组成（1~48 字符，字母或数字开头）",
            )
        if key in mode_presets.PRESETS_BY_KEY:
            raise err(base_path, f"自定义预设不得冒用官方预设名 '{key}'（官方 5 档以 presets.py 为唯一权威）")
        if not isinstance(definition, dict):
            raise err(base_path, "必须是对象（command 必填；可选 extends / label / options）")
        for sub_key in definition:
            if sub_key not in CUSTOM_PRESET_KEYS:
                raise err(
                    _join(base_path, str(sub_key)),
                    "未知字段（自定义预设允许: command、extends、label、options）",
                )
        if "command" not in definition:
            raise err(_join(base_path, "command"), "缺失必填字段（只能是 scan 或 check）")
        command = definition["command"]
        if not isinstance(command, str) or command not in COMMANDS:
            raise err(_join(base_path, "command"), f"必须是 'scan' 或 'check'，当前为 {command!r}")
        label = definition.get("label", key)
        if not isinstance(label, str) or not label.strip():
            raise err(_join(base_path, "label"), "label 必须是非空字符串")
        extends = definition.get("extends")
        if extends is not None and (not isinstance(extends, str) or not extends.strip()):
            raise err(_join(base_path, "extends"), "extends 必须是非空预设名字符串")
        options = _validate_options(
            definition.get("options", {}),
            _join(base_path, "options"),
            command,
            err,
        )
        pending[key] = CustomPreset(
            key=key,
            label=label.strip(),
            command=command,
            extends=extends,
            options=options,
        )

    # extends 引用与命令兼容
    for key, custom in pending.items():
        if custom.extends is None:
            continue
        target = custom.extends
        if target in mode_presets.PRESETS_BY_KEY:
            target_command: str | None = _official_command(target)
        elif target in pending:
            target_command = pending[target].command
        else:
            raise err(
                f"custom_presets.{key}.extends",
                f"未知预设 '{target}'（需为官方预设或本文件 custom_presets 中定义的预设）",
            )
        if target == key:
            raise err(f"custom_presets.{key}.extends", f"extends 不能指向自身 '{key}'")
        if target_command != custom.command:
            raise err(
                f"custom_presets.{key}.extends",
                f"extends 预设 '{target}' 的 command 是 {target_command}，"
                f"与当前自定义预设 command={custom.command} 不一致",
            )

    # extends 循环检测
    state: dict[str, int] = {}

    def visit(key: str, stack: list[str]) -> None:
        status = state.get(key, 0)
        if status == 1:
            # stack 末尾就是重复出现的 key；闭合边来自前一个节点 stack[-2]
            cycle = stack[stack.index(key):]
            closing = stack[-2] if len(stack) > 1 else key
            raise err(
                f"custom_presets.{closing}.extends",
                "extends 形成循环: " + " -> ".join(cycle),
            )
        if status == 2:
            return
        state[key] = 1
        target = pending[key].extends
        if target in pending:
            visit(target, stack + [target])
        state[key] = 2

    for key in pending:
        visit(key, [key])

    # ---- options（全局层） ----
    options_map = _validate_options(raw.get("options", {}), "options", None, err)

    # ---- overrides（按预设定向层） ----
    overrides_raw = raw.get("overrides", {})
    if not isinstance(overrides_raw, dict):
        raise err("overrides", "必须是对象（预设名 → 参数覆盖对象）")
    overrides: dict[str, dict[str, Any]] = {}
    for key, bucket in overrides_raw.items():
        base_path = f"overrides.{key}"
        if key in mode_presets.PRESETS_BY_KEY:
            override_command = _official_command(key)
        elif key in pending:
            override_command = pending[key].command
        else:
            raise err(
                base_path,
                f"未知预设 '{key}'（可覆盖官方预设或 custom_presets 中定义的预设）",
            )
        overrides[key] = _validate_options(bucket, base_path, override_command, err)

    # ---- preset（默认选中的预设） ----
    preset_value = raw.get("preset")
    if preset_value is not None:
        if not isinstance(preset_value, str) or not preset_value.strip():
            raise err("preset", "必须是非空预设名字符串")
        if preset_value not in mode_presets.PRESETS_BY_KEY and preset_value not in pending:
            raise err(
                "preset",
                f"未知预设 '{preset_value}'（需为官方预设或 custom_presets 中定义的预设）",
            )

    return LoadedConfig(
        path=source,
        schema_version=schema_version,
        preset=preset_value,
        options=options_map,
        overrides=overrides,
        custom_presets=pending,
    )


def default_selected_preset(args, command: str) -> str | None:
    """未显式给 --preset / 配置 preset 时，从传统 CLI 开关推断"选中的预设"。

    仅用于让 ``overrides`` 命中：

    * check：``--quick`` → quick-check，否则 standard-check；
    * scan：``--conservative`` → conservative-scan，否则 None（普通/临时参数组合不视为命名预设）。
    """
    if command == "check":
        return (
            mode_presets.QUICK_CHECK.key
            if getattr(args, "quick", False)
            else mode_presets.STANDARD_CHECK.key
        )
    if command == "scan" and getattr(args, "conservative", False):
        return mode_presets.CONSERVATIVE_SCAN.key
    return None


def _official_option_tokens(preset: mode_presets.ModePreset) -> list[str]:
    """把官方预设的 ``to_cli_args`` 转成"可前置到用户 argv 的选项 token"。"""
    target = PRESET_TARGET_PLACEHOLDER
    argv = preset.to_cli_args(target, image_path=None)
    if preset.command == "check":
        prefix = ["check", target]
    else:
        prefix = ["scan", "--volume", target]
    if argv[: len(prefix)] != prefix:  # pragma: no cover - presets.to_cli_args 契约保护
        raise RuntimeError(f"预设 {preset.key} 的 to_cli_args 形状不符合预期: {argv!r}")
    return list(argv[len(prefix):])


def _option_tokens(name: str, value: Any) -> list[str]:
    spec = PARAMETERS_BY_NAME[name]
    if not spec.cli_flags:  # pragma: no cover - 白名单自检
        raise RuntimeError(f"可外置参数 {name} 缺少 CLI 参数映射")
    text = repr(value) if isinstance(value, float) else str(value)
    return [spec.cli_flags[0], text]


def preset_option_tokens(loaded: LoadedConfig | None, key: str, command: str) -> list[str]:
    """解析官方/自定义预设（extends 链 + 自身 options）为可前置的 CLI 选项 token 列表。"""
    source = loaded.path if loaded is not None else None

    def resolve(current: str, stack: list[str]) -> list[str]:
        if current in mode_presets.PRESETS_BY_KEY:
            preset = mode_presets.PRESETS_BY_KEY[current]
            if preset.command != command:
                raise ConfigError(
                    "preset",
                    f"预设 '{current}' 属于 {preset.command} 命令，不能用于 {command}",
                    source=source,
                )
            return _official_option_tokens(preset)
        if loaded is None or current not in loaded.custom_presets:
            official = "、".join(p.key for p in mode_presets.MODE_PRESETS)
            raise ConfigError(
                "preset",
                f"未知预设 '{current}'（官方预设: {official}；"
                "自定义预设需先通过 --config 载入定义）",
                source=source,
            )
        custom = loaded.custom_presets[current]
        if custom.command != command:
            raise ConfigError(
                "preset",
                f"自定义预设 '{current}' 的 command 是 {custom.command}，不能用于 {command}",
                source=source,
            )
        if current in stack:
            cycle = stack[stack.index(current):] + [current]
            raise ConfigError(
                f"custom_presets.{stack[-1]}.extends",
                "extends 形成循环: " + " -> ".join(cycle),
                source=source,
            )
        tokens: list[str] = []
        if custom.extends is not None:
            tokens.extend(resolve(custom.extends, stack + [current]))
        for name, value in custom.options.items():
            tokens.extend(_option_tokens(name, value))
        return tokens

    return resolve(key, [])


def merged_config_values(
    loaded: LoadedConfig,
    preset_key: str | None,
    command: str,
) -> dict[str, Any]:
    """返回配置层最终数值（``overrides[preset_key]`` 在下，``options`` 在上）。

    同时校验所选层里的参数是否适用于当前命令（例如 ``options.rescan_step`` 用于 check
    会报字段路径错误）。
    """
    values: dict[str, Any] = {}

    def apply_layer(mapping: dict[str, Any], prefix: str) -> None:
        for name, value in mapping.items():
            spec = PARAMETERS_BY_NAME[name]
            if command not in spec.commands:
                allowed = " / ".join(sorted(spec.commands)) or "无"
                raise ConfigError(
                    f"{prefix}.{name}",
                    f"参数 {name} 仅适用于 {allowed}，不适用于 {command}",
                    source=loaded.path,
                )
            values[name] = value

    if preset_key is not None:
        bucket = loaded.overrides.get(preset_key)
        if bucket:
            apply_layer(bucket, f"overrides.{preset_key}")
    if loaded.options:
        apply_layer(loaded.options, "options")
    return values


__all__ = [
    "ConfigError",
    "CustomPreset",
    "LoadedConfig",
    "SCHEMA_VERSION",
    "TOP_LEVEL_KEYS",
    "CUSTOM_PRESET_KEYS",
    "PRESET_TARGET_PLACEHOLDER",
    "load_config",
    "default_selected_preset",
    "preset_option_tokens",
    "merged_config_values",
]
