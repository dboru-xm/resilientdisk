import unittest

from resilientdisk.fs import build_file_map, probe
from resilientdisk.readers import FileReader
from resilientdisk.synth import build_exfat_image

from helpers import work_dir


class TestExfat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("exfat")
        cls.image = str(cls.dir / "exfat.img")
        build_exfat_image(cls.image)

    def test_probe(self):
        with FileReader(self.image) as reader:
            meta = probe(reader, 0, reader.size)
        self.assertEqual(meta.fs_type, "exFAT")
        self.assertEqual(meta.cluster_size, 512)
        self.assertTrue(meta.mappable)

    def test_file_map(self):
        with FileReader(self.image) as reader:
            filemap = build_file_map(reader, 0, reader.size)
        paths = {entry.path: entry for entry in filemap.entries}
        self.assertIn("\\A.TXT", paths)
        self.assertIn("\\SUB\\B.TXT", paths)
        self.assertEqual(paths["\\A.TXT"].size, 3)
        self.assertEqual(paths["\\A.TXT"].runs, [(5, 1)])
        self.assertEqual(paths["\\SUB\\B.TXT"].runs, [(7, 1)])
        self.assertEqual(filemap.stats.get("files"), 3)

    def test_long_filename_not_truncated(self):
        """回归：exFAT NameLength 是字符数，旧代码按字节数/2 截断到 13~14 个字符。"""
        with FileReader(self.image) as reader:
            filemap = build_file_map(reader, 0, reader.size)
        paths = {entry.path: entry for entry in filemap.entries}
        long_name = "\\LONG_FILENAME_20260818_DEMO.TXT"
        self.assertIn(long_name, paths)
        self.assertEqual(len(long_name) - 1, 31)  # 远超旧的 13~14 字符
        self.assertEqual(paths[long_name].size, 5)
        self.assertEqual(paths[long_name].runs, [(8, 1)])


if __name__ == "__main__":
    unittest.main()
