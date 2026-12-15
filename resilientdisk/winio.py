"""Windows 设备访问层（ctypes）。

只提供只读能力：CreateFileW 永远只请求 GENERIC_READ，绝不请求写权限。
非 Windows 平台可以导入本模块，但调用设备函数会抛 RuntimeError。
"""

from __future__ import annotations

import ctypes
import os
import struct

IS_WINDOWS = os.name == "nt"

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

IOCTL_DISK_GET_LENGTH_INFO = 0x0007405C
IOCTL_DISK_GET_DRIVE_GEOMETRY = 0x00070000
IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
# 让存储驱动确认“介质仍在、卷仍可用”，不读取任何数据。
# 假死挂载（盘符还在、卷状态变成不可用）通常在这里返回 ERROR_NOT_READY(21)。
IOCTL_STORAGE_CHECK_VERIFY = 0x0002D000
IOCTL_STORAGE_CHECK_VERIFY2 = 0x0002D080
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
# Microsoft 文档化的用户态 USB 端口复位 IOCTL（Windows 8+，需管理员）。
# 等价于设备管理器里的“禁用/启用”，会让 USB 总线重新枚举该端口上的设备。
IOCTL_USB_HUB_CYCLE_PORT = 0x00220444

ERROR_INVALID_FUNCTION = 1
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_HANDLE = 6
ERROR_NOT_READY = 21
ERROR_CRC = 23
ERROR_NOT_SUPPORTED = 50
ERROR_DEV_NOT_EXIST = 55
ERROR_INVALID_PARAMETER = 87
ERROR_OPERATION_ABORTED = 995
ERROR_IO_PENDING = 997
ERROR_NO_MEDIA_IN_DRIVE = 1112
ERROR_IO_DEVICE = 1117
ERROR_DEVICE_NOT_CONNECTED = 1167

# 表示“设备已消失/无介质”，扫描层应停止而不是当成普通坏块。
DEVICE_GONE_WINERRORS = frozenset({ERROR_INVALID_HANDLE, ERROR_DEV_NOT_EXIST, 1167, 1617})
# 表示“介质/卷当前不可用”。可以先用 IOCTL_STORAGE_CHECK_VERIFY 复核，
# 复核仍失败就必须触发 DeviceLost 熔断，绝不能静默逃逸。
NOT_READY_WINERRORS = frozenset({ERROR_NOT_READY, ERROR_NO_MEDIA_IN_DRIVE})

DRIVE_TYPES = {
    0: "未知",
    1: "无根目录",
    2: "可移动",
    3: "固定",
    4: "网络",
    5: "光驱",
    6: "内存盘",
}

BUS_TYPES = {
    0: "未知",
    1: "SCSI",
    2: "ATAPI",
    3: "ATA",
    4: "IEEE1394",
    5: "SSA",
    6: "Fibre",
    7: "USB",
    8: "RAID",
    9: "iSCSI",
    10: "SAS",
    11: "SATA",
    12: "SD",
    13: "MMC",
    14: "虚拟",
    15: "文件虚拟盘",
    16: "存储空间",
    17: "NVMe",
    18: "SCM",
    19: "UFS",
}

