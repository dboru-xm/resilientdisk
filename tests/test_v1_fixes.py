"""V1.0 修复回归：mountvol 快速降级、冷却计时、人工等待超时。"""

import contextlib
import io
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, eventlog, reset
from resilientdisk.readers import BlockReader, FileReader
from resilientdisk.scan import ScanConfig, ScanEngine, build_plan
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


class TestMountvolDismount(unittest.TestCase):
    def test_dry_run_does_not_call_subprocess(self):
        with mock.patch.object(reset.subprocess, "run") as run:
            ok, message = reset.mountvol_dismount("E:", dry_run=True)
        self.assertTrue(ok)
        self.assertIn("mountvol E: /D", message)
        run.assert_not_called()

    def test_invalid_target_and_non_admin(self):
        self.assertFalse(reset.mountvol_dismount("\\\\.\\PhysicalDrive1")[0])
        with mock.patch.object(reset.winio, "is_admin", return_value=False):
            ok, message = reset.mountvol_dismount("E:")
        self.assertFalse(ok)
        self.assertIn("管理员", message)

    def test_runs_mountvol_with_drive(self):
        completed = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset.shutil, "which", return_value=os.sys.executable), \
             mock.patch.object(reset.subprocess, "run", return_value=completed) as run:
            ok, _message = reset.mountvol_dismount("\\\\.\\E:")
        self.assertTrue(ok)
        args = run.call_args.args[0]
        self.assertEqual(args[0], os.sys.executable)
        self.assertIn("E:", args)
        self.assertIn("/D", args)


@unittest.skipUnless(reset.IS_WINDOWS, "仅 Windows")
class TestAccessDeniedFastFail(unittest.TestCase):
    """v0.4.3 日志：pnputil 成功但探测 31 次全是 ACCESS_DENIED，白等 15s。"""

    def _probe_ad(self, _path):
        return {
            "ok": False,
            "method": "check_verify",
            "winerror": 5,
            "message": "[Errno 5] 拒绝访问。",
        }

    def test_access_denied_triggers_mountvol_and_fails_fast(self):
        calls = []

        def fake_dismount(letter):
            calls.append(letter)
            return True, f"mountvol {letter}: /D 成功"

        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")), \
             mock.patch.object(reset, "_MOUNTVOL_GRACE_S", 0.3):
            began = time.monotonic()
            result = reset.soft_reset(
                "\\\\.\\E:",
                reset_wait_s=15,
                poll_interval_s=0.02,
                instance_id="USBSTOR\\DISK&VEN_TEST",
                allow_internal=True,
                probe=self._probe_ad,
                dismount=fake_dismount,
                dismount_enabled=True,
            )
            elapsed = time.monotonic() - began
        self.assertFalse(result.ok)
        self.assertEqual(calls, ["E"])
        self.assertIn("mountvol E: /D", result.message)
        self.assertIn("立即降级人工拔插", result.message)
        # 0.3s 宽限 + 2 次探测即可，绝不能耗满 15s
        self.assertLess(elapsed, 3.0)
        self.assertLess(result.poll_attempts, 10)
        self.assertIsNotNone(result.last_probe)

    def test_mountvol_only_once_even_if_denied_continues(self):
        calls = []
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")), \
             mock.patch.object(reset, "_MOUNTVOL_GRACE_S", 0.2):
            reset.soft_reset(
                "\\\\.\\E:", reset_wait_s=15, poll_interval_s=0.02,
                instance_id="USBSTOR\\DISK", allow_internal=True,
                probe=self._probe_ad,
                dismount=lambda letter: (calls.append(letter), (True, "ok"))[1],
                dismount_enabled=True,
            )
        self.assertEqual(calls, ["E"])

    def test_access_denied_then_ready_returns_success(self):
        state = {"n": 0}

        def probe(_path):
            state["n"] += 1
            if state["n"] <= 3:
                return {"ok": False, "method": "check_verify", "winerror": 5, "message": "denied"}
            return {"ok": True, "method": "check_verify", "winerror": None, "message": ""}

        calls = []
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")), \
             mock.patch.object(reset, "_MOUNTVOL_GRACE_S", 0.3):
            result = reset.soft_reset(
                "\\\\.\\E:", reset_wait_s=15, poll_interval_s=0.01,
                instance_id="USBSTOR\\DISK", allow_internal=True,
                probe=probe,
                dismount=lambda letter: (calls.append(letter), (True, "ok"))[1],
                dismount_enabled=True,
            )
        self.assertTrue(result.ok)
        self.assertEqual(calls, ["E"])
        self.assertEqual(result.poll_attempts, 4)

    def test_other_error_does_not_trigger_mountvol(self):
        calls = []
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")):
            result = reset.soft_reset(
                "\\\\.\\E:", reset_wait_s=0.2, poll_interval_s=0.05,
                instance_id="USBSTOR\\DISK", allow_internal=True,
                probe=lambda _p: {
                    "ok": False, "method": "check_verify",
                    "winerror": 21, "message": "not ready",
                },
                dismount=lambda letter: (calls.append(letter), (True, "ok"))[1],
            )
        self.assertFalse(result.ok)
        self.assertEqual(calls, [])
        self.assertIn("0.2s", result.message)


