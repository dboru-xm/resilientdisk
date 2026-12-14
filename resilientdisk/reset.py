"""USB 设备“软复位 / 软重连”（best effort）。

Windows 没有公开的“软件拔插”API，但下面三条路径可以在管理员权限下让 USB
设备节点重新枚举：

1. ``IOCTL_USB_HUB_CYCLE_PORT``：对目标 USB 设备所在父 Hub 的端口下发端口
   复位（Microsoft 文档：Windows 8+、管理员；等价于设备管理器里的禁用/启用）。
2. ``pnputil /restart-device <instance>``：Windows 10 1903+ 自带的设备重启。
3. SetupAPI ``DIF_PROPERTYCHANGE``（DICS_DISABLE / DICS_ENABLE）：DevCon 的
   经典做法，作为最后兜底。

限制与风险（必须如实告知用户）：

* 需要管理员权限；非 USB 设备（内置 SATA/NVMe/虚拟盘）不会尝试。
* 端口复位/设备重启后，Windows 可能重新分配盘符；本模块只负责“复位”，
  重新打开由调用方按原路径重试，失败则回落到人工拔插提示。
* 某些主板/ Hub 驱动会拒绝端口复位；这时自动重连失败，仍保留人工提示。
* 该操作只作用于 USB Hub/设备节点，**不会向源磁盘写入任何数据**。

v0.4.2 关键修复：复位命令下发后**不再用固定 ``time.sleep()`` 猜枚举时间**，
而是每 0.5 秒做一次「CreateFile + IOCTL_STORAGE_CHECK_VERIFY」探测，
默认最多等 15 秒（``--reset-wait``）。探测通过立即返回成功，
超时才降级为人工拔插提示，并在日志里留下每一次探测的错误码。
"""

from __future__ import annotations

import ctypes
import os
import shutil
import struct
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from . import eventlog, winio

IS_WINDOWS = os.name == "nt"

# SetupAPI / CfgMgr32 常量
DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010
DIF_PROPERTYCHANGE = 0x00000012
DICS_ENABLE = 0x00000001
DICS_DISABLE = 0x00000002
DICS_FLAG_GLOBAL = 0x00000001
CM_DRP_DEVICEDESC = 0x00000000
CM_DRP_CLASS = 0x00000008
CM_DRP_MFG = 0x0000000C
CM_DRP_FRIENDLYNAME = 0x0000000D
CM_DRP_LOCATION_INFORMATION = 0x0000000E
CM_DRP_ADDRESS = 0x0000001D
CM_GET_DEVICE_INTERFACE_LIST_PRESENT = 0x00000000
CR_SUCCESS = 0

# 允许 pnputil 重启的 USB 设备节点前缀。内置 SATA/NVMe/虚拟盘必须拒绝。
_USB_INSTANCE_PREFIXES = ("USB\\", "USBSTOR\\")

# v1.0：复位后若连续探测到 ERROR_ACCESS_DENIED(5)，说明旧卷挂载点已经卡死。
# 先尝试 mountvol <盘符>: /D 强制卸载；此后只再给 5 秒，仍不可访问就立刻
# 降级为人工拔插，不再把 15 秒等待窗口全部耗在死等上。
_ACCESS_DENIED_STREAK = 2
_MOUNTVOL_GRACE_S = 5.0

GUID_DEVINTERFACE_VOLUME = "{53f5630d-b6bf-11d0-94f2-00a0c91efb8b}"
GUID_DEVINTERFACE_DISK = "{53f56307-b6bf-11d0-94f2-00a0c91efb8b}"
GUID_DEVINTERFACE_USB_HUB = "{f18a0e88-c30c-11d0-8815-00a0c906bed8}"


@dataclass
class UsbTarget:
    """USB 设备及其父 Hub/端口信息。"""

    usb_instance: str
    hub_instance: str
    port: int
    hub_path: str = ""

    def describe(self) -> str:
        return (
            f"{self.usb_instance}（父 Hub {self.hub_instance}，端口 {self.port}）"
            if self.port
            else f"{self.usb_instance}（端口未知）"
        )


@dataclass
class ResetResult:
    ok: bool
    method: str
    message: str
    target: UsbTarget | None = None
    # v0.4.2：复位后的轮询探测结果
    poll_attempts: int = 0
    poll_elapsed_s: float = 0.0
    last_probe: dict | None = None

    def describe_poll(self) -> str:
        """把最后一次探测结果格式化成一行中文，便于日志/终端阅读。"""
        if not self.poll_attempts:
            return "未探测"
        return _describe_probe(
            self.last_probe or {}, self.poll_attempts, self.poll_elapsed_s
        )


@dataclass
class ReadyProbe:
    """复位后轮询探测的结果。"""

    ok: bool
    attempts: int
    elapsed_s: float
    last: dict = field(default_factory=dict)
    stopped_early: bool = False
    stop_reason: str = ""


def _describe_probe(last: dict, attempts: int, elapsed_s: float) -> str:
    method = last.get("method") or "unknown"
    code = last.get("winerror")
    if last.get("ok"):
        return f"第 {attempts} 次探测：就绪成功（{method}，{elapsed_s:.1f}s）"
    text = f"第 {attempts} 次探测：设备未就绪（{method}"
    if code:
        name = eventlog.winerror_name(code)
        text += f"，WinError {int(code)}" + (f" {name}" if name else "")
    text += f"，{elapsed_s:.1f}s"
    message = str(last.get("message") or "").strip()
    if message:
        text += f"：{message}"
    return text + "）"


def wait_until_ready(
    path: str,
    timeout_s: float = 15.0,
    interval_s: float = 0.5,
    probe: Callable[[str], dict] | None = None,
    on_poll: Callable[[int, dict, float], None] | None = None,
) -> ReadyProbe:
    """每 ``interval_s`` 秒探测一次卷是否重新枚举就绪，直到超时。

    每次探测都是「重新 CreateFile 打开卷 + IOCTL_STORAGE_CHECK_VERIFY」
    （即 :func:`winio.check_volume_ready`）。这正是 v0.4.1 软复位失败的根因：
    固定 sleep 猜枚举时间，设备还没就绪就急着重连。

    ``probe`` 可注入（测试用）；``on_poll`` 在每次探测后回调
    （attempt, result, elapsed）。超时返回 ``ok=False``，由调用方降级为
    人工拔插提示。
    """
    timeout_s = max(0.0, float(timeout_s))
    interval_s = max(0.05, float(interval_s))
    probe_fn = probe or (
        lambda target: winio.check_volume_ready(
            target, timeout_s=min(2.0, max(0.5, interval_s * 4))
        )
    )
    began = time.monotonic()
    deadline = began + timeout_s
    attempts = 0
    last: dict = {}
    while True:
        attempts += 1
        try:
            last = dict(probe_fn(path) or {})
        except Exception as exc:  # 探测本身失败不能把复位流程打崩
            last = {
                "ok": False,
                "method": "exception",
                "winerror": getattr(exc, "winerror", None),
                "message": f"{type(exc).__name__}: {exc}",
            }
        elapsed = time.monotonic() - began
        outcome = None
        if on_poll is not None:
            try:
                outcome = on_poll(attempts, last, elapsed)
            except Exception:
                outcome = None
        if last.get("ok"):
            return ReadyProbe(True, attempts, elapsed, last)
        if outcome is False:
            # on_poll 主动要求提前结束（例如 mountvol 后 5 秒仍 ACCESS_DENIED）
            return ReadyProbe(
                False, attempts, elapsed, last,
                stopped_early=True, stop_reason="poll_stopped",
            )
        now = time.monotonic()
        if now >= deadline:
            return ReadyProbe(False, attempts, now - began, last)
        time.sleep(min(interval_s, max(0.0, deadline - now)))