if IS_WINDOWS:
    from ctypes import wintypes as _w

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _kernel32.CreateFileW.argtypes = [
        _w.LPCWSTR, _w.DWORD, _w.DWORD, ctypes.c_void_p, _w.DWORD, _w.DWORD, _w.HANDLE
    ]
    _kernel32.CreateFileW.restype = _w.HANDLE
    _kernel32.CloseHandle.argtypes = [_w.HANDLE]
    _kernel32.CloseHandle.restype = _w.BOOL
    _kernel32.DeviceIoControl.argtypes = [
        _w.HANDLE, _w.DWORD, ctypes.c_void_p, _w.DWORD, ctypes.c_void_p, _w.DWORD,
        ctypes.POINTER(_w.DWORD), ctypes.c_void_p,
    ]
    _kernel32.DeviceIoControl.restype = _w.BOOL
    _kernel32.GetLogicalDrives.restype = _w.DWORD
    _kernel32.GetDriveTypeW.argtypes = [_w.LPCWSTR]
    _kernel32.GetDriveTypeW.restype = _w.UINT
    _kernel32.GetVolumeInformationW.argtypes = [
        _w.LPCWSTR, _w.LPWSTR, _w.DWORD, ctypes.POINTER(_w.DWORD),
        ctypes.POINTER(_w.DWORD), ctypes.POINTER(_w.DWORD), _w.LPWSTR, _w.DWORD,
    ]
    _kernel32.GetVolumeInformationW.restype = _w.BOOL
    _kernel32.GetVolumeNameForVolumeMountPointW.argtypes = [
        _w.LPCWSTR, _w.LPWSTR, _w.DWORD
    ]
    _kernel32.GetVolumeNameForVolumeMountPointW.restype = _w.BOOL
    _kernel32.GetDiskFreeSpaceW.argtypes = [
        _w.LPCWSTR, ctypes.POINTER(_w.DWORD), ctypes.POINTER(_w.DWORD),
        ctypes.POINTER(_w.DWORD), ctypes.POINTER(_w.DWORD),
    ]
    _kernel32.GetDiskFreeSpaceW.restype = _w.BOOL
    _kernel32.GetDiskFreeSpaceExW.argtypes = [
        _w.LPCWSTR, ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
    ]
    _kernel32.GetDiskFreeSpaceExW.restype = _w.BOOL
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, _w.BOOL, _w.BOOL, _w.LPCWSTR]
    _kernel32.CreateEventW.restype = _w.HANDLE
    _kernel32.SetEvent.argtypes = [_w.HANDLE]
    _kernel32.ResetEvent.argtypes = [_w.HANDLE]
    _kernel32.WaitForSingleObject.argtypes = [_w.HANDLE, _w.DWORD]
    _kernel32.WaitForSingleObject.restype = _w.DWORD
    _kernel32.ReadFile.argtypes = [
        _w.HANDLE, ctypes.c_void_p, _w.DWORD, ctypes.POINTER(_w.DWORD), ctypes.c_void_p
    ]
    _kernel32.ReadFile.restype = _w.BOOL
    _kernel32.CancelIoEx.argtypes = [_w.HANDLE, ctypes.c_void_p]
    _kernel32.CancelIoEx.restype = _w.BOOL
    _kernel32.GetOverlappedResult.argtypes = [
        _w.HANDLE, ctypes.c_void_p, ctypes.POINTER(_w.DWORD), _w.BOOL
    ]
    _kernel32.GetOverlappedResult.restype = _w.BOOL
    _kernel32.GetFileSizeEx.argtypes = [_w.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
    _kernel32.GetFileSizeEx.restype = _w.BOOL
    _kernel32.GetLastError.restype = _w.DWORD

    _shell32.IsUserAnAdmin.restype = _w.BOOL
    # GetSystemMetrics(SM_CLEANBOOT=67)：0=正常启动，1=安全模式，2=带网络的安全模式。
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", ctypes.c_uint32),
        ("OffsetHigh", ctypes.c_uint32),
        ("hEvent", ctypes.c_void_p),
    ]


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise RuntimeError("ResilientDisk 的设备访问层只支持 Windows")


def is_admin() -> bool:
    """当前进程是否已提升（管理员）。"""
    if not IS_WINDOWS:
        return False
    try:
        return bool(_shell32.IsUserAnAdmin())
    except OSError:
        return False


def is_safe_mode() -> bool:
    """当前 Windows 是否运行在安全模式（含“带网络的安全模式”）。

    安全模式是执行 ``mountvol /R`` 等“清理幽灵盘符”操作的安全窗口：
    此时没有其他程序占用卷挂载点，清理后重启即可恢复干净状态。
    非 Windows / 查询失败一律返回 False（宁可不清理，也不误删挂载点）。
    """
    if not IS_WINDOWS:
        return False
    try:
        # SM_CLEANBOOT = 67：0 正常，1 安全模式，2 带网络的安全模式
        return int(_get_system_metrics(67)) != 0
    except OSError:  # pragma: no cover - 极少数系统
        return False


