"""NTFS 只读解析：引导扇区、MFT 记录、Runlist、$Bitmap 与文件映射。

只解析阶段一/二需要的信息（文件名、父目录、大小、时间、LCN 区间），
不解析索引、不尝试恢复已删除记录（那是阶段三的内容）。
"""

from __future__ import annotations

import bisect
import struct

from ..readers import BlockReader, OffsetReader, ReadError
from ..util import filetime_to_unix
from . import FileEntry, FileMap, VolumeMeta

ATTR_STANDARD_INFORMATION = 0x10
ATTR_ATTRIBUTE_LIST = 0x20
ATTR_FILE_NAME = 0x30
ATTR_DATA = 0x80
ATTR_BITMAP = 0xB0
ATTR_END = 0xFFFFFFFF

_ROOT_RECORD = 5
_BITMAP_RECORD = 6


def _u16(buf, off: int) -> int:
    return int.from_bytes(buf[off : off + 2], "little")


def _u32(buf, off: int) -> int:
    return int.from_bytes(buf[off : off + 4], "little")


def _u64(buf, off: int) -> int:
    return int.from_bytes(buf[off : off + 8], "little")


def decode_runlist(data: bytes) -> list[tuple[int | None, int]]:
    """解码 NTFS Runlist，返回 [(LCN 或 None(稀疏), 簇数), ...]。"""
    runs: list[tuple[int | None, int]] = []
    pos = 0
    lcn = 0
    size = len(data)
    while pos < size:
        header = data[pos]
        pos += 1
        if header == 0:
            break
        length_size = header & 0x0F
        offset_size = header >> 4
        if length_size == 0 or pos + length_size + offset_size > size:
            break
        length = int.from_bytes(data[pos : pos + length_size], "little")
        pos += length_size
        if offset_size == 0:
            runs.append((None, length))
            continue
        delta = int.from_bytes(data[pos : pos + offset_size], "little", signed=True)
        pos += offset_size
        lcn += delta
        runs.append((lcn, length))
    return runs


class RunReader:
    """把 Runlist 当作连续虚拟空间来读（用于 $MFT、$Bitmap 等元文件）。"""

    def __init__(self, view, runs, cluster_size: int, data_size: int):
        self.view = view
        self.cluster_size = cluster_size
        self.size = data_size
        self._segments: list[tuple[int, int, int | None]] = []
        vcn = 0
        for lcn, count in runs:
            if count <= 0:
                continue
            self._segments.append((vcn, count, lcn))
            vcn += count
        self._starts = [s[0] for s in self._segments]

    def _segment_for(self, vcn: int):
        i = bisect.bisect_right(self._starts, vcn) - 1
        if i < 0:
            return None
        start, count, lcn = self._segments[i]
        if vcn >= start + count:
            return None
        return start, count, lcn

    def read(self, offset: int, length: int) -> bytes:
        """读取虚拟偏移区间；超出 data_size 时返回可读部分。"""
        if offset < 0 or length < 0:
            raise ValueError("非法读取范围")
        end = min(offset + length, self.size)
        out = bytearray()
        pos = offset
        cs = self.cluster_size
        while pos < end:
            vcn = pos // cs
            within = pos % cs
            seg = self._segment_for(vcn)
            if seg is None:
                break
            start, count, lcn = seg
            if lcn is None:
                chunk = min(cs - within, end - pos)
                out.extend(b"\0" * chunk)
                pos += chunk
                continue
            phys = (lcn + (vcn - start)) * cs + within
            chunk = min(cs - within, end - pos)
            out.extend(self.view.read_at(phys, chunk))
            pos += chunk
        return bytes(out)

    def read_exact(self, offset: int, length: int) -> bytes:
        data = self.read(offset, length)
        if len(data) < length:
            raise ReadError(f"元文件读取不完整: 偏移 {offset} 期望 {length} 实得 {len(data)}", offset, length)
        return data


