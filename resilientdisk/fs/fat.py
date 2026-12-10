"""FAT32 / exFAT 基础文件→簇映射（只读）。

阶段一/二只保证“文件名 + 大小 + 簇区间”，不解析长文件名之外的元数据，
也不做目录索引修复；无法解析的目录会被跳过并记入 warnings。
"""

from __future__ import annotations

import collections

from ..readers import BlockReader, OffsetReader, ReadError
from . import FS_EXFAT, FileEntry, FileMap, VolumeMeta

_FAT_EOC = 0x0FFFFFF8


class FatTable:
    """按页缓存的 FAT 表，避免把数百 MB 的 FAT 全读进内存。"""

    def __init__(self, view, byte_offset: int, entry_count: int):
        self.view = view
        self.base = byte_offset
        self.count = max(0, entry_count)
        self._pages: dict[int, bytes] = {}
        self._page_entries = 4096

    def get(self, cluster: int) -> int:
        if cluster < 0 or cluster >= self.count + 2:
            return _FAT_EOC
        page = cluster // self._page_entries
        if page not in self._pages:
            if len(self._pages) >= 512:
                self._pages.clear()
            start = self.base + page * self._page_entries * 4
            length = min(self._page_entries * 4, max(0, (self.count + 2 - page * self._page_entries) * 4))
            try:
                self._pages[page] = self.view.read_at(start, length)
            except ReadError:
                self._pages[page] = b""
        data = self._pages[page]
        offset = (cluster % self._page_entries) * 4
        if offset + 4 > len(data):
            return _FAT_EOC
        return int.from_bytes(data[offset : offset + 4], "little")


def _cluster_offset(cluster: int, cluster_size: int, data_offset: int) -> int:
    return data_offset + (cluster - 2) * cluster_size


def _chain_clusters(
    fat: FatTable,
    start: int,
    limit: int,
    cluster_count: int,
    contiguous: bool = False,
    mask: int = 0x0FFFFFFF,
) -> list[int]:
    """跟随簇链，返回前 limit 个簇号；遇到 EOC/环/越界停止。"""
    if start < 2 or start >= cluster_count + 2 or limit <= 0:
        return []
    clusters = []
    seen = set()
    cluster = start
    while 2 <= cluster < cluster_count + 2 and len(clusters) < limit:
        if cluster in seen:
            break
        seen.add(cluster)
        clusters.append(cluster)
        if contiguous:
            cluster += 1
        else:
            nxt = fat.get(cluster) & mask
            if nxt >= _FAT_EOC or nxt < 2:
                break
            cluster = nxt
    return clusters


def _runs_from_clusters(clusters: list[int]) -> list[tuple[int, int]]:
    if not clusters:
        return []
    runs = []
    start = prev = clusters[0]
    for cluster in clusters[1:]:
        if cluster == prev + 1:
            prev = cluster
            continue
        runs.append((start, prev - start + 1))
        start = prev = cluster
    runs.append((start, prev - start + 1))
    return runs


def _fat_datetime(date_value: int, time_value: int) -> float | None:
    if not date_value:
        return None
    year = ((date_value >> 9) & 0x7F) + 1980
    month = (date_value >> 5) & 0x0F
    day = date_value & 0x1F
    hour = (time_value >> 11) & 0x1F
    minute = (time_value >> 5) & 0x3F
    second = (time_value & 0x1F) * 2
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    import datetime as _dt

    try:
        return _dt.datetime(year, month, day, min(hour, 23), min(minute, 59), min(second, 59)).timestamp()
    except ValueError:
        return None


def _short_name(raw: bytes) -> str:
    name = bytearray(raw[:11])
    for i in range(len(name)):
        if name[i] == 0x05:  # 首字节 0xE5 的转义
            name[i] = 0xE5
    base = bytes(name[:8]).decode("cp437", "replace").rstrip(" ")
    ext = bytes(name[8:11]).decode("cp437", "replace").rstrip(" ")
    base = base.replace("\x05", "\xe5")
    return f"{base}.{ext}" if ext else base


def _lfn_text(entries: list[tuple[int, list[int]]]) -> str:
    chars: list[int] = []
    for _seq, part in sorted(entries, key=lambda item: item[0]):
        chars.extend(part)
    raw = b"".join(int(c).to_bytes(2, "little") for c in chars)
    text = raw.decode("utf-16-le", "replace")
    for stop in ("\x00", "\uffff"):
        text = text.split(stop)[0]
    return text


