import contextlib
import io
import json
import os
import unittest
from pathlib import Path

from resilientdisk.cli import main
from resilientdisk.store import Store

from helpers import build_ntfs_image, work_dir


class TestCliRescue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("cli_rescue")
        cls.image = cls.dir / "disk.img"
        build_ntfs_image(str(cls.image))

    def _run(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_default_output_dir_in_cwd(self):
        run_dir = work_dir("cli_rescue") / "run1"
        if run_dir.exists():
            for child in run_dir.iterdir():
                if child.is_dir():
                    import shutil

                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
        run_dir.mkdir(exist_ok=True)
        db = self.dir / "run1.db"
        if db.exists():
            db.unlink()
        previous = Path.cwd()
        try:
            os.chdir(run_dir)
            code, _stdout, stderr = self._run(
                [
                    "scan", "--image", str(self.image), "--no-fs",
                    "--max-bytes", "64K", "--block-size", "64K",
                    "--retries", "1", "--yes", "--no-open", "--db", str(db),
                ]
            )
        finally:
            os.chdir(previous)
        self.assertEqual(code, 0, stderr)
        reports = list((run_dir / "ResilientDisk_Reports").glob("scan_*"))
        self.assertEqual(len(reports), 1)
        self.assertTrue((reports[0] / "report.html").exists())
        store = Store(db)
        row = store.get_scan(1)
        config = json.loads(row["config_json"])
        store.close()
        self.assertEqual(Path(config["report_dir"]), reports[0])

    def test_make_image(self):
        out = self.dir / "rescue.img"
        if out.exists():
            out.unlink()
        db = self.dir / "image.db"
        if db.exists():
            db.unlink()
        code, _stdout, stderr = self._run(
            [
                "scan", "--image", str(self.image), "--no-fs",
                "--max-bytes", "64K", "--block-size", "64K",
                "--retries", "1", "--yes", "--no-open", "--db", str(db),
                "--make-image", str(out), "--output-dir", str(self.dir / "image-out"),
            ]
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(out.stat().st_size, self.image.stat().st_size)
        written = out.read_bytes()[: 64 * 1024]
        original = self.image.read_bytes()[: 64 * 1024]
        self.assertEqual(written, original)
        tail = out.read_bytes()[64 * 1024 :]
        self.assertTrue(tail)
        self.assertFalse(any(tail))

    def test_output_dir_alias(self):
        out_dir = self.dir / "alias-out"
        db = self.dir / "alias.db"
        if db.exists():
            db.unlink()
        code, _stdout, stderr = self._run(
            [
                "scan", "--image", str(self.image), "--no-fs",
                "--max-bytes", "32K", "--block-size", "32K",
                "--retries", "1", "--yes", "--no-open", "--db", str(db),
                "--out", str(out_dir),
            ]
        )
        self.assertEqual(code, 0, stderr)
        self.assertTrue((out_dir / "report.html").exists())

    def test_wizard_rescue_parameters_to_engine(self):
        """模式 4 的完整参数组合 + 相对镜像路径必须落到正确位置。"""
        run_dir = work_dir("cli_rescue") / "rescue-run"
        if run_dir.exists():
            import shutil

            shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True, exist_ok=True)
        db = self.dir / "rescue-run.db"
        if db.exists():
            db.unlink()
        previous = Path.cwd()
        try:
            os.chdir(run_dir)
            code, _stdout, stderr = self._run(
                [
                    "scan", "--image", str(self.image), "--no-fs",
                    "--block-size", "512K", "--timeout", "3",
                    "--retries", "0", "--escape-after", "2",
                    "--escape-max-step", "4M", "--gentle", "--cooldown", "1.5",
                    "--max-bytes", "64K",
                    "--yes", "--no-open", "--db", str(db),
                    "--make-image", "ResilientDisk_Images/rescue_test.img",
                    "--output-dir", "out",
                ]
            )
        finally:
            os.chdir(previous)
        self.assertEqual(code, 0, stderr)
        image_path = run_dir / "ResilientDisk_Images" / "rescue_test.img"
        self.assertTrue(image_path.exists())
        self.assertEqual(image_path.stat().st_size, self.image.stat().st_size)
        self.assertEqual(image_path.read_bytes()[: 64 * 1024], self.image.read_bytes()[: 64 * 1024])


if __name__ == "__main__":
    unittest.main()
