"""合成卷镜像与故障注入读取器（自检、演示、回归测试用）。

这里生成的 NTFS/FAT32 镜像只包含解析所需的最小结构，**不是**可挂载的真实卷；
用途是让扫描/可视化/续传逻辑在没有任何真实设备的情况下也能被验证。
"""

from __future__ import annotations

import struct
import time

from .readers import BlockReader, ReadError

FILETIME = 133_000_000_000_000_000


# ---------------------------------------------------------------------------
# 通用属性构造
# ---------------------------------------------------------------------------
def _minimal_signed(value: int) -> bytes:
    for size in range(1, 9):
        try:
            raw = value.to_bytes(size, "little", signed=True)
        except OverflowError:
            continue
        if int.from_bytes(raw, "little", signed=True) == value:
            return raw
    raise ValueError("数值超出范围")


def encode_runlist(runs) -> bytes:
    data = bytearray()
    previous = 0
    for lcn, count in runs:
        length = count.to_bytes((count.bit_length() + 7) // 8, "little")
        delta = _minimal_signed(lcn - previous)
        previous = lcn
        data.append((len(delta) << 4) | len(length))
        data += length
        data += delta
    data.append(0)
    return bytes(data)


def attr_resident(atype: int, value: bytes, name: str = "", attr_id: int = 1) -> bytes:
    name_bytes = name.encode("utf-16-le")
    name_offset = 0x18
    value_offset = (0x18 + len(name_bytes) + 7) & ~7
    length = (value_offset + len(value) + 7) & ~7
    buf = bytearray(length)
    struct.pack_into("<II", buf, 0, atype, length)
    buf[8] = 0
    buf[9] = len(name_bytes) // 2
    struct.pack_into("<H", buf, 10, name_offset if name_bytes else 0)
    struct.pack_into("<H", buf, 14, attr_id)
    struct.pack_into("<I", buf, 16, len(value))
    struct.pack_into("<H", buf, 20, value_offset)
    buf[name_offset : name_offset + len(name_bytes)] = name_bytes
    buf[value_offset : value_offset + len(value)] = value
    return bytes(buf)


def attr_nonresident(
    atype: int, runs, data_size: int, name: str = "", attr_id: int = 1, cluster_size: int = 4096
) -> bytes:
    name_bytes = name.encode("utf-16-le")
    name_offset = 0x40
    run_offset = 0x40 + len(name_bytes)
    runlist = encode_runlist(runs)
    length = (run_offset + len(runlist) + 7) & ~7
    buf = bytearray(length)
    struct.pack_into("<II", buf, 0, atype, length)
    buf[8] = 1
    buf[9] = len(name_bytes) // 2
    struct.pack_into("<H", buf, 10, name_offset if name_bytes else 0)
    struct.pack_into("<H", buf, 14, attr_id)
    struct.pack_into("<Q", buf, 16, 0)
    struct.pack_into("<Q", buf, 24, sum(count for _lcn, count in runs) - 1)
    struct.pack_into("<H", buf, 32, run_offset)
    struct.pack_into("<Q", buf, 40, sum(count for _lcn, count in runs) * cluster_size)
    struct.pack_into("<Q", buf, 48, data_size)
    struct.pack_into("<Q", buf, 56, data_size)
    buf[name_offset : name_offset + len(name_bytes)] = name_bytes
    buf[run_offset : run_offset + len(runlist)] = runlist
    return bytes(buf)


def standard_information(mtime: int = FILETIME) -> bytes:
    value = bytearray(72)
    for offset in (0, 8, 16, 24):
        struct.pack_into("<Q", value, offset, mtime)
    return bytes(value)


def file_name_value(parent: int, name: str, size: int, allocated: int, is_dir: bool = False) -> bytes:
    name_bytes = name.encode("utf-16-le")
    value = bytearray(66 + len(name_bytes))
    struct.pack_into("<Q", value, 0, parent)
    for offset in (8, 16, 24, 32):
        struct.pack_into("<Q", value, offset, FILETIME)
    struct.pack_into("<Q", value, 40, allocated)
    struct.pack_into("<Q", value, 48, size)
    struct.pack_into("<I", value, 56, 0x10000000 if is_dir else 0)
    value[64] = len(name_bytes) // 2
    value[65] = 1
    value[66:] = name_bytes
    return bytes(value)


def mft_record(record_no: int, flags: int, attrs: list[bytes], record_size: int = 1024) -> bytes:
    buf = bytearray(record_size)
    buf[0:4] = b"FILE"
    usa_offset = 0x30
    usa_count = record_size // 512 + 1
    struct.pack_into("<HH", buf, 4, usa_offset, usa_count)
    struct.pack_into("<H", buf, 16, 1)
    struct.pack_into("<H", buf, 18, 1)
    first_attr = 0x38
    struct.pack_into("<H", buf, 20, first_attr)
    struct.pack_into("<H", buf, 22, flags)
    struct.pack_into("<H", buf, 40, len(attrs) + 1)
    struct.pack_into("<I", buf, 44, record_no)
    position = first_attr
    for attr in attrs:
        buf[position : position + len(attr)] = attr
        position += len(attr)
    struct.pack_into("<I", buf, position, 0xFFFFFFFF)
    position += 8
    struct.pack_into("<I", buf, 24, position)
    struct.pack_into("<I", buf, 28, record_size)
    signature = 0xA000 + record_no
    usa = [signature]
    for index in range(1, usa_count):
        end = index * 512 - 2
        usa.append(struct.unpack_from("<H", buf, end)[0])
        struct.pack_into("<H", buf, end, signature)
    struct.pack_into("<%dH" % usa_count, buf, usa_offset, *usa)
    return bytes(buf)


# ---------------------------------------------------------------------------
# NTFS / FAT32 镜像
# ---------------------------------------------------------------------------
def build_ntfs_image(path, cluster_size: int = 4096, total_clusters: int = 128, extra_files=()) -> dict:
    """极小的 NTFS 卷：MFT + $Bitmap + 3 个文件 + 1 个目录 + 1 条删除记录。"""
    spc = cluster_size // 512
    total_sectors = total_clusters * spc
    image = bytearray(total_clusters * cluster_size)

    boot = bytearray(512)
    boot[0:3] = b"\xeb\x52\x90"
    boot[3:11] = b"NTFS    "
    struct.pack_into("<H", boot, 0x0B, 512)
    boot[0x0D] = spc
    boot[0x15] = 0xF8
    struct.pack_into("<Q", boot, 0x28, total_sectors)
    struct.pack_into("<Q", boot, 0x30, 4)
    struct.pack_into("<Q", boot, 0x38, 2)
    struct.pack_into("<b", boot, 0x40, -10)
    struct.pack_into("<b", boot, 0x44, -10)
    struct.pack_into("<Q", boot, 0x48, 0x1122334455667788)
    boot[510:512] = b"\x55\xAA"
    image[0:512] = boot

    mft_lcn = 4
    mft_clusters = 16
    bitmap_lcn = 24
    bitmap = bytearray(64)
    used = {0, 1, 2, 3, *range(mft_lcn, mft_lcn + mft_clusters), bitmap_lcn, 40, 50, 61, 62, 70, 90}
    for _name, lcn, count, _size in extra_files:
        used.update(range(lcn, lcn + count))
    for cluster in used:
        bitmap[cluster >> 3] |= 1 << (cluster & 7)
    image[bitmap_lcn * cluster_size : bitmap_lcn * cluster_size + len(bitmap)] = bitmap

    records: dict[int, bytes] = {}
    records[0] = mft_record(
        0,
        1,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "$MFT", 32768, 32768), attr_id=2),
            attr_nonresident(0x80, [(mft_lcn, mft_clusters)], mft_clusters * cluster_size, attr_id=3, cluster_size=cluster_size),
        ],
    )
    records[5] = mft_record(
        5,
        3,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, ".", 0, 0, is_dir=True), attr_id=2),
        ],
    )
    records[6] = mft_record(
        6,
        1,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "$Bitmap", 64, 4096), attr_id=2),
            attr_nonresident(0x80, [(bitmap_lcn, 1)], 64, attr_id=3, cluster_size=cluster_size),
        ],
    )
    records[24] = mft_record(
        24,
        1,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "a.txt", 1000, 4096), attr_id=2),
            attr_nonresident(0x80, [(40, 1)], 1000, attr_id=3, cluster_size=cluster_size),
        ],
    )
    records[25] = mft_record(
        25,
        1,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "b.bin", 12288, 12288), attr_id=2),
            attr_nonresident(0x80, [(50, 1), (61, 2)], 12288, attr_id=3, cluster_size=cluster_size),
        ],
    )
    records[26] = mft_record(
        26,
        3,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "sub", 0, 0, is_dir=True), attr_id=2),
        ],
    )
    records[27] = mft_record(
        27,
        1,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(26, "c.txt", 10, 4096), attr_id=2),
            attr_nonresident(0x80, [(70, 1)], 10, attr_id=3, cluster_size=cluster_size),
        ],
    )
    records[28] = mft_record(
        28,
        0,
        [
            attr_resident(0x10, standard_information(), attr_id=1),
            attr_resident(0x30, file_name_value(5, "deleted.txt", 4096, 4096), attr_id=2),
            attr_nonresident(0x80, [(90, 1)], 4096, attr_id=3, cluster_size=cluster_size),
        ],
    )

    for offset, (name, lcn, count, size) in enumerate(extra_files):
        record_no = 40 + offset
        records[record_no] = mft_record(
            record_no,
            1,
            [
                attr_resident(0x10, standard_information(), attr_id=1),
                attr_resident(
                    0x30,
                    file_name_value(5, name, size, count * cluster_size),
                    attr_id=2,
                ),
                attr_nonresident(0x80, [(lcn, count)], size, attr_id=3, cluster_size=cluster_size),
            ],
        )

    mft_offset = mft_lcn * cluster_size
    for record_no, raw in records.items():
        start = mft_offset + record_no * 1024
        image[start : start + 1024] = raw

    with open(path, "wb") as handle:
        handle.write(image)
    return {
        "cluster_size": cluster_size,
        "total_bytes": len(image),
        "files": {"\\a.txt": (40, 1), "\\b.bin": [(50, 1), (61, 2)], "\\sub\\c.txt": (70, 1)},
    }