def _apply_fixup(raw: bytearray, usa_offset: int, usa_count: int) -> bool:
    """还原 USA（Update Sequence Array）修复记录末尾的两个字节。

    USA 的步长等于卷的扇区大小：usa_count = 1 + 记录大小/扇区大小，
    因此从记录长度反推步长即可同时兼容 512e 与 4Kn。
    """
    if usa_count <= 1 or usa_offset + usa_count * 2 > len(raw):
        return False
    unit = len(raw) // (usa_count - 1)
    if unit <= 1:
        return False
    segments = [raw[usa_offset + i * 2 : usa_offset + i * 2 + 2] for i in range(usa_count)]
    signature = segments[0]
    for index in range(1, usa_count):
        end = index * unit
        if end > len(raw):
            break
        if raw[end - 2 : end] != signature:
            return False
        raw[end - 2 : end] = segments[index]
    return True


def _parse_attrs(raw: bytearray, offset: int) -> list[dict]:
    attrs = []
    pos = offset
    limit = len(raw)
    while pos + 8 <= limit:
        atype = _u32(raw, pos)
        if atype == ATTR_END:
            break
        length = _u32(raw, pos + 4)
        if length < 16 or pos + length > limit:
            break
        non_resident = raw[pos + 8] == 1
        name_len = raw[pos + 9]
        name_off = _u16(raw, pos + 10)
        flags = _u16(raw, pos + 12)
        attr: dict = {"type": atype, "flags": flags, "non_resident": non_resident, "name": ""}
        try:
            if name_len and name_off:
                attr["name"] = bytes(raw[pos + name_off : pos + name_off + name_len * 2]).decode(
                    "utf-16-le", "replace"
                )
            if non_resident:
                run_off = _u16(raw, pos + 32)
                attr.update(
                    {
                        "start_vcn": _u64(raw, pos + 16),
                        "last_vcn": _u64(raw, pos + 24),
                        "alloc_size": _u64(raw, pos + 40),
                        "data_size": _u64(raw, pos + 48),
                        "runs": decode_runlist(bytes(raw[pos + run_off : pos + length])),
                    }
                )
            else:
                value_len = _u32(raw, pos + 16)
                value_off = _u16(raw, pos + 20)
                attr.update(
                    {
                        "value": bytes(raw[pos + value_off : pos + value_off + value_len]),
                        "data_size": value_len,
                        "alloc_size": value_len,
                    }
                )
        except (IndexError, ValueError):
            pos += length
            continue
        attrs.append(attr)
        pos += length
    return attrs


class ParsedRecord:
    __slots__ = ("record_no", "in_use", "is_dir", "base_ref", "attrs")

    def __init__(self, record_no, in_use, is_dir, base_ref, attrs):
        self.record_no = record_no
        self.in_use = in_use
        self.is_dir = is_dir
        self.base_ref = base_ref
        self.attrs = attrs

    def first(self, atype: int, named: bool | None = None) -> dict | None:
        for attr in self.attrs:
            if attr["type"] != atype:
                continue
            if named is True and not attr["name"]:
                continue
            if named is False and attr["name"]:
                continue
            return attr
        return None


def parse_record(raw: bytes, record_no: int) -> ParsedRecord | None:
    """解析单条 MFT 记录；签名不符返回 None。"""
    if len(raw) < 48 or raw[:4] != b"FILE":
        return None
    buf = bytearray(raw)
    usa_offset = _u16(buf, 4)
    usa_count = _u16(buf, 6)
    _apply_fixup(buf, usa_offset, usa_count)
    flags = _u16(buf, 0x16)
    first_attr = _u16(buf, 0x14)
    used_size = _u32(buf, 0x18)
    limit = min(used_size or len(buf), len(buf))
    if first_attr < 0x30 or first_attr >= limit:
        return None
    attrs = _parse_attrs(buf[:limit], first_attr)
    base_ref = _u64(buf, 0x20) & 0xFFFFFFFFFFFF
    return ParsedRecord(record_no, bool(flags & 0x1), bool(flags & 0x2), base_ref, attrs)


def _parse_filename(value: bytes) -> dict:
    name_len = value[64] if len(value) > 64 else 0
    namespace = value[65] if len(value) > 65 else 0
    name = value[66 : 66 + name_len * 2].decode("utf-16-le", "replace")
    return {
        "parent": _u64(value, 0) & 0xFFFFFFFFFFFF,
        "mtime": filetime_to_unix(_u64(value, 16)),
        "allocated": _u64(value, 40),
        "size": _u64(value, 48),
        "flags": _u32(value, 56) if len(value) >= 60 else 0,
        "name": name,
        "namespace": namespace,
    }