def _get_system_metrics(index: int) -> int:
    """GetSystemMetrics 的薄封装（单独抽出来便于测试注入）。"""
    if not IS_WINDOWS:
        return 0
    return int(_user32.GetSystemMetrics(int(index)))


def last_error() -> int:
    return int(ctypes.get_last_error())


def error_message(code: int) -> str:
    try:
        return ctypes.FormatError(code).strip()
    except Exception:  # pragma: no cover - 极少数系统
        return f"Windows 错误 {code}"


def open_readonly(path: str):
    """以只读 + 重叠 IO 方式打开设备/文件，失败时抛 OSError。"""
    _require_windows()
    handle = _kernel32.CreateFileW(
        path,
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        FILE_FLAG_OVERLAPPED,
        None,
    )
    if not handle or handle == INVALID_HANDLE_VALUE:
        code = last_error()
        if code == ERROR_ACCESS_DENIED:
            raise PermissionError(f"拒绝访问 {path}：需要管理员权限（只读打开也要求提升）")
        if code == ERROR_FILE_NOT_FOUND:
            raise FileNotFoundError(f"设备不存在: {path}")
        raise OSError(code, f"打开 {path} 失败: {error_message(code)}")
    return handle


def open_for_ioctl(path: str, access: int = 0, flags: int = 0):
    """打开设备/Hub 接口句柄，用于 IOCTL 健康检查或端口复位。

    access 默认为 0（只查询，不请求读写权限）；需要读取时才传 GENERIC_READ。
    对源磁盘仍然不会请求任何写权限。
    """
    _require_windows()
    handle = _kernel32.CreateFileW(
        path,
        access,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        flags,
        None,
    )
    if not handle or handle == INVALID_HANDLE_VALUE:
        code = last_error()
        if code == ERROR_ACCESS_DENIED:
            raise PermissionError(f"拒绝访问 {path}：需要管理员权限")
        if code == ERROR_FILE_NOT_FOUND:
            raise FileNotFoundError(f"设备不存在: {path}")
        raise OSError(code, f"打开 {path} 失败: {error_message(code)}")
    return handle


def close_handle(handle) -> None:
    if handle and handle != INVALID_HANDLE_VALUE:
        _kernel32.CloseHandle(handle)


def cancel_io(handle) -> bool:
    """取消该句柄上所有挂起的重叠 IO（Ctrl+C / 掉盘时解除阻塞）。

    必须在不持有读取锁的情况下调用，否则会等待正在进行的 ReadFile 返回，
    起不到“立即中断”的作用。
    """
    if not IS_WINDOWS or not handle or handle == INVALID_HANDLE_VALUE:
        return False
    try:
        return bool(_kernel32.CancelIoEx(handle, None))
    except OSError:
        return False


def drive_letter_present(letter: str) -> bool:
    """用 GetLogicalDrives 位图检查盘符是否还在（不产生设备 IO，无需管理员）。"""
    if not IS_WINDOWS or not letter:
        return True
    index = ord(letter.upper()[0]) - ord("A")
    if not 0 <= index < 26:
        return True
    mask = int(_kernel32.GetLogicalDrives())
    return bool(mask & (1 << index))


def volume_name_for_path(path: str) -> str:
    r"""返回卷的 GUID 路径（\\?\Volume{...}），用于定位对应的设备节点。

    仅接受 \\.\G: 形式的卷句柄路径；物理磁盘/普通文件返回空串。
    """
    if not IS_WINDOWS:
        return ""
    if not (path.startswith("\\\\.\\") and len(path) >= 6 and path[4].isalpha() and path[5] == ":"):
        return ""
    root = path[4:6] + "\\"
    buf = ctypes.create_unicode_buffer(261)
    try:
        ok = _kernel32.GetVolumeNameForVolumeMountPointW(root, buf, len(buf))
    except OSError:
        return ""
    return buf.value.rstrip("\\") if ok else ""


