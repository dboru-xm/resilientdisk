"""ResilientDisk 命令行兼容 façade（V1.4.0）。

本文件只保留入口 ``main()``、旧名字重导出与共享状态转发：

* ``cli_parser.py``  —— 全部 argparse 定义（``build_parser``）；
* ``cli_dispatch.py`` —— 显式 17 子命令注册表 ``DISPATCH``；
* ``cli_commands.py`` —— 命令实现（先统一收纳；领域细拆留待后续）；
* ``cli_wizard.py``   —— 原文本向导逻辑；
* ``cli_support.py``  —— 共享 helper 与可变全局状态。

旧代码/测试/GUI 继续使用 ``resilientdisk.cli`` 的 ``cmd_*``、``_scan_config``、
``_LAST_SCAN_ID``、``_LAST_REPORT_DIR`` 等名字，行为与 V1.3.4 一致。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__
from . import check as check_report
from . import config_merge
from . import device_watch
from . import eventlog
from . import presets as mode_presets
from . import remap as drive_remap
from . import reset as usbreset
from . import verify as image_verify
from . import winio
from .paths import DataRootError, PathResolver
from .cluster import cluster_blocks
from .fs import build_file_map, probe
from .fs.partition import read_partitions
from .image import ImageError, ImageWriter, check_image_target
from .readers import BlockReader, FileReader, OffsetReader, Win32Reader
from .report import collect, export_all
from .scan import (
    REGION_LABELS,
    DeviceLost,
    Plan,
    Region,
    ScanConfig,
    ScanEngine,
    ScanStopped,
    build_plan,
    describe_plan,
    reopen_reader,
    reopen_target,
)
from .store import Store, default_db_path, row_dict, row_get
from .surgical import (
    SurgicalConfig,
    SurgicalFilterError,
    SurgicalRunner,
    cumulative_fields as surgical_cumulative_fields,
    load_file_runs as surgical_load_file_runs,
)
from .surgical import format_summary as format_surgical_summary
from .trend import compare_clusters, format_trend
from .util import IntervalSet, human_size, iso_time, now_iso, parse_size, to_json
from .viz import write_html


import types

from .paths import DataRootError, PathResolver

from . import cli_support
from .cli_support import *  # noqa: F401,F403
from .cli_commands import *  # noqa: F401,F403
from .cli_wizard import *  # noqa: F401,F403
from .cli_parser import build_parser
from .cli_dispatch import DISPATCH, READ_ONLY_COMMANDS
from . import cli_config
from .config_schema import ConfigError


# --------------------------------------------------------------------------
# 入口（原 cli.main 机械迁移；新增数据根目录尽早检查，其余行为不变）
# --------------------------------------------------------------------------
def _source_volume_letter_for_command(command, args) -> str:
    """V1.4.1：返回 scan/check/bind 直接操作的卷盘符（无则空串）。"""
    if command not in ("scan", "check", "bind"):
        return ""
    volume = getattr(args, "volume", None)
    if not volume:
        return ""
    try:
        return usbreset.volume_letter(str(volume))
    except Exception:
        return ""


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        # V1.3.0：无参数默认进入 Tkinter GUI 向导；无 tkinter 时回退到文本向导。
        return cmd_gui()
    parser = build_parser()
    args = parser.parse_args(argv)
    command = getattr(args, "command", None)
    paths = PathResolver.resolve(args)
    args._paths = paths
    # --version / --help 由 argparse 在 parse_args 内直接退出（不走到这里），
    # 因此它们不写文件、也不要求数据根目录可写。
    if command not in READ_ONLY_COMMANDS:
        # V1.4.1 安全护栏：数据根目录若位于待操作源盘上，必须在创建任何目录/写日志前拒绝，
        # 绝不能因为 --data-dir 指向源盘而把 DB/报告/日志写回源卷。
        source_letter = _source_volume_letter_for_command(command, args)
        root_drive = paths.root.drive.rstrip("\\/:").upper()
        if (
            source_letter
            and root_drive
            and root_drive == source_letter.rstrip("\\/:").upper()
        ):
            print(
                f"错误: 数据根目录 {paths.root} 不能位于待操作的源盘 {source_letter}: 上；"
                f"请用 --data-dir 指定其他磁盘上的可写目录。",
                file=sys.stderr,
            )
            return 2
        # P2：可选配置文件/预设（仅 scan/check，且只在显式 --config/--preset 或配置 preset 时生效）。
        # 在任何目录/DB/日志写入之前完成校验；非法配置打印字段路径并退出 2。
        if command in ("scan", "check"):
            try:
                args = cli_config.prepare_args(parser, argv, args, command)
            except ConfigError as exc:
                print(f"错误: {exc}", file=sys.stderr)
                return 2
            args._paths = paths
        try:
            paths.ensure_writable()
        except DataRootError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        _maybe_hint_legacy_db(args)
    try:
        try:
            handler = DISPATCH.get(command) or getattr(args, "func", None)
            if handler is None:
                print(f"未知命令: {command}", file=sys.stderr)
                return 2
            return int(handler(args) or 0)
        except KeyboardInterrupt:
            eventlog.warn("INTERRUPT", "用户中断（Ctrl+C）")
            print("\n已取消", file=sys.stderr)
            return 130
        except SystemExit:
            raise
        except Exception as exc:  # 顶层兜底，避免难看的 traceback
            eventlog.exception("ERROR", exc, "未处理异常")
            print(f"错误: {exc}", file=sys.stderr)
            if __debug__ and "--traceback" in (argv or []):
                raise
            return 1
    finally:
        # 刷新并关闭本次运行的日志文件（未启动日志时是空操作）。
        eventlog.shutdown()



# --------------------------------------------------------------------------
# 兼容 façade：可读写共享状态 + monkeypatch 转发
# --------------------------------------------------------------------------
_STATE_NAMES = frozenset(['_LAST_SCAN_ID', '_LAST_REPORT_DIR', '_LEGACY_DB_HINT_SHOWN', '_GHOST_LETTER_HINT_SHOWN', '_MOUNTVOL_SCRUB_DONE'])
_PROPAGATE_EXCLUDE = frozenset({"main"})


def _implementation_modules():
    """返回实际实现模块（用于把旧测试对 cli.* 的 patch 转发到实现处）。"""
    modules = []
    for short in (
        "cli_support", "cli_commands", "cli_wizard", "cli_parser", "cli_dispatch",
    ):
        module = sys.modules.get(f"{__package__}.{short}")
        if module is not None:
            modules.append(module)
    return modules


class _CliFacadeModule(types.ModuleType):
    """让 ``cli._LAST_*`` 等共享状态读写真正落到 cli_support。

    ``cli._LAST_SCAN_ID = 42`` / ``cli._LAST_REPORT_DIR = path`` 等旧写法必须继续
    生效（GUID/测试直接读写），所以状态不做静态值重导出，而是经
    ``__getattr__`` / ``__setattr__`` 转发。其他旧名字被 monkeypatch 时也同步到
    实际持有该名字的实现模块，保证 ``mock.patch.object(cli, "_open_target")`` 等
    既有测试写法不变。
    """

    def __getattr__(self, name):
        if name in _STATE_NAMES:
            from . import cli_support as _support

            try:
                return getattr(_support, name)
            except AttributeError:
                pass
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in _STATE_NAMES:
            from . import cli_support as _support

            setattr(_support, name, value)
            return
        types.ModuleType.__setattr__(self, name, value)
        if name.startswith("__") or name in _PROPAGATE_EXCLUDE:
            return
        for module in _implementation_modules():
            if module is not self and name in module.__dict__:
                try:
                    setattr(module, name, value)
                except Exception:
                    pass

    def __delattr__(self, name):
        if name in _STATE_NAMES:
            from . import cli_support as _support

            delattr(_support, name)
            return
        types.ModuleType.__delattr__(self, name)
        if name.startswith("__") or name in _PROPAGATE_EXCLUDE:
            return
        for module in _implementation_modules():
            if module is not self and name in module.__dict__:
                try:
                    delattr(module, name)
                except Exception:
                    pass


sys.modules[__name__].__class__ = _CliFacadeModule
