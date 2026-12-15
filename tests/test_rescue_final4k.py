"""V1.3.x：抢救预设的 4K 内联 + 扫描结束后自动残余 4K 确认。"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import threading
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import cli, eventlog, gui, presets
from resilientdisk.image import ImageWriter
from resilientdisk.readers import FileReader, HealthCheck, ReadError, Win32Reader
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader

from helpers import work_dir


class GranularReader(FaultyReader):
    """512K 大读失败，4K 仅指定偏移失败；其余 4K 可读（模拟 ECC 连坐）。"""

    def __init__(self, inner, bad_4k_offsets=(), block_end=512 << 10):
        super().__init__(inner, bad_ranges=())
        self.bad_4k_offsets = set(int(x) for x in bad_4k_offsets)
        self.block_end = int(block_end)
        self.health_calls = 0

    def read_at(self, offset, length, timeout_s=None):
        self.reads += 1
        if length > 4096 and offset < self.block_end and offset + length > 0:
            raise ReadError("模拟 512K 介质错误", offset, length, winerror=1117)
        if length <= 4096 and offset in self.bad_4k_offsets:
            raise ReadError("模拟 4K 介质错误", offset, length, winerror=1117)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return HealthCheck(
            ok=True, method="check_verify", online=True, verified=True,
            check_verify_ok=True, lba0_ok=True,
        )


class OfflineAfterFailuresReader(GranularReader):
    """4K 全部失败，三次连续失败后的健康检查确认离线。"""

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return HealthCheck(
            ok=False, method="check_verify", winerror=21,
            online=False, verified=True, check_verify_ok=False, lba0_ok=False,
        )


def _run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestPresetAndCliWiring(unittest.TestCase):
    def test_rescue_presets_enable_inline_and_final_only_where_intended(self):
        gentle = list(presets.GENTLE_RESCUE.extra_scan_args)
        very_slow = list(presets.VERY_SLOW_RESCUE.extra_scan_args)
        self.assertIn("--inline-surgical", gentle)
        self.assertEqual(gentle[gentle.index("--inline-surgical-pause-every") + 1], "64")
        self.assertEqual(gentle[gentle.index("--inline-surgical-pause-seconds") + 1], "0.5")
        self.assertIn("--final-surgical", gentle)
        self.assertEqual(gentle[gentle.index("--final-surgical-pause-every") + 1], "64")
        self.assertEqual(gentle[gentle.index("--final-surgical-pause-seconds") + 1], "1.0")
        self.assertIn("--final-surgical", very_slow)
        self.assertNotIn("--inline-surgical", very_slow)
        for preset in (presets.QUICK_CHECK, presets.STANDARD_CHECK, presets.CONSERVATIVE_SCAN):
            self.assertNotIn("--inline-surgical", preset.extra_scan_args)
            self.assertNotIn("--final-surgical", preset.extra_scan_args)

    def test_gui_presets_pass_new_flags_but_old_cli_defaults_stay_off(self):
        gentle = gui.job_argv_for(presets.GENTLE_RESCUE, "G", False, "D:\\rescue\\g.img")
        very_slow = gui.job_argv_for(presets.VERY_SLOW_RESCUE, "G", False, "D:\\rescue\\g.img")
        self.assertIn("--inline-surgical", gentle)
        self.assertIn("--final-surgical", gentle)
        self.assertIn("--final-surgical", very_slow)
        self.assertNotIn("--inline-surgical", very_slow)
        parser = cli.build_parser()
        old = parser.parse_args(
            ["scan", "--volume", "G", "--gentle", "--make-image", "D:\\rescue\\g.img"]
        )
        self.assertFalse(old.inline_surgical)
        self.assertFalse(old.final_surgical)
        new = parser.parse_args(
            [
                "scan", "--volume", "G", "--gentle", "--make-image", "D:\\rescue\\g.img",
                "--inline-surgical", "--final-surgical",
            ]
        )
        self.assertTrue(new.inline_surgical)
        self.assertTrue(new.final_surgical)
        self.assertEqual(new.final_surgical_pause_every, 64)
        self.assertEqual(new.final_surgical_pause_seconds, 1.0)

    def test_final_surgical_requires_image(self):
        case = work_dir("rescue_final4k") / "no_image"
        if case.exists():
            shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True, exist_ok=True)
        source = case / "source.img"
        source.write_bytes(b"A" * (128 << 10))
        code, _stdout, stderr = _run_main(
            [
                "scan", "--image", str(source), "--no-fs", "--final-surgical",
                "--yes", "--no-open", "--db", str(case / "x.db"),
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("--final-surgical", stderr)
        self.assertIn("--make-image", stderr)
        self.assertFalse((case / "x.db").exists())

    def test_win32_oserror_errno_is_normalized_to_readerror_winerror(self):
        # 真实设备抛的是 OSError(1117, ...)：.errno=1117 而 .winerror=None。
        reader = object.__new__(Win32Reader)
        reader._lock = threading.Lock()
        reader._handle = 123
        reader.size = 1 << 20
        reader.sector_size = 512
        reader.timeout_s = 3.0
        reader._io_cache = None
        with mock.patch(
            "resilientdisk.readers.winio.read_overlapped",
            side_effect=OSError(1117, "模拟 I/O 设备错误"),
        ):
            with self.assertRaises(ReadError) as caught:
                reader.read_at(4096, 4096, timeout_s=3.0)
        self.assertEqual(caught.exception.winerror, 1117)
        self.assertFalse(caught.exception.timeout)


class TestFinalSurgicalPipeline(unittest.TestCase):
    def setUp(self):
        self.base = work_dir("rescue_final4k")
        self.case = self.base / self.id().rsplit(".", 1)[-1]
        if self.case.exists():
            shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self.source = self.case / "source.img"
        self.source.write_bytes(b"\x6B" * (1 << 20))
        self.db = self.case / "state.db"
        self.mirror = self.case / "mirror.img"
        self.report_dir = self.case / "report"

    def tearDown(self):
        eventlog.shutdown()

    def test_scan_auto_inline_then_final_sweep_recovers_both_stages(self):
        reader = GranularReader(
            FileReader(str(self.source)), bad_4k_offsets=(8192, 12288, 16384)
        )
        argv = [
            "scan", "--image", str(self.source), "--no-fs",
            "--block-size", "512K", "--timeout", "1", "--retries", "0",
            "--cooldown", "0", "--gentle",
            "--make-image", str(self.mirror),
            "--inline-surgical", "--inline-surgical-fail-stop", "3",
            "--inline-surgical-pause-every", "0",
            "--final-surgical", "--final-surgical-pause-every", "0",
            "--final-surgical-pause-seconds", "0",
            "--yes", "--no-open", "--db", str(self.db),
            "--output-dir", str(self.report_dir),
        ]
        with mock.patch.object(
            cli, "_open_target",
            return_value=(reader, "image", str(self.source.resolve()), 0, 1 << 20),
        ):
            code, stdout, stderr = _run_main(argv)
        self.assertEqual(code, 0, stderr)
        self.assertIn("内联 4K 降级找回", stderr)
        self.assertIn("4K 定点找回", stderr)
        store = Store(self.db)
        try:
            row = store.get_scan(1)
            stats = store.stats(1)
            config = json.loads(row["config_json"])
            self.assertEqual(row["status"], "done")
            self.assertEqual(config["final_surgical"], True)
            self.assertEqual(config["final_surgical_pause_every"], 0)
            self.assertTrue(config["inline_surgical"])
            self.assertEqual(stats["inline_surgical_events"], 1)
            self.assertEqual(stats["inline_surgical_recovered_bytes"], 8192)
            self.assertEqual(stats["inline_surgical_bad_bytes"], 12288)
            self.assertEqual(stats["surgical_scanned_bytes"], 516096)
            self.assertEqual(stats["surgical_recovered_bytes"], 503808)
            self.assertEqual(stats["surgical_bad_bytes"], 12288)
            self.assertTrue(stats["surgical_complete"])
            self.assertTrue(stats["final_surgical_complete"])
            self.assertEqual(stats["surgical_jobs"], 1)
            self.assertEqual(stats["surgical_done_jobs"], 1)
            summary = store.bad_summary(1)
            self.assertEqual(summary["bad_bytes"], 12288)
            self.assertEqual(len(store.bad_blocks(1, state="bad")), 3)
            self.assertEqual(len(store.surgical_jobs(1)), 1)
            self.assertEqual(store.surgical_jobs(1)[0]["status"], "done")
        finally:
            store.close()
        image = self.mirror.read_bytes()
        original = self.source.read_bytes()
        self.assertEqual(image[:8192], original[:8192])
        self.assertEqual(image[8192:20480], b"\x00" * 12288)
        self.assertEqual(image[20480:], original[20480:])
        payload = json.loads((self.report_dir / "scan-1-report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["summary"]["bad_bytes"], 12288)
        self.assertEqual(payload["recovery_accounting"]["inline_surgical_recovered_bytes"]["value"], 8192)
        self.assertEqual(payload["recovery_accounting"]["surgical_recovered_bytes"]["value"], 503808)
        self.assertEqual(payload["recovery_accounting"]["combined_bytes"], 512000)

    def test_final_surgical_skips_when_no_bad_blocks(self):
        argv = [
            "scan", "--image", str(self.source), "--no-fs",
            "--block-size", "64K", "--retries", "0", "--cooldown", "0",
            "--make-image", str(self.mirror), "--final-surgical",
            "--final-surgical-pause-every", "0", "--yes", "--no-open",
            "--db", str(self.db), "--output-dir", str(self.report_dir),
        ]
        code, _stdout, stderr = _run_main(argv)
        self.assertEqual(code, 0, stderr)
        store = Store(self.db)
        try:
            self.assertEqual(store.get_scan(1)["status"], "done")
            self.assertEqual(store.bad_blocks(1, state="bad"), [])
            self.assertEqual(store.surgical_jobs(1), [])
            stats = store.stats(1)
            self.assertEqual(int(stats.get("surgical_recovered_bytes", 0) or 0), 0)
            self.assertNotIn("final_surgical_complete", stats)
        finally:
            store.close()
        self.assertTrue((self.report_dir / "scan-1-files.csv").is_file())

    def test_final_stage_device_lost_keeps_partial_surgical_queue(self):
        store = Store(self.db)
        try:
            sid = store.create_scan(
                str(self.source.resolve()), "image", total_bytes=1 << 20,
                config={"base": 0, "size": 1 << 20},
            )
            store.update_scan(sid, status="done")
            store.add_bad_block(sid, 0, 16384, "bad")
            reader = OfflineAfterFailuresReader(
                FileReader(str(self.source)), bad_4k_offsets=(0, 4096, 8192, 12288),
                block_end=16384,
            )
            writer = ImageWriter(self.mirror, 1 << 20)
            try:
                stats, status, code = cli._run_final_surgical(
                    reader, store, sid, writer,
                    pause_every=0, pause_seconds=0, timeout_s=0.5,
                )
            finally:
                writer.close()
                reader.close()
            self.assertEqual(status, "device_lost")
            self.assertEqual(code, 3)
            self.assertFalse(stats["final_surgical_complete"])
            self.assertEqual(store.get_scan(sid)["status"], "device_lost")
            pending = store.pending_surgicals(sid, str(self.mirror.resolve()))
            self.assertEqual(len(pending), 1)
            self.assertEqual(int(pending[0]["cursor"]), 8192)
            self.assertFalse(stats["surgical_complete"])
            self.assertGreaterEqual(reader.health_calls, 1)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