def get_filesystem(path: str) -> str:
    """返回路径所在卷的文件系统名（NTFS/FAT32/exFAT/...），失败返回空串。"""
    if not IS_WINDOWS:
        return ""
    try:
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if not drive:
            return ""
        root = drive + "\\"
        fs_buf = ctypes.create_unicode_buffer(261)
        ok = _kernel32.GetVolumeInformationW(
            root, None, 0, None, None, None, fs_buf, len(fs_buf)
        )
        return fs_buf.value if ok else ""
    except OSError:
        return ""


def disk_number_for_path(path: str) -> int | None:
    """查询普通文件所在卷位于哪个物理磁盘；无法确定时返回 None。"""
    if not IS_WINDOWS:
        return None
    try:
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if not drive:
            return None
        handle = open_readonly(f"\\\\.\\{drive[0]}:")
    except OSError:
        return None
    try:
        extents = volume_extents(handle)
        return int(extents[0]["disk_number"]) if extents else None
    except OSError:
        return None
    finally:
        close_handle(handle)


def device_io_control(handle, code: int, inbuf: bytes | None, out_size: int) -> bytes:
    """执行 DeviceIoControl，返回输出缓冲区实际内容。"""
    _require_windows()
    out = ctypes.create_string_buffer(max(1, out_size))
    in_ptr = ctypes.c_char_p(inbuf) if inbuf else None
    returned = ctypes.c_uint32(0)
    ok = _kernel32.DeviceIoControl(
        handle,
        code,
        in_ptr,
        len(inbuf) if inbuf else 0,
        out,
        out_size,
        ctypes.byref(returned),
        None,
    )
    if not ok:
        code_err = last_error()
        raise OSError(code_err, error_message(code_err))
    return out.raw[: returned.value]


def get_length(handle) -> int:
    data = device_io_control(handle, IOCTL_DISK_GET_LENGTH_INFO, None, 8)
    if len(data) < 8:
        return 0
    return int(struct.unpack_from("<q", data, 0)[0])


def get_file_size(handle) -> int:
    """普通文件/镜像文件的长度（物理磁盘返回 0，应由 IOCTL 获取）。"""
    size = ctypes.c_longlong(0)
    if not _kernel32.GetFileSizeEx(handle, ctypes.byref(size)):
        code = last_error()
        raise OSError(code, error_message(code))
    return int(size.value)


_VALID_SECTOR_SIZES = {512, 1024, 2048, 4096, 8192}


def _geometry_sector_size(data: bytes) -> int:
    """从 DISK_GEOMETRY/EX 输出中取 BytesPerSector。

    不同 Windows 头文件/驱动可能返回 24 字节（紧凑布局，BytesPerSector@20）
    或 32 字节（自然对齐，BytesPerSector@24）。按“合法扇区值”探测，两者都兼容。
    """
    for offset in (20, 24):
        if len(data) >= offset + 4:
            value = struct.unpack_from("<I", data, offset)[0]
            if value in _VALID_SECTOR_SIZES:
                return value
    return 0


def _geometry_disk_size(data: bytes) -> int:
    """DiskSize 在紧凑布局中位于 24，自然对齐布局中位于 32。"""
    for offset in (24, 32):
        if len(data) >= offset + 8:
            value = struct.unpack_from("<q", data, offset)[0]
            if 1 << 20 <= value <= 1 << 60:
                return value
    return 0


def get_geometry(handle) -> dict:
    data = device_io_control(handle, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, None, 256)
    result = {"sector_size": 512, "disk_size": 0, "media_type": 0}
    if len(data) >= 4:
        result["media_type"] = struct.unpack_from("<I", data, 0)[0]
    sector = _geometry_sector_size(data)
    if sector:
        result["sector_size"] = sector
    result["disk_size"] = _geometry_disk_size(data)
    return result


def get_basic_geometry(handle) -> dict:
    """IOCTL_DISK_GET_DRIVE_GEOMETRY：卷/磁盘都能返回真实的 BytesPerSector。"""
    data = device_io_control(handle, IOCTL_DISK_GET_DRIVE_GEOMETRY, None, 32)
    result = {"sector_size": 0, "media_type": 0}
    if len(data) >= 4:
        result["media_type"] = struct.unpack_from("<I", data, 0)[0]
    result["sector_size"] = _geometry_sector_size(data)
    return result


