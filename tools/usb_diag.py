#!/usr/bin/env python3
"""USB 拓扑诊断脚本（ResilientDisk 自动软复位备用/深入分析）。

用法（在管理员 PowerShell 中，从 ResilientDisk 项目根目录运行）：

    python tools/usb_diag.py --list
    python tools/usb_diag.py --volume G
    python tools/usb_diag.py --watch
    python tools/usb_diag.py --watch --volume G

``--watch`` 会先提示拔下设备、按回车后插入，然后打印：

* 盘符、卷 GUID、物理磁盘号；
* 物理磁盘 PNPDeviceID（可直接用于 ``pnputil /restart-device``）；
* 卷 → 磁盘 → USBSTOR → USB\\VID... → Hub 的完整节点树；
* 每个节点的 Location 信息（例如 Port_#0003.Hub_#0003）；
* USB 父设备、父 Hub、端口号和 Hub 接口路径；
* 可直接复制执行的 pnputil / IOCTL_USB_HUB_CYCLE_PORT 调试参数。

脚本只读设备信息，不会自动重启任何设备。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 允许从项目根目录直接运行：python tools/usb_diag.py
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from resilientdisk import device_watch, reset, winio  # noqa: E402
from resilientdisk.store import Store  # noqa: E402


def _current_volumes() -> dict[str, dict]:
    return {
        str(volume.get("letter") or "").upper(): volume
        for volume in winio.list_volumes()
        if int(volume.get("total_bytes") or 0) > 0
    }


def _print_tree(info: dict) -> None:
    print(f"卷: {info.get('letter')}:")
    print(f"  卷 GUID: {info.get('volume_name') or '-'}")
    print(f"  物理磁盘号: {info.get('disk_number')}")
    print(f"  物理磁盘 PNPDeviceID: {info.get('disk_instance') or '-'}")
    print(f"  USB 父设备: {info.get('usb_instance') or '-'}")
    print(f"  父 Hub: {info.get('hub_instance') or '-'}")
    print(f"  端口号: {info.get('port') or '-'}")
    print(f"  Hub 接口路径: {info.get('hub_path') or '-'}")
    print(f"  是否 USB: {'是' if info.get('is_usb') else '否'}")
    print("\n  设备节点树（卷/磁盘 → 根）：")
    chain = info.get("chain") or []
    if not chain:
        print("    （无法枚举；请确认设备已健康挂载并以管理员运行）")
    for index, node in enumerate(chain):
        indent = "    " + "  " * index
        print(f"{indent}[{index}] {node.get('instance_id') or '-'}")
        if node.get("description"):
            print(f"{indent}    描述: {node['description']}")
        if node.get("class"):
            print(f"{indent}    类: {node['class']}")
        if node.get("location"):
            print(f"{indent}    Location: {node['location']}")
        if node.get("address"):
            print(f"{indent}    Address/Port: {node['address']}")

    print("\n  建议调试命令（管理员 PowerShell）：")
    if info.get("disk_instance"):
        print(f'    pnputil /restart-device "{info["disk_instance"]}"')
    else:
        print("    （没有捕获到物理磁盘 PNPDeviceID，无法给出 pnputil 命令）")
    if info.get("hub_instance") and info.get("port"):
        print(
            "    Hub 端口复位参数: "
            f'Hub="{info["hub_instance"]}", Port={info["port"]}, '
            f'IOCTL=0x00220444 (USB_CYCLE_PORT_PARAMS)'
        )
        if info.get("hub_path"):
            print(f'    Hub 接口路径: "{info["hub_path"]}"')
    if not info.get("is_usb"):
        print("    注意: 非 USB 设备，ResilientDisk 不会自动软复位。")


def _capture_and_print(volume: dict) -> dict:
    info = reset.inspect_volume(volume.get("path") or f"\\\\.\\{volume['letter']}:")
    print("=" * 72)
    print(
        f"盘符 {volume.get('letter')}:  {volume.get('filesystem') or '未知'}"
        f"  {int(volume.get('total_bytes') or 0) / (1 << 30):.1f} GB"
        f"  标签={volume.get('label') or '-'}  类型={volume.get('drive_type') or '-'}"
    )
    _print_tree(info)
    return info


def cmd_list(args) -> int:
    print("当前有容量的卷：")
    volumes = _current_volumes()
    if not volumes:
        print("  （未发现）")
    for letter, volume in sorted(volumes.items()):
        print(
            f"  {letter}:  {volume.get('filesystem') or '未知':6s}"
            f"  {int(volume.get('total_bytes') or 0) / (1 << 30):8.1f} GB"
            f"  {volume.get('drive_type') or ''}"
        )
    try:
        store = Store(args.db)
        bindings = store.list_device_bindings()
        store.close()
    except Exception as exc:
        print(f"\n读取绑定失败: {exc}")
        return 0
    print("\n已保存的自动软复位绑定：")
    if not bindings:
        print("  （无；可运行 resilientdisk bind 或 python tools/usb_diag.py --watch）")
    for binding in bindings:
        print(f"  {device_watch.format_binding(binding)}")
    return 0


def cmd_volume(args) -> int:
    letter = str(args.volume).upper().rstrip("\\").rstrip(":")
    volumes = _current_volumes()
    volume = volumes.get(letter)
    if volume is None:
        print(f"当前未找到卷 {letter}:；请插入设备或改用 --watch。", file=sys.stderr)
        return 3
    _capture_and_print(volume)
    return 0


def cmd_watch(args) -> int:
    letter = (
        str(args.volume).upper().rstrip("\\").rstrip(":")
        if args.volume
        else ""
    )
    baseline = set(_current_volumes())
    print("=" * 72)
    print(" USB 拓扑诊断：请拔下目标设备，按回车后插入设备 ...")
    print("=" * 72)
    try:
        input()
    except EOFError:
        print("输入已结束，取消。", file=sys.stderr)
        return 2
    found = device_watch.wait_for_insertion(
        timeout_s=float(args.timeout),
        baseline=baseline,
        require_letter=letter or None,
        on_status=lambda message: print(f"  {message}", file=sys.stderr),
    )
    if not found:
        print(
            f"等待超时（{args.timeout:g}s），未捕获到新设备。"
            "请确认是 USB 设备、已插入，并以管理员运行。",
            file=sys.stderr,
        )
        return 3
    for volume in found:
        try:
            _capture_and_print(volume)
        except Exception as exc:
            print(f"诊断 {volume.get('letter')}: 失败: {exc}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ResilientDisk USB 拓扑/InstanceID 诊断（只读，不自动重启设备）"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="列出当前卷与已保存绑定")
    mode.add_argument("--watch", action="store_true", help="等待设备插入后诊断")
    parser.add_argument(
        "--volume", help="诊断当前已插入的指定盘符（如 G）；可与 --watch 组合过滤"
    )
    parser.add_argument("--timeout", type=float, default=180.0, help="--watch 等待秒数")
    parser.add_argument(
        "--db", default=None,
        help="SQLite 路径（默认 %%LOCALAPPDATA%%\\ResilientDisk\\resilientdisk.db）",
    )
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list:
        return cmd_list(args)
    if args.watch:
        return cmd_watch(args)
    if args.volume:
        return cmd_volume(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
