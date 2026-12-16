"""块读取抽象：设备、镜像文件与偏移包装。

扫描层只依赖 BlockReader 接口，因此：
  * 真实磁盘走 Win32Reader（只读 + 超时）；
  * 测试与离线分析走 FileReader（镜像文件）；
  * 分区内的文件系统解析走 OffsetReader。
"""

from __future__ import annotations

import os
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass

from . import winio

# 这些错误码表示设备已经消失，重试没有意义，应立即保存断点并等待重新插拔。
# 1112 = ERROR_NO_MEDIA_IN_DRIVE：读卡器/录音笔介质已不可用，同样不能继续扫。
FATAL_WINERRORS = set(winio.DEVICE_GONE_WINERRORS) | {winio.ERROR_NO_MEDIA_IN_DRIVE}

# 设备级错误：可能是整盘掉线，也可能只是当前区域坏。扫描层会先做一次
# “卷健康检查”（IOCTL_STORAGE_CHECK_VERIFY / LBA 0）来确认；
# 确认失败才判定掉盘，避免把一大片坏区误判成掉盘。
# V1.3.3：1110 = ERROR_MEDIA_CHANGED。实测 H: 连续返回 1110 后 LBA 0 仍可读，
# 所以它只触发健康检查（在线则按坏区处理），不放进 FATAL_WINERRORS 直接判掉盘。
DEVICE_HARD_WINERRORS = set(winio.NOT_READY_WINERRORS) | {31, 1110, 1117}


@dataclass
class HealthCheck:
    """卷健康检查结果。

    v1.1.0 新增 ``online`` / ``verified``：

    * ``online``：盘符仍在 **且** 至少一项真实探测成功（CHECK_VERIFY 或 LBA 0）。
      扫描层用它区分“严重坏区（继续逃逸）”与“设备掉线（熔断）”。
    * ``verified``：这个结果是否来自真正的系统级探测。镜像/测试桩的默认
      ``HealthCheck()`` 是 ``method="none"``、未验证，扫描层会退回旧的
      “最近成功位置 4K 回读”兜底，避免把“假设健康”当成“设备在线”。
    """

    ok: bool = True
    method: str = "none"
    winerror: int | None = None
    message: str = ""
    online: bool | None = None
    verified: bool = False
    check_verify_ok: bool | None = None
    lba0_ok: bool | None = None
    # V1.3.2：诊断字段。之前只有 ok 布尔值，日志里永远只看到 CHECK_VERIFY 的
    # WinError 5，无法知道 LBA 0 探测到底超时还是返回了哪个错误。
    drive_letter: bool | None = None
    check_verify_winerror: int | None = None
    check_verify_message: str = ""
    lba0_winerror: int | None = None
    lba0_message: str = ""

    @property
    def is_verified(self) -> bool:
        """是否真的验证过：显式标记，或给出了真实的探测方法名。"""
        if self.verified:
            return True
        return self.method not in ("", "none", "unsupported")

    @property
    def is_online(self) -> bool | None:
        """设备是否在线；无法判断时返回 None（交给旧的 4K 回读兜底）。"""
        if self.online is not None:
            return bool(self.online)
        if self.is_verified:
            return bool(self.ok)
        return None

    def describe(self) -> str:
        if self.ok:
            text = f"正常（{self.method}）"
        else:
            code = f"WinError {self.winerror}" if self.winerror else "无错误码"
            text = f"失败（{self.method}，{code}）"
        details: list[str] = []
        for label, status, winerror, message in (
            ("CHECK_VERIFY", self.check_verify_ok, self.check_verify_winerror, self.check_verify_message),
            ("LBA 0", self.lba0_ok, self.lba0_winerror, self.lba0_message),
        ):
            if status is None:
                continue
            if status:
                details.append(f"{label} 成功")
            else:
                detail = f"{label} 失败"
                if winerror is not None:
                    detail += f"（WinError {winerror}）"
                if message:
                    detail += f"：{message}"
                details.append(detail)
        if details:
            text += "；" + "；".join(details)
        elif not self.ok and self.message:
            text += f"：{self.message}"
        online = self.is_online
        if online is True:
            text += "；设备在线"
        elif online is False:
            if self.drive_letter is False:
                text += "；盘符已消失（设备不在线）"
            elif self.drive_letter is True:
                text += "；盘符仍在，但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）"
            else:
                text += "；设备不在线（盘符消失或 LBA 0 不可读）"
        elif not self.is_verified:
            text += "；未做真实探测"
        return text


class ReadError(OSError):
    """一次块读取失败；保留偏移、长度与 Win32 错误码便于分析。"""

    def __init__(self, message: str, offset: int = 0, length: int = 0, winerror: int | None = None, timeout: bool = False):
        super().__init__(winerror or 0, message)
        self.message = message
        self.offset = offset
        self.length = length
        self.winerror = winerror
        self.timeout = timeout

    @property
    def fatal(self) -> bool:
        """设备是否已掉线（重试无意义）。"""
        return self.winerror in FATAL_WINERRORS

    def __str__(self) -> str:
        return self.message


