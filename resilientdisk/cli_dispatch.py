"""V1.4.0：CLI 显式命令注册表（17 个子命令；无参数入口 cmd_gui 不在表内）。"""

from __future__ import annotations

from .cli_commands import (
    cmd_devices,
    cmd_volumes,
    cmd_bind,
    cmd_scan,
    cmd_check,
    cmd_resume,
    cmd_surgical,
    cmd_verify,
    cmd_scans,
    cmd_info,
    cmd_files,
    cmd_cluster,
    cmd_compare,
    cmd_report,
    cmd_visualize,
    cmd_doctor,
)
from .cli_wizard import _cmd_wizard_command

#: 显式命令注册表：子命令名 → 处理函数（argparse 的 args.func 指向同一函数对象）。
DISPATCH = {
    "devices": cmd_devices,
    "volumes": cmd_volumes,
    "bind": cmd_bind,
    "scan": cmd_scan,
    "check": cmd_check,
    "resume": cmd_resume,
    "surgical": cmd_surgical,
    "verify": cmd_verify,
    "scans": cmd_scans,
    "info": cmd_info,
    "files": cmd_files,
    "cluster": cmd_cluster,
    "compare": cmd_compare,
    "report": cmd_report,
    "visualize": cmd_visualize,
    "doctor": cmd_doctor,
    "wizard": _cmd_wizard_command,
}

#: 不写数据根目录的只读命令（doctor 自行诊断并给出可写性/旧库提示）。
READ_ONLY_COMMANDS = frozenset({"devices", "volumes", "doctor"})

__all__ = ["DISPATCH", "READ_ONLY_COMMANDS"]
