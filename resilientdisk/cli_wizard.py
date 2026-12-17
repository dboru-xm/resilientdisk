"""V1.4.0：原文本交互向导逻辑（cli.py 仅保留兼容 façade 入口）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import cli_support, winio
from .cli_support import *  # noqa: F401,F403
from .paths import PathResolver
from .util import human_size


def main(argv=None) -> int:
    """动态转发到兼容 façade ``cli.main``（测试/ GUI 对 cli.main 的 patch 仍生效）。"""
    from . import cli as _cli

    return _cli.main(argv)


# --------------------------------------------------------------------------
# 以下为原 cli.py 的原文本向导逻辑（纯机械迁移，交互不变）
# --------------------------------------------------------------------------
def _volume_line(index: int, volume: dict) -> str:
    filesystem = volume.get("filesystem") or "未知"
    label = (volume.get("label") or "").strip()
    drive_type = volume.get("drive_type") or ""
    size = human_size(volume.get("total_bytes") or 0)
    line = f"  [{index}] {volume.get('root', ''):<4} {filesystem:<6} {size:>9}"
    extras = " · ".join(part for part in (label, drive_type) if part)
    if extras:
        line += f"  {extras}"
    return line


def _ask_volume(volumes: list[dict]) -> dict | None:
    while True:
        raw = input("请输入盘符或编号（例如 G 或 1，输入 q 退出）: ").strip()
        if raw.lower() in ("q", "quit", "exit"):
            return None
        if raw.isdigit():
            index = int(raw)
            if 0 <= index < len(volumes):
                return volumes[index]
            print("  ✗ 编号超出范围，请重新输入。")
            continue
        letter = raw.rstrip("\\").rstrip(":").upper()
        if len(letter) == 1:
            for volume in volumes:
                if str(volume.get("letter", "")).upper() == letter:
                    return volume
        print("  ✗ 输入无效，请输入列表中的盘符或编号。")


def _ask_mode() -> int:
    print("\n请选择操作模式：")
    print("  [1] 快速预演（只生成扫描计划，不读取数据，最安全）")
    print("  [2] 标准扫描（默认参数）")
    print("  [3] 极端保守扫描（--block-size 64K --timeout 10，适合不稳定设备）")
    print("  [4] 极限温柔抢救模式（边扫边存 + 假死熔断 + 第二轮回头补扫，适用于濒死设备）")
    while True:
        raw = input("请选择 [1/2/3/4]（默认 1）: ").strip() or "1"
        if raw in ("1", "2", "3", "4"):
            return int(raw)
        print("  ✗ 请输入 1、2、3 或 4。")


def _ask_image_path(source_letter: str | None = None) -> str:
    """询问镜像路径；直接回车默认写到数据根目录下的 ResilientDisk_Images。

    V1.4.0 起默认路径来自统一 ``PathResolver``（冻结版 exe 同目录 / 源码运行 CWD）。
    若默认根目录就在源盘上，默认改到用户目录，避免把镜像写回正在抢救的设备；
    用户手工输入源盘路径也会被拒绝并重新询问。
    """
    stamp = _timestamp()
    default_name = f"rescue_{stamp}.img"
    default = PathResolver.resolve().default_image_path(stamp)
    source_drive = f"{source_letter.upper()}:" if source_letter else None
    if source_drive and default.resolve().drive.upper() == source_drive:
        fallback = Path.home() / "ResilientDisk_Images" / default_name
        if fallback.resolve().drive.upper() == source_drive:
            default = None
            print(
                f"⚠ 数据根目录和用户目录都位于源盘 {source_drive}，"
                f"请手工输入其他磁盘上的镜像路径"
            )
        else:
            print(f"⚠ 数据根目录位于源盘 {source_drive}，默认镜像改为 {fallback}")
            default = fallback
    prompt = "请输入镜像保存路径（如 D:\\rescue\\disk.img，直接回车使用默认数据目录）: "
    while True:
        raw = input(prompt).strip()
        if not raw:
            if default is None:
                print("  ✗ 当前没有安全的默认路径，请输入其他磁盘上的路径。")
                continue
            path = default
        else:
            path = Path(raw).expanduser()
            if raw.endswith(("\\", "/")) or path.is_dir():
                path = path / default_name
            elif not path.suffix:
                path = Path(str(path) + ".img")
        if source_drive and path.resolve().drive.upper() == source_drive:
            print(f"  ✗ 镜像不能保存在正在抢救的源盘 {source_drive}，请换一个路径。")
            continue
        print(f"镜像将保存到: {path}")
        return str(path)


def _scan_args_for(volume: dict, mode: int, image_path: str | None = None) -> list[str]:
    args = ["scan", "--volume", str(volume.get("letter", "")), "--yes"]
    if mode == 1:
        args.append("--plan-only")
    elif mode == 3:
        args.extend(["--block-size", "64K", "--timeout", "10"])
    elif mode == 4:
        if not image_path:
            raise ValueError("极限温柔抢救模式需要镜像路径")
        args.extend(
            [
                "--make-image", image_path,
                "--block-size", "512K",
                "--timeout", "3",
                "--retries", "0",
                "--escape-after", "2",
                "--escape-step", "1M",
                "--escape-max-step", "4M",
                "--probe-size", "4K",
                "--gentle",
                "--cooldown", "1.5",
                "--rescan-step", "4K",
                "--rescan-timeout", "2",
                "--auto-reset",
            ]
        )
    return args


def _pause_on_exit(code: int = 0) -> None:
    """双击 exe 时窗口不要一闪而过；中断/掉盘退出时不暂停，避免“按回车也不退”。"""
    if not getattr(sys, "frozen", False):
        return
    if code in (130, 3):
        return
    try:
        input("\n按回车键退出...")
    except (EOFError, KeyboardInterrupt):
        pass


def cmd_wizard() -> int:
    code = 2
    try:
        code = _wizard_body()
        return code
    except EOFError:
        print("\n输入已结束，退出。")
        code = 2
        return code
    except KeyboardInterrupt:
        print("\n已取消。")
        code = 130
        return code
    finally:
        _pause_on_exit(code)


def _cmd_wizard_command(_args) -> int:
    """`resilientdisk wizard` 子命令入口（传给 main 的 func 需要接收 args）。"""
    return cmd_wizard()


def cmd_gui() -> int:
    """V1.3.0 默认入口：Tkinter GUI 向导；无 tkinter/Tk 时回退到原文本向导。"""
    try:
        import tkinter  # noqa: F401  仅探测标准库是否可用
        from . import gui
    except Exception:
        return cmd_wizard()
    try:
        return gui.run_gui()
    except gui.TkUnavailableError:
        return cmd_wizard()


def _wizard_body() -> int:
    print("=" * 62)
    print(" ResilientDisk 交互向导")
    print("=" * 62)
    print("提示: 如需掉盘后自动软复位，可先运行 `resilientdisk bind` 捕获设备 InstanceID；")
    print("      直接扫描时也会在设备健康时自动捕获。")

    if not winio.IS_WINDOWS:
        print("本向导只支持 Windows。")
        return 2
    try:
        volumes = [v for v in winio.list_volumes() if int(v.get("total_bytes") or 0) > 0]
    except OSError as exc:
        print(f"枚举卷失败：{exc}")
        return 2
    if not volumes:
        print("未发现可用卷。请确认设备已插好，并以管理员身份运行。")
        return 2

    print("\n检测到以下卷：")
    for index, volume in enumerate(volumes):
        print(_volume_line(index, volume))

    volume = _ask_volume(volumes)
    if volume is None:
        print("已取消。")
        return 0

    # V1.0.1 防呆：大容量设备在向导里就先拦一次，避免一路走到镜像创建才发现。
    if not _warn_large_target(int(volume.get("total_bytes") or 0)):
        return 0

    mode = _ask_mode()
    mode_text = {
        1: "快速预演",
        2: "标准扫描",
        3: "极端保守扫描",
        4: "极限温柔抢救模式（.img）",
    }[mode]
    print(
        f"\n目标：{volume.get('root')}"
        f"（{volume.get('filesystem') or '未知'}，{human_size(volume.get('total_bytes') or 0)}）"
    )
    print(f"模式：{mode_text}")

    image_path = None
    if mode == 4:
        image_path = _ask_image_path(volume.get("letter"))
        print(f"镜像：{image_path}")

    if not winio.is_admin():
        print("\n⚠ 当前不是管理员权限，无法读取物理磁盘/卷。")
        print("  请右键 resilientdisk.exe → “以管理员身份运行”，")
        print("  或在“管理员 PowerShell”中启动本程序后重试。")
        return 2

    answer = input("继续？[Y/n]: ").strip().lower()
    if answer not in ("", "y", "yes"):
        print("已取消。")
        return 0

    args = _scan_args_for(volume, mode, image_path)
    cli_support._LAST_SCAN_ID = None
    print("\n开始执行：" + " ".join(args))
    try:
        code = main(args)
    except PermissionError as exc:
        print(f"\n权限不足：{exc}")
        print("请右键 resilientdisk.exe → “以管理员身份运行”后重试。")
        return 2

    if code == 2:
        print("\n无法读取该卷：权限不足或设备被占用。")
        print("请右键 resilientdisk.exe → “以管理员身份运行”后重试。")
        return 2
    if code in (130, 3):
        # 用户中断 / 掉盘退出：断点和部分报告已保存，直接退出，不再 visualize/暂停。
        return code

    scan_id = cli_support._LAST_SCAN_ID
    if mode != 1 and scan_id and code == 0:
        print("\n扫描结束，生成可视化报告 ...")
        main(["visualize", str(scan_id), "--no-open"])
    elif mode == 1:
        print("\n预演完成（未写入扫描记录，也未读取数据）。")
    else:
        print("\n未获得扫描记录，跳过可视化。")
    return code


__all__ = ['_volume_line', '_ask_volume', '_ask_mode', '_ask_image_path', '_scan_args_for', '_pause_on_exit', 'cmd_wizard', '_cmd_wizard_command', 'cmd_gui', '_wizard_body']