class BlockReader(ABC):
    """只读块设备抽象。size 为总字节数，sector_size 为物理扇区大小。"""

    label = "reader"
    size = 0
    sector_size = 512

    @abstractmethod
    def read_at(self, offset: int, length: int, timeout_s: float | None = None) -> bytes:
        """读取 [offset, offset+length)，失败抛 ReadError。

        timeout_s 仅对真实设备有效（逃逸/健康探针需要更短的超时）；镜像读取忽略。
        """

    def cancel(self) -> None:
        """取消正在挂起的 IO（Ctrl+C / 掉盘）；基类无需处理。"""

    def is_present(self) -> bool:
        """设备是否仍然存在；镜像/普通文件默认视为存在。"""
        return True

    def health_check(self, timeout_s: float | None = None) -> HealthCheck:
        """卷是否仍可访问。

        默认实现总是健康（镜像/测试读取器）；Win32Reader 会真正重新打开卷并
        发送 IOCTL_STORAGE_CHECK_VERIFY 或读取 LBA 0，用于识别“假死挂载”。
        """
        return HealthCheck()

    def close(self) -> None:  # pragma: no cover - 基类无资源
        pass

    def __enter__(self) -> "BlockReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class FileReader(BlockReader):
    """读取镜像文件（测试、离线分析、或用户提供的 dd 镜像）。"""

    def __init__(self, path: str, sector_size: int = 512):
        self.path = os.path.abspath(path)
        self._file = open(self.path, "rb", buffering=0)
        self.size = os.fstat(self._file.fileno()).st_size
        self.sector_size = sector_size
        self.label = os.path.basename(self.path)

    def read_at(self, offset: int, length: int, timeout_s: float | None = None) -> bytes:
        if offset < 0 or length < 0:
            raise ReadError("非法读取范围", offset, length)
        if offset >= self.size:
            raise ReadError(f"读取偏移 {offset} 超出镜像大小", offset, length)
        self._file.seek(offset)
        data = self._file.read(length)
        if len(data) != length:
            raise ReadError(
                f"镜像短读: 偏移 {offset} 期望 {length} 字节，实际 {len(data)}",
                offset,
                length,
            )
        return data

    def close(self) -> None:
        self._file.close()