class TestCooldownTiming(unittest.TestCase):
    """冷却时间必须从 elapsed/吞吐中扣除，不能算成设备 IO 或慢块。"""

    def setUp(self):
        self.dir = work_dir("v1_timing")
        self.image = self.dir / "timing.img"
        self.image.write_bytes(b"\x00" * (256 * 1024))
        self.db = self.dir / "timing.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.db) + suffix)
            if candidate.exists():
                candidate.unlink()

    def test_cooldown_excluded_from_elapsed_and_rate(self):
        store = Store(self.db)
        config = ScanConfig(
            block_size=64 * 1024,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            cooldown_s=0.3,
            gentle=True,
            slow_ms=1500,
            escape_after=100,
            lost_after=100,
            rescan_enabled=False,
        )
        reader = FaultyReader(FileReader(str(self.image)), bad_ranges=[(0, 64 * 1024)])
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=reader.size)
        plan = build_plan(None, IntervalSet(), reader.size, config)
        store.save_plan(scan_id, plan.to_rows())
        stats = ScanEngine(reader, store, scan_id, config).run(plan)

        self.assertGreaterEqual(stats["cooldown_s"], 0.25)
        self.assertGreaterEqual(stats["elapsed_s"] - stats["io_elapsed_s"], 0.25)
        self.assertGreater(stats["rate_bps"], 0)
        # 快速健康块不会被判成 slow（gentle 阈值 1500ms）
        self.assertEqual(store.bad_blocks(scan_id, state="slow"), [])
        self.assertEqual(len(store.bad_blocks(scan_id, state="bad")), 1)
        store.close()


class TestGentleSlowThreshold(unittest.TestCase):
    def _config(self, extra):
        args = cli.build_parser().parse_args(["scan", "--image", "x.img"] + extra)
        return cli._scan_config(args)

    def test_gentle_default_slow_ms_is_higher(self):
        self.assertEqual(self._config(["--make-image", "y.img"]).slow_ms, 1500)
        self.assertEqual(self._config(["--gentle"]).slow_ms, 1500)

    def test_normal_default_stays_300(self):
        self.assertEqual(self._config([]).slow_ms, 300)

    def test_explicit_slow_ms_overrides(self):
        self.assertEqual(self._config(["--gentle", "--slow-ms", "900"]).slow_ms, 900)
        self.assertEqual(self._config(["--slow-ms", "120"]).slow_ms, 120)


class TestManualWaitTimeout(unittest.TestCase):
    def setUp(self):
        eventlog.shutdown()
        self.dir = work_dir("v1_manual_wait")

    def tearDown(self):
        eventlog.shutdown()

    def test_prompt_times_out_and_logs(self):
        log = eventlog.start(path=self.dir / "logs")
        err = io.StringIO()
        with mock.patch.object(cli, "_read_line_with_timeout", return_value=None), \
             mock.patch.object(cli, "_can_prompt", return_value=True), \
             contextlib.redirect_stderr(err):
            result = cli._device_lost_prompt(
                10, 1024, timeout_s=0.05, lba=2, pass_no=1
            )
        eventlog.shutdown()
        self.assertFalse(result)
        self.assertIn("自动保存断点并退出", err.getvalue())
        text = log.path.read_text(encoding="utf-8")
        self.assertIn("[TIMEOUT]", text)
        self.assertIn("scan_id=10", text)

    def test_prompt_retry_and_quit(self):
        with mock.patch.object(cli, "_read_line_with_timeout", return_value=""):
            self.assertTrue(cli._device_lost_prompt(3, 0, timeout_s=10))
        with mock.patch.object(cli, "_read_line_with_timeout", return_value="q"):
            self.assertFalse(cli._device_lost_prompt(3, 0, timeout_s=10))

    def test_wait_for_device_stops_on_timeout(self):
        with mock.patch.object(cli, "_can_prompt", return_value=True), \
             mock.patch.object(cli, "_device_lost_prompt", return_value=False), \
             mock.patch.object(cli, "reopen_reader") as reopen, \
             contextlib.redirect_stderr(io.StringIO()):
            result = cli._wait_for_device(
                SimpleNamespace(timeout=5, manual_wait=0.01), "\\\\.\\G:", "volume", 0, 1024
            )
        self.assertIsNone(result)
        reopen.assert_not_called()

    def test_manual_wait_seconds_and_cli_flag(self):
        self.assertEqual(cli._manual_wait_seconds(SimpleNamespace(manual_wait=None)), 600.0)
        self.assertEqual(cli._manual_wait_seconds(SimpleNamespace(manual_wait=0)), 0.0)
        parser = cli.build_parser()
        self.assertEqual(
            parser.parse_args(["scan", "--image", "x.img"]).manual_wait, 600.0
        )
        self.assertEqual(
            parser.parse_args(
                ["scan", "--image", "x.img", "--manual-wait", "30"]
            ).manual_wait,
            30.0,
        )
        self.assertEqual(
            parser.parse_args(["resume", "1", "--manual-wait", "0"]).manual_wait, 0.0
        )


if __name__ == "__main__":
    unittest.main()