def _fat_dir_entry(short_name: bytes, attr: int, cluster: int, size: int) -> bytes:
    entry = bytearray(32)
    entry[0:11] = short_name
    entry[11] = attr
    struct.pack_into("<H", entry, 20, cluster >> 16)
    struct.pack_into("<H", entry, 22, 0x6000)
    struct.pack_into("<H", entry, 24, 0x5000)
    struct.pack_into("<H", entry, 26, cluster & 0xFFFF)
    struct.pack_into("<I", entry, 28, size)
    return bytes(entry)


def _lfn_entry(sequence: int, name: str) -> bytes:
    entry = bytearray(32)
    entry[0] = sequence
    entry[11] = 0x0F
    encoded = name.encode("utf-16-le")[:26].ljust(26, b"\x00")
    entry[1:11] = encoded[0:10]
    entry[14:26] = encoded[10:22]
    entry[28:32] = encoded[22:26]
    return bytes(entry)


def build_fat32_image(path) -> dict:
    bps, spc = 512, 1
    reserved = 32
    fat_sectors = 1
    data_clusters = 64
    total_sectors = reserved + fat_sectors + data_clusters
    image = bytearray(total_sectors * bps)

    boot = bytearray(512)
    boot[0:3] = b"\xeb\x3c\x90"
    boot[3:11] = b"MSWIN4.1"
    struct.pack_into("<H", boot, 0x0B, bps)
    boot[0x0D] = spc
    struct.pack_into("<H", boot, 0x0E, reserved)
    boot[0x10] = 1
    boot[0x15] = 0xF8
    struct.pack_into("<I", boot, 0x20, total_sectors)
    struct.pack_into("<I", boot, 0x24, fat_sectors)
    struct.pack_into("<I", boot, 0x2C, 2)
    boot[0x52:0x5A] = b"FAT32   "
    boot[510:512] = b"\x55\xAA"
    image[0:512] = boot

    fat_offset = reserved * bps
    for index, value in enumerate([0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF,
                                   0x0FFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF, 0x0FFFFFFF]):
        struct.pack_into("<I", image, fat_offset + index * 4, value)

    data_offset = (reserved + fat_sectors) * bps
    cluster_size = bps * spc

    def cluster_at(cluster: int) -> int:
        return data_offset + (cluster - 2) * cluster_size

    root = bytearray(cluster_size)
    root[0:32] = _fat_dir_entry(b"HELLO   TXT", 0x20, 3, 5)
    root[32:64] = _lfn_entry(0x41, "LongName.txt")
    root[64:96] = _fat_dir_entry(b"LONGNA~1TXT", 0x20, 6, 4)
    root[96:128] = _fat_dir_entry(b"SUB        ", 0x10, 4, 0)
    image[cluster_at(2) : cluster_at(2) + cluster_size] = root
    image[cluster_at(3) : cluster_at(3) + 5] = b"hello"
    image[cluster_at(6) : cluster_at(6) + 4] = b"long"
    sub = bytearray(cluster_size)
    sub[0:32] = _fat_dir_entry(b"IN      TXT", 0x20, 5, 3)
    image[cluster_at(4) : cluster_at(4) + cluster_size] = sub
    image[cluster_at(5) : cluster_at(5) + 3] = b"abc"

    with open(path, "wb") as handle:
        handle.write(image)
    return {"cluster_size": cluster_size, "total_bytes": len(image)}