class Win32Reader(BlockReader):
    """只读打开物理磁盘或卷，带逐次读取超时的重叠 IO。

    底层设备要求 offset/length 按真实扇区对齐（4Kn 卷/磁盘上 512 字节读取会返回
    ERROR_INVALID_PARAMETER 87）。本类在 read_at() 内完成对齐与切片，
    上层仍然可以按任意偏移读取，不需要关心扇区大小。
    """

    def __init__(self, path: str, timeout_s: float = 30.0, label: str | None = None):
        self.path = path
        self.timeout_s = float(timeout_s)
        self.label = label or path
        self._lock = threading.Lock()
        self._handle = winio.open_readonly(path)
        # \\.\G: 这类卷路径可以无 IO 地检查盘符是否还在；物理磁盘返回 None。
        self._drive_letter = None
        if len(path) >= 6 and path[4].isalpha() and path[5] == ":" and path.startswith("\\\\"):
            self._drive_letter = path[4].upper()
        self._io_cache = winio.IOCache()
        try:
            try:
                geometry = winio.get_geometry(self._handle)
            except OSError:
                geometry = {"sector_size": 0, "disk_size": 0}
            # 优先 IOCTL_DISK_GET_DRIVE_GEOMETRY 的真实 BytesPerSector（4Kn 卷尤其重要）
            self.sector_size = int(winio.get_sector_size(self._handle, self.path)) or int(geometry.get("sector_size") or 512)
            if self.sector_size <= 0:
                self.sector_size = 512
            self.size = 0
            # IOCTL_DISK_GET_LENGTH_INFO 在卷/磁盘上最可靠；几何结构的 DiskSize
            # 在不同驱动下偏移不一致，只作为兜底。
            try:
                self.size = winio.get_length(self._handle)
            except OSError:
                self.size = 0
            if not self.size:
                self.size = int(geometry.get("disk_size") or 0)
            if not self.size:
                self.size = winio.get_file_size(self._handle)
            try:
                self.bus_type = winio.BUS_TYPES.get(winio.get_bus_type(self._handle), "未知")
            except OSError:
                self.bus_type = "未知"
        except Exception:
            self._io_cache.close()
            winio.close_handle(self._handle)
            raise

    def _aligned_range(self, offset: int, length: int) -> tuple[int, int]:
        """把请求扩展到整扇区，并保证不越过设备末尾的最后一个完整扇区。"""
        sector = max(1, int(self.sector_size))
        aligned_start = offset - (offset % sector)
        aligned_end = ((offset + length + sector - 1) // sector) * sector
        legal_end = (self.size // sector) * sector
        if legal_end >= aligned_start:
            aligned_end = min(aligned_end, legal_end)
        return aligned_start, max(0, aligned_end - aligned_start)

    def read_at(self, offset: int, length: int, timeout_s: float | None = None) -> bytes:
        if offset < 0 or length <= 0:
            raise ReadError("非法读取范围", offset, length)
        if offset >= self.size:
            raise ReadError(f"读取偏移 {offset} 超出设备容量 {self.size}", offset, length)
        length = min(length, self.size - offset)
        aligned_start, aligned_len = self._aligned_range(offset, length)
        if aligned_len <= 0 or offset + length > aligned_start + aligned_len:
            raise ReadError(
                f"读取范围 {offset}+{length} 超出设备末尾的整扇区边界（扇区 {self.sector_size}）",
                offset,
                length,
            )
        timeout = self.timeout_s if timeout_s is None else max(0.5, float(timeout_s))
        with self._lock:
            if not self._handle:
                raise ReadError("设备句柄已关闭", offset, length, winerror=winio.ERROR_INVALID_HANDLE)
            try:
                data = winio.read_overlapped(
                    self._handle, aligned_len, aligned_start, timeout, cache=self._io_cache
                )
            except TimeoutError as exc:
                raise ReadError(str(exc), offset, length, timeout=True) from exc
            except OSError as exc:
                raise ReadError(
                    f"读取失败 @ {offset}（扇区对齐后 {aligned_start}+{aligned_len}）: {exc}",
                    offset,
                    length,
                    # Python 在 Windows 上用 OSError(code, message) 构造错误时，
                    # code 落在 errno 而 winerror 仍是 None；真实 ReadFile 错误
                    # 来自 winio.read_overlapped 的 OSError(1117/1110, ...)。
                    # inline surgical / 三态健康判断都依赖 winerror，必须归一化。
                    winerror=(
                        getattr(exc, "winerror", None)
                        or getattr(exc, "errno", None)
                        or None
                    ),
                ) from exc
        if len(data) != aligned_len:
            raise ReadError(
                f"设备短读: 偏移 {offset} 期望 {aligned_len} 字节（对齐后），实际 {len(data)}",
                offset,
                length,
            )
        start = offset - aligned_start
        if start == 0 and length == len(data):
            return data
        return data[start : start + length]

    def cancel(self) -> None:
        """取消挂起的重叠读取；不拿读锁，确保能打断阻塞中的 ReadFile。"""
        handle = self._handle
        if handle:
            winio.cancel_io(handle)

    def is_present(self) -> bool:
        if self._drive_letter:
            return winio.drive_letter_present(self._drive_letter)
        return True

    def health_check(self, timeout_s: float | None = None) -> HealthCheck:
        """重新打开卷句柄并检查卷状态（不依赖当前可能已假死的句柄）。"""
        timeout = max(0.5, float(timeout_s or 2.0))
        if not self._handle:
            return HealthCheck(
                False, "handle", winio.ERROR_INVALID_HANDLE, "设备句柄已关闭",
                online=False, verified=True,
            )
        try:
            result = winio.check_volume_ready(self.path, timeout_s=timeout)
        except Exception as exc:  # 健康检查本身不能把扫描线程打崩
            return HealthCheck(False, "exception", None, str(exc), online=False, verified=True)
        return HealthCheck(
            ok=bool(result.get("ok")),
            method=str(result.get("method") or "unknown"),
            winerror=result.get("winerror"),
            message=str(result.get("message") or ""),
            online=result.get("online"),
            verified=bool(result.get("verified", True)),
            check_verify_ok=result.get("check_verify_ok"),
            lba0_ok=result.get("lba0_ok"),
            drive_letter=result.get("drive_letter"),
            check_verify_winerror=result.get("check_verify_winerror"),
            check_verify_message=str(result.get("check_verify_message") or ""),
            lba0_winerror=result.get("lba0_winerror"),
            lba0_message=str(result.get("lba0_message") or ""),
        )

    def close(self) -> None:
        with self._lock:
            if self._handle:
                winio.close_handle(self._handle)
                self._handle = None
            self._io_cache.close()


class OffsetReader(BlockReader):
    """把底层读取器包装成从某个分区起点开始寻址的视图。"""

    def __init__(self, inner: BlockReader, base: int, size: int | None = None):
        if base < 0:
            raise ValueError("分区偏移不能为负")
        self.inner = inner
        self.base = base
        self.size = size if size is not None else max(0, inner.size - base)
        self.sector_size = inner.sector_size
        self.label = f"{inner.label}@{base}"

    def read_at(self, offset: int, length: int, timeout_s: float | None = None) -> bytes:
        if offset < 0 or length < 0:
            raise ReadError("非法读取范围", offset, length)
        if offset + length > self.size:
            raise ReadError(
                f"读取超出分区范围: 偏移 {offset} + {length} > {self.size}", offset, length
            )
        return self.inner.read_at(self.base + offset, length, timeout_s=timeout_s)

    def cancel(self) -> None:
        self.inner.cancel()

    def is_present(self) -> bool:
        return self.inner.is_present()

    def health_check(self, timeout_s: float | None = None) -> HealthCheck:
        return self.inner.health_check(timeout_s=timeout_s)

    def close(self) -> None:
        self.inner.close()


def open_image(path: str, sector_size: int = 512) -> FileReader:
    return FileReader(path, sector_size=sector_size)


def open_device(path: str, timeout_s: float = 30.0) -> Win32Reader:
    return Win32Reader(path, timeout_s=timeout_s)
