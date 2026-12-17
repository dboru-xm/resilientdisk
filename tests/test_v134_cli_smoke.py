"""V1.3.4 CLI 行为冒烟护栏：版本/帮助/plan-only/体检三档与报告契约。

这些测试只走公开 CLI 行为（``cli.main`` + argparse），不锁定内部实现细节；
V1.4.0 重构后必须保持同样退出码、关键输出行、报告文件名与 JSON 关键字段。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import __version__, cli, eventlog
from resilientdisk.check import (
    CONCLUSION_ATTENTION,
    CONCLUSION_BACKUP,
    CONCLUSION_HEALTHY,
)
from resilientdisk.readers import FileReader
from resilientdisk.synth import FaultyReader

from helpers import work_dir


class TestCliBehaviorSmoke(unittest.TestCase):
    def setUp(self):
        self.case = work_dir("v134_cli") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        eventlog.shutdown()

    def _run(self, argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _run_exit(self, argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                cli.main(argv)
        return int(caught.exception.code or 0), out.getvalue(), err.getvalue()

    def test_version_flag(self):
        code, stdout, stderr = self._run_exit(["--version"])
        self.assertEqual(code, 0)
        self.assertEqual((stdout + stderr).strip(), f"ResilientDisk {__version__}")
        self.assertEqual(__version__, "1.4.0")

    def test_check_scan_resume_surgical_verify_help_exit_zero(self):
        for command in ("check", "scan", "resume", "surgical", "verify"):
            with self.subTest(command=command):
                code, stdout, stderr = self._run_exit([command, "--help"])
                self.assertEqual(code, 0, stderr)
                text = stdout + stderr
                self.assertIn(f"usage: resilientdisk {command}", text)
                self.assertIn("--help", text)

    def test_scan_plan_only_key_output_lines(self):
        image = self.case / "plan.img"
        image.write_bytes(b"\x00" * (2 << 20))
        db = self.case / "should_not_exist.db"
        code, _stdout, stderr = self._run([
            "scan", "--image", str(image), "--no-fs", "--plan-only",
            "--db", str(db),
        ])
        self.assertEqual(code, 0, stderr)
        self.assertFalse(db.exists(), "--plan-only 不应创建数据库")
        for line in (
            "目标范围: 0 B - 2 MB（共 2 MB）",
            "扫描区域: 1 个，计划读取 2 MB",
            "文件: 0 个（高风险 0，跳过 0）",
            "跳过黑名单文件: 0 B",
            "空闲/元数据: 1 段 / 2 MB",
            "约 4096 个 LBA 扇区待读取",
        ):
            self.assertIn(line, stderr)

    def test_check_synthetic_three_tier_conclusions(self):
        size = 1 << 20
        cases = (
            ("healthy", None, ["--block-size", "4K", "--slow-ms", "10"], CONCLUSION_HEALTHY),
            (
                "attention",
                {"slow_ranges": [(0, 4096)]},
                ["--block-size", "4K", "--slow-ms", "10"],
                CONCLUSION_ATTENTION,
            ),
            (
                "backup",
                {"bad_ranges": [(0, 512 << 10)]},
                [],
                CONCLUSION_BACKUP,
            ),
        )
        for tier, faults, extra, expected in cases:
            with self.subTest(tier=tier):
                image = self.case / f"{tier}.img"
                image.write_bytes(b"\xAB" * size)
                db = self.case / f"{tier}.db"
                out_dir = self.case / f"{tier}_report"
                reader = None
                if faults is not None:
                    reader = FaultyReader(FileReader(str(image)), **faults)
                argv = [
                    "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
                    "--db", str(db), "--output-dir", str(out_dir),
                ] + extra
                if reader is None:
                    code, stdout, stderr = self._run(argv)
                else:
                    with mock.patch.object(
                        cli, "_open_target",
                        return_value=(reader, "image", str(image), 0, size),
                    ):
                        code, stdout, stderr = self._run(argv)
                self.assertEqual(code, 0, stderr)
                payload = json.loads(
                    (out_dir / "check-1-report.json").read_text(encoding="utf-8")
                )
                self.assertEqual(payload["conclusion"], expected)
                self.assertEqual(payload["scan"]["status"], "done")
                self.assertTrue(payload["complete"])
                self.assertEqual(payload["rates"]["bad_bytes"] + payload["escaped_unverified_bytes"], payload["total_bad_bytes"])
                if tier == "healthy":
                    self.assertEqual(payload["rates"]["slow_bytes"], 0)
                    self.assertEqual(payload["verified_bad_bytes"], 0)
                elif tier == "attention":
                    self.assertEqual(payload["rates"]["slow_bytes"], 4096)
                    self.assertEqual(payload["verified_bad_bytes"], 0)
                    self.assertEqual(payload["escaped_unverified_bytes"], 0)
                else:
                    self.assertEqual(payload["verified_bad_bytes"], 512 << 10)
                    self.assertEqual(payload["escaped_unverified_bytes"], 0)
                    self.assertGreater(payload["rates"]["bad_percent"], 0)

    def test_check_report_filename_and_json_key_fields(self):
        size = 1 << 20
        image = self.case / "report.img"
        image.write_bytes(b"\x00" * size)
        db = self.case / "report.db"
        out_dir = self.case / "report"
        code, stdout, stderr = self._run([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--db", str(db), "--output-dir", str(out_dir),
        ])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(
            sorted(path.name for path in out_dir.iterdir()),
            ["check-1-report.json", "check-1-report.md"],
        )
        payload = json.loads((out_dir / "check-1-report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["report_type"], "check")
        self.assertEqual(payload["tool"]["name"], "ResilientDisk")
        self.assertEqual(payload["tool"]["version"], "1.4.0")
        self.assertEqual(payload["scan"]["id"], 1)
        self.assertEqual(payload["scan"]["status"], "done")
        self.assertIs(payload["complete"], True)
        self.assertEqual(payload["conclusion"], CONCLUSION_HEALTHY)
        self.assertEqual(payload["mode"]["key"], "standard-check")
        self.assertEqual(payload["next_step"]["key"], "continue_using")
        for key in ("verified_bad_bytes", "escaped_unverified_bytes", "total_bad_bytes"):
            self.assertIn(key, payload)
        self.assertEqual(payload["verified_bad_bytes"], 0)
        self.assertEqual(payload["escaped_unverified_bytes"], 0)
        self.assertEqual(payload["total_bad_bytes"], 0)
        rates = payload["rates"]
        for key in (
            "checked_bytes", "healthy_bytes", "slow_bytes", "bad_bytes",
            "healthy_percent", "slow_percent", "bad_percent",
            "verified_bad_bytes", "escaped_unverified_bytes",
        ):
            self.assertIn(key, rates)
        self.assertEqual(rates["checked_bytes"], size)
        self.assertEqual(rates["bad_bytes"], 0)
        self.assertIn("结论: 健康", stdout)
        md = (out_dir / "check-1-report.md").read_text(encoding="utf-8")
        for text in ("体检报告", "健康率", "坏块率（已验证）", "逃逸未验证跳过"):
            self.assertIn(text, md)


if __name__ == "__main__":
    unittest.main()
