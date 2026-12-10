"""v0.4.2 结构化事件日志与复位轮询的单元测试。"""

import contextlib
import io
import os
import re
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, eventlog
from resilientdisk.readers import BlockReader, FileReader, HealthCheck, ReadError
from resilientdisk.scan import BadBlockLog, DeviceLost, ScanConfig, ScanEngine, build_plan
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import work_dir

LINE_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\.\d{3}\] \[(INFO|WARN|ERROR)\] \[[A-Z_]+\] ")
FILE_RE = re.compile(r"^resilientdisk_\d{8}_\d{6}(_\d+)?\.log$")


def tags_of(text: str) -> list[str]:
    return re.findall(r"\[\d{2}:\d{2}:\d{2}\.\d{3}\] \[[A-Z]+\] \[([A-Z_]+)\]", text)


class EventLogFormat(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("eventlog")
        eventlog.shutdown()
        for path in self.dir.glob("*.log"):
            try:
                path.unlink()
            except OSError:
                pass

    def tearDown(self):
        eventlog.shutdown()

    def _start(self, name="logs"):
        log = eventlog.start(path=self.dir / name)
        self.assertIsNotNone(log)
        return log

    def test_filename_timestamp_level_and_tags(self):
        log = self._start()
        eventlog.info("START", "设备信息", target="\\\\.\\G:", size=123)
        eventlog.warn("BAD_BLOCK", "坏块区间", lba_start=2, lba_end=7)
        eventlog.error("LOST", "掉盘熔断", winerror=21, consecutive_failures=3)
        eventlog.shutdown()

        self.assertTrue(FILE_RE.match(log.path.name), log.path.name)
        lines = log.path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, LINE_RE)
        self.assertEqual(
            tags_of("\n".join(lines)), ["INIT", "START", "BAD_BLOCK", "LOST"]
        )
        start_line = [line for line in lines if "[START]" in line][0]
        self.assertIn("target=", start_line)
        self.assertIn("size=123", start_line)

    def test_exception_carries_python_type_and_winerror(self):
        log = self._start()

        class DeviceError(RuntimeError):
            def __init__(self, message, winerror):
                super().__init__(message)
                self.winerror = winerror

        try:
            raise DeviceError("设备未就绪", 21)
        except DeviceError as caught:
            eventlog.exception("LOST", caught, "掉盘")
        eventlog.shutdown()

        line = [
            item
            for item in log.path.read_text(encoding="utf-8").splitlines()
            if "[LOST]" in item
        ][0]
        self.assertIn("type=DeviceError", line)
        self.assertIn("winerror=21", line)
        self.assertIn("winerror_name=ERROR_NOT_READY", line)
        self.assertIn("frames=", line)

    def test_multiline_values_stay_on_one_line(self):
        log = self._start()
        eventlog.warn("RESET_FAIL", "多行输出", output="line1\nline2\r\nline3")
        eventlog.shutdown()
        lines = log.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)  # INIT + RESET_FAIL
        self.assertIn("output=", lines[1])
        self.assertIn("\\n", lines[1])

    def test_start_is_idempotent(self):
        first = self._start()
        second = eventlog.start(path=self.dir / "other")
        self.assertIs(first, second)
        self.assertEqual(second.path, first.path)

    def test_writes_after_shutdown_are_dropped_silently(self):
        log = self._start()
        eventlog.shutdown()
        eventlog.info("START", "不应写入")
        text = log.path.read_text(encoding="utf-8")
        self.assertNotIn("不应写入", text)

    def test_avoid_drive_uses_fallback_directory(self):
        fallback = self.dir / "fallback"
        with mock.patch.object(eventlog, "default_log_dir", return_value=Path("G:/logs")), \
             mock.patch.object(eventlog, "fallback_log_dir", return_value=fallback), \
             mock.patch.object(
                 eventlog, "_drive_of",
                 side_effect=lambda p: "G" if str(p).upper().startswith("G:") else "D",
             ):
            log = eventlog.start(avoid_drive="G")
        self.assertIsNotNone(log)
        self.assertEqual(Path(log.path).parent, fallback)