if IS_WINDOWS:
    from ctypes import wintypes as _w

    _setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    _cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", _w.DWORD),
            ("ClassGuid", GUID),
            ("DevInst", _w.DWORD),
            ("Reserved", ctypes.c_size_t),
        ]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", _w.DWORD),
            ("InterfaceClassGuid", GUID),
            ("Flags", _w.DWORD),
            ("Reserved", ctypes.c_size_t),
        ]

    class SP_CLASSINSTALL_HEADER(ctypes.Structure):
        _fields_ = [
            ("cbSize", _w.DWORD),
            ("InstallFunction", _w.DWORD),
        ]

    class SP_PROPCHANGE_PARAMS(ctypes.Structure):
        _fields_ = [
            ("ClassInstallHeader", SP_CLASSINSTALL_HEADER),
            ("StateChange", _w.DWORD),
            ("Scope", _w.DWORD),
            ("HwProfile", _w.DWORD),
        ]

    _setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(GUID), _w.LPCWSTR, ctypes.c_void_p, _w.DWORD
    ]
    _setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    _setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    _setupapi.SetupDiDestroyDeviceInfoList.restype = _w.BOOL
    _setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
        _w.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ]
    _setupapi.SetupDiEnumDeviceInterfaces.restype = _w.BOOL
    _setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
        _w.DWORD, ctypes.POINTER(_w.DWORD), ctypes.POINTER(SP_DEVINFO_DATA),
    ]
    _setupapi.SetupDiGetDeviceInterfaceDetailW.restype = _w.BOOL
    _setupapi.SetupDiCreateDeviceInfoList.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
    _setupapi.SetupDiOpenDeviceInfoW.argtypes = [
        ctypes.c_void_p, _w.LPCWSTR, ctypes.c_void_p, _w.DWORD,
        ctypes.POINTER(SP_DEVINFO_DATA),
    ]
    _setupapi.SetupDiOpenDeviceInfoW.restype = _w.BOOL
    _setupapi.SetupDiSetClassInstallParamsW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.c_void_p, _w.DWORD,
    ]
    _setupapi.SetupDiSetClassInstallParamsW.restype = _w.BOOL
    _setupapi.SetupDiCallClassInstaller.argtypes = [
        _w.DWORD, ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
    ]
    _setupapi.SetupDiCallClassInstaller.restype = _w.BOOL

    _cfgmgr32.CM_Get_Parent.argtypes = [
        ctypes.POINTER(_w.DWORD), _w.DWORD, _w.ULONG
    ]
    _cfgmgr32.CM_Get_Parent.restype = _w.ULONG
    _cfgmgr32.CM_Locate_DevNodeW.argtypes = [
        ctypes.POINTER(_w.DWORD), _w.LPCWSTR, _w.ULONG
    ]
    _cfgmgr32.CM_Locate_DevNodeW.restype = _w.ULONG
    _cfgmgr32.CM_Get_Device_ID_Size.argtypes = [
        ctypes.POINTER(_w.ULONG), _w.DWORD, _w.ULONG
    ]
    _cfgmgr32.CM_Get_Device_ID_Size.restype = _w.ULONG
    _cfgmgr32.CM_Get_Device_IDW.argtypes = [
        _w.DWORD, _w.LPWSTR, _w.ULONG, _w.ULONG
    ]
    _cfgmgr32.CM_Get_Device_IDW.restype = _w.ULONG
    _cfgmgr32.CM_Get_DevNode_Registry_PropertyW.argtypes = [
        _w.DWORD, _w.ULONG, ctypes.POINTER(_w.ULONG), ctypes.c_void_p,
        ctypes.POINTER(_w.ULONG), _w.ULONG,
    ]
    _cfgmgr32.CM_Get_DevNode_Registry_PropertyW.restype = _w.ULONG
    _cfgmgr32.CM_Get_Device_Interface_List_SizeW.argtypes = [
        ctypes.POINTER(_w.ULONG), ctypes.POINTER(GUID), _w.LPCWSTR, _w.ULONG
    ]
    _cfgmgr32.CM_Get_Device_Interface_List_SizeW.restype = _w.ULONG
    _cfgmgr32.CM_Get_Device_Interface_ListW.argtypes = [
        ctypes.POINTER(GUID), _w.LPCWSTR, _w.LPWSTR, _w.ULONG, _w.ULONG
    ]
    _cfgmgr32.CM_Get_Device_Interface_ListW.restype = _w.ULONG


def _guid(text: str) -> "GUID":
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise RuntimeError("USB 软复位只支持 Windows")


def _open_control(path: str):
    """以最小权限打开设备接口，必要时退回只读。"""
    last: OSError | None = None
    for access in (0, winio.GENERIC_READ):
        try:
            return winio.open_for_ioctl(path, access=access)
        except OSError as exc:
            last = exc
    raise last or OSError(5, f"无法打开 {path}")