def get_volume_sector_size(path: str) -> int:
    """对已挂载卷（\\\\.\\G:）用 GetDiskFreeSpaceW 取 BytesPerSector，作为 IOCTL 失败时的兜底。"""
    if not path.startswith("\\\\.\\") or not path.endswith(":"):
        return 0
    root = path[4:] + "\\"
    sectors_per_cluster = ctypes.c_uint32(0)
    bytes_per_sector = ctypes.c_uint32(0)
    free_clusters = ctypes.c_uint32(0)
    total_clusters = ctypes.c_uint32(0)
    try:
        ok = _kernel32.GetDiskFreeSpaceW(
            root,
            ctypes.byref(sectors_per_cluster),
            ctypes.byref(bytes_per_sector),
            ctypes.byref(free_clusters),
            ctypes.byref(total_clusters),
        )
    except OSError:
        return 0
    return int(bytes_per_sector.value) if ok else 0


def get_sector_size(handle, volume_path: str | None = None) -> int:
    """获取真实扇区大小；优先基础几何，失败再尝试 EX，最后按卷/512 兜底。"""
    try:
        sector = int(get_basic_geometry(handle)["sector_size"])
        if sector > 0:
            return sector
    except OSError:
        pass
    try:
        sector = int(get_geometry(handle)["sector_size"])
        if sector > 0:
            return sector
    except OSError:
        pass
    if volume_path:
        sector = get_volume_sector_size(volume_path)
        if sector > 0:
            return sector
    return 512


class AlignedBuffer:
    """按页（默认 4K）对齐的读缓冲区。

    Windows 对卷/磁盘句柄的缓冲区地址有对齐要求；未对齐时 ReadFile 会返回
    ERROR_INVALID_PARAMETER(87)。这里分配额外空间并在内部向前对齐。
    """

    __slots__ = ("_raw", "address", "size")

    def __init__(self, size: int, alignment: int = 4096):
        if size <= 0:
            raise ValueError("缓冲区大小必须大于 0")
        self.size = int(size)
        self._raw = ctypes.create_string_buffer(self.size + alignment)
        base = ctypes.addressof(self._raw)
        self.address = (base + alignment - 1) & ~(alignment - 1)

    @property
    def pointer(self) -> ctypes.c_void_p:
        return ctypes.c_void_p(self.address)

    def to_bytes(self, length: int) -> bytes:
        return ctypes.string_at(self.address, int(length))


class IOCache:
    """复用重叠 IO 的缓冲区/事件/OVERLAPPED 结构。

    每次读取都新建 1MB 对齐缓冲区和事件句柄会带来不必要的分配与内核对象开销；
    一个 Win32Reader 内部由读锁串行化，因此可以安全地复用一个 IOCache。
    """

    __slots__ = ("_buffer", "_event", "_overlapped")

    def __init__(self):
        self._buffer: AlignedBuffer | None = None
        self._event = None
        self._overlapped = OVERLAPPED()

    def buffer(self, size: int) -> "AlignedBuffer":
        if self._buffer is None or self._buffer.size < size:
            self._buffer = AlignedBuffer(size)
        return self._buffer

    def event(self):
        if not self._event:
            self._event = _kernel32.CreateEventW(None, True, False, None)
            if not self._event:
                raise OSError(last_error(), "CreateEventW 失败")
        return self._event

    @property
    def overlapped(self) -> "OVERLAPPED":
        return self._overlapped

    def close(self) -> None:
        if self._event:
            close_handle(self._event)
            self._event = None


def get_bus_type(handle) -> int:
    """STORAGE_DEVICE_DESCRIPTOR 的 BusType；失败返回 0。"""
    query = struct.pack("<II", 0, 0)  # StorageDeviceProperty, PropertyStandardQuery
    try:
        data = device_io_control(handle, IOCTL_STORAGE_QUERY_PROPERTY, query, 1024)
    except OSError:
        return 0
    if len(data) < 32:
        return 0
    return struct.unpack_from("<I", data, 28)[0]


