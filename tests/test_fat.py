import unittest

from resilientdisk.fs import build_file_map, probe
from resilientdisk.readers import FileReader

from helpers import build_fat32_image, work_dir


class TestFat32(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("fat")
        cls.image = str(cls.dir / "fat32.img")
        build_fat32_image(cls.image)

    def test_probe(self):
        with FileReader(self.image) as reader:
            meta = probe(reader, 0, reader.size)
        self.assertEqual(meta.fs_type, "FAT32")
        self.assertEqual(meta.cluster_size, 512)

    def test_file_map(self):
        with FileReader(self.image) as reader:
            filemap = build_file_map(reader, 0, reader.size)
        paths = {entry.path: entry for entry in filemap.entries}
        self.assertIn("\\HELLO.TXT", paths)
        self.assertIn("\\LongName.txt", paths)  # 长文件名
        self.assertIn("\\SUB\\IN.TXT", paths)
        self.assertEqual(paths["\\HELLO.TXT"].size, 5)
        self.assertEqual(paths["\\HELLO.TXT"].runs, [(3, 1)])
        self.assertEqual(paths["\\SUB\\IN.TXT"].runs, [(5, 1)])
        self.assertEqual(filemap.stats.get("files"), 3)


if __name__ == "__main__":
    unittest.main()
