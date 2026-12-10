import os
import unittest

from resilientdisk.fs import build_file_map, probe
from resilientdisk.fs.ntfs import decode_runlist, parse_record
from resilientdisk.readers import FileReader

from helpers import build_ntfs_image, encode_runlist, mft_record, work_dir


class TestNtfs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("ntfs")
        cls.image = str(cls.dir / "ntfs.img")
        build_ntfs_image(cls.image)

    def test_decode_runlist(self):
        runs = [(5, 3), (40, 1)]
        self.assertEqual(decode_runlist(encode_runlist(runs)), runs)
        # 稀疏区间：offset size 为 0
        self.assertEqual(decode_runlist(b"\x01\x02\x11\x03\x05\x00"), [(None, 2), (5, 3)])

    def test_probe(self):
        with FileReader(self.image) as reader:
            meta = probe(reader, 0, reader.size)
        self.assertEqual(meta.fs_type, "NTFS")
        self.assertEqual(meta.cluster_size, 4096)
        self.assertTrue(meta.mappable)

    def test_file_map(self):
        with FileReader(self.image) as reader:
            filemap = build_file_map(reader, 0, reader.size)
        self.assertEqual(filemap.fs_type, "NTFS")
        paths = {entry.path: entry for entry in filemap.entries}
        self.assertIn("\\a.txt", paths)
        self.assertIn("\\b.bin", paths)
        self.assertIn("\\sub\\c.txt", paths)
        self.assertNotIn("\\sub", paths)  # 目录不进入文件映射
        self.assertEqual(paths["\\a.txt"].runs, [(40, 1)])
        self.assertEqual(paths["\\b.bin"].runs, [(50, 1), (61, 2)])
        self.assertTrue(paths["\\b.bin"].fragmented)
        self.assertEqual(paths["\\a.txt"].size, 1000)
        self.assertEqual(filemap.stats.get("deleted_records"), 1)
        # $Bitmap 中簇 40 已占用、簇 41 空闲
        self.assertIsNotNone(filemap.bitmap)
        self.assertTrue(filemap.bitmap[40 >> 3] & (1 << (40 & 7)))
        self.assertFalse(filemap.bitmap[41 >> 3] & (1 << (41 & 7)))
        free = filemap.free_ranges()
        self.assertTrue(any(start <= 41 * 4096 < end for start, end in free))

    def test_record_fixup(self):
        with FileReader(self.image) as reader:
            raw = reader.read_at(4 * 4096, 1024)
        record = parse_record(raw, 0)
        self.assertIsNotNone(record)
        self.assertEqual(record.record_no, 0)
        self.assertTrue(any(attr["type"] == 0x80 for attr in record.attrs))

    def test_unknown_signature(self):
        path = str(work_dir("ntfs") / "unknown.img")
        with open(path, "wb") as handle:
            handle.write(b"\x00" * 4096)
        with FileReader(path) as reader:
            meta = probe(reader, 0, reader.size)
            self.assertEqual(meta.fs_type, "未知")
            filemap = build_file_map(reader, 0, reader.size)
            self.assertEqual(filemap.entries, [])
            self.assertTrue(filemap.warnings)

    def test_mft_record_offset_stable(self):
        raw = mft_record(7, 1, [])
        self.assertEqual(raw[:4], b"FILE")
        self.assertEqual(len(raw), 1024)


if __name__ == "__main__":
    unittest.main()
