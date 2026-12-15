import contextlib
import io
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, reset
from resilientdisk.image import ImageWriter
from resilientdisk.readers import BlockReader, FileReader, HealthCheck, ReadError
from resilientdisk.scan import (
    OFFLINE_CONFIRM_RETRIES,
    DeviceLost,
    ScanConfig,
    ScanEngine,
    build_plan,
)
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("health_rescan") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def patterned_image(path: Path, size: int, byte: int = 0xAB) -> None:
    path.write_bytes(bytes([byte]) * size)


class FailingVolume(BlockReader):
    """所有读取失败，健康检查结果可控。"""

    size = 16 << 20
    sector_size = 512

    def __init__(self, health_ok: bool, winerror: int = 23):
        self.health_ok = health_ok
        self.winerror = winerror
        self.health_calls = 0

    def read_at(self, offset, length, timeout_s=None):
        raise ReadError("模拟卷不可用", offset, length, winerror=self.winerror)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        if self.health_ok:
            return HealthCheck(True, "check_verify")
        return HealthCheck(False, "check_verify", 21, "ERROR_NOT_READY")


class TestFakeDeadCircuitBreaker(unittest.TestCase):
    def test_health_check_failure_raises_device_lost(self):
        size = FailingVolume.size
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=4 << 20,
            lost_after=3,
            gentle=True,
            cooldown_s=0,
            rescan_enabled=False,
        )
        store = fresh_store("circuit")
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = FailingVolume(health_ok=False)
        with self.assertRaises(DeviceLost) as caught:
            ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertIn("假死", str(caught.exception))
        # V1.3.2：首次判离线后会短退避复测；透传全部失败才熔断。
        self.assertEqual(reader.health_calls, 1 + OFFLINE_CONFIRM_RETRIES)
        row = store.get_scan(scan_id)
        self.assertEqual(row["status"], "device_lost")
        self.assertGreaterEqual(store.stats(scan_id).get("health_checks", 0), 1)
        store.close()

    def test_not_ready_error_triggers_immediate_check(self):
        size = FailingVolume.size
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=100,
            lost_after=3,
            gentle=True,
            cooldown_s=0,
            rescan_enabled=False,
        )
        store = fresh_store("not_ready")
        scan_id = store.create_scan("\\\\.\\Y:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = FailingVolume(health_ok=False, winerror=21)
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, config).run(plan)
        # ERROR_NOT_READY 属于设备级错误码，第 1 次失败就检查。
        self.assertEqual(reader.health_calls, 1 + OFFLINE_CONFIRM_RETRIES)
        store.close()

    def test_health_check_passes_so_gentle_escape_continues(self):
        size = 8 << 20
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=2 << 20,
            lost_after=3,
            gentle=True,
            cooldown_s=0,
            rescan_enabled=False,
        )
        store = fresh_store("healthy_device")
        scan_id = store.create_scan("\\\\.\\Z:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = FailingVolume(health_ok=True)
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreater(stats["escaped_bytes"], 0)
        self.assertGreaterEqual(reader.health_calls, 1)
        store.close()


class TestSecondPassRescan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("health_rescan")
        cls.size = 32 << 20
        cls.source = cls.dir / "pattern.img"
        patterned_image(cls.source, cls.size)

    def _config(self):
        return ScanConfig(
            block_size=1 << 20,
            retries=1,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=4 << 20,
            probe_size=4096,
            lost_after=100,
            rescan_enabled=True,
            rescan_step=4096,
            rescan_timeout_s=2.0,
            rescan_retries=0,
        )

    def test_pass2_recovers_healthy_island_inside_escape(self):
        config = self._config()
        store = fresh_store("island")
        scan_id = store.create_scan("pattern.img", "image", total_bytes=self.size)
        plan = build_plan(None, IntervalSet(), self.size, config)
        store.save_plan(scan_id, plan.to_rows())
        out = self.dir / "island.img"
        if out.exists():
            out.unlink()
        writer = ImageWriter(out, self.size)
        reader = FaultyReader(
            FileReader(str(self.source)),
            bad_ranges=[(8 << 20, 10 << 20), (12 << 20, 24 << 20)],
        )
        stats = ScanEngine(reader, store, scan_id, config, image=writer).run(plan)
        reader.close()
        writer.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreaterEqual(stats["rescued_bytes"], 1 << 20)
        self.assertGreater(stats["rescan_bad_bytes"], 0)
        self.assertEqual(stats["rescan_complete"], True)
        self.assertFalse(store.pending_rescans(scan_id))
        data = out.read_bytes()
        # 第一轮逃逸把 10~11MB 填 0；第二轮应把这段健康数据找回。
        self.assertEqual(data[10 << 20 : (10 << 20) + 4], b"\xAB" * 4)
        self.assertEqual(data[(10 << 20) + (512 << 10) : (10 << 20) + (512 << 10) + 4], b"\xAB" * 4)
        # 真正的坏区仍然保持 0。
        self.assertEqual(data[20 << 20 : (20 << 20) + 4], b"\x00" * 4)
        # 坏块表应剔除已确认可读的 10~11MB。
        self.assertFalse(store.bad_covered(scan_id, 10 << 20, (10 << 20) + 4096))
        store.close()

    def test_resume_pass2_with_no_rescan_marks_jobs_skipped(self):
        size = 8 << 20
        config = self._config()
        config.rescan_enabled = False
        store = fresh_store("resume_no_rescan")
        scan_id = store.create_scan("pattern.img", "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        store.add_rescan_interval(scan_id, 2 << 20, 3 << 20)
        stats = ScanEngine(FileReader(str(self.source)), store, scan_id, config).run(
            plan, resume_pass=2
        )
        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats.get("rescued_bytes", 0), 0)
        self.assertEqual(store.rescan_jobs(scan_id)[0]["status"], "skipped")
        store.close()

    def test_resume_pass2_skips_first_pass(self):
        size = 8 << 20
        config = self._config()
        store = fresh_store("resume_pass2")
        scan_id = store.create_scan("pattern.img", "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        store.add_rescan_interval(scan_id, 2 << 20, 3 << 20)
        store.update_scan(scan_id, resume_region=len(plan.regions), resume_pass=2)
        out = self.dir / "resume.img"
        if out.exists():
            out.unlink()
        writer = ImageWriter(out, size)
        reader = FileReader(str(self.source))
        stats = ScanEngine(reader, store, scan_id, config, image=writer).run(
            plan, resume_pass=2
        )
        reader.close()
        writer.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreaterEqual(stats["rescued_bytes"], 1 << 20)
        self.assertEqual(stats.get("scanned_bytes", 0), 0)
        self.assertTrue(store.rescan_jobs(scan_id)[0]["status"] == "done")
        self.assertEqual(out.read_bytes()[2 << 20 : (2 << 20) + 4], b"\xAB" * 4)
        store.close()


class TestStoreRescanQueue(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store("queue")

    def tearDown(self):
        self.store.close()

    def test_queue_merges_and_tracks(self):
        scan_id = self.store.create_scan("x", "image")
        first = self.store.add_rescan_interval(scan_id, 0, 100)
        second = self.store.add_rescan_interval(scan_id, 50, 150)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        rows = self.store.rescan_jobs(scan_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["start"], rows[0]["end"]), (0, 150))
        self.store.update_rescan_job(rows[0]["id"], status="partial", cursor=60)
        pending = self.store.pending_rescans(scan_id)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["cursor"], 60)

    def test_resolved_bad_range_splits_rows(self):
        scan_id = self.store.create_scan("x", "image")
        self.store.add_bad_block(scan_id, 100, 200, "bad", error="逃逸模式跳过")
        changed = self.store.resolved_bad_range(scan_id, 120, 140)
        self.assertEqual(changed, 1)
        rows = self.store.bad_blocks(scan_id, state="bad")
        self.assertEqual([(row["start"], row["end"]) for row in rows], [(100, 120), (140, 200)])
        self.assertFalse(self.store.bad_covered(scan_id, 120, 140))
        self.assertTrue(self.store.bad_covered(scan_id, 150, 160))

    def test_resolved_bad_range_deletes_fully_rescued_row(self):
        scan_id = self.store.create_scan("x", "image")
        self.store.add_bad_block(scan_id, 100, 200, "bad")
        self.store.resolved_bad_range(scan_id, 100, 200)
        self.assertEqual(self.store.bad_blocks(scan_id), [])


@unittest.skipUnless(reset.IS_WINDOWS, "仅 Windows")
class TestUsbSoftReset(unittest.TestCase):
    def _ready(self, attempts=2, method="check_verify"):
        return reset.ReadyProbe(
            True, attempts, 0.25 * attempts,
            {"ok": True, "method": method, "winerror": None, "message": ""},
        )

    def test_requires_admin(self):
        with mock.patch.object(reset.winio, "is_admin", return_value=False):
            result = reset.soft_reset("\\\\.\\G:")
        self.assertFalse(result.ok)
        self.assertEqual(result.method, "permission")

    def test_non_usb_device_is_not_reset(self):
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "locate_usb_target", return_value=None):
            result = reset.soft_reset("\\\\.\\C:")
        self.assertFalse(result.ok)
        self.assertEqual(result.method, "not_usb")

    def test_hub_cycle_success(self):
        target = reset.UsbTarget("USB\\VID_1&PID_2", "USB\\ROOT_HUB30", 3, "\\\\?\\usb#hub")
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "locate_usb_target", return_value=target), \
             mock.patch.object(reset, "restart_device", return_value=(False, "no pnputil")), \
             mock.patch.object(reset, "_cycle_hub_port", return_value=(True, "ok")), \
             mock.patch.object(reset, "wait_until_ready", return_value=self._ready(3)) as ready, \
             mock.patch.object(reset.time, "sleep"):
            result = reset.soft_reset("\\\\.\\G:", reset_wait_s=0)
        self.assertTrue(result.ok)
        self.assertEqual(result.method, "hub_cycle")
        self.assertIs(result.target, target)
        self.assertEqual(result.poll_attempts, 3)
        # 复位后必须走轮询探测，不能再固定 sleep 猜枚举时间。
        ready.assert_called_once()
        self.assertEqual(ready.call_args.kwargs["timeout_s"], 0.0)
        self.assertEqual(ready.call_args.kwargs["interval_s"], 0.5)

    def test_falls_back_to_pnputil_then_setupapi(self):
        target = reset.UsbTarget("USB\\VID_1&PID_2", "USB\\ROOT_HUB30", 0)
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "locate_usb_target", return_value=target), \
             mock.patch.object(reset, "restart_device", return_value=(False, "no pnputil")), \
             mock.patch.object(reset, "_cycle_hub_port", return_value=(False, "no port")), \
             mock.patch.object(reset, "_pnputil_restart", return_value=(False, "no pnputil")), \
             mock.patch.object(reset, "_setupapi_restart", return_value=(True, "ok")), \
             mock.patch.object(reset, "wait_until_ready", return_value=self._ready(1)), \
             mock.patch.object(reset.time, "sleep"):
            result = reset.soft_reset("\\\\.\\G:", reset_wait_s=0)
        self.assertTrue(result.ok)
        self.assertEqual(result.method, "setupapi")

    def test_all_methods_fail_keeps_message(self):
        target = reset.UsbTarget("USB\\VID_1&PID_2", "USB\\ROOT_HUB30", 0)
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "locate_usb_target", return_value=target), \
             mock.patch.object(reset, "restart_device", return_value=(False, "pnputil failed")), \
             mock.patch.object(reset, "_cycle_hub_port", return_value=(False, "cycle failed")), \
             mock.patch.object(reset, "_pnputil_restart", return_value=(False, "pnputil failed")), \
             mock.patch.object(reset, "_setupapi_restart", return_value=(False, "setupapi failed")), \
             mock.patch.object(reset.time, "sleep"):
            result = reset.soft_reset("\\\\.\\G:", reset_wait_s=0)
        self.assertFalse(result.ok)
        self.assertIn("cycle failed", result.message)
        self.assertIn("pnputil failed", result.message)
        self.assertIn("setupapi failed", result.message)

    def test_reset_sent_but_poll_timeout_falls_back_to_manual(self):
        """v0.4.1 的坑：复位成功但设备还没枚举完就重连。现在必须轮询到超时。"""
        probe = {
            "ok": False, "method": "check_verify",
            "winerror": 21, "message": "设备未就绪",
        }
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")), \
             mock.patch.object(reset, "wait_until_ready",
                               return_value=reset.ReadyProbe(False, 4, 1.5, probe)):
            result = reset.soft_reset(
                "\\\\.\\G:", reset_wait_s=15, instance_id="USBSTOR\\DISK"
            )
        self.assertFalse(result.ok)
        self.assertEqual(result.method, "pnputil")
        self.assertEqual(result.poll_attempts, 4)
        self.assertIn("人工拔插", result.message)
        self.assertIn("WinError 21", result.message)

    def test_wait_until_ready_polls_until_ok(self):
        calls = {"n": 0}

        def fake_probe(path):
            calls["n"] += 1
            return {
                "ok": calls["n"] >= 3,
                "method": "check_verify",
                "winerror": None if calls["n"] >= 3 else 21,
                "message": "",
            }

        seen = []
        ready = reset.wait_until_ready(
            "\\\\.\\G:", timeout_s=5, interval_s=0.01, probe=fake_probe,
            on_poll=lambda attempt, result, elapsed: seen.append(attempt),
        )
        self.assertTrue(ready.ok)
        self.assertEqual(ready.attempts, 3)
        self.assertEqual(seen, [1, 2, 3])

    def test_wait_until_ready_timeout_keeps_last_probe(self):
        ready = reset.wait_until_ready(
            "\\\\.\\G:", timeout_s=0, interval_s=0.01,
            probe=lambda path: {"ok": False, "method": "open", "winerror": 2, "message": ""},
        )
        self.assertFalse(ready.ok)
        self.assertEqual(ready.attempts, 1)
        self.assertEqual(ready.last.get("winerror"), 2)