def _pick_filename(record: ParsedRecord) -> dict | None:
    """优先长文件名（命名空间 1/3），其次 POSIX，最后 8.3 短名。"""
    candidates = []
    for attr in record.attrs:
        if attr["type"] == ATTR_FILE_NAME and attr.get("value"):
            try:
                info = _parse_filename(attr["value"])
            except (IndexError, ValueError):
                continue
            if info["name"]:
                candidates.append(info)
    if not candidates:
        return None
    order = {1: 0, 3: 1, 0: 2, 2: 3}

    def score(item):
        return (order.get(item["namespace"], 4), -len(item["name"]))

    return sorted(candidates, key=score)[0]


def _resolve_paths(names: dict[int, tuple[str, int]], max_depth: int = 512) -> dict[int, str]:
    """根据父引用把记录号解析成完整路径（以 \\ 开头）。"""
    memo: dict[int, str] = {}

    def resolve(record_no: int) -> str:
        if record_no in memo:
            return memo[record_no]
        chain = []
        current = record_no
        seen = set()
        base = ""
        while True:
            if current == _ROOT_RECORD:
                memo[current] = ""
                base = ""
                break
            if current in memo:
                base = memo[current]
                break
            if current in seen or current not in names:
                base = "\\[未知目录]"
                break
            if len(chain) > max_depth:
                base = "\\[层级过深]"
                break
            seen.add(current)
            chain.append(current)
            current = names[current][1]
        for node in reversed(chain):
            name, _parent = names[node]
            base = base.rstrip("\\") + "\\" + name
            memo[node] = base
        return memo.get(record_no, base)

    return {record_no: resolve(record_no) for record_no in names}