class BadBlockAggregation(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("eventlog_bad")
        eventlog.shutdown()
        self.log = eventlog.start(path=self.dir / "logs")
        self.assertIsNotNone(self.log)

    def tearDown(self):
        eventlog.shutdown()

    def _bad_lines(self):
        return [
            line
            for line in self.log.path.read_text(encoding="utf-8").splitlines()
            if "[BAD_BLOCK]" in line
        ]

    def test_consecutive_bad_blocks_become_one_range(self):
        agg = BadBlockLog(512)
        for index in range(3):
            start = 1024 + index * 1024
            agg.add(
                start, start + 1024, duration_ms=10, attempts=2,
                winerror=1117, label="file.txt", region_index=0,
            )
        agg.flush()
        eventlog.shutdown()

        lines = self._bad_lines()
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertIn("lba_start=2", line)
        self.assertIn("lba_end=7", line)
        self.assertIn("blocks=3", line)
        self.assertIn("bytes=3072", line)
        self.assertIn("attempts=6", line)
        self.assertIn("winerror=1117", line)
        self.assertIn("winerror_name=ERROR_IO_DEVICE", line)
        self.assertIn("label=file.txt", line)

    def test_gap_splits_ranges_and_region_change_flushes(self):
        agg = BadBlockLog(512)
        agg.add(0, 512, winerror=23, region_index=0)
        agg.add(512, 1024, winerror=23, region_index=0)
        agg.add(4096, 4608, winerror=23, region_index=1)
        agg.flush()
        eventlog.shutdown()
        lines = self._bad_lines()
        self.assertEqual(len(lines), 2)
        self.assertIn("lba_start=0", lines[0])
        self.assertIn("lba_end=1", lines[0])
        self.assertIn("lba_start=8", lines[1])

    def test_no_pending_no_log(self):
        BadBlockLog(512).flush()
        eventlog.shutdown()
        self.assertEqual(self._bad_lines(), [])


class FailingVolume(BlockReader):
    size = 4 << 20
    sector_size = 512

    def read_at(self, offset, length, timeout_s=None):
        raise ReadError("模拟卷不可用", offset, length, winerror=21)

    def health_check(self, timeout_s=None):
        return HealthCheck(False, "check_verify", 21, "ERROR_NOT_READY")


class LostEventLogging(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("eventlog_lost")
        eventlog.shutdown()
        self.log = eventlog.start(path=self.dir / "logs")
        self.db = self.dir / "lost.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = self.db.with_name(self.db.name + suffix)
            if candidate.exists():
                candidate.unlink()

    def tearDown(self):
        eventlog.shutdown()

    def test_device_lost_logs_winerror_failures_and_lba(self):
        store = Store(self.db)
        config = ScanConfig(
            block_size=1 << 20, retries=0, retry_delay_s=0, checkpoint_s=0,
            lost_after=3, gentle=True, cooldown_s=0, rescan_enabled=False,
        )
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=FailingVolume.size)
        plan = build_plan(None, IntervalSet(), FailingVolume.size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = FailingVolume()
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, config).run(plan)
        store.close()
        eventlog.shutdown()

        lines = [
            line
            for line in self.log.path.read_text(encoding="utf-8").splitlines()
            if "[LOST]" in line
        ]
        self.assertEqual(len(lines), 1, lines)
        line = lines[0]
        self.assertIn("scan_id=1", line)
        self.assertIn("winerror=21", line)
        self.assertIn("winerror_name=ERROR_NOT_READY", line)
        self.assertIn("consecutive_failures=1", line)
        self.assertIn("lba=0", line)
        self.assertIn("health=", line)


class CliLogIntegration(unittest.TestCase):
    def setUp(self):
        eventlog.shutdown()
        self.dir = work_dir("eventlog_cli")
        self.logs = self.dir / "logs"
        for path in self.logs.glob("*.log") if self.logs.exists() else []:
            try:
                path.unlink()
            except OSError:
                pass
        self.image = self.dir / "disk.img"
        self.image.write_bytes(b"\x00" * (128 * 1024))

    def tearDown(self):
        eventlog.shutdown()

    def _run(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, err.getvalue()

    def test_scan_writes_start_scan_end(self):
        db = self.dir / "scan.db"
        out_dir = self.dir / "out"
        with mock.patch.dict(os.environ, {"RESILIENTDISK_LOG_DIR": str(self.logs)}):
            code, stderr = self._run(
                [
                    "scan", "--image", str(self.image), "--no-fs",
                    "--max-bytes", "64K", "--block-size", "16K",
                    "--yes", "--no-export", "--db", str(db),
                    "--out", str(out_dir),
                ]
            )
        self.assertEqual(code, 0, stderr)
        files = list(self.logs.glob("resilientdisk_*.log"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        tags = tags_of(text)
        self.assertEqual(tags[0], "INIT")
        self.assertIn("START", tags)
        self.assertIn("SCAN", tags)
        self.assertEqual(tags[-1], "END")
        scan_line = [line for line in text.splitlines() if "[SCAN]" in line][0]
        self.assertIn('image="', scan_line)
        self.assertIn("block_size=16384", scan_line)
        end_line = [line for line in text.splitlines() if "[END]" in line][0]
        self.assertIn("status=done", end_line)

    def test_reset_wait_cli_options(self):
        parser = cli.build_parser()
        default = parser.parse_args(["scan", "--image", "x.img"])
        self.assertEqual(cli._reset_wait_seconds(default), 15.0)
        custom = parser.parse_args(["scan", "--image", "x.img", "--reset-wait", "3"])
        self.assertEqual(cli._reset_wait_seconds(custom), 3.0)
        legacy = parser.parse_args(["scan", "--image", "x.img", "--auto-reset-wait", "2"])
        self.assertEqual(cli._reset_wait_seconds(legacy), 2.0)
        resume = parser.parse_args(["resume", "1", "--reset-wait", "7"])
        self.assertEqual(cli._reset_wait_seconds(resume), 7.0)


class SqliteRowBindingRegression(unittest.TestCase):
    """v0.4.2 向导崩溃回归：sqlite3.Row 没有 .get()，日志代码不能直接调用。"""

    def setUp(self):
        eventlog.shutdown()
        self.dir = work_dir("eventlog_row")
        self.logs = self.dir / "logs"
        self.db = self.dir / "row.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.db) + suffix)
            if candidate.exists():
                candidate.unlink()
        if self.logs.exists():
            for path in self.logs.glob("*.log"):
                try:
                    path.unlink()
                except OSError:
                    pass

    def tearDown(self):
        eventlog.shutdown()

    def _binding(self) -> sqlite3.Row:
        store = Store(self.db)
        try:
            store.save_device_binding(
                "G",
                target="\\\\.\\G:",
                disk_instance="USBSTOR\\DISK&VEN_TEST",
                usb_instance="USB\\VID_1&PID_2",
                hub_instance="USB\\ROOT_HUB30",
                disk_number=2,
                is_usb=True,
                label="TEST",
                filesystem="exFAT",
                total_bytes=128 * 1024,
            )
            row = store.get_device_binding("G")
        finally:
            store.close()
        self.assertIsInstance(row, sqlite3.Row)
        return row

    def test_log_scan_start_accepts_sqlite_row(self):
        log = eventlog.start(path=self.logs)
        self.assertIsNotNone(log)
        row = self._binding()
        reader = SimpleNamespace(sector_size=512)
        # 修复前这里会抛 AttributeError: 'sqlite3.Row' object has no attribute 'get'
        cli._log_scan_start(
            "\\\\.\\G:", "volume", 128 * 1024, 0, reader, "exFAT", 4096, row
        )
        eventlog.shutdown()
        text = log.path.read_text(encoding="utf-8")
        self.assertIn("[START]", text)
        self.assertIn("instance_id=USBSTOR\\DISK&VEN_TEST", text)
        self.assertIn("is_usb=true", text)
        self.assertIn("label=TEST", text)

    def test_capture_binding_returns_plain_dict(self):
        store = Store(self.db)
        try:
            row = self._binding()
            with mock.patch.object(
                cli.device_watch, "capture_current", return_value=row
            ):
                result = cli._capture_binding_if_needed(
                    store, "\\\\.\\G:", quiet=True
                )
        finally:
            store.close()
        self.assertIsInstance(result, dict)
        self.assertEqual(result["disk_instance"], "USBSTOR\\DISK&VEN_TEST")

    def test_scan_volume_with_sqlite_row_binding_end_to_end(self):
        """整条 cmd_scan（含向导调用的那条路径）不能因为绑定行是 Row 而崩。"""
        image = self.dir / "disk.img"
        image.write_bytes(b"\x00" * (128 * 1024))
        row = self._binding()
        reader = FileReader(str(image))

        def fake_capture(store, raw_target, quiet=False):
            return store.get_device_binding("G")  # 故意返回 sqlite3.Row

        err = io.StringIO()
        with mock.patch.object(
            cli, "_open_target",
            return_value=(reader, "volume", "\\\\.\\G:", 0, image.stat().st_size),
        ), mock.patch.object(
            cli, "_capture_binding_if_needed", side_effect=fake_capture
        ), mock.patch.dict(
            os.environ, {"RESILIENTDISK_LOG_DIR": str(self.logs)}
        ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = cli.main(
                [
                    "scan", "--volume", "G", "--no-fs",
                    "--max-bytes", "64K", "--block-size", "16K",
                    "--yes", "--no-export", "--db", str(self.db),
                    "--out", str(self.dir / "out"),
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        self.assertNotIn("sqlite3.Row", err.getvalue())
        files = list(self.logs.glob("resilientdisk_*.log"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("instance_id=USBSTOR\\DISK&VEN_TEST", text)
        self.assertEqual(tags_of(text)[-1], "END")


if __name__ == "__main__":
    unittest.main()
