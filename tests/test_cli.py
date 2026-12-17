import contextlib
import io
import json
import os
import unittest
from pathlib import Path

from resilientdisk.cli import main
from resilientdisk.scan import ScanConfig, build_plan
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import build_ntfs_image, work_dir


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("cli")
        cls.image = str(cls.dir / "disk.img")
        build_ntfs_image(cls.image)
        cls.data = cls.dir / "data"
        cls.data.mkdir(parents=True, exist_ok=True)
        cls._previous_data_env = os.environ.get("RESILIENTDISK_DATA")
        os.environ["RESILIENTDISK_DATA"] = str(cls.data)
        for name in ("resilientdisk.db", "resilientdisk.db-wal", "resilientdisk.db-shm"):
            candidate = cls.data / name
            if candidate.exists():
                candidate.unlink()

    @classmethod
    def tearDownClass(cls):
        # V1.4.0：RESILIENTDISK_DATA 现在是统一数据根目录（影响 DB/报告/镜像/日志），
        # 不能泄漏给后续测试类。
        if cls._previous_data_env is None:
            os.environ.pop("RESILIENTDISK_DATA", None)
        else:
            os.environ["RESILIENTDISK_DATA"] = cls._previous_data_env

    def _run(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_01_scan_image(self):
        out_dir = self.dir / "out"
        code, stdout, stderr = self._run(
            [
                "scan",
                "--image", self.image,
                "--no-fs",
                "--max-bytes", "256K",
                "--block-size", "64K",
                "--retries", "1",
                "--yes",
                "--out", str(out_dir),
            ]
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("扫描记录 #1", stderr)
        self.assertTrue((out_dir / "report.html").exists())
        self.assertTrue((out_dir / "scan-1-report.json").exists())
        payload = json.loads((out_dir / "scan-1-report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["scan"]["status"], "done")
        self.assertEqual(payload["stats"]["planned_bytes"], 256 * 1024)

        store = Store()
        row = store.get_scan(1)
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["fs_type"], "未解析")
        store.close()

    def test_02_list_and_info(self):
        code, stdout, _ = self._run(["scans"])
        self.assertEqual(code, 0)
        self.assertIn("完成", stdout)
        code, stdout, _ = self._run(["info", "1"])
        self.assertEqual(code, 0)
        self.assertIn("目标", stdout)
        self.assertIn("disk.img", stdout)

    def test_03_cluster_compare(self):
        code, stdout, _ = self._run(["cluster", "1"])
        self.assertEqual(code, 0)
        self.assertIn("未发现坏块区域", stdout)
        code, stdout, _ = self._run(["compare", "1", "1"])
        self.assertEqual(code, 0)
        self.assertIn("稳定", stdout)

    def test_04_report_and_visualize(self):
        out = self.dir / "manual"
        code, stdout, _ = self._run(["report", "1", "--format", "html,json,csv,md", "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertTrue((out / "report.html").exists())
        code, stdout, _ = self._run(["visualize", "1", "--out", str(out / "v.html")])
        self.assertEqual(code, 0)
        self.assertTrue((out / "v.html").exists())

    def test_05_plan_only_creates_nothing(self):
        target = self.dir / "plan.db"
        if target.exists():
            target.unlink()
        code, stdout, stderr = self._run(
            ["scan", "--image", self.image, "--no-fs", "--plan-only", "--db", str(target)]
        )
        self.assertEqual(code, 0)
        self.assertIn("扫描区域", stderr)
        self.assertFalse((self.dir / "plan.db").exists())

    def test_07_resume_paused_scan(self):
        image_size = Path(self.image).stat().st_size
        config = ScanConfig(block_size=65536, retries=1, retry_delay_s=0, checkpoint_s=0)
        plan = build_plan(None, IntervalSet(), image_size, config)
        store = Store()
        scan_id = store.create_scan(
            target=str(Path(self.image).resolve()),
            target_kind="image",
            total_bytes=image_size,
            config={**config.to_dict(), "base": 0, "size": image_size},
        )
        store.save_plan(scan_id, plan.to_rows())
        store.update_scan(scan_id, status="paused")
        store.close()

        code, stdout, stderr = self._run(["resume", str(scan_id), "--no-export"])
        self.assertEqual(code, 0, stderr)
        store = Store()
        row = store.get_scan(scan_id)
        stats = store.stats(scan_id)
        store.close()
        self.assertEqual(row["status"], "done")
        self.assertEqual(stats["scanned_bytes"], image_size)

    def test_06_devices_without_admin(self):
        import resilientdisk.winio as winio

        if not winio.IS_WINDOWS or winio.is_admin():
            self.skipTest("仅在非管理员 Windows 上验证权限提示")
        code, stdout, stderr = self._run(["scan", "--device", "0", "--yes"])
        self.assertEqual(code, 2)
        self.assertIn("管理员权限", stderr)


if __name__ == "__main__":
    unittest.main()
