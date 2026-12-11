"""抢救镜像写入：预分配、双路缓冲、坏块零填充、可断点续写。

扫描线程只负责把「偏移 + 数据」放进有界队列，独立写线程顺序落盘；
这样读取下一块和写入上一块可以重叠，坏块则直接写 0x00。

镜像是目标区域（卷/分区/镜像）的完整副本，偏移与扫描坐标一致；
未扫描到的区域保持 0（稀疏文件在读取时也是 0）。
"""

from __future__ import annotations

import os
import queue
import shutil
import threading
import time
from pathlib import Path

ZERO_CHUNK = 1 << 20
SYNC_INTERVAL = 128 << 20


class ImageError(RuntimeError):
    """镜像创建/写入失败（空间不足、路径不可写、刷盘失败等）。"""


class ImageWriter:
    """把扫描数据并行写入 .img；支持在中断/掉盘后 fsync 并继续写。"""

    def __init__(
        self,
        path: str | Path,
        size: int,
        resume: bool = False,
        overwrite: bool = False,
        queue_depth: int = 4,
    ):
        self.path = Path(path).expanduser().resolve()
        self.size = int(size)
        if self.size <= 0:
            raise ImageError("镜像大小必须大于 0")
        exists = self.path.exists()
        existing = self.path.stat().st_size if exists else 0
        if exists and existing and not resume and not overwrite:
            raise ImageError(
                f"镜像已存在且非空: {self.path}；请换一个路径，或使用 --overwrite-image"
            )
        if resume and not exists:
            raise ImageError(f"镜像不存在，无法续写: {self.path}")
        if resume and existing != self.size:
            raise ImageError(
                f"镜像大小 {existing} 字节与目标大小 {self.size} 字节不一致，无法续写"
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        mode = "r+b" if exists and (resume or overwrite) else "w+b"
        self._handle = open(self.path, mode, buffering=0)
        try:
            if resume:
                if self._handle.seek(0, os.SEEK_END) != self.size:
                    raise ImageError("镜像大小校验失败")
            else:
                # 逻辑大小立即到位；NTFS 上是稀疏的，真正写入时才分配簇。
                self._handle.truncate(self.size)
        except Exception:
            self._handle.close()
            raise

        self._queue: queue.Queue = queue.Queue(maxsize=max(2, int(queue_depth)))
        self._thread = threading.Thread(target=self._loop, name="resilientdisk-image", daemon=True)
        self._error: ImageError | None = None
        self._written = 0
        self._synced = 0
        self._closed = False
        self._thread.start()

    # ---- 对外接口 -------------------------------------------------
    @property
    def written(self) -> int:
        return self._written

    @property
    def error(self) -> ImageError | None:
        return self._error

    def write(self, offset: int, data: bytes | None = None, length: int | None = None) -> None:
        """写入真实数据；data=None 时用 0x00 填充 length 字节。"""
        if self._closed:
            raise ImageError("镜像写入器已关闭")
        if self._error:
            raise self._error
        if data is None:
            size = int(length or 0)
            if size <= 0:
                return
            if offset < 0 or offset + size > self.size:
                raise ImageError(f"镜像写入越界: {offset}+{size} > {self.size}")
            self._queue.put((offset, None, size))
        else:
            size = len(data)
            if offset < 0 or offset + size > self.size:
                raise ImageError(f"镜像写入越界: {offset}+{size} > {self.size}")
            self._queue.put((offset, data, size))

    def write_zeros(self, offset: int, length: int, chunk: int = ZERO_CHUNK) -> None:
        """把一段坏区填 0；分块入队，避免一次性占用大内存。"""
        pos = int(offset)
        end = int(offset) + int(length)
        while pos < end:
            piece = min(int(chunk), end - pos)
            self.write(pos, None, piece)
            pos += piece

    def sync(self, timeout: float = 60.0) -> None:
        """排空已入队数据并 fsync；掉盘/中断/完成时调用。"""
        if self._error:
            raise self._error
        if self._closed:
            return
        done = threading.Event()
        try:
            self._queue.put(("sync", done), timeout=timeout)
        except queue.Full as exc:
            raise ImageError("镜像写入队列长时间无响应") from exc
        deadline = time.monotonic() + timeout
        while not done.wait(0.2):
            if self._error:
                raise self._error
            if not self._thread.is_alive():
                raise self._error or ImageError("镜像写线程已停止")
            if time.monotonic() >= deadline:
                raise ImageError("等待镜像刷盘超时")
        if self._error:
            raise self._error

    def close(self, timeout: float = 60.0) -> None:
        if self._closed:
            return
        try:
            self.sync(timeout)
        except ImageError:
            pass
        self._closed = True
        try:
            self._queue.put(None, timeout=5)
        except queue.Full:
            pass
        self._thread.join(timeout)
        try:
            self._handle.flush()
            os.fsync(self._handle.fileno())
        except OSError:
            pass
        try:
            self._handle.close()
        except OSError:
            pass

    # ---- 写线程 ---------------------------------------------------
    def _loop(self) -> None:
        zero = b"\x00" * ZERO_CHUNK
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                if isinstance(item[0], str):
                    self._flush_locked()
                    item[1].set()
                    continue
                offset, data, length = item
                if data is None:
                    remaining = int(length)
                    position = int(offset)
                    while remaining > 0:
                        piece = min(remaining, len(zero))
                        self._handle.seek(position)
                        self._handle.write(zero[:piece])
                        position += piece
                        remaining -= piece
                else:
                    self._handle.seek(int(offset))
                    self._handle.write(data)
                self._written += int(length)
                if self._written - self._synced >= SYNC_INTERVAL:
                    self._flush_locked()
        except BaseException as exc:  # 写线程不能把异常吞掉
            self._error = ImageError(f"写入镜像失败: {exc}")
        finally:
            try:
                self._flush_locked()
            except OSError:
                pass

    def _flush_locked(self) -> None:
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._synced = self._written


def check_image_target(
    image_path: str | Path,
    size: int,
    source_drive: str | None = None,
    source_disk: int | None = None,
    source_kind: str = "",
) -> None:
    """创建镜像前的安全检查：空间、FAT32 4GB 限制、不要写回源设备。"""
    from . import winio

    path = Path(image_path).expanduser().resolve()
    parent = path.parent

    # 先做同盘检查，避免在源设备上创建目录（那会写入正在抢救的设备）。
    if source_kind in ("volume", "device"):
        drive = path.drive.upper()
        if source_drive and drive == source_drive.upper():
            raise ImageError("镜像路径不能位于正在抢救的源卷上，请换到另一块磁盘")
        if source_kind == "device" and source_disk is not None:
            target_disk = winio.disk_number_for_path(parent if parent.exists() else parent.parent)
            if target_disk is not None and int(target_disk) == int(source_disk):
                raise ImageError("镜像路径位于正在抢救的物理磁盘上，请换到另一块磁盘")

    parent.mkdir(parents=True, exist_ok=True)

    try:
        free = shutil.disk_usage(parent).free
    except OSError:
        free = None
    if free is not None and free < int(size) + (64 << 20):
        # V1.0.1：严格预检——剩余空间必须覆盖“镜像预期大小 + 64 MiB 余量”，
        # 否则直接拒绝，绝不先创建/预分配再写到一半失败。
        needed = int(size) + (64 << 20)
        raise ImageError(
            f"目标磁盘剩余空间不足：镜像预期 {size / (1 << 30):.2f} GB，"
            f"加 64 MiB 余量共需 {needed / (1 << 30):.2f} GB，"
            f"当前可用仅 {free / (1 << 30):.2f} GB。"
            f"请换到空间足够的磁盘，或只扫描不加 --make-image。"
        )

    filesystem = winio.get_filesystem(parent)
    if filesystem.upper() == "FAT32" and int(size) >= 4 << 30:
        raise ImageError("FAT32 单文件最大 4GB，镜像目标请选择 NTFS 或 exFAT 分区")
