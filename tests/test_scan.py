import unittest

from resilientdisk.fs import build_file_map
from resilientdisk.readers import FileReader
from resilientdisk.scan import (
    REGION_FILE,
    REGION_FREE,
    REGION_RISK,
    DeviceLost,
    ScanConfig,
    ScanEngine,
    build_plan,
)
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import FaultyReader, build_ntfs_image, work_dir


def fresh_store(name):
    path = work_dir("scan") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


class TestPlanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("scan")
        cls.image = str(cls.dir / "ntfs.img")
        build_ntfs_image(cls.image)
        with FileReader(cls.image) as reader:
            cls.filemap = build_file_map(reader, 0, reader.size)
        cls.size = 128 * 4096

    def test_skip_and_risky(self):
        bad = IntervalSet([(40 * 4096, 41 * 4096), (61 * 4096, 62 * 4096)])
        plan = build_plan(self.filemap, bad, self.size, ScanConfig())
        labels = [region.label for region in plan.regions]
        self.assertNotIn("\\a.txt", labels)  # 完全落在黑名单，跳过
        self.assertIn("\\b.bin", labels)  # 部分重叠，高风险后置
        self.assertEqual(plan.files_skipped, 1)
        self.assertEqual(plan.files_risky, 1)
        self.assertEqual(plan.skipped_bytes, 4096)
        self.assertEqual(plan.risky_paths, {"\\b.bin"})
        self.assertEqual(plan.regions[0].kind, REGION_FILE)
        self.assertEqual(plan.regions[-1].kind, REGION_RISK)
        self.assertTrue(any(region.kind == REGION_FREE for region in plan.regions))

    def test_plan_covers_target(self):
        plan = build_plan(self.filemap, IntervalSet(), self.size, ScanConfig())
        total = sum(region.length for region in plan.regions)
        self.assertEqual(total, self.size)

    def test_skip_free(self):
        plan = build_plan(self.filemap, IntervalSet(), self.size, ScanConfig(skip_free=True))
        self.assertFalse(any(region.kind == REGION_FREE for region in plan.regions))
        self.assertLess(plan.planned_bytes, self.size)

    def test_max_bytes(self):
        plan = build_plan(self.filemap, IntervalSet(), self.size, ScanConfig(max_bytes=100_000))
        self.assertTrue(plan.truncated)
        self.assertEqual(plan.planned_bytes, 100_000)


class TestScanEngine(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("scan")
        self.image = str(self.dir / "engine.img")
        build_ntfs_image(self.image)
        self.size = 128 * 4096
        self.config = ScanConfig(
            block_size=65536,
            retries=2,
            retry_delay_s=0,
            slow_ms=1000,
            checkpoint_s=0,
        )

    def _plan(self, store, scan_id):
        return build_plan(None, IntervalSet(), self.size, self.config)

    def test_bad_block_detection(self):
        store = fresh_store("bad")
        scan_id = store.create_scan("test.img", "image", fs_type="", total_bytes=self.size)
        plan = self._plan(store, scan_id)
        store.save_plan(scan_id, plan.to_rows())
        inner = FileReader(self.image)
        reader = FaultyReader(inner, bad_ranges=[(131072, 196608)])
        stats = ScanEngine(reader, store, scan_id, self.config).run(plan)
        reader.close()
        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats["bad_bytes"], 65536)
        self.assertEqual(stats["healthy_bytes"], self.size - 65536)
        self.assertEqual(stats["planned_bytes"], self.size)
        rows = store.bad_blocks(scan_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "bad")
        self.assertEqual(rows[0]["start"], 131072)
        self.assertEqual(rows[0]["attempts"], 2)
        self.assertEqual(store.get_scan(scan_id)["status"], "done")
        store.close()

    def test_bad_block_records_file_label(self):
        store = fresh_store("label")
        with FileReader(self.image) as reader:
            filemap = build_file_map(reader, 0, reader.size)
            sector = reader.sector_size
        scan_id = store.create_scan("test.img", "image", fs_type="NTFS", sector_size=sector,
                                    cluster_size=filemap.cluster_size, total_bytes=self.size)
        config = ScanConfig(block_size=4096, retries=1, retry_delay_s=0, slow_ms=1000, checkpoint_s=0)
        plan = build_plan(filemap, IntervalSet(), self.size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = FaultyReader(FileReader(self.image), bad_ranges=[(40 * 4096, 41 * 4096)])
        ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], "\\a.txt")
        self.assertTrue(rows[0]["created_at"])
        store.close()

    def test_slow_block_recorded(self):
        store = fresh_store("slow")
        scan_id = store.create_scan("test.img", "image", total_bytes=self.size)
        plan = self._plan(store, scan_id)
        store.save_plan(scan_id, plan.to_rows())
        config = ScanConfig(block_size=65536, retries=1, retry_delay_s=0, slow_ms=10, checkpoint_s=0)
        reader = FaultyReader(FileReader(self.image), slow_ranges=[(0, 65536)])
        engine = ScanEngine(reader, store, scan_id, config)
        stats = engine.run(plan)
        reader.close()
        self.assertGreaterEqual(stats["slow_blocks"], 1)
        states = [row["state"] for row in store.bad_blocks(scan_id)]
        self.assertIn("slow", states)
        store.close()

    def test_device_lost_and_resume(self):
        store = fresh_store("resume")
        scan_id = store.create_scan("test.img", "image", total_bytes=self.size)
        plan = self._plan(store, scan_id)
        store.save_plan(scan_id, plan.to_rows())

        reader = FaultyReader(FileReader(self.image), fatal_after=2)
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, self.config).run(plan)
        reader.close()

        row = store.get_scan(scan_id)
        self.assertEqual(row["status"], "device_lost")
        self.assertEqual(row["resume_offset"], 131072)
        self.assertEqual(store.bad_blocks(scan_id), [])

        # 重新插拔设备后用干净读取器续传
        plan2 = build_plan(None, IntervalSet(), self.size, self.config)
        resume_reader = FileReader(self.image)
        stats = ScanEngine(resume_reader, store, scan_id, self.config).run(
            plan2, resume_region=int(row["resume_region"]), resume_offset=int(row["resume_offset"])
        )
        resume_reader.close()
        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats["scanned_bytes"], self.size)
        self.assertEqual(stats["bad_bytes"], 0)
        self.assertEqual(store.get_scan(scan_id)["status"], "done")
        store.close()


if __name__ == "__main__":
    unittest.main()