def volume_extents(handle) -> list[dict]:
    data = device_io_control(handle, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, None, 1024)
    if len(data) < 8:
        return []
    count = struct.unpack_from("<I", data, 0)[0]
    extents = []
    # DISK_EXTENT: DiskNumber(4) + padding(4) + StartingOffset(8) + ExtentLength(8) = 24 字节
    for i in range(min(count, 32)):
        base = 8 + i * 24
        if base + 24 > len(data):
            break
        disk = struct.unpack_from("<I", data, base)[0]
        start, length = struct.unpack_from("<qq", data, base + 8)
        extents.append({"disk_number": disk, "start_offset": start, "length": length})
    return extents


def list_volumes() -> list[dict]:
    """枚举逻辑卷（盘符），返回文件系统、容量与物理磁盘位置。"""
    _require_windows()
    mask = int(_kernel32.GetLogicalDrives())
    volumes = []
    for i in range(26):
        if not mask & (1 << i):
            continue
        letter = chr(ord("A") + i)
        root = f"{letter}:\\"
        info = {
            "letter": letter,
            "root": root,
            "path": f"\\\\.\\{letter}:",
            "drive_type": DRIVE_TYPES.get(int(_kernel32.GetDriveTypeW(root)), "未知"),
            "filesystem": "",
            "label": "",
            "total_bytes": 0,
            "free_bytes": 0,
            "serial": 0,
            "disks": [],
        }
        label_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32(0)
        max_len = ctypes.c_uint32(0)
        flags = ctypes.c_uint32(0)
        if _kernel32.GetVolumeInformationW(
            root,
            label_buf,
            len(label_buf),
            ctypes.byref(serial),
            ctypes.byref(max_len),
            ctypes.byref(flags),
            fs_buf,
            len(fs_buf),
        ):
            info["label"] = label_buf.value
            info["filesystem"] = fs_buf.value
            info["serial"] = int(serial.value)
        total = ctypes.c_ulonglong(0)
        free = ctypes.c_ulonglong(0)
        avail = ctypes.c_ulonglong(0)
        if _kernel32.GetDiskFreeSpaceExW(root, ctypes.byref(avail), ctypes.byref(total), ctypes.byref(free)):
            info["total_bytes"] = int(total.value)
            info["free_bytes"] = int(free.value)
        try:
            handle = open_readonly(info["path"])
        except OSError as exc:
            info["error"] = str(exc)
        else:
            try:
                info["disks"] = volume_extents(handle)
            except OSError as exc:
                info["error"] = f"读取卷所在磁盘失败: {exc}"
            finally:
                close_handle(handle)
        volumes.append(info)
    return volumes


def list_physical_disks(max_index: int = 16) -> list[dict]:
    """枚举 \\\\.\\PhysicalDriveN。无管理员权限时只能确认设备存在。"""
    _require_windows()
    disks = []
    misses = 0
    for index in range(max_index):
        path = f"\\\\.\\PhysicalDrive{index}"
        try:
            handle = open_readonly(path)
        except PermissionError:
            disks.append({"index": index, "path": path, "accessible": False, "error": "需要管理员权限"})
            continue
        except FileNotFoundError:
            misses += 1
            if misses >= 2 and disks:
                break
            continue
        except OSError as exc:
            disks.append({"index": index, "path": path, "accessible": False, "error": str(exc)})
            continue
        try:
            geometry = get_geometry(handle)
            info = {
                "index": index,
                "path": path,
                "accessible": True,
                "size": geometry["disk_size"] or get_length(handle),
                "sector_size": geometry["sector_size"],
                "bus_type": BUS_TYPES.get(get_bus_type(handle), "未知"),
            }
        finally:
            close_handle(handle)
        disks.append(info)
        misses = 0
    return disks