def parse(
    reader: BlockReader,
    meta: VolumeMeta,
    base: int = 0,
    size: int | None = None,
    max_files: int = 300_000,
    progress=None,
) -> FileMap:
    """扫描 MFT 建立文件映射。"""
    volume_bytes = min(size if size is not None else meta.volume_bytes, meta.volume_bytes or reader.size)
    view = OffsetReader(reader, base, volume_bytes)
    boot = view.read_at(0, 512)
    bps = _u16(boot, 0x0B)
    spc = boot[0x0D]
    cluster_size = bps * spc
    total_sectors = _u64(boot, 0x28)
    mft_lcn = _u64(boot, 0x30)
    cpr = int.from_bytes(boot[0x40:0x41], "little", signed=True)
    record_size = (1 << (-cpr)) if cpr < 0 else cpr * cluster_size
    total_clusters = min(meta.total_clusters or total_sectors // spc, volume_bytes // cluster_size)

    warnings: list[str] = []
    stats = {"records_scanned": 0, "records_in_use": 0, "deleted_records": 0, "dirs": 0, "files": 0}

    if record_size < 512 or record_size > 65536 or record_size & (record_size - 1):
        warnings.append(f"MFT 记录大小异常({record_size})，放弃文件映射")
        return FileMap("NTFS", cluster_size, total_clusters, volume_bytes, warnings=warnings, stats=stats)

    mft_offset = mft_lcn * cluster_size
    raw0 = view.read_at(mft_offset, record_size)
    record0 = parse_record(raw0, 0)
    if record0 is None:
        raise ReadError("MFT 记录 0 解析失败，卷可能已损坏", mft_offset, record_size)
    data0 = record0.first(ATTR_DATA, named=False)
    if not data0 or not data0.get("runs"):
        raise ReadError("MFT 的 $DATA 属性缺失", mft_offset, record_size)
    mft_reader = RunReader(view, data0["runs"], cluster_size, data0["data_size"])
    record_count = min(data0["data_size"] // record_size, 2_000_000)
    batch_bytes = 1 << 20
    batch_records = max(1, batch_bytes // record_size)

    names: dict[int, tuple[str, int]] = {}
    pending: list[tuple[int, dict, list[tuple[int, int]], int]] = []
    attribute_list_records = 0
    unreadable = 0
    truncated = False

    for start_record in range(0, record_count, batch_records):
        count = min(batch_records, record_count - start_record)
        try:
            chunk = mft_reader.read(start_record * record_size, count * record_size)
        except ReadError as exc:
            if exc.fatal:
                raise
            unreadable += count
            continue
        for i in range(count):
            raw = chunk[i * record_size : (i + 1) * record_size]
            if len(raw) < record_size:
                break
            record_no = start_record + i
            stats["records_scanned"] += 1
            record = parse_record(raw, record_no)
            if record is None:
                continue
            if not record.in_use:
                stats["deleted_records"] += 1
                continue
            stats["records_in_use"] += 1
            if record.base_ref:
                continue
            if record.first(ATTR_ATTRIBUTE_LIST) is not None:
                attribute_list_records += 1
            name_info = _pick_filename(record)
            if not name_info or not name_info["name"] or name_info["name"] == ".":
                if record.is_dir:
                    stats["dirs"] += 1
                continue
            names[record_no] = (name_info["name"], name_info["parent"])
            if record.is_dir:
                stats["dirs"] += 1
                continue
            data_attr = record.first(ATTR_DATA, named=False)
            runs = []
            data_size = 0
            if data_attr and data_attr.get("runs"):
                runs = [(lcn, cnt) for lcn, cnt in data_attr["runs"] if lcn is not None and cnt > 0]
                data_size = data_attr.get("data_size", 0)
            elif data_attr and not data_attr.get("non_resident"):
                data_size = data_attr.get("data_size", 0)
            if not runs and name_info["size"] == 0:
                # 空文件或纯稀疏文件：没有磁盘位置，但仍有文件名
                pass
            pending.append((record_no, name_info, runs, data_size))
            stats["files"] += 1
            if len(pending) >= max_files:
                truncated = True
                break
        if truncated:
            warnings.append(f"文件数量超过上限 {max_files}，映射被截断（可用 --max-files 调整）")
            break
        if progress:
            progress(min(1.0, (start_record + count) / max(1, record_count)))

    if attribute_list_records:
        warnings.append(
            f"{attribute_list_records} 条记录带 $ATTRIBUTE_LIST（多处碎片扩展），仅映射了主记录中的数据区间"
        )
    if unreadable:
        warnings.append(f"{unreadable} 条 MFT 记录因读取错误被跳过")

    paths = _resolve_paths(names)
    entries: list[FileEntry] = []
    unknown_paths = 0
    for record_no, info, runs, data_size in pending:
        path = paths.get(record_no)
        if not path:
            unknown_paths += 1
            path = "\\[未知路径]\\" + info["name"]
        allocated = info["allocated"] or sum(cnt for _lcn, cnt in runs) * cluster_size
        entries.append(
            FileEntry(
                path=path,
                size=max(info["size"], data_size),
                allocated=allocated,
                mtime=info["mtime"],
                runs=runs,
                in_use=True,
                is_dir=False,
                system=record_no < 16,
            )
        )
    if unknown_paths:
        warnings.append(f"{unknown_paths} 个文件的父目录无法解析，路径标记为 [未知路径]")

    bitmap = None
    try:
        bitmap_raw = mft_reader.read(_BITMAP_RECORD * record_size, record_size)
        bitmap_record = parse_record(bitmap_raw, _BITMAP_RECORD)
        if bitmap_record is not None:
            bitmap_attr = bitmap_record.first(ATTR_DATA, named=False)
            if bitmap_attr and bitmap_attr.get("runs"):
                bitmap_reader = RunReader(view, bitmap_attr["runs"], cluster_size, bitmap_attr["data_size"])
                need = (total_clusters + 7) // 8
                bitmap = bitmap_reader.read(0, need)
    except ReadError as exc:
        warnings.append(f"$Bitmap 读取失败，无法计算空闲区间: {exc}")

    stats["files_mapped"] = len(entries)
    stats["fragmented_files"] = sum(1 for e in entries if e.fragmented)
    return FileMap(
        "NTFS",
        cluster_size,
        total_clusters,
        volume_bytes,
        entries=entries,
        bitmap=bitmap,
        warnings=warnings,
        stats=stats,
    )