def build_exfat_image(path) -> dict:
    """极小的 exFAT 卷：根目录 + 一个文件 + 一个子目录 + 子目录内文件。"""
    bps, spc = 512, 1
    total_sectors = 96
    fat_sector, heap_sector, cluster_count = 24, 32, 64
    image = bytearray(total_sectors * bps)

    boot = bytearray(512)
    boot[0:3] = b"\xeb\x76\x90"
    boot[3:11] = b"EXFAT   "
    struct.pack_into("<Q", boot, 0x40, 0)
    struct.pack_into("<Q", boot, 0x48, total_sectors)
    struct.pack_into("<I", boot, 0x50, fat_sector)
    struct.pack_into("<I", boot, 0x54, 1)
    struct.pack_into("<I", boot, 0x58, heap_sector)
    struct.pack_into("<I", boot, 0x5C, cluster_count)
    struct.pack_into("<I", boot, 0x60, 4)
    struct.pack_into("<I", boot, 0x64, 0x12345678)
    struct.pack_into("<H", boot, 0x68, 0x0100)
    boot[0x6C] = 9
    boot[0x6D] = 0
    boot[0x6E] = 1
    boot[510:512] = b"\x55\xAA"
    image[0:512] = boot

    for index, value in enumerate([0xFFFFFFF8, 0xFFFFFFFF, 0, 0, 0xFFFFFFFF,
                                   0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF]):
        struct.pack_into("<I", image, fat_sector * bps + index * 4, value)

    data_offset = heap_sector * bps
    cluster_size = bps * spc

    def cluster_at(cluster: int) -> int:
        return data_offset + (cluster - 2) * cluster_size

    def entry_set(name: str, attr: int, cluster: int, size: int) -> bytes:
        name_bytes = name.encode("utf-16-le")
        name_chars = len(name)  # exFAT NameLength 的单位是 UTF-16 字符数
        name_entries = max(1, (name_chars + 14) // 15)
        first = bytearray(32)
        first[0] = 0x85
        first[1] = 1 + name_entries  # SecondaryCount = Stream Extension + FileName 项
        struct.pack_into("<H", first, 4, attr)
        struct.pack_into("<H", first, 12, 0x6000)
        struct.pack_into("<H", first, 14, 0x5000)
        stream = bytearray(32)
        stream[0] = 0xC0
        stream[1] = 0x01  # NoFatChain
        stream[3] = name_chars
        struct.pack_into("<Q", stream, 8, size)
        struct.pack_into("<I", stream, 20, cluster)
        struct.pack_into("<Q", stream, 24, size)
        parts = bytearray()
        for index in range(name_entries):
            chunk = bytearray(32)
            chunk[0] = 0xC1
            segment = name_bytes[index * 30 : (index + 1) * 30]
            chunk[2 : 2 + len(segment)] = segment
            parts += chunk
        return bytes(first + stream + bytes(parts))

    root = bytearray(cluster_size)
    root[0:96] = entry_set("A.TXT", 0x20, 5, 3)
    root[96:192] = entry_set("SUB", 0x10, 6, cluster_size)
    long_name = "LONG_FILENAME_20260818_DEMO.TXT"
    long_entries = entry_set(long_name, 0x20, 8, 5)
    root[192 : 192 + len(long_entries)] = long_entries
    image[cluster_at(4) : cluster_at(4) + cluster_size] = root
    image[cluster_at(5) : cluster_at(5) + 3] = b"abc"
    image[cluster_at(8) : cluster_at(8) + 5] = b"long!"
    sub = bytearray(cluster_size)
    sub[0:96] = entry_set("B.TXT", 0x20, 7, 2)
    image[cluster_at(6) : cluster_at(6) + cluster_size] = sub
    image[cluster_at(7) : cluster_at(7) + 2] = b"hi"

    with open(path, "wb") as handle:
        handle.write(image)
    return {"cluster_size": cluster_size, "total_bytes": len(image)}


class FaultyReader(BlockReader):
    """在读接口上模拟坏块、慢块与掉盘，用于验证扫描引擎而不碰真实设备。"""

    def __init__(self, inner: BlockReader, bad_ranges=(), slow_ranges=(), fatal_after: int | None = None):
        self.inner = inner
        self.size = inner.size
        self.sector_size = inner.sector_size
        self.label = f"faulty:{getattr(inner, 'label', '')}"
        self.bad_ranges = [tuple(item) for item in bad_ranges]
        self.slow_ranges = [tuple(item) for item in slow_ranges]
        self.fatal_after = fatal_after
        self.reads = 0

    def read_at(self, offset: int, length: int, timeout_s: float | None = None) -> bytes:
        self.reads += 1
        if self.fatal_after is not None and self.reads > self.fatal_after:
            raise ReadError("模拟设备移除", offset, length, winerror=1167)
        for start, end in self.bad_ranges:
            if offset < end and offset + length > start:
                raise ReadError("模拟介质错误", offset, length, winerror=23)
        for start, end in self.slow_ranges:
            if offset < end and offset + length > start:
                time.sleep(0.03)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def close(self) -> None:
        self.inner.close()