def _enumerate_interfaces(class_guid: str, with_devdata: bool = True):
    """枚举某类设备接口，返回 (设备路径, SP_DEVINFO_DATA) 或仅路径。"""
    guid = _guid(class_guid)
    flags = DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    hdev = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, flags
    )
    if not hdev or hdev == winio.INVALID_HANDLE_VALUE:
        return
    # cbSize 在 64 位是 8（结构体按 8 字节对齐），但 DevicePath 从偏移 4 开始
    # （DWORD 后紧跟 WCHAR，WCHAR 对齐 2）。不要把 cbSize 当作字符串偏移。
    cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    string_offset = 4
    try:
        index = 0
        while True:
            interface = SP_DEVICE_INTERFACE_DATA()
            interface.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                hdev, None, ctypes.byref(guid), index, ctypes.byref(interface)
            ):
                break
            required = _w.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(interface), None, 0, ctypes.byref(required), None
            )
            if required.value:
                buffer = ctypes.create_string_buffer(required.value)
                struct.pack_into("<I", buffer, 0, cb_size)
                devdata = SP_DEVINFO_DATA()
                devdata.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
                ok = _setupapi.SetupDiGetDeviceInterfaceDetailW(
                    hdev,
                    ctypes.byref(interface),
                    ctypes.cast(buffer, ctypes.c_void_p),
                    required.value,
                    ctypes.byref(required),
                    ctypes.byref(devdata) if with_devdata else None,
                )
                if ok:
                    path = ctypes.wstring_at(
                        ctypes.addressof(buffer) + string_offset
                    )
                    if path:
                        yield (path, devdata) if with_devdata else path
            index += 1
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hdev)


def _devnode_instance_id(devinst: int) -> str:
    size = _w.ULONG(0)
    _cfgmgr32.CM_Get_Device_ID_Size(ctypes.byref(size), devinst, 0)
    if size.value <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(size.value + 1)
    if _cfgmgr32.CM_Get_Device_IDW(devinst, buffer, len(buffer), 0) != CR_SUCCESS:
        return ""
    return buffer.value


def _parent_devinst(devinst: int) -> int | None:
    parent = _w.DWORD(0)
    status = _cfgmgr32.CM_Get_Parent(ctypes.byref(parent), devinst, 0)
    return int(parent.value) if status == CR_SUCCESS and parent.value else None


def _devnode_address(devinst: int) -> int:
    """USB 设备在父 Hub 上的端口号（SPDRP_ADDRESS / CM_DRP_ADDRESS）。"""
    buffer = ctypes.create_string_buffer(256)
    length = _w.ULONG(256)
    prop_type = _w.ULONG(0)
    status = _cfgmgr32.CM_Get_DevNode_Registry_PropertyW(
        devinst, CM_DRP_ADDRESS, ctypes.byref(prop_type),
        ctypes.cast(buffer, ctypes.c_void_p), ctypes.byref(length), 0,
    )
    if status != CR_SUCCESS or length.value == 0:
        return 0
    # REG_DWORD = 4；只有确认是 DWORD 才解析，避免把字符串属性误当端口号。
    if prop_type.value == 4 and length.value >= 4:
        return int(struct.unpack_from("<I", buffer.raw, 0)[0])
    return 0


def _devnode_property_string(devinst: int, prop: int) -> str:
    """读取设备节点的字符串属性（描述/类/Location 等）。"""
    buffer = ctypes.create_string_buffer(2048)
    length = _w.ULONG(2048)
    prop_type = _w.ULONG(0)
    status = _cfgmgr32.CM_Get_DevNode_Registry_PropertyW(
        devinst, prop, ctypes.byref(prop_type),
        ctypes.cast(buffer, ctypes.c_void_p), ctypes.byref(length), 0,
    )
    if status != CR_SUCCESS or length.value <= 0:
        return ""
    raw = buffer.raw[: length.value]
    try:
        return raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
    except Exception:
        return ""


def device_node_info(devinst: int) -> dict:
    """返回单个设备节点的 InstanceID、描述、类、Location、端口号。"""
    devinst = int(devinst)
    return {
        "devinst": devinst,
        "instance_id": _devnode_instance_id(devinst),
        "description": _devnode_property_string(devinst, CM_DRP_DEVICEDESC)
        or _devnode_property_string(devinst, CM_DRP_FRIENDLYNAME),
        "class": _devnode_property_string(devinst, CM_DRP_CLASS),
        "location": _devnode_property_string(devinst, CM_DRP_LOCATION_INFORMATION),
        "address": _devnode_address(devinst),
    }


def parent_chain(devinst: int, limit: int = 14) -> list[dict]:
    """从卷/磁盘节点一路向上打印到根设备，包含 Location 信息。"""
    chain: list[dict] = []
    node: int | None = int(devinst)
    for _ in range(max(1, limit)):
        if not node:
            break
        info = device_node_info(node)
        if not info.get("instance_id"):
            break
        chain.append(info)
        node = _parent_devinst(node)
    return chain


def _find_disk_ancestor(devinst: int) -> int:
    """从卷节点向上找到物理磁盘节点（class=DiskDrive 或 USBSTOR/SCSI/NVMe）。"""
    node: int | None = int(devinst)
    for _ in range(10):
        if not node:
            break
        info = device_node_info(node)
        instance = (info.get("instance_id") or "").upper()
        klass = (info.get("class") or "").strip().lower()
        if klass == "diskdrive" or instance.startswith(
            ("USBSTOR\\", "SCSI\\", "NVME\\", "IDE\\")
        ):
            return int(node)
        node = _parent_devinst(node)
    return 0


def volume_letter(path: str) -> str:
    """从 \\\\.\\G: / G: / G 中提取盘符。"""
    text = str(path or "").strip().upper()
    if text.startswith("\\\\.\\"):
        rest = text[4:]
        if rest.upper().startswith(("PHYSICALDRIVE", "HARDDISKVOLUME")):
            return ""
        if rest and rest[0].isalpha() and (len(rest) == 1 or rest[1] == ":"):
            return rest[0]
    text = text.rstrip("\\")
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        return text[0]
    if len(text) == 1 and text.isalpha():
        return text
    return ""


def disk_instance_for_volume(path: str) -> dict:
    """在设备“健康”时捕获：盘符 → 物理磁盘 PNPDeviceID / USB 父设备。

    这是自动软复位的核心数据。必须在设备可正常打开时调用；
    写入数据库后，掉盘时不再需要反查 USB Hub 父设备。
    """
    result = {
        "letter": volume_letter(path),
        "target": path,
        "volume_name": "",
        "disk_number": -1,
        "disk_instance": "",
        "usb_instance": "",
        "hub_instance": "",
        "port": 0,
        "hub_path": "",
        "is_usb": False,
        "chain": [],
    }
    if not IS_WINDOWS:
        return result
    letter = result["letter"]
    if not letter:
        return result
    volume_path = path if str(path).startswith("\\\\.\\") else f"\\\\.\\{letter}:"
    result["target"] = volume_path
    result["volume_name"] = winio.volume_name_for_path(volume_path)

    disk_number = -1
    handle = None
    try:
        handle = _open_control(volume_path)
        data = winio.device_io_control(
            handle, winio.IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 12
        )
        if len(data) >= 8:
            disk_number = int(struct.unpack_from("<I", data, 4)[0])
    except OSError:
        disk_number = -1
    finally:
        if handle:
            winio.close_handle(handle)
    if disk_number >= 0:
        result["disk_number"] = disk_number

    # 优先通过卷的设备节点父链找物理磁盘：不需要管理员权限打开磁盘接口。
    volume_devinst = _volume_devinst(volume_path)
    disk_devinst = _find_disk_ancestor(volume_devinst) if volume_devinst else 0
    if not disk_devinst and disk_number >= 0:
        disk_devinst = _disk_devinst(disk_number)
    if not disk_devinst:
        return result
    result["disk_instance"] = _devnode_instance_id(disk_devinst)
    result["chain"] = parent_chain(disk_devinst)

    usb_devinst, usb_instance = _find_usb_ancestor(disk_devinst)
    if usb_devinst:
        result["usb_instance"] = usb_instance
        result["is_usb"] = True
        hub_devinst = _parent_devinst(usb_devinst)
        if hub_devinst:
            hub_instance = _devnode_instance_id(hub_devinst)
            result["hub_instance"] = hub_instance
            result["port"] = _devnode_address(usb_devinst)
            result["hub_path"] = _hub_interface_path(hub_instance)
    return result