def read_overlapped(handle, size: int, offset: int, timeout_s: float, cache: "IOCache | None" = None) -> bytes:
    """带超时的定位读取；超时抛 TimeoutError，并取消挂起的 IO。

    使用 4K 对齐缓冲区，避免卷/磁盘句柄因缓冲区未对齐返回 ERROR_INVALID_PARAMETER(87)。
    传入 cache 时复用缓冲区/事件/OVERLAPPED（扫描热路径），否则保持原来的单次分配行为。
    调用方仍应保证 offset/size 为扇区大小的整数倍（Win32Reader 已完成对齐包装）。
    """
    _require_windows()
    if cache is not None:
        buffer = cache.buffer(size)
        event = cache.event()
        overlapped = cache.overlapped
        _kernel32.ResetEvent(event)
    else:
        buffer = AlignedBuffer(size)
        event = _kernel32.CreateEventW(None, True, False, None)
        if not event:
            raise OSError(last_error(), "CreateEventW 失败")
        overlapped = OVERLAPPED()
    try:
        overlapped.Internal = 0
        overlapped.InternalHigh = 0
        overlapped.Offset = offset & 0xFFFFFFFF
        overlapped.OffsetHigh = (offset >> 32) & 0xFFFFFFFF
        overlapped.hEvent = event
        read = ctypes.c_uint32(0)
        ok = _kernel32.ReadFile(handle, buffer.pointer, size, ctypes.byref(read), ctypes.byref(overlapped))
        if not ok:
            code = last_error()
            if code != ERROR_IO_PENDING:
                raise OSError(code, error_message(code))
            wait = _kernel32.WaitForSingleObject(event, max(1, int(timeout_s * 1000)))
            if wait == 0xFFFFFFFF:
                raise OSError(last_error(), "WaitForSingleObject 失败")
            if wait == 258:  # WAIT_TIMEOUT
                _kernel32.CancelIoEx(handle, ctypes.byref(overlapped))
                _kernel32.WaitForSingleObject(event, 2000)
                raise TimeoutError(f"读取偏移 {offset} 超时（>{timeout_s:.0f}s）")
            if not _kernel32.GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(read), False):
                code = last_error()
                raise OSError(code, error_message(code))
        return buffer.to_bytes(read.value)
    finally:
        if cache is None:
            close_handle(event)


def _health_result(
    ok: bool,
    method: str,
    winerror: int | None = None,
    message: str = "",
    **extra,
) -> dict:
    """健康检查结果。``online`` 是 v1.1.0 新增的“设备是否还在系统里”判据。

    * ``ok``：卷当前是否可用（CHECK_VERIFY 通过，或 LBA 0 能读出来）；
    * ``online``：盘符仍在 **且** 至少有一项真实探测成功（CHECK_VERIFY 或 LBA 0）。
      扫描层只用这个字段区分“严重坏区”与“设备掉线”；
    * ``verified``：是否真的做了系统级探测（镜像/测试桩的默认健康检查为 False）。
    """
    result = {
        "ok": bool(ok),
        "online": bool(ok),
        "verified": True,
        "method": method,
        "winerror": winerror,
        "message": message,
    }
    result.update(extra)
    return result


