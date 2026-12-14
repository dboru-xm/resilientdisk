"""设备“健康插入”监听与 InstanceID 绑定。

思路：不要等设备假死后再反查 USB Hub，而是在插入瞬间捕获
“盘符 → 物理磁盘 PNPDeviceID / USB 父设备”，掉盘时直接 pnputil 重启。

监听优先级：

1. ``WM_DEVICECHANGE`` + ``RegisterDeviceNotificationW``（卷接口 / USB 设备接口）；
2. 如果窗口/通知注册失败，退回 0.5s 轮询 ``GetLogicalDrives`` / 卷枚举。

``wait_for_insertion`` 只依赖 ``winio.list_volumes``，因此可以用假卷列表做单元测试。
"""

from __future__ import annotations

import ctypes
import os
import time
import uuid
from ctypes import wintypes
from typing import Callable

from . import reset, winio

IS_WINDOWS = os.name == "nt"

WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_DEVTYP_DEVICEINTERFACE = 5
DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000
PM_REMOVE = 0x0001

GUID_DEVINTERFACE_VOLUME = reset.GUID_DEVINTERFACE_VOLUME
GUID_DEVINTERFACE_USB_DEVICE = "{a5dcbf10-6530-11d2-901f-00c04fb951ed}"


def _current_volumes() -> list[dict]:
    """当前有容量的卷（盘符统一大写）。"""
    volumes = []
    try:
        for volume in winio.list_volumes():
            if int(volume.get("total_bytes") or 0) <= 0:
                continue
            volume = dict(volume)
            volume["letter"] = str(volume.get("letter") or "").upper()
            if volume["letter"]:
                volumes.append(volume)
    except OSError:
        pass
    return volumes


def _volume_map() -> dict[str, dict]:
    return {volume["letter"]: volume for volume in _current_volumes()}


def _new_letters(baseline: set[str], current: dict[str, dict], require_letter: str | None = None) -> list[dict]:
    wanted = require_letter.upper() if require_letter else None
    found = []
    for letter, volume in current.items():
        if letter in baseline:
            continue
        if wanted and letter != wanted:
            continue
        found.append(volume)
    return sorted(found, key=lambda item: item["letter"])


if IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HANDLE),
            ("hIcon", wintypes.HANDLE),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class DEV_BROADCAST_DEVICEINTERFACE_W(ctypes.Structure):
        _fields_ = [
            ("dbcc_size", wintypes.DWORD),
            ("dbcc_devicetype", wintypes.DWORD),
            ("dbcc_reserved", wintypes.DWORD),
            ("dbcc_classguid", reset.GUID),
            ("dbcc_name", wintypes.WCHAR * 1),
        ]

    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    _user32.RegisterClassW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HANDLE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND,
        wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _user32.RegisterDeviceNotificationW.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD
    ]
    _user32.RegisterDeviceNotificationW.restype = wintypes.HANDLE
    _user32.UnregisterDeviceNotification.argtypes = [wintypes.HANDLE]
    _user32.UnregisterDeviceNotification.restype = wintypes.BOOL
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HANDLE


class _DeviceWatcher:
    """隐藏窗口 + RegisterDeviceNotification 的 WM_DEVICECHANGE 监听器。"""

    def __init__(self) -> None:
        self.hwnd = None
        self.class_name = f"ResilientDiskWatch_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self._hinstance = None
        self._notifications: list = []
        self._dirty = False
        self._wndproc_cb = None

    @property
    def dirty(self) -> bool:
        return self._dirty

    def clear(self) -> None:
        self._dirty = False

    def start(self) -> bool:
        if not IS_WINDOWS:
            return False
        try:
            self._hinstance = _kernel32.GetModuleHandleW(None)
            self._wndproc_cb = WNDPROC(self._on_message)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wndproc_cb
            wc.hInstance = self._hinstance
            wc.lpszClassName = self.class_name
            if not _user32.RegisterClassW(ctypes.byref(wc)):
                return False
            self.hwnd = _user32.CreateWindowExW(
                0, self.class_name, "ResilientDiskDeviceWatch", 0,
                0, 0, 0, 0, None, None, self._hinstance, None,
            )
            if not self.hwnd:
                self.close()
                return False
            for guid_text in (GUID_DEVINTERFACE_VOLUME, GUID_DEVINTERFACE_USB_DEVICE):
                filter_data = DEV_BROADCAST_DEVICEINTERFACE_W()
                filter_data.dbcc_size = ctypes.sizeof(DEV_BROADCAST_DEVICEINTERFACE_W)
                filter_data.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE
                filter_data.dbcc_classguid = reset.GUID.from_buffer_copy(
                    uuid.UUID(guid_text).bytes_le
                )
                handle = _user32.RegisterDeviceNotificationW(
                    self.hwnd, ctypes.byref(filter_data), DEVICE_NOTIFY_WINDOW_HANDLE
                )
                if handle:
                    self._notifications.append(handle)
            return True
        except OSError:
            self.close()
            return False

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_DEVICECHANGE and int(wparam) in (
            DBT_DEVICEARRIVAL,
            DBT_DEVICEREMOVECOMPLETE,
        ):
            self._dirty = True
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def pump(self, timeout_s: float = 0.1) -> bool:
        if not self.hwnd:
            return False
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        message = wintypes.MSG()
        while time.monotonic() < deadline:
            while _user32.PeekMessageW(
                ctypes.byref(message), None, 0, 0, PM_REMOVE
            ):
                _user32.TranslateMessage(ctypes.byref(message))
                _user32.DispatchMessageW(ctypes.byref(message))
            if self._dirty:
                return True
            time.sleep(0.02)
        return self._dirty

    def close(self) -> None:
        for handle in self._notifications:
            try:
                _user32.UnregisterDeviceNotification(handle)
            except OSError:
                pass
        self._notifications = []
        if self.hwnd:
            try:
                _user32.DestroyWindow(self.hwnd)
            except OSError:
                pass
            self.hwnd = None
        if self._hinstance:
            try:
                _user32.UnregisterClassW(self.class_name, self._hinstance)
            except OSError:
                pass
            self._hinstance = None
        self._wndproc_cb = None


