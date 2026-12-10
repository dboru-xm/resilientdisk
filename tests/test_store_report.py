import json
import unittest
from pathlib import Path

from resilientdisk.fs import FileEntry
from resilientdisk.report import collect, export_all
from resilientdisk.store import Store
from resilientdisk.util import now_iso
from resilientdisk.viz import _json_for_script, build_payload, write_html

from helpers import work_dir


class TestStoreReport(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("store")
        self.db = self.dir / "store.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.db) + suffix)
            if candidate.exists():
                candidate.unlink()
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()

    def _make_scan(self, status="done", resume_region=2):
        scan_id = self.store.create_scan(
            target="E:\\demo.img",
            target_kind="image",
            label="演示",
            fs_type="NTFS",
            sector_size=512,
            cluster_size=4096,
            total_bytes=1 << 20,
            config={"block_size": 65536, "base": 0, "size": 1 << 20},
        )
        regions = [
            (0, 4096, "file", "\\a.txt", 0),
            (4096, 8192, "file", "\\b.txt", 1),
            (8192, 1 << 20, "free", "", 2),
        ]
        self.store.save_plan(scan_id, regions)
        self.store.save_files(
            scan_id,
            [
                FileEntry("\\a.txt", 4096, 4096, 1700000000.0, [(0, 1)]),
                FileEntry("\\b.txt", 4096, 4096, 1700000000.0, [(1, 1)]),
            ],
            risky={"\\a.txt"},
        )
        self.store.add_bad_block(scan_id, 2048, 4096, "bad", 120, 3, "模拟介质错误", 0)
        self.store.add_bad_block(scan_id, 8192, 12288, "slow", 800, 2, "", 2)
        self.store.update_scan(
            scan_id,
            status=status,
            finished_at=now_iso() if status == "done" else "",
            resume_region=resume_region,
            resume_offset=0,
        )
        self.store.merge_stats(
            scan_id,
            {
                "planned_bytes": 1 << 20,
                "scanned_bytes": 1 << 20,
                "healthy_bytes": 1 << 20,
                "bad_bytes": 2048,
                "slow_bytes": 4096,
                "rate_bps": 10 << 20,
                "elapsed_s": 0.1,
                "warnings": ["测试警告"],
            },
        )
        return scan_id

    def test_collect_and_clusters(self):
        scan_id = self._make_scan()
        data = collect(self.store, scan_id)
        self.assertEqual(data["scan"]["id"], scan_id)
        self.assertEqual(data["summary"]["bad_blocks"], 1)
        self.assertEqual(data["summary"]["slow_blocks"], 1)
        self.assertEqual(data["summary"]["cluster_count"], 2)
        self.assertEqual(data["summary"]["files_affected"], 1)
        impacted = [item["path"] for item in data["file_impacts"]]
        self.assertEqual(impacted, ["\\a.txt"])
        self.assertEqual(data["warnings"], ["测试警告"])
        self.assertIn("只读扫描", data["boundary_notes"][0])

    def test_exports(self):
        scan_id = self._make_scan()
        out = self.dir / "out"
        outputs = export_all(self.store, scan_id, out)
        for key in ("json", "csv_bad_blocks", "csv_clusters", "csv_files", "markdown"):
            self.assertTrue(outputs[key].exists(), key)
            self.assertGreater(outputs[key].stat().st_size, 10, key)
        payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
        self.assertEqual(payload["tool"]["name"], "ResilientDisk")
        self.assertEqual(payload["summary"]["bad_blocks"], 1)
        markdown = outputs["markdown"].read_text(encoding="utf-8")
        self.assertIn("坏块 / 慢块区域", markdown)
        self.assertIn("边界声明", markdown)
        csv_text = outputs["csv_bad_blocks"].read_text(encoding="utf-8-sig")
        self.assertIn("state", csv_text)
        self.assertIn("bad", csv_text)

    def test_viz_html(self):
        scan_id = self._make_scan()
        path = write_html(self.store, scan_id, self.dir / "report.html", max_files=10)
        page = path.read_text(encoding="utf-8")
        self.assertIn('id="strip"', page)
        self.assertIn("<canvas", page)
        self.assertIn("一维条带视图", page)
        self.assertIn("a.txt", page)
        self.assertIn("测试警告", page)

    def test_script_escape(self):
        text = _json_for_script({"path": "x</script>.txt"})
        self.assertNotIn("</script>", text)
        self.assertIn("\\u003c", text)

    def test_coverage_and_pending(self):
        scan_id = self._make_scan(status="paused", resume_region=1)
        # 暂停在第 1 段起点：第 0 段已扫完，其余待扫
        self.store.update_scan(scan_id, resume_offset=4096)
        payload = build_payload(self.store, scan_id, max_files=10)
        self.assertEqual(payload["coverage"], [[0, 4096]])
        self.assertTrue(payload["pending"])
        self.assertEqual(payload["bad"][0][0], 2048)

    def test_missing_scan(self):
        with self.assertRaises(KeyError):
            collect(self.store, 9999)


class TestRowAccess(unittest.TestCase):
    """sqlite3.Row 只有下标访问，没有 .get()——这里锁死安全取值辅助函数。"""

    def setUp(self):
        self.dir = work_dir("store_row")
        self.db = self.dir / "row.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.db) + suffix)
            if candidate.exists():
                candidate.unlink()
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()

    def test_row_dict_and_row_get_handle_sqlite_row(self):
        import sqlite3

        from resilientdisk.store import row_dict, row_get

        self.store.save_device_binding(
            "G",
            target="\\\\.\\G:",
            disk_instance="USBSTOR\\DISK&VEN_TEST",
            usb_instance="USB\\VID_1&PID_2",
            hub_instance="USB\\ROOT_HUB30",
            disk_number=2,
            is_usb=True,
        )
        row = self.store.get_device_binding("G")
        self.assertIsInstance(row, sqlite3.Row)
        # 直接 .get() 会 AttributeError —— 这正是 v0.4.2 向导崩溃的原因
        self.assertFalse(hasattr(row, "get"))
        self.assertEqual(row_dict(row)["disk_instance"], "USBSTOR\\DISK&VEN_TEST")
        self.assertEqual(row_get(row, "is_usb"), 1)
        self.assertIsNone(row_get(row, "not_a_column"))
        self.assertEqual(row_get(row, "not_a_column", "fallback"), "fallback")
        self.assertEqual(row_dict(None), {})
        self.assertIsNone(row_get(None, "x"))

    def test_helpers_handle_plain_dict(self):
        from resilientdisk.store import row_dict, row_get

        data = {"disk_instance": "USB\\VID_1", "is_usb": False}
        self.assertEqual(row_dict(data), data)
        self.assertFalse(row_get(data, "is_usb"))
        self.assertEqual(row_get(data, "missing", 0), 0)


if __name__ == "__main__":
    unittest.main()