class _DirParser:
    """解析一段目录数据，产出 (文件名, 属性, 首簇, 大小, mtime) 列表。"""

    def __init__(self, data: bytes):
        self.data = data

    def entries(self):
        data = self.data
        lfn_parts: list[tuple[int, list[int]]] = []
        for offset in range(0, len(data) - 31, 32):
            raw = data[offset : offset + 32]
            first = raw[0]
            if first == 0x00:
                break
            if first == 0xE5:
                lfn_parts = []
                continue
            attr = raw[11]
            if attr == 0x0F:
                seq = first & 0x1F
                chars = []
                for start, count in ((1, 5), (14, 6), (28, 2)):
                    for i in range(count):
                        chars.append(int.from_bytes(raw[start + i * 2 : start + i * 2 + 2], "little"))
                lfn_parts.append((seq, chars))
                continue
            if attr & 0x08:
                lfn_parts = []
                continue
            name = _short_name(raw[:11])
            if name in (".", ".."):
                lfn_parts = []
                continue
            if lfn_parts:
                long_name = _lfn_text(lfn_parts)
                if long_name:
                    name = long_name
            lfn_parts = []
            if raw[0] == 0x05:
                name = "\xe5" + name[1:]
            cluster = int.from_bytes(raw[20:22], "little") << 16 | int.from_bytes(raw[26:28], "little")
            size = int.from_bytes(raw[28:32], "little")
            date = int.from_bytes(raw[24:26], "little")
            time = int.from_bytes(raw[22:24], "little")
            yield name, attr, cluster, size, _fat_datetime(date, time)


