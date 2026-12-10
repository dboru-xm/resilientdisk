"""MBR / GPT 分区表解析（只读，用于按物理磁盘扫描单个分区）。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ..readers import BlockReader

MBR_SIGNATURE = 0xAA55
TYPE_NAMES = {
    0x07: "NTFS/exFAT",
    0x0B: "FAT32",
    0x0C: "FAT32(LBA)",
    0x0E: "FAT16(LBA)",
    0x83: "Linux",
    0x82: "Linux swap",
    0xAF: "HFS+",
    0xEE: "GPT 保护分区",
}


@dataclass
class Partition:
    index: int
    start: int
    size: int
    type_id: str
    label: str = ""
    scheme: str = "MBR"

    @property
    def end(self) -> int:
        return self.start + self.size

    def describe(self) -> str:
        return f"#{self.index} {self.scheme} {self.type_id} 起始 {self.start} 大小 {self.size} {self.label}".strip()


def _guid(raw: bytes) -> str:
    if len(raw) < 16 or not any(raw):
        return ""
    d1, d2, d3 = struct.unpack_from("<IHH", raw, 0)
    tail = raw[8:16].hex()
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{tail[:4]}-{tail[4:]}"


def _read(reader: BlockReader, offset: int, length: int) -> bytes:
    return reader.read_at(offset, length)


def parse_mbr(reader: BlockReader, offset: int = 0) -> list[Partition]:
    sector = _read(reader, offset, 512)
    if len(sector) < 512 or struct.unpack_from("<H", sector, 510)[0] != MBR_SIGNATURE:
        return []
    partitions: list[Partition] = []
    for i in range(4):
        base = 446 + i * 16
        entry = sector[base : base + 16]
        type_id = entry[4]
        lba = struct.unpack_from("<I", entry, 8)[0]
        sectors = struct.unpack_from("<I", entry, 12)[0]
        if type_id == 0 or sectors == 0:
            continue
        partitions.append(
            Partition(
                index=len(partitions),
                start=offset + lba * 512,
                size=sectors * 512,
                type_id=TYPE_NAMES.get(type_id, f"0x{type_id:02x}"),
            )
        )
    return partitions


def parse_gpt(reader: BlockReader, offset: int = 0) -> list[Partition]:
    header = _read(reader, offset + 512, 512)
    if header[:8] != b"EFI PART":
        return []
    entry_lba = struct.unpack_from("<Q", header, 0x48)[0]
    count = struct.unpack_from("<I", header, 0x50)[0]
    entry_size = struct.unpack_from("<I", header, 0x54)[0] or 128
    count = min(count, 256)
    entry_size = min(max(entry_size, 128), 512)
    raw = _read(reader, offset + entry_lba * 512, count * entry_size)
    partitions: list[Partition] = []
    for i in range(count):
        entry = raw[i * entry_size : (i + 1) * entry_size]
        if len(entry) < 128 or not any(entry[:16]):
            continue
        first_lba, last_lba = struct.unpack_from("<QQ", entry, 32)
        name = entry[56:128].decode("utf-16-le", "replace").split("\x00")[0]
        partitions.append(
            Partition(
                index=len(partitions),
                start=offset + first_lba * 512,
                size=(last_lba - first_lba + 1) * 512,
                type_id=_guid(entry[:16]),
                label=name,
                scheme="GPT",
            )
        )
    return partitions


def read_partitions(reader: BlockReader, offset: int = 0) -> list[Partition]:
    """读取分区表；GPT 优先（保护性 MBR 会同时出现）。"""
    mbr = parse_mbr(reader, offset)
    if any(p.type_id == "GPT 保护分区" for p in mbr):
        gpt = parse_gpt(reader, offset)
        if gpt:
            return gpt
        return mbr
    return mbr