def inspect_volume(path: str) -> dict:
    """诊断用别名：返回卷→磁盘→USB 父设备→Hub 的完整信息。"""
    return disk_instance_for_volume(path)


def _find_usb_ancestor(devinst: int) -> tuple[int, str]:
    """从卷/磁盘节点向上找到 USB\\VID_xxx 设备节点。"""
    node = int(devinst)
    for _ in range(12):
        instance = _devnode_instance_id(node).upper()
        if instance.startswith("USB\\") and not instance.startswith("USBSTOR\\"):
            return node, instance
        parent = _parent_devinst(node)
        if parent is None:
            break
        node = parent
    return 0, ""


def _hub_interface_path(hub_instance: str) -> str:
    size = _w.ULONG(0)
    status = _cfgmgr32.CM_Get_Device_Interface_List_SizeW(
        ctypes.byref(size),
        ctypes.byref(_guid(GUID_DEVINTERFACE_USB_HUB)),
        hub_instance,
        CM_GET_DEVICE_INTERFACE_LIST_PRESENT,
    )
    if status != CR_SUCCESS or size.value <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(size.value)
    status = _cfgmgr32.CM_Get_Device_Interface_ListW(
        ctypes.byref(_guid(GUID_DEVINTERFACE_USB_HUB)),
        hub_instance,
        buffer,
        size.value,
        CM_GET_DEVICE_INTERFACE_LIST_PRESENT,
    )
    if status != CR_SUCCESS:
        return ""
    return ctypes.wstring_at(ctypes.addressof(buffer))


def _device_number_for_path(path: str) -> tuple[int, int] | None:
    """读取 \\\\.\\G: 的 (盘号, 分区号)。"""
    handle = None
    try:
        handle = _open_control(path)
        data = winio.device_io_control(
            handle, winio.IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 12
        )
        if len(data) >= 12:
            _dtype, disk, partition = struct.unpack_from("<III", data, 0)
            return int(disk), int(partition)
    except OSError:
        return None
    finally:
        if handle:
            winio.close_handle(handle)
    return None


def _volume_devinst(path: str) -> int:
    """按 (盘号, 分区号) 匹配卷设备节点。

    注意：GUID_DEVINTERFACE_VOLUME 的接口路径是
    ``\\\\?\\storage#volume#...``，并不是挂载点 ``\\\\?\\Volume{GUID}``；
    所以不能按卷 GUID 字符串比较，必须用 IOCTL_STORAGE_GET_DEVICE_NUMBER。
    """
    wanted = _device_number_for_path(path)
    if wanted is None:
        return 0
    for interface_path, devdata in _enumerate_interfaces(GUID_DEVINTERFACE_VOLUME):
        handle = None
        try:
            handle = _open_control(interface_path)
            data = winio.device_io_control(
                handle, winio.IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 12
            )
            if len(data) >= 12:
                _dtype, disk, partition = struct.unpack_from("<III", data, 0)
                if (int(disk), int(partition)) == wanted:
                    return int(devdata.DevInst)
        except OSError:
            continue
        finally:
            if handle:
                winio.close_handle(handle)
    return 0


def _disk_devinst(device_index: int) -> int:
    for interface_path, devdata in _enumerate_interfaces(GUID_DEVINTERFACE_DISK):
        handle = None
        try:
            handle = _open_control(interface_path)
            data = winio.device_io_control(
                handle, winio.IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 12
            )
            if len(data) >= 8:
                number = int(struct.unpack_from("<I", data, 4)[0])
                if number == int(device_index):
                    return int(devdata.DevInst)
        except OSError:
            continue
        finally:
            if handle:
                winio.close_handle(handle)
    return 0


def locate_usb_target(path: str) -> UsbTarget | None:
    """定位卷/物理磁盘对应的 USB 设备、父 Hub 与端口。

    非 USB 设备（内置 SATA/NVMe/虚拟盘）返回 None，绝不尝试复位。
    """
    if not IS_WINDOWS:
        return None
    devinst = 0
    if path.startswith("\\\\.\\PhysicalDrive"):
        try:
            devinst = _disk_devinst(int(path.rsplit("PhysicalDrive", 1)[1]))
        except (ValueError, IndexError):
            devinst = 0
    else:
        devinst = _volume_devinst(path)
    if not devinst:
        return None
    usb_devinst, usb_instance = _find_usb_ancestor(devinst)
    if not usb_devinst:
        return None
    hub_devinst = _parent_devinst(usb_devinst)
    if hub_devinst is None:
        return None
    hub_instance = _devnode_instance_id(hub_devinst)
    port = _devnode_address(usb_devinst)
    return UsbTarget(
        usb_instance=usb_instance,
        hub_instance=hub_instance,
        port=port,
        hub_path=_hub_interface_path(hub_instance) if hub_instance else "",
    )


def _cycle_hub_port(target: UsbTarget) -> tuple[bool, str]:
    if not target.hub_path:
        return False, "找不到父 Hub 的设备接口路径"
    if target.port <= 0:
        return False, "无法确定 USB 端口号"
    last_message = "无法打开 Hub 接口"
    # 有的 Hub 驱动允许 0 权限打开但拒绝 IOCTL，必须再试只读句柄。
    # 这里只打开 USB Hub（不是源磁盘），且不请求任何写权限。
    for access in (0, winio.GENERIC_READ):
        handle = None
        try:
            handle = winio.open_for_ioctl(target.hub_path, access=access)
        except OSError as exc:
            last_message = str(exc)
            continue
        try:
            params = struct.pack("<II", int(target.port), 0)
            try:
                data = winio.device_io_control(
                    handle, winio.IOCTL_USB_HUB_CYCLE_PORT, params, 8
                )
            except OSError as exc:
                code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
                if int(code or 0) != winio.ERROR_INVALID_PARAMETER:
                    raise
                # 部分 Hub 驱动按文档要求“无输出缓冲区”，退回 0 长度再试。
                data = winio.device_io_control(
                    handle, winio.IOCTL_USB_HUB_CYCLE_PORT, params, 0
                )
            status = int(struct.unpack_from("<I", data, 4)[0]) if len(data) >= 8 else 0
            if status:
                return False, f"端口复位返回状态 0x{status:08X}"
            return True, f"已请求复位 Hub 端口 {target.port}"
        except OSError as exc:
            last_message = str(exc)
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            if int(code or 0) != winio.ERROR_ACCESS_DENIED:
                continue
        finally:
            winio.close_handle(handle)
    return False, last_message