def _parse_fat32(
    view, meta: VolumeMeta, volume_bytes: int, max_files: int
) -> FileMap:
    boot = view.read_at(0, 512)
    bps = int.from_bytes(boot[0x0B:0x0D], "little") or 512
    spc = boot[0x0D] or 1
    cluster_size = bps * spc
    reserved = int.from_bytes(boot[0x0E:0x10], "little")
    num_fats = boot[0x10] or 1
    total_sectors = int.from_bytes(boot[0x20:0x24], "little") or int.from_bytes(boot[0x13:0x15], "little")
    fat_size = int.from_bytes(boot[0x24:0x28], "little") or int.from_bytes(boot[0x16:0x18], "little")
    root_cluster = int.from_bytes(boot[0x2C:0x30], "little")
    data_sector = reserved + num_fats * fat_size
    total_sectors = min(total_sectors or volume_bytes // bps, volume_bytes // bps)
    cluster_count = max(0, (total_sectors - data_sector) // spc)
    data_offset = data_sector * bps
    fat = FatTable(view, reserved * bps, cluster_count + 2)

    warnings = []
    stats = {"dirs": 0, "files": 0, "skipped_dirs": 0}
    entries: list[FileEntry] = []
    max_cluster = cluster_count + 2
    dirs = collections.deque([(root_cluster, "")])
    visited_dirs: set[int] = set()
    while dirs and len(entries) < max_files:
        cluster, parent = dirs.popleft()
        if cluster in visited_dirs or cluster < 2:
            continue
        visited_dirs.add(cluster)
        chain = _chain_clusters(fat, cluster, 4096, cluster_count)
        if not chain:
            stats["skipped_dirs"] += 1
            continue
        chunks = []
        for cl in chain:
            chunks.append(view.read_at(_cluster_offset(cl, cluster_size, data_offset), cluster_size))
        try:
            for name, attr, first_cluster, size, mtime in _DirParser(b"".join(chunks)).entries():
                path = parent + "\\" + name
                if attr & 0x10:
                    stats["dirs"] += 1
                    if path.count("\\") <= 64:
                        dirs.append((first_cluster, path))
                    continue
                clusters: list[int] = []
                if size > 0 and first_cluster >= 2:
                    need = (size + cluster_size - 1) // cluster_size
                    clusters = _chain_clusters(fat, first_cluster, min(need, cluster_count), cluster_count)
                runs = _runs_from_clusters(clusters)
                entries.append(
                    FileEntry(
                        path=path,
                        size=size,
                        allocated=sum(cnt for _lcn, cnt in runs) * cluster_size,
                        mtime=mtime,
                        runs=runs,
                    )
                )
                stats["files"] += 1
                if len(entries) >= max_files:
                    warnings.append(f"文件数量超过上限 {max_files}，映射被截断")
                    break
        except ReadError as exc:
            stats["skipped_dirs"] += 1
            warnings.append(f"目录读取失败({parent}): {exc}")
    stats["files_mapped"] = len(entries)
    return FileMap(
        "FAT32",
        cluster_size,
        cluster_count,
        volume_bytes,
        entries=entries,
        warnings=warnings,
        stats=stats,
    )


def _parse_exfat(view, meta: VolumeMeta, volume_bytes: int, max_files: int) -> FileMap:
    boot = view.read_at(0, 512)
    bps_shift = boot[0x6C] or 9
    spc_shift = boot[0x6D] or 0
    bps = 1 << bps_shift
    cluster_size = bps << spc_shift
    fat_sector = int.from_bytes(boot[0x50:0x54], "little")
    heap_sector = int.from_bytes(boot[0x58:0x5C], "little")
    cluster_count = int.from_bytes(boot[0x5C:0x60], "little")
    root_cluster = int.from_bytes(boot[0x60:0x64], "little")
    fat_offset = fat_sector * bps
    data_offset = heap_sector * bps
    fat = FatTable(view, fat_offset, cluster_count + 2)
    cluster_size = cluster_size or 4096

    warnings = []
    stats = {"dirs": 0, "files": 0, "skipped_dirs": 0}
    entries: list[FileEntry] = []
    dirs = collections.deque([(root_cluster, "")])
    visited: set[int] = set()

    while dirs and len(entries) < max_files:
        cluster, parent = dirs.popleft()
        if cluster in visited or cluster < 2:
            continue
        visited.add(cluster)
        chain = _chain_clusters(fat, cluster, 4096, cluster_count)
        if not chain:
            stats["skipped_dirs"] += 1
            continue
        data = b"".join(
            view.read_at(_cluster_offset(cl, cluster_size, data_offset), cluster_size) for cl in chain
        )
        offset = 0
        while offset + 32 <= len(data):
            entry = data[offset : offset + 32]
            kind = entry[0]
            if kind == 0x00:
                break
            if kind == 0x85:
                secondary = entry[1]
                attr = int.from_bytes(entry[4:6], "little")
                create_time = int.from_bytes(entry[8:10], "little")
                mod_time = int.from_bytes(entry[12:14], "little")
                mod_date = int.from_bytes(entry[14:16], "little")
                name = ""
                first_cluster = 0
                size = 0
                flags = 0
                name_len = 0
                name_bytes = bytearray()
                for i in range(1, secondary + 1):
                    sub = data[offset + i * 32 : offset + (i + 1) * 32]
                    if len(sub) < 32:
                        break
                    if sub[0] == 0xC0:
                        flags = sub[1]
                        name_len = sub[3]
                        first_cluster = int.from_bytes(sub[20:24], "little")
                        size = int.from_bytes(sub[24:32], "little")
                    elif sub[0] == 0xC1:
                        name_bytes.extend(sub[2:])
                # 必须先把所有 FileName 项拼成完整字节再解码，
                # 否则跨条目的 UTF-16 代理对可能被拆开。
                name = bytes(name_bytes).decode("utf-16-le", "replace")
                # exFAT 规范：Stream Extension 的 NameLength（字节 3）是
                # **UTF-16 字符数**，不是字节数。旧代码按字节数除以 2，
                # 导致超过 13 个字符的长文件名被拦腰截断（遗留 Bug）。
                if name_len:
                    name = name[: int(name_len)]
                name = name.split("\x00")[0]
                offset += (secondary + 1) * 32
                if not name:
                    continue
                path = parent + "\\" + name
                if attr & 0x10:
                    stats["dirs"] += 1
                    dirs.append((first_cluster, path))
                    continue
                need = (size + cluster_size - 1) // cluster_size if size else 0
                contiguous = bool(flags & 0x1)
                clusters = (
                    list(range(first_cluster, first_cluster + need))
                    if contiguous and first_cluster >= 2
                    else _chain_clusters(fat, first_cluster, need, cluster_count, mask=0xFFFFFFFF)
                )
                runs = _runs_from_clusters([c for c in clusters if 2 <= c < cluster_count + 2])
                entries.append(
                    FileEntry(
                        path=path,
                        size=size,
                        allocated=sum(cnt for _lcn, cnt in runs) * cluster_size,
                        mtime=_fat_datetime(mod_date, mod_time),
                        runs=runs,
                    )
                )
                stats["files"] += 1
                if len(entries) >= max_files:
                    warnings.append(f"文件数量超过上限 {max_files}，映射被截断")
                    break
                continue
            offset += 32
    stats["files_mapped"] = len(entries)
    return FileMap(
        "exFAT",
        cluster_size,
        cluster_count,
        volume_bytes,
        entries=entries,
        warnings=warnings,
        stats=stats,
    )


def parse(
    reader: BlockReader,
    meta: VolumeMeta,
    base: int = 0,
    size: int | None = None,
    max_files: int = 300_000,
    progress=None,
) -> FileMap:
    volume_bytes = size if size is not None else min(meta.volume_bytes, reader.size - base)
    view = OffsetReader(reader, base, volume_bytes)
    if meta.fs_type == FS_EXFAT:
        return _parse_exfat(view, meta, volume_bytes, max_files)
    return _parse_fat32(view, meta, volume_bytes, max_files)
