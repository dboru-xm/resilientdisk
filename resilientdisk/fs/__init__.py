"""文件系统探测与文件→物理位置映射。

阶段一/二只做只读解析，且只承诺 NTFS 完整映射、FAT32/exFAT 基础映射；
其他文件系统降级为纯扇区扫描。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..readers import BlockReader, ReadError
from ..util import IntervalSet

FS_NTFS = "NTFS"
FS_FAT32 = "FAT32"
FS_EXFAT = "exFAT"
FS_FAT_OTHER = "FAT(不支持)"
FS_UNKNOWN = "未知"

_MAPPABLE = {FS_NTFS, FS_FAT32, FS_EXFAT}


@dataclass
class VolumeMeta:
    fs_type: str
    bytes_per_sector: int
    cluster_size: int
    total_clusters: int
    volume_bytes: int
    serial: int = 0
    label: str = ""
    version: str = ""

    @property
    def mappable(self) -> bool:
        return self.fs_type in _MAPPABLE


@dataclass
class FileEntry:
    path: str
    size: int
    allocated: int
    mtime: float | None
    runs: list[tuple[int, int]]  # (LCN, 簇数)，LCN 为相对卷起点的逻辑簇号
    in_use: bool = True
    is_dir: bool = False
    system: bool = False

    @property
    def fragmented(self) -> bool:
        return len(self.runs) > 1


@dataclass
class FileMap:
    fs_type: str
    cluster_size: int
    total_clusters: int
    volume_bytes: int
    entries: list[FileEntry] = field(default_factory=list)
    bitmap: bytes | None = None
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def run_offsets(self, entry: FileEntry):
        """把文件 Runlist 换算成卷内字节区间 [(start, end), ...]。"""
        cs = self.cluster_size
        for lcn, count in entry.runs:
            if lcn is None:
                continue
            yield lcn * cs, min((lcn + count) * cs, self.volume_bytes)

    def all_run_intervals(self) -> list[tuple[int, int]]:
        out = []
        cs = self.cluster_size
        for entry in self.entries:
            for lcn, count in entry.runs:
                if lcn is not None:
                    out.append((lcn * cs, (lcn + count) * cs))
        return out

    def entry_bad_bytes(self, entry: FileEntry, bad: IntervalSet) -> int:
        return sum(bad.intersect_len(s, e) for s, e in self.run_offsets(entry))

    def free_ranges(self, limit: int | None = None) -> list[tuple[int, int]]:
        """依据 $Bitmap / FAT 计算空闲簇对应的字节区间。"""
        if not self.bitmap:
            return []
        cs = self.cluster_size
        limit = limit or self.volume_bytes
        ranges: list[tuple[int, int]] = []
        run_start = None
        bitmap_len = len(self.bitmap)
        for cluster in range(self.total_clusters):
            if (cluster >> 3) >= bitmap_len:
                break
            used = self.bitmap[cluster >> 3] & (1 << (cluster & 7))
            if not used:
                if run_start is None:
                    run_start = cluster
            elif run_start is not None:
                ranges.append((run_start * cs, min(cluster * cs, limit)))
                run_start = None
        if run_start is not None:
            ranges.append((run_start * cs, limit))
        return [(s, e) for s, e in ranges if e > s]


def _u16(buf: bytes, off: int) -> int:
    return int.from_bytes(buf[off : off + 2], "little")


def _u32(buf: bytes, off: int) -> int:
    return int.from_bytes(buf[off : off + 4], "little")


def _u64(buf: bytes, off: int) -> int:
    return int.from_bytes(buf[off : off + 8], "little")


def _read_boot(reader: BlockReader, base: int, length: int = 512) -> bytes:
    return reader.read_at(base, length)


def probe(reader: BlockReader, base: int = 0, size: int | None = None) -> VolumeMeta:
    """读取引导区判断文件系统类型与几何参数。"""
    volume_size = size if size is not None else reader.size - base
    try:
        boot = _read_boot(reader, base)
    except ReadError as exc:
        raise ReadError(f"无法读取引导扇区: {exc}", base, 512) from exc
    if len(boot) < 512:
        return VolumeMeta(FS_UNKNOWN, 512, 4096, 0, volume_size)

    oem = boot[3:11]
    if oem == b"NTFS    ":
        bps = _u16(boot, 0x0B)
        spc = boot[0x0D]
        if bps not in (512, 1024, 2048, 4096) or spc == 0:
            return VolumeMeta(FS_UNKNOWN, 512, 4096, 0, volume_size)
        return VolumeMeta(
            FS_NTFS,
            bps,
            bps * spc,
            max(0, volume_size // (bps * spc)),
            volume_size,
            serial=_u64(boot, 0x48),
            version="3.1",
        )
    if oem == b"EXFAT   ":
        bps_shift = boot[0x6C]
        spc_shift = boot[0x6D]
        bps = 1 << bps_shift if 9 <= bps_shift <= 12 else 512
        cluster_size = bps << spc_shift if 0 <= spc_shift <= 25 else 4096
        cluster_count = _u32(boot, 0x5C)
        return VolumeMeta(
            FS_EXFAT,
            bps,
            cluster_size,
            cluster_count,
            volume_size,
            serial=_u32(boot, 0x64),
            version="1.0",
        )
    fs_label = boot[0x52:0x5A]
    if fs_label.startswith(b"FAT32"):
        bps = _u16(boot, 0x0B)
        spc = boot[0x0D]
        if bps not in (512, 1024, 2048, 4096) or spc == 0:
            return VolumeMeta(FS_UNKNOWN, 512, 4096, 0, volume_size)
        return VolumeMeta(FS_FAT32, bps, bps * spc, max(0, volume_size // (bps * spc)), volume_size)
    if fs_label.startswith(b"FAT"):
        bps = _u16(boot, 0x0B) or 512
        spc = boot[0x0D] or 1
        return VolumeMeta(FS_FAT_OTHER, bps, bps * spc, max(0, volume_size // (bps * spc)), volume_size)
    return VolumeMeta(FS_UNKNOWN, 512, 4096, 0, volume_size)


def build_file_map(
    reader: BlockReader,
    base: int = 0,
    size: int | None = None,
    max_files: int = 300_000,
    progress=None,
) -> FileMap:
    """探测文件系统并建立文件映射；不支持时返回空映射而不是抛错。"""
    meta = probe(reader, base, size)
    if meta.fs_type == FS_NTFS:
        from . import ntfs

        return ntfs.parse(reader, meta, base=base, size=size, max_files=max_files, progress=progress)
    if meta.fs_type in (FS_FAT32, FS_EXFAT):
        from . import fat

        return fat.parse(reader, meta, base=base, size=size, max_files=max_files, progress=progress)
    return FileMap(
        meta.fs_type,
        meta.cluster_size,
        meta.total_clusters,
        size if size is not None else reader.size - base,
        warnings=[f"未识别的文件系统（{meta.fs_type}），降级为纯扇区扫描，无法提供文件级归属"],
        stats={"fs_type": meta.fs_type},
    )