def device_exists(instance_id: str) -> tuple[bool, int]:
    """检查 InstanceID 对应的设备节点当前是否还在系统里。"""
    instance_id = str(instance_id or "").strip()
    if not IS_WINDOWS or not instance_id:
        return False, 0
    devinst = _w.DWORD(0)
    status = _cfgmgr32.CM_Locate_DevNodeW(
        ctypes.byref(devinst), instance_id, 0
    )
    return status == CR_SUCCESS and bool(devinst.value), int(devinst.value)


def restart_device(
    instance_id: str,
    allow_internal: bool = False,
    timeout: float = 30.0,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """用系统自带 pnputil 重启指定设备节点（PNPDeviceID / InstanceID）。

    allow_internal=False 是安全护栏：只允许 USB\\ / USBSTOR\\ 节点；
    内置 SATA/NVMe/虚拟盘即使误传 InstanceID 也不会被重启。
    dry_run=True 只打印将执行的命令，不实际重启（供诊断/测试）。
    """
    if not IS_WINDOWS:
        return False, "仅支持 Windows"
    instance_id = str(instance_id or "").strip()
    if not instance_id:
        return False, "InstanceID 为空"
    upper = instance_id.upper()
    if not allow_internal and not upper.startswith(_USB_INSTANCE_PREFIXES):
        return False, "拒绝重启非 USB 设备节点（安全护栏；内置盘不自动重启）"
    command = ["pnputil", "/restart-device", instance_id]
    command_text = f'pnputil /restart-device "{instance_id}"'
    if dry_run:
        eventlog.info("RESET_START", "dry-run：未执行复位命令", cmd=command_text)
        return True, f'pnputil /restart-device "{instance_id}"（dry-run，未执行）'
    if not winio.is_admin():
        eventlog.error(
            "RESET_STEP", "pnputil 被拒绝：需要管理员权限",
            cmd=command_text, method="pnputil",
        )
        return False, "需要管理员权限（非管理员下 pnputil 可能返回 0 但不会真正重启）"
    exists, _devinst = device_exists(instance_id)
    if not exists:
        eventlog.error(
            "RESET_STEP", "pnputil 被拒绝：设备节点当前不存在",
            cmd=command_text, instance_id=instance_id,
        )
        return False, f"设备节点当前不存在: {instance_id}（可能已拔下，改用人工拔插）"
    executable = shutil.which("pnputil") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "pnputil.exe"
    )
    if not os.path.exists(executable):
        eventlog.error("RESET_STEP", "pnputil 不存在（需要 Windows 10 1903+）", cmd=command_text)
        return False, "pnputil 不存在（需要 Windows 10 1903+）"
    command[0] = executable
    # 这是“准备执行 pnputil”的落点：日志里必须能看到完整拼装命令。
    eventlog.info(
        "RESET_START", "执行复位命令", cmd=command_text, executable=executable,
        timeout_s=float(timeout),
    )
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=max(5.0, float(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        eventlog.exception("RESET_STEP", exc, "pnputil 调用异常", cmd=command_text)
        return False, f"pnputil 调用失败: {exc}"
    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    if completed.returncode == 0:
        lowered = output.lower()
        markers = (
            "no matching", "not found", "failed", "error",
            "找不到", "失败", "错误", "拒绝",
        )
        if any(marker in lowered for marker in markers):
            eventlog.warn(
                "RESET_STEP", "pnputil 返回 0 但输出包含失败信息",
                cmd=command_text, returncode=0, output=output[-360:],
            )
            return False, f"pnputil 返回 0 但输出包含失败信息: {output[-360:]}"
        suffix = f": {output[-240:]}" if output else ""
        eventlog.info(
            "RESET_STEP", "pnputil 返回成功",
            cmd=command_text, returncode=0, output=output[-240:],
        )
        return True, f'pnputil /restart-device 成功{suffix}'
    suffix = f": {output[-360:]}" if output else ""
    eventlog.warn(
        "RESET_STEP", "pnputil 返回非 0",
        cmd=command_text, returncode=int(completed.returncode), output=output[-360:],
    )
    return False, f'pnputil 返回码 {completed.returncode}{suffix}'


def _pnputil_restart(instance_id: str) -> tuple[bool, str]:
    """内部兼容入口：SetupAPI 恢复启用时允许对已确认的节点执行 pnputil。"""
    return restart_device(instance_id, allow_internal=True)


def _set_device_state(instance_id: str, enable: bool) -> tuple[bool, str]:
    """用 SetupAPI DIF_PROPERTYCHANGE 禁用/启用设备节点（DevCon 做法）。"""
    hdev = _setupapi.SetupDiCreateDeviceInfoList(None, None)
    if not hdev or hdev == winio.INVALID_HANDLE_VALUE:
        return False, "SetupDiCreateDeviceInfoList 失败"
    try:
        devdata = SP_DEVINFO_DATA()
        devdata.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
        if not _setupapi.SetupDiOpenDeviceInfoW(
            hdev, instance_id, None, 0, ctypes.byref(devdata)
        ):
            return False, f"无法打开设备节点 {instance_id}"
        params = SP_PROPCHANGE_PARAMS()
        params.ClassInstallHeader.cbSize = ctypes.sizeof(SP_CLASSINSTALL_HEADER)
        params.ClassInstallHeader.InstallFunction = DIF_PROPERTYCHANGE
        params.StateChange = DICS_ENABLE if enable else DICS_DISABLE
        params.Scope = DICS_FLAG_GLOBAL
        params.HwProfile = 0
        if not _setupapi.SetupDiSetClassInstallParamsW(
            hdev,
            ctypes.byref(devdata),
            ctypes.cast(ctypes.byref(params), ctypes.c_void_p),
            ctypes.sizeof(params),
        ):
            return False, "SetupDiSetClassInstallParams 失败"
        if not _setupapi.SetupDiCallClassInstaller(
            DIF_PROPERTYCHANGE, hdev, ctypes.byref(devdata)
        ):
            return False, "SetupDiCallClassInstaller 失败"
        return True, "SetupAPI 状态切换成功"
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hdev)


def _setupapi_restart(instance_id: str) -> tuple[bool, str]:
    ok, message = _set_device_state(instance_id, enable=False)
    if not ok:
        return False, f"禁用失败: {message}"
    time.sleep(1.0)
    ok, message = _set_device_state(instance_id, enable=True)
    if not ok:
        # 极端情况下启用失败：再尝试一次 pnputil 把设备唤回。
        fallback_ok, fallback_message = _pnputil_restart(instance_id)
        if fallback_ok:
            return True, f"禁用后 SetupAPI 启用失败，已用 pnputil 恢复"
        return False, f"启用失败: {message}（恢复也失败: {fallback_message}）"
    return True, "SetupAPI 禁用/启用成功"


def mountvol_dismount(
    drive: str, dry_run: bool = False, timeout: float = 15.0
) -> tuple[bool, str]:
    """强制卸载旧卷挂载点：``mountvol <盘符>: /D``。

    实测（v0.4.3 日志）：pnputil 已成功重启设备，但卷挂载点仍卡死，
    每次探测都返回 ``ERROR_ACCESS_DENIED(5)``，15 秒窗口被白白耗尽。
    ``mountvol /D`` 会删除旧挂载点，让 Windows 重新枚举卷。
    只对卷目标生效（物理磁盘没有盘符），不向源设备写任何数据。

    ``dry_run=True`` 只记录命令不执行（诊断/测试）；返回 (ok, message)。
    """
    letter = volume_letter(drive)
    if not letter:
        text = str(drive or "").strip().rstrip(":").upper()
        letter = text if len(text) == 1 and text.isalpha() else ""
    if not letter:
        return False, "无法从目标路径确定盘符（mountvol 仅适用于卷目标）"
    command = ["mountvol", f"{letter}:", "/D"]
    command_text = f"mountvol {letter}: /D"
    if dry_run:
        eventlog.info("RESET_MOUNTVOL", "dry-run：未执行挂载点卸载", cmd=command_text)
        return True, f"{command_text}（dry-run，未执行）"
    if not winio.is_admin():
        return False, "需要管理员权限"
    executable = shutil.which("mountvol") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "mountvol.exe"
    )
    if not os.path.exists(executable):
        return False, "mountvol 不存在（仅 Windows 10/11 支持）"
    command[0] = executable
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=max(5.0, float(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        eventlog.exception("RESET_MOUNTVOL", exc, "mountvol 调用异常", cmd=command_text)
        return False, f"mountvol 调用失败: {exc}"
    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    ok = completed.returncode == 0
    if ok:
        eventlog.info(
            "RESET_MOUNTVOL", "已强制卸载旧卷挂载点",
            cmd=command_text, returncode=0, output=output[-240:],
        )
        return True, f"{command_text} 成功"
    eventlog.warn(
        "RESET_MOUNTVOL", "强制卸载旧卷挂载点失败",
        cmd=command_text, returncode=int(completed.returncode), output=output[-360:],
    )
    return False, f"{command_text} 返回码 {completed.returncode}: {output[-360:]}"


def mountvol_remove_stale(dry_run: bool = False, timeout: float = 30.0) -> tuple[bool, str]:
    """``mountvol /R``：清理“卷已不在系统中”的失效挂载点（幽灵盘符）。

    与 ``mountvol <盘符>: /D`` 不同，``/R`` 不会删除任何**现存**卷的盘符：
    它只移除指向已不存在的卷的挂载点/注册表项，正是多次假死拔插后
    “设备管理器能看到、此电脑没盘符”的一键修复动作。

    需要管理员权限；只改挂载点，不格式化、不写源设备数据。
    """
    command_text = "mountvol /R"
    if dry_run:
        eventlog.info("RESET_MOUNTVOLR", "dry-run：未执行失效挂载点清理", cmd=command_text)
        return True, f"{command_text}（dry-run，未执行）"
    if not winio.is_admin():
        return False, "需要管理员权限"
    executable = shutil.which("mountvol") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "mountvol.exe"
    )
    if not os.path.exists(executable):
        return False, "mountvol 不存在（仅 Windows 10/11 支持）"
    try:
        completed = subprocess.run(
            [executable, "/R"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=max(5.0, float(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        eventlog.exception("RESET_MOUNTVOLR", exc, "mountvol /R 调用异常", cmd=command_text)
        return False, f"mountvol /R 调用失败: {exc}"
    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    ok = completed.returncode == 0
    if ok:
        eventlog.info(
            "RESET_MOUNTVOLR", "已清理失效卷挂载点（mountvol /R）",
            cmd=command_text, returncode=0, output=output[-240:],
        )
        return True, f"{command_text} 成功"
    eventlog.warn(
        "RESET_MOUNTVOLR", "清理失效卷挂载点失败",
        cmd=command_text, returncode=int(completed.returncode), output=output[-360:],
    )
    return False, f"{command_text} 返回码 {completed.returncode}: {output[-360:]}"


def auto_clean_stale_mounts(dry_run: bool = False) -> tuple[bool, str, bool]:
    """仅**安全模式**下自动执行 ``mountvol /R``；返回 (ok, message, executed)。

    安全模式是唯一安全的清理窗口：此时没有程序占用卷挂载点，清理后重启即可。
    正常模式下不做任何操作，把决定权交给用户（``--mountvol-scrub`` 或
    ``fix_drive_letter.bat``），避免在正在抢救的设备上误删挂载点。
    """
    try:
        safe = winio.is_safe_mode()
    except Exception:
        safe = False
    if not safe:
        return (
            False,
            "当前不是安全模式，跳过 mountvol /R（需要时用 --mountvol-scrub "
            "或双击 fix_drive_letter.bat）",
            False,
        )
    ok, message = mountvol_remove_stale(dry_run=dry_run)
    return ok, message, True


def _with_stale_cleanup(result: "ResetResult") -> "ResetResult":
    """软复位最终失败时，若处于安全模式则顺手清一次幽灵盘符（只一次）。"""
    if result.ok:
        return result
    try:
        ok, message, executed = auto_clean_stale_mounts()
    except Exception:  # 清理失败不能掩盖原始复位错误
        return result
    if executed:
        result.message = (
            f"{result.message}；已在安全模式自动执行 mountvol /R："
            f"{'成功' if ok else message}"
        )
    return result


def soft_reset(
    path: str,
    reset_wait_s: float = 15.0,
    poll_interval_s: float = 0.5,
    instance_id: str | None = None,
    fallback_instance: str | None = None,
    allow_internal: bool = False,
    probe: Callable[[str], dict] | None = None,
    dismount: Callable[[str], tuple[bool, str]] | None = None,
    dismount_enabled: bool = False,
) -> ResetResult:
    """软复位目标设备，并轮询等待它重新枚举就绪。

    首选路径：使用“健康插入时捕获”的物理磁盘 InstanceID，直接调用
    ``pnputil /restart-device``；失败后才回退到 USB 父设备 / Hub 端口复位 /
    SetupAPI。instance_id 为空时保留旧的 Hub 定位逻辑。

    复位命令下发后不再 ``time.sleep()``，而是每 ``poll_interval_s`` 秒
    （默认 0.5s）执行一次 ``CreateFile + IOCTL_STORAGE_CHECK_VERIFY`` 探测；
    ``reset_wait_s``（默认 15s）内就绪立即返回成功，超时才判定失败并
    由调用方降级为人工拔插提示。``probe`` 可注入（测试用）。

    连续 ``_ACCESS_DENIED_STREAK`` 次 ``ERROR_ACCESS_DENIED(5)`` 说明旧卷挂载点
    已经死锁，此时**不再等满 ``reset_wait_s``**：只再给 ``_MOUNTVOL_GRACE_S`` 秒，
    仍不可访问就立即返回失败（V1.0.1 默认路径，保留盘符）。

    ``dismount_enabled=True`` 时额外尝试一次 ``mountvol <盘符>: /D``（V1.0 行为）。
    实测在濒死设备上它会把盘符删掉、探测变成 ``ERROR_FILE_NOT_FOUND(2)``，
    只能靠人工拔插恢复，因此 V1.0.1 默认关闭，需 ``--mountvol-reset`` 显式启用。

    allow_internal 只应由调用方在确认该 InstanceID 属于 USB 设备链时设为 True
    （用于 UASP 设备的 SCSI\\Disk 节点）；默认拒绝内置盘。
    """
    if not IS_WINDOWS:
        return ResetResult(False, "unsupported", "仅支持 Windows")
    if not winio.is_admin():
        eventlog.error(
            "RESET_FAIL", "软复位需要管理员权限",
            path=path, method="permission", instance_id=instance_id,
        )
        return ResetResult(False, "permission", "软复位需要管理员权限")

    reset_wait_s = max(0.0, float(reset_wait_s))
    poll_interval_s = max(0.05, float(poll_interval_s))
    eventlog.info(
        "RESET_START", "准备软复位目标设备",
        path=path, reset_wait_s=reset_wait_s, poll_interval_s=poll_interval_s,
        instance_id=instance_id, fallback_instance=fallback_instance,
        allow_internal=bool(allow_internal),
    )

    errors: list[str] = []
    target: UsbTarget | None = None
    target_letter = volume_letter(path)
    dismount_fn = dismount or mountvol_dismount

    def probe_and_finish(method: str, message: str) -> ResetResult:
        """复位命令已下发：立刻进入轮询，不要固定 sleep 猜枚举时间。"""
        state = {
            "ad_streak": 0,
            "dismounted": False,
            "dismount_at": None,
            "mountvol_ok": None,
            "denied_at": None,
        }

        def on_poll(attempt: int, result: dict, elapsed: float) -> bool | None:
            code = result.get("winerror")
            ok = bool(result.get("ok"))
            if ok:
                eventlog.info(
                    "RESET_POLLING", "第 %d 次探测：就绪成功" % attempt,
                    attempt=attempt, ok=True, method=result.get("method"),
                    elapsed_s=round(elapsed, 2),
                )
                return None
            eventlog.info(
                "RESET_POLLING", "第 %d 次探测：设备未就绪" % attempt,
                attempt=attempt, ok=False, method=result.get("method"),
                winerror=code,
                winerror_name=eventlog.winerror_name(code) if code else None,
                elapsed_s=round(elapsed, 2),
                probe_message=str(result.get("message") or "")[:200] or None,
            )
            if int(code or 0) == winio.ERROR_ACCESS_DENIED:
                state["ad_streak"] += 1
            else:
                state["ad_streak"] = 0
            # 连续 ACCESS_DENIED：旧挂载点卡死。
            # V1.0.1 默认不动挂载点（mountvol /D 会删掉盘符，濒死设备只能靠物理
            # 拔插重新枚举，等于把“假死”变成“盘符消失”），只快速失败转人工；
            # 显式 --mountvol-reset 时才按 V1.0 行为强制卸载一次。
            if state["ad_streak"] >= _ACCESS_DENIED_STREAK:
                if dismount_enabled and target_letter and not state["dismounted"]:
                    state["dismounted"] = True
                    state["dismount_at"] = elapsed
                    eventlog.warn(
                        "RESET_MOUNTVOL",
                        "连续 ERROR_ACCESS_DENIED，强制卸载旧挂载点",
                        letter=target_letter,
                        cmd=f"mountvol {target_letter}: /D",
                        attempt=attempt,
                        elapsed_s=round(elapsed, 2),
                    )
                    try:
                        mount_ok, mount_msg = dismount_fn(target_letter)
                    except Exception as exc:  # 卸载失败不能打断复位流程
                        mount_ok, mount_msg = False, f"{type(exc).__name__}: {exc}"
                        eventlog.exception(
                            "RESET_MOUNTVOL", exc, "mountvol 调用异常",
                            letter=target_letter,
                        )
                    state["mountvol_ok"] = bool(mount_ok)
                    if mount_msg and not mount_ok:
                        eventlog.warn(
                            "RESET_MOUNTVOL", "mountvol 未成功",
                            letter=target_letter, detail=str(mount_msg)[:300],
                        )
                elif state["denied_at"] is None:
                    state["denied_at"] = elapsed
                    eventlog.warn(
                        "RESET_DENIED",
                        "连续 ERROR_ACCESS_DENIED：旧挂载点死锁，未执行 mountvol",
                        letter=target_letter,
                        attempt=attempt,
                        elapsed_s=round(elapsed, 2),
                        hint="保留盘符；需要强制卸载请加 --mountvol-reset",
                    )
            # mountvol / 死锁判定之后只再给 5 秒；仍不可访问就立即降级人工拔插。
            if (
                state["dismount_at"] is not None
                and (elapsed - state["dismount_at"]) >= _MOUNTVOL_GRACE_S
            ):
                return False
            if (
                state["denied_at"] is not None
                and (elapsed - state["denied_at"]) >= _MOUNTVOL_GRACE_S
            ):
                return False
            return None

        ready = wait_until_ready(
            path,
            timeout_s=reset_wait_s,
            interval_s=poll_interval_s,
            probe=probe,
            on_poll=on_poll,
        )
        if ready.ok:
            eventlog.info(
                "RESET_SUCCESS", "设备已重新枚举并就绪",
                method=method, attempts=ready.attempts,
                elapsed_s=round(ready.elapsed_s, 2),
                probe_method=(ready.last or {}).get("method"),
                mountvol=state["mountvol_ok"],
                detail=message[:200],
            )
            return ResetResult(
                True, method, message, target,
                poll_attempts=ready.attempts,
                poll_elapsed_s=ready.elapsed_s,
                last_probe=ready.last,
            )
        detail = _describe_probe(ready.last or {}, ready.attempts, ready.elapsed_s)
        if state["dismounted"]:
            # 走了 mountvol 快速降级：明确告诉用户卡在哪一步。
            eventlog.error(
                "RESET_FAIL",
                "mountvol 后仍无法访问卷，立即降级人工拔插",
                method=method, attempts=ready.attempts,
                elapsed_s=round(ready.elapsed_s, 2),
                mountvol=state["mountvol_ok"],
                letter=target_letter,
                last_winerror=(ready.last or {}).get("winerror"),
                last_probe_method=(ready.last or {}).get("method"),
                fallback="已降级为人工拔插提示",
            )
            return _with_stale_cleanup(ResetResult(
                False, method,
                f"{message}；连续 ERROR_ACCESS_DENIED，已执行 "
                f"mountvol {target_letter}: /D 强制卸载旧挂载点，但 "
                f"{_MOUNTVOL_GRACE_S:g}s 内仍无法访问（{detail}），立即降级人工拔插",
                target,
                poll_attempts=ready.attempts,
                poll_elapsed_s=ready.elapsed_s,
                last_probe=ready.last,
            ))
        if state["denied_at"] is not None:
            # V1.0.1 默认路径：连续 ACCESS_DENIED 但**没有**动挂载点。
            eventlog.error(
                "RESET_FAIL",
                "连续 ACCESS_DENIED（旧挂载点死锁），未执行 mountvol，立即降级人工拔插",
                method=method, attempts=ready.attempts,
                elapsed_s=round(ready.elapsed_s, 2),
                mountvol=False,
                mount_deadlock=True,
                letter=target_letter,
                last_winerror=(ready.last or {}).get("winerror"),
                last_probe_method=(ready.last or {}).get("method"),
                fallback="已降级为人工拔插提示",
            )
            return _with_stale_cleanup(ResetResult(
                False, method,
                f"{message}；连续 ERROR_ACCESS_DENIED(5)，旧卷挂载点已死锁。"
                f"为避免删除盘符，未执行 mountvol（需要时加 --mountvol-reset），"
                f"{_MOUNTVOL_GRACE_S:g}s 内仍无法访问（{detail}），"
                f"立即降级人工拔插——这类设备通常只有物理断电/拔插才能恢复。",
                target,
                poll_attempts=ready.attempts,
                poll_elapsed_s=ready.elapsed_s,
                last_probe=ready.last,
            ))
        eventlog.error(
            "RESET_FAIL", "复位命令已下发，但等待设备就绪超时",
            method=method, attempts=ready.attempts,
            reset_wait_s=reset_wait_s,
            last_winerror=(ready.last or {}).get("winerror"),
            last_probe_method=(ready.last or {}).get("method"),
            last_probe_message=str((ready.last or {}).get("message") or "")[:200] or None,
            fallback="已降级为人工拔插提示",
        )
        return _with_stale_cleanup(ResetResult(
            False, method,
            f"{message}；但 {reset_wait_s:g}s 内设备未重新枚举就绪（{detail}），"
            f"已降级为人工拔插提示",
            target,
            poll_attempts=ready.attempts,
            poll_elapsed_s=ready.elapsed_s,
            last_probe=ready.last,
        ))

    # 1) 用户提供的 InstanceID（健康插入时捕获的物理磁盘 PNPDeviceID）
    if instance_id:
        ok, message = restart_device(instance_id, allow_internal=bool(allow_internal))
        if ok:
            return probe_and_finish("pnputil", message)
        errors.append(f"pnputil[{instance_id}]: {message}")

    # 2) 同一设备链上的 USB 父设备 InstanceID（USB\\VID_...）兜底
    if fallback_instance and fallback_instance.strip() and fallback_instance != instance_id:
        ok, message = restart_device(fallback_instance, allow_internal=True)
        if ok:
            return probe_and_finish("pnputil", message)
        errors.append(f"pnputil[{fallback_instance}]: {message}")

    # 3) 旧方案：定位 USB 父设备 + Hub 端口（仅在直接 pnputil 失败后使用）
    try:
        target = locate_usb_target(path)
    except Exception as exc:  # 枚举失败不能影响主扫描流程
        target = None
        errors.append(f"定位 USB 设备失败: {exc}")
        eventlog.exception("RESET_STEP", exc, "定位 USB 父设备失败", path=path)

    if target is None:
        eventlog.error(
            "RESET_FAIL", "没有可用的复位路径",
            path=path, reason="not_usb" if not errors else "failed",
            errors="；".join(errors)[:600] or None,
        )
        if errors:
            return _with_stale_cleanup(ResetResult(False, "failed", "；".join(errors), None))
        return ResetResult(
            False,
            "not_usb",
            "未找到 USB 父设备，且没有可用的 InstanceID（内置盘/虚拟盘不做软复位）",
        )

    if target.usb_instance and target.usb_instance not in (instance_id, fallback_instance):
        ok, message = restart_device(target.usb_instance, allow_internal=True)
        if ok:
            return probe_and_finish("pnputil", message)
        errors.append(f"pnputil[{target.usb_instance}]: {message}")

    eventlog.info(
        "RESET_START", "回退到 Hub 端口复位",
        method="hub_cycle", hub_instance=target.hub_instance, port=target.port,
    )
    ok, message = _cycle_hub_port(target)
    if ok:
        return probe_and_finish("hub_cycle", message)
    errors.append(f"端口复位: {message}")
    eventlog.warn("RESET_STEP", "Hub 端口复位失败", method="hub_cycle", detail=message[:300])

    eventlog.info(
        "RESET_START", "回退到 SetupAPI 禁用/启用",
        method="setupapi", instance_id=target.usb_instance,
    )
    ok, message = _setupapi_restart(target.usb_instance)
    if ok:
        return probe_and_finish("setupapi", message)
    errors.append(f"SetupAPI: {message}")
    eventlog.warn("RESET_STEP", "SetupAPI 禁用/启用失败", method="setupapi", detail=message[:300])

    eventlog.error(
        "RESET_FAIL", "所有软复位方式均失败",
        path=path, errors="；".join(errors)[:900],
        target=target.describe() if target else None,
    )
    return _with_stale_cleanup(ResetResult(False, "failed", "；".join(errors), target))