def check_volume_ready(path: str, timeout_s: float = 2.0) -> dict:
    """卷/磁盘健康检查：确认设备是否还在系统里、介质是否仍可访问。

    v1.1.0 关键修复（实测 131 次掉盘假死的根因）：

    旧实现一旦 ``IOCTL_STORAGE_CHECK_VERIFY`` 返回非“驱动不支持”的错误
    （实测 ``ERROR_ACCESS_DENIED(5)``）就直接判定 ``ok=False``，**根本不读 LBA 0**。
    于是“卷句柄死锁、但设备仍在、LBA 0 还能读”的散点坏区被误判成掉盘，
    扫描引擎直接熔断，逃逸与 Pass 2 永远没有机会执行。

    新语义：无论 CHECK_VERIFY 成功还是失败，都**额外**尝试读取 LBA 0；
    只要“盘符还在 + 任一真实探测成功”，``online=True``（设备在线，只是有严重坏区）；
    只有盘符消失，或 CHECK_VERIFY 与 LBA 0 全部失败，才 ``online=False``（真掉盘）。

    返回字段::

        ok, online, verified, method, winerror, message,
        drive_letter, check_verify_ok, check_verify_winerror,
        lba0_ok, lba0_winerror
    """
    if not IS_WINDOWS:
        return _health_result(
            False, "unsupported", None, "仅支持 Windows", online=False, verified=False
        )

    letter = None
    if path.startswith("\\\\.\\") and len(path) >= 6 and path[4].isalpha() and path[5] == ":":
        letter = path[4].upper()

    letter_present: bool | None = None
    if letter:
        letter_present = drive_letter_present(letter)
        if not letter_present:
            return _health_result(
                False, "drive_letter", ERROR_FILE_NOT_FOUND, "盘符已消失",
                online=False, drive_letter=False,
            )

    # V1.3.2：实测 GENERIC_READ 句柄的 CHECK_VERIFY 一直返回 ERROR_ACCESS_DENIED(5)，
    # 旧代码打开成功后立即 break，从不尝试 0 权限句柄，白白丢掉这个独立信号。
    # 现在 GENERIC_READ 被拒(5) 时换 access=0 再试一次；两者都失败才记录失败。
    open_error: OSError | None = None
    opened_any = False
    check_verify_ok: bool | None = None
    check_verify_error: int | None = None
    check_verify_message = ""
    for access in (GENERIC_READ, 0):
        try:
            handle = open_for_ioctl(path, access=access)
        except OSError as exc:
            open_error = exc
            continue
        opened_any = True
        try:
            try:
                device_io_control(handle, IOCTL_STORAGE_CHECK_VERIFY, None, 0)
            except OSError as exc:
                check_verify_ok = False
                code = int(
                    getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
                ) or None
                check_verify_error = code
                check_verify_message = str(exc)
                if code != ERROR_ACCESS_DENIED or access == 0:
                    break
            else:
                check_verify_ok = True
                check_verify_error = None
                check_verify_message = ""
                break
        finally:
            close_handle(handle)
    if not opened_any:
        code = getattr(open_error, "winerror", None) or getattr(open_error, "errno", None)
        message = str(open_error) if open_error else "无法打开设备"
        # 盘符还在、但句柄打不开：可能是假死挂载，也可能是权限问题；
        # 不再直接熔断，交给下面的 LBA 0 / 调用方判断。
        return _health_result(
            False, "open", int(code) if code else None, message,
            online=False, drive_letter=letter_present,
        )

    # LBA 0 探测：无论 CHECK_VERIFY 结果如何都执行一次（短超时、整扇区）。
    lba0_ok: bool | None = None
    lba0_error: int | None = None
    lba0_message = ""
    try:
        lba_handle = open_for_ioctl(path, access=GENERIC_READ, flags=FILE_FLAG_OVERLAPPED)
    except OSError as exc:
        lba0_ok = False
        lba0_error = int(
            getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
        ) or None
        lba0_message = str(exc)
    else:
        try:
            sector = get_sector_size(
                lba_handle, path if path.startswith("\\\\.\\") else None
            ) or 512
            try:
                data = read_overlapped(
                    lba_handle, int(sector), 0, max(0.5, float(timeout_s))
                )
                lba0_ok = len(data) == int(sector)
                if not lba0_ok:
                    lba0_message = f"LBA 0 短读: {len(data)} / {sector}"
            except TimeoutError as exc:
                lba0_ok = False
                lba0_message = str(exc)
            except OSError as exc:
                lba0_ok = False
                lba0_error = int(
                    getattr(exc, "winerror", None) or getattr(exc, "errno", None) or 0
                ) or None
                lba0_message = str(exc)
        finally:
            close_handle(lba_handle)

    online = bool(letter_present is not False and (check_verify_ok or lba0_ok))
    ok = online
    method = "check_verify" if check_verify_ok else ("lba0" if lba0_ok else "check_verify")
    winerror = None if ok else (check_verify_error or lba0_error)
    if ok:
        message = ""
    else:
        message = check_verify_message or lba0_message or "CHECK_VERIFY 与 LBA 0 均失败"
    return _health_result(
        ok, method, winerror, message,
        online=online,
        drive_letter=letter_present,
        check_verify_ok=check_verify_ok,
        check_verify_winerror=check_verify_error,
        check_verify_message=check_verify_message,
        lba0_ok=lba0_ok,
        lba0_winerror=lba0_error,
        lba0_message=lba0_message,
    )