class TestCliAutoResetAndConfig(unittest.TestCase):
    def _args(self, **values):
        base = dict(auto_reset=True, auto_reset_attempts=1, auto_reset_wait=0, timeout=5)
        base.update(values)
        return SimpleNamespace(**base)

    def test_auto_reset_reopens_reader(self):
        reader = mock.Mock()
        target = reset.UsbTarget("USB\\VID", "USB\\ROOT", 2)
        result = reset.ResetResult(True, "hub_cycle", "ok", target)
        with mock.patch.object(cli.usbreset, "soft_reset", return_value=result), \
             mock.patch.object(cli, "reopen_reader", return_value=reader), \
             mock.patch.object(cli.time, "sleep"), \
             contextlib.redirect_stderr(io.StringIO()):
            reopened = cli._try_auto_reset(
                self._args(), "\\\\.\\G:", "volume", 0, 1 << 20
            )
        self.assertIs(reopened, reader)

    def test_auto_reset_disabled_or_image_returns_none(self):
        with mock.patch.object(cli.usbreset, "soft_reset") as soft:
            self.assertIsNone(
                cli._try_auto_reset(self._args(auto_reset=False), "\\\\.\\G:", "volume", 0, 0)
            )
            self.assertIsNone(
                cli._try_auto_reset(self._args(), "x.img", "image", 0, 0)
            )
        soft.assert_not_called()

    def test_soft_reset_failure_returns_none(self):
        result = reset.ResetResult(False, "not_usb", "不是 USB")
        with mock.patch.object(cli.usbreset, "soft_reset", return_value=result), \
             mock.patch.object(cli, "reopen_reader") as reopen, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(
                cli._try_auto_reset(self._args(), "\\\\.\\C:", "volume", 0, 0)
            )
        reopen.assert_not_called()

    def test_no_rescan_flag(self):
        args = cli.build_parser().parse_args(["scan", "--image", "x.img", "--no-rescan"])
        config = cli._scan_config(args)
        self.assertFalse(config.rescan_enabled)

    def test_rescan_defaults_and_roundtrip(self):
        args = cli.build_parser().parse_args(["scan", "--image", "x.img"])
        config = cli._scan_config(args)
        self.assertTrue(config.rescan_enabled)
        self.assertEqual(config.rescan_step, 4096)
        self.assertEqual(config.rescan_timeout_s, 2.0)
        self.assertEqual(config.rescan_retries, 0)
        restored = ScanConfig.from_dict(config.to_dict())
        self.assertEqual(restored.rescan_step, 4096)
        self.assertEqual(restored.rescan_timeout_s, 2.0)

    def test_rescue_wizard_args_include_new_features(self):
        argv = cli._scan_args_for({"letter": "G"}, 4, "E:\\rescue.img")
        self.assertIn("--rescan-step", argv)
        self.assertIn("--rescan-timeout", argv)
        self.assertIn("--auto-reset", argv)


if __name__ == "__main__":
    unittest.main()
