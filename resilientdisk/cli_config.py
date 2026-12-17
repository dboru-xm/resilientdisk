"""P2 CLI 配置接入层：``--config`` 加载、``--preset`` 展开与分层优先级应用。

只在显式 ``resilientdisk scan/check ... --config PATH`` 时读取配置文件；
默认不加载任何文件（不读 CWD，不读环境变量）。其他命令的解析器没有
``--config`` / ``--preset``，由 argparse 直接报参数错误（退出 2）。

优先级：**CLI 显式 > 配置 options > 配置 overrides[选中预设] > 选中预设 > 内置默认**。
"""

from __future__ import annotations

from . import config_schema, parameters
from .config_schema import ConfigError, LoadedConfig, load_config


def _command_index(argv: list[str], command: str) -> int | None:
    """在原始 argv 中定位子命令 token（跳过命令前的全局选项及其取值）。"""
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("--data-dir", "--db"):
            index += 2
            continue
        if token.startswith("--data-dir=") or token.startswith("--db="):
            index += 1
            continue
        if token.startswith("-") and token != "-":
            index += 1
            continue
        return index if token == command else None
    return None


def _cli_explicit_fields(args, command: str) -> set[str]:
    """原始（未展开预设的）CLI 参数里显式给出的可外置字段集合。"""
    explicit: set[str] = set()
    for name in parameters.CONFIG_PARAMETER_NAMES:
        spec = parameters.PARAMETERS_BY_NAME[name]
        if command not in spec.commands:
            continue
        dest = spec.cli_dest or name
        if getattr(args, dest, None) is not None:
            explicit.add(name)
    return explicit


def prepare_args(parser, argv, args, command: str):
    """在命令分发前应用配置与预设。返回新的（或同一个）argparse Namespace。

    失败抛 :class:`ConfigError`（由 ``cli.main`` 统一打印并返回 2）。
    """
    original_argv = [str(token) for token in argv]
    config_path = getattr(args, "config", None)
    loaded: LoadedConfig | None = load_config(config_path) if config_path is not None else None

    selected = getattr(args, "preset", None)
    if selected is None and loaded is not None:
        selected = loaded.preset

    tokens: list[str] = []
    if selected is not None:
        tokens = config_schema.preset_option_tokens(loaded, selected, command)

    final_args = args
    if tokens:
        index = _command_index(original_argv, command)
        if index is None:  # pragma: no cover - main() 从已成功解析的 argv 进入
            raise ConfigError("preset", "无法在命令行中定位子命令以注入预设参数")
        expanded_argv = original_argv[: index + 1] + tokens + original_argv[index + 1:]
        final_args = parser.parse_args(expanded_argv)
        # 保留 main() 注入的内部属性
        final_args._paths = getattr(args, "_paths", None)

    explicit = _cli_explicit_fields(args, command)
    applied: dict[str, object] = {}
    if loaded is not None:
        override_key = selected
        if override_key is None:
            override_key = config_schema.default_selected_preset(args, command)
        values = config_schema.merged_config_values(loaded, override_key, command)
        for name, value in values.items():
            if name in explicit:
                continue
            spec = parameters.PARAMETERS_BY_NAME[name]
            dest = spec.cli_dest or name
            setattr(final_args, dest, value)
            applied[name] = value

    final_args._loaded_config = loaded
    final_args._selected_preset = selected
    final_args._config_applied = applied
    return final_args


__all__ = ["ConfigError", "load_config", "prepare_args"]
