import struct
import unittest

from resilientdisk.fs.partition import parse_gpt, parse_mbr, read_partitions
from resilientdisk.readers import FileReader

from helpers import work_dir


def build_mbr_image(path):
    image = bytearray(4 * 1024 * 1024)
    image[510:512] = b"\x55\xAA"
    base = 446
    image[base + 4] = 0x07
    struct.pack_into("<I", image, base + 8, 2048)
    struct.pack_into("<I", image, base + 12, 1024)
    base2 = 446 + 16
    image[base2 + 4] = 0x0B
    struct.pack_into("<I", image, base2 + 8, 4096)
    struct.pack_into("<I", image, base2 + 12, 2048)
    with open(path, "wb") as handle:
        handle.write(image)


def build_gpt_image(path):
    image = bytearray(8 * 1024 * 1024)
    # 保护性 MBR
    image[510:512] = b"\x55\xAA"
    struct.pack_into("<B", image, 446 + 4, 0xEE)
    struct.pack_into("<I", image, 446 + 8, 1)
    struct.pack_into("<I", image, 446 + 12, 0xFFFFFFFF)
    header = bytearray(512)
    header[0:8] = b"EFI PART"
    struct.pack_into("<I", header, 8, 0x00010000)
    struct.pack_into("<I", header, 12, 92)
    struct.pack_into("<Q", header, 24, 1)
    struct.pack_into("<Q", header, 32, 8 * 1024 * 1024 // 512 - 1)
    struct.pack_into("<Q", header, 40, 34)
    struct.pack_into("<Q", header, 48, 8 * 1024 * 1024 // 512 - 34)
    struct.pack_into("<Q", header, 72, 2)
    struct.pack_into("<I", header, 80, 4)
    struct.pack_into("<I", header, 84, 128)
    image[512:1024] = header
    entry = bytearray(128)
    entry[0:16] = bytes(range(16))
    struct.pack_into("<QQ", entry, 32, 2048, 4095)
    name = "Data".encode("utf-16-le")
    entry[56 : 56 + len(name)] = name
    image[1024 : 1024 + 128] = entry
    with open(path, "wb") as handle:
        handle.write(image)


class TestPartition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("partition")
        cls.mbr = str(cls.dir / "mbr.img")
        cls.gpt = str(cls.dir / "gpt.img")
        build_mbr_image(cls.mbr)
        build_gpt_image(cls.gpt)

    def test_mbr(self):
        with FileReader(self.mbr) as reader:
            partitions = parse_mbr(reader)
            self.assertEqual(len(partitions), 2)
            self.assertEqual(partitions[0].start, 2048 * 512)
            self.assertEqual(partitions[0].size, 1024 * 512)
            self.assertEqual(partitions[0].type_id, "NTFS/exFAT")
            self.assertEqual(partitions[1].type_id, "FAT32")

    def test_gpt(self):
        with FileReader(self.gpt) as reader:
            partitions = read_partitions(reader)
            self.assertEqual(len(partitions), 1)
            self.assertEqual(partitions[0].scheme, "GPT")
            self.assertEqual(partitions[0].start, 2048 * 512)
            self.assertEqual(partitions[0].size, (4095 - 2048 + 1) * 512)
            self.assertEqual(partitions[0].label, "Data")
            self.assertTrue(partitions[0].type_id)

    def test_no_signature(self):
        path = str(self.dir / "blank.img")
        with open(path, "wb") as handle:
            handle.write(b"\x00" * 4096)
        with FileReader(path) as reader:
            self.assertEqual(parse_mbr(reader), [])
            self.assertEqual(parse_gpt(reader), [])


if __name__ == "__main__":
    unittest.main()