def _wait_until_absent(
    letter: str,
    timeout_s: float,
    watcher: _DeviceWatcher | None,
    poll_s: float,
    on_status: Callable[[str], None] | None = None,
) -> bool:
    letter = letter.upper()
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while time.monotonic() < deadline:
        if watcher is not None:
            watcher.pump(0.1)
        if letter not in _volume_map():
            return True
        if on_status:
            on_status(f"等待拔下 {letter}: ...")
        time.sleep(poll_s)
    return False


def wait_for_insertion(
    timeout_s: float = 180.0,
    baseline: set[str] | None = None,
    require_letter: str | None = None,
    settle_s: float = 1.0,
    poll_s: float = 0.5,
    on_status: Callable[[str], None] | None = None,
) -> list[dict]:
    """等待新卷插入；返回新出现的卷列表（空列表表示超时）。

    - baseline：开始监听时的盘符集合；默认自动取当前卷。
    - require_letter：只等待指定盘符。若它当前已存在，会先等它消失，
      再等它重新出现（适用于“先拔下再插入”的捕获流程）。
    - WM_DEVICECHANGE 不可用时自动轮询，不依赖消息循环。
    """
    if not IS_WINDOWS:
        return []
    current = _volume_map()
    if baseline is None:
        baseline = set(current)
    else:
        baseline = {str(item).upper().rstrip("\\").rstrip(":") for item in baseline}
    wanted = require_letter.upper() if require_letter else None

    watcher = _DeviceWatcher()
    watch_ok = watcher.start()
    if on_status and not watch_ok:
        on_status("WM_DEVICECHANGE 不可用，改用盘符轮询（功能相同，略有延迟）")
    try:
        if wanted and wanted in baseline:
            if on_status:
                on_status(f"请先拔下 {wanted}: 设备；等待移除 ...")
            if not _wait_until_absent(wanted, timeout_s, watcher if watch_ok else None, poll_s, on_status):
                return []
            baseline.discard(wanted)

        deadline = time.monotonic() + max(0.0, float(timeout_s))
        last_status = 0.0
        while time.monotonic() < deadline:
            if watch_ok:
                watcher.pump(0.1)
            current = _volume_map()
            candidates = _new_letters(baseline, current, wanted)
            if candidates:
                if on_status:
                    on_status("检测到设备插入，等待卷挂载稳定 ...")
                time.sleep(max(0.0, float(settle_s)))
                stable_map = _volume_map()
                letters = {item["letter"] for item in candidates}
                stable = [
                    volume for letter, volume in stable_map.items()
                    if letter in letters
                ]
                if stable:
                    return sorted(stable, key=lambda item: item["letter"])
            now = time.monotonic()
            if on_status and now - last_status >= 10.0:
                last_status = now
                suffix = f"（等待 {wanted}:）" if wanted else ""
                on_status(f"等待设备插入{suffix} ...")
            time.sleep(poll_s)
        return []
    finally:
        watcher.close()


def capture_binding(volume: dict, store) -> "object":
    """捕获一个卷的 InstanceID 并写入 Store，返回数据库行。"""
    letter = str(volume.get("letter") or "").upper()
    if not letter:
        raise ValueError("卷缺少盘符")
    path = volume.get("path") or f"\\\\.\\{letter}:"
    info = {}
    for _attempt in range(5):
        info = reset.disk_instance_for_volume(path)
        if info.get("disk_instance"):
            break
        time.sleep(1.0)
    if not info.get("disk_instance"):
        raise RuntimeError(
            f"无法捕获 {letter}: 的物理磁盘 PNPDeviceID"
            "（请确认设备已健康挂载、以管理员运行）"
        )
    store.save_device_binding(
        volume=letter,
        target=info.get("target") or path,
        disk_instance=info.get("disk_instance") or "",
        usb_instance=info.get("usb_instance") or "",
        hub_instance=info.get("hub_instance") or "",
        disk_number=int(info.get("disk_number") or -1),
        is_usb=bool(info.get("is_usb")),
        label=volume.get("label") or "",
        filesystem=volume.get("filesystem") or "",
        total_bytes=int(volume.get("total_bytes") or 0),
        volume_serial=int(volume.get("serial") or 0),
    )
    return store.get_device_binding(letter)


def capture_current(letter: str, store) -> "object":
    """捕获当前已插入的目标卷（扫描开始时设备仍健康，可直接抓）。"""
    wanted = str(letter or "").upper().rstrip("\\").rstrip(":")
    for volume in _current_volumes():
        if volume["letter"] == wanted:
            return capture_binding(volume, store)
    raise RuntimeError(f"当前未找到卷 {wanted}:，请确认设备已插入")


def format_binding(row) -> str:
    if row is None:
        return "-"
    return (
        f"{row['volume']}: 磁盘={row['disk_instance'] or '-'}"
        f"  USB父={row['usb_instance'] or '-'}"
        f"  Hub={row['hub_instance'] or '-'}"
        f"  USB={'是' if row['is_usb'] else '否'}"
    )
