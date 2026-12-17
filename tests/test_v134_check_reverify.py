"""V1.3.4 复验 V1.3.3 check 修复：在线继续、离线熔断、三档与 scan 一致。

V1.3.4 不改 scan 健康判定/逃逸/熔断，也不改 check 的行为；这些回归测试把
V1.3.3 的修复结果固定为后续 V1.4.0 重构的护栏。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import time
import unittest
from unittest import mock

from resilientdisk import cli, eventlog
from resilientdisk.check import (
    CONCLUSION_ATTENTION,
    CONCLUSION_BACKUP,
    CONCLUSION_HEALTHY,
    CONCLUSION_UNKNOWN,
    classify_check,
)
from resilientdisk.readers import BlockReader, HealthCheck, ReadError
from resilientdisk.store import Store

from helpers import work_dir


class SyntheticReader(BlockReader):
    """合成盘：指定区间坏/慢；可模拟健康检查先在线后离线，或某偏移后彻底失败。"""

    def __init__(
        self,
        size: int,
        *,
        bad_ranges=(),
        slow_ranges=(),
        slow_sleep_s: float = 0.0,
        online: bool = True,
        online_checks: int | None = None,
        dead_from: int | None = None,
        winerror: int = 23,
    ):
        self.size = int(size)
        self.sector_size = 512
        self.bad_ranges = [tuple(item) for item in bad_ranges]
        self.slow_ranges = [tuple(item) for item in slow_ranges]
        self.slow_sleep_s = float(slow_sleep_s)
        self.online = bool(online)
        self.online_checks = online_checks
        self.dead_from = dead_from
        self.winerror = int(winerror)
        self.health_calls = 0
        self.read_offsets: list[int] = []

    def read_at(self, offset, length, timeout_s=None):
        self.read_offsets.append(int(offset))
        if self.dead_from is not None and int(offset) >= int(self.dead_from):
            raise ReadError("模拟设备离线", offset, length, winerror=self.winerror)
        for start, end in self.bad_ranges:
            if offset < end and offset + length > start:
                raise ReadError("模拟坏区", offset, length, winerror=self.winerror)
        for start, end in self.slow_ranges:
            if offset < end and offset + length > start and self.slow_sleep_s > 0:
                time.sleep(self.slow_sleep_s)
        return b"\x5A" * int(length)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        if self.online_checks is not None:
            online = self.online_checks > 0
            if online:
                self.online_checks -= 1
        else:
            online = self.online
        return HealthCheck(
            ok=online, method="check_verify",
            winerror=None if online else 21,
            message="" if online else "ERROR_NOT_READY",
            online=online, verified=True,
            check_verify_ok=online, lba0_ok=online, drive_letter=True,
        )

    def close(self):
        return None


class TestCheckReverifyV134(unittest.TestCase):
    def setUp(self):
        self.case = work_dir("v134_check_reverify") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        eventlog.shutdown()

    def _run_cli(self, argv, reader, image_path, size) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(
            cli, "_open_target", return_value=(reader, "image", str(image_path), 0, size)
        ), mock.patch.object(cli, "_can_prompt", return_value=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _run_check(self, name, reader, size, extra=()):
        image = self.case / f"{name}.img"
        image.write_bytes(b"X" * 1024)
        db = self.case / f"{name}.db"
        out_dir = self.case / f"{name}_report"
        argv = [
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--db", str(db), "--output-dir", str(out_dir), *extra,
        ]
        code, stdout, stderr = self._run_cli(argv, reader, image, size)
        return code, stdout, stderr, db, out_dir

    def _run_scan(self, name, reader, size, extra=()):
        image = self.case / f"{name}.img"
        image.write_bytes(b"X" * 1024)
        db = self.case / f"{name}.db"
        out_dir = self.case / f"{name}_report"
        argv = [
            "scan", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--db", str(db), "--output-dir", str(out_dir), "--no-export", *extra,
        ]
        code, stdout, stderr = self._run_cli(argv, reader, image, size)
        return code, stdout, stderr, db

    @staticmethod
    def _stats(db) -> tuple[object, dict]:
        store = Store(db)
        try:
            return store.get_scan(1), store.stats(1)
        finally:
            store.close()

    def test_check_online_bad_region_keeps_reading_tail_and_no_tail_false_bad(self):
        size = 16 << 20
        reader = SyntheticReader(size, bad_ranges=[(2 << 20, 6 << 20)], online=True)
        code, stdout, stderr, db, out_dir = self._run_check("online_bad", reader, size)
        self.assertEqual(code, 0, stderr)
        row, stats = self._stats(db)
        self.assertEqual(row["status"], "done")
        self.assertGreaterEqual(stats.get("health_online", 0), 1)
        self.assertEqual(stats.get("health_offline", 0), 0)
        # 在线：坏区确认后仍继续读后面的健康尾部，不是整段尾部当坏块。
        self.assertGreater(stats["healthy_bytes"], 8 << 20)
        self.assertGreater(stats.get("scanned_bytes", 0), 8 << 20)
        self.assertLess(stats.get("escaped_bytes", 0), (size - (2 << 20)))
        self.assertTrue(
            any(offset >= (10 << 20) for offset in reader.read_offsets),
            "坏区之后必须继续读取健康尾部",
        )
        payload = json.loads((out_dir / "check-1-report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["conclusion"], CONCLUSION_BACKUP)
        self.assertTrue(payload["complete"])
        self.assertGreater(payload["verified_bad_bytes"], 0)
        self.assertGreater(payload["escaped_unverified_bytes"], 0)
        self.assertEqual(
            payload["verified_bad_bytes"] + payload["escaped_unverified_bytes"],
            payload["total_bad_bytes"],
        )
        # 不再出现把未验证尾部算进“坏块率”的 72% 类失真。
        self.assertLess(payload["rates"]["bad_percent"], 50.0)
        self.assertIn("结论: 建议尽快备份", stdout)

    def test_check_offline_after_bad_blocks_fuses_and_report_is_incomplete(self):
        size = 24 << 20
        # 首次健康检查在线（故障前刚检查过），随后逃逸探测全失败并持续离线。
        reader = SyntheticReader(
            size, online_checks=1, dead_from=2 << 20, winerror=1110
        )
        code, stdout, stderr, db, out_dir = self._run_check("offline_bad", reader, size)
        self.assertEqual(code, 3, stderr)
        row, stats = self._stats(db)
        self.assertEqual(row["status"], "device_lost")
        self.assertEqual(stats.get("escaped_bytes", 0), 0)
        self.assertLess(stats.get("bad_bytes", 0), 4 << 20)
        self.assertGreaterEqual(stats.get("health_offline", 0), 1)
        self.assertGreaterEqual(stats.get("health_checks", 0), 2)
        payload = json.loads((out_dir / "check-1-report.json").read_text(encoding="utf-8"))
        self.assertFalse(payload["complete"])
        self.assertEqual(payload["scan"]["status"], "device_lost")
        self.assertEqual(payload["conclusion"], CONCLUSION_UNKNOWN)
        self.assertEqual(payload["escaped_unverified_bytes"], 0)
        self.assertLess(payload["total_bad_bytes"], 4 << 20)
        md = (out_dir / "check-1-report.md").read_text(encoding="utf-8")
        self.assertIn("体检未完整完成", md)
        self.assertIn("无法判断", md)

    def test_check_and_scan_three_tier_conclusions_agree(self):
        size = 1 << 20
        common = ["--block-size", "4K", "--slow-ms", "100"]
        cases = (
            ("healthy", {}, CONCLUSION_HEALTHY),
            (
                "attention",
                {"slow_ranges": [(0, 4096)], "slow_sleep_s": 0.2},
                CONCLUSION_ATTENTION,
            ),
            (
                "backup",
                {"bad_ranges": [(0, 4096)]},
                CONCLUSION_BACKUP,
            ),
        )
        for tier, reader_kwargs, expected in cases:
            with self.subTest(tier=tier):
                check_reader = SyntheticReader(size, **reader_kwargs)
                code, _stdout, stderr, _db, out_dir = self._run_check(
                    f"{tier}_check", check_reader, size, extra=common
                )
                self.assertEqual(code, 0, stderr)
                payload = json.loads(
                    (out_dir / "check-1-report.json").read_text(encoding="utf-8")
                )
                self.assertEqual(payload["conclusion"], expected)

                scan_reader = SyntheticReader(size, **reader_kwargs)
                code, _stdout, stderr, scan_db = self._run_scan(
                    f"{tier}_scan", scan_reader, size, extra=common
                )
                self.assertEqual(code, 0, stderr)
                _row, scan_stats = self._stats(scan_db)
                scan_conclusion = classify_check(
                    scan_stats.get("healthy_bytes", 0),
                    scan_stats.get("slow_bytes", 0),
                    scan_stats.get("bad_bytes", 0),
                )
                self.assertEqual(payload["conclusion"], scan_conclusion)
                self.assertEqual(scan_conclusion, expected)


if __name__ == "__main__":
    unittest.main()
