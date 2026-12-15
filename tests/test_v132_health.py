"""V1.3.2 回归：健康检查诊断、CHECK_VERIFY 0 权限回退、离线复测与 inline 节流。

背景（真实 H: 盘 scan #8，2026-12-15）：
* 资源管理器一直显示 H:，但日志 51 次 `[LOST]`；所有 `[LOST]` 的 health 都显示
  `check_verify WinError 5`，没有一次“盘符已消失”。实际上 CHECK_VERIFY 在这次
  运行中从未成功过（在线时也失败），在线判定完全靠单次 LBA 0 读；
* `HealthCheck` 没有保存 `lba0_winerror/lba0_message/drive_letter`，日志无法说明
  LBA 0 到底为什么失败；
* inline 4K 每个坏 4K 都强制健康检查，一次完整扫描触发 51 次 pnputil 软复位。
"""

from __future__ import annotations

import unittest
from unittest import mock

from resilientdisk import scan, winio
from resilientdisk.readers import BlockReader, FileReader, HealthCheck, ReadError, Win32Reader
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
    path = work_dir("v132_health") / name
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def offline_check() -> HealthCheck:
    return HealthCheck(
        ok=False, method="check_verify", winerror=5, message="[Errno 5] 拒绝访问。",
        online=False, verified=True, check_verify_ok=False, lba0_ok=False,
        drive_letter=True,
        check_verify_winerror=5, check_verify_message="[Errno 5] 拒绝访问。",
        lba0_winerror=None, lba0_message="读取偏移 0 超时（>3s）",
    )


def online_via_lba0_check() -> HealthCheck:
    return HealthCheck(
        ok=True, method="lba0", online=True, verified=True,
        check_verify_ok=False, lba0_ok=True, drive_letter=True,
        check_verify_winerror=5, check_verify_message="[Errno 5] 拒绝访问。",
    )


class ScriptedHealthReader(BlockReader):
    """按给定顺序返回 HealthCheck 的最小读取器（read_at 不应被调用）。"""

    size = 1 << 20
    sector_size = 512

    def __init__(self, checks):
        self.checks = list(checks)
        self.health_calls = 0

    def read_at(self, offset, length, timeout_s=None):
        raise ReadError("测试器不应被读取", offset, length, winerror=23)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return self.checks[min(self.health_calls - 1, len(self.checks) - 1)]


class RecordingOnlineReader(FaultyReader):
    """坏区读取失败，健康检查始终“在线（通过 LBA 0）”，记录调用次数。"""

    def __init__(self, inner, bad_ranges=()):
        super().__init__(inner, bad_ranges=bad_ranges)
        self.health_calls = 0

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return online_via_lba0_check()


class TestCheckVerifyAccessFallback(unittest.TestCase):
    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_check_verify_denied_on_read_handle_retries_with_zero_access(self):
        opened: list[int] = []

        def fake_open(path, access=0, flags=0):
            opened.append(int(access))
            return 100 + len(opened)

        def fake_ioctl(handle, code, inbuf, out_size):
            if handle == 101:  # 第一次是 GENERIC_READ 句柄
                raise OSError(5, "拒绝访问")
            return b""

        with mock.patch.object(winio, "drive_letter_present", return_value=True), \
             mock.patch.object(winio, "open_for_ioctl", side_effect=fake_open), \
             mock.patch.object(winio, "device_io_control", side_effect=fake_ioctl), \
             mock.patch.object(winio, "read_overlapped", return_value=b"\x00" * 512), \
             mock.patch.object(winio, "get_sector_size", return_value=512), \
             mock.patch.object(winio, "close_handle"):
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        self.assertTrue(result["check_verify_ok"], "应换 access=0 后 CHECK_VERIFY 成功")
        self.assertTrue(result["online"])
        self.assertEqual(result["method"], "check_verify")
        self.assertEqual(result["check_verify_winerror"], None)
        self.assertEqual(opened[:2], [winio.GENERIC_READ, 0])

    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_lba0_failure_error_and_message_are_preserved(self):
        with mock.patch.object(winio, "drive_letter_present", return_value=True), \
             mock.patch.object(winio, "open_for_ioctl", return_value=1), \
             mock.patch.object(winio, "device_io_control", side_effect=OSError(5, "拒绝访问")), \
             mock.patch.object(winio, "read_overlapped", side_effect=OSError(1117, "模拟 LBA0 读取失败")), \
             mock.patch.object(winio, "get_sector_size", return_value=512), \
             mock.patch.object(winio, "close_handle"):
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        self.assertFalse(result["online"])
        self.assertFalse(result["check_verify_ok"])
        self.assertFalse(result["lba0_ok"])
        self.assertEqual(result["check_verify_winerror"], 5)
        self.assertEqual(result["lba0_winerror"], 1117)
        self.assertIn("模拟 LBA0 读取失败", result["lba0_message"])
        self.assertTrue(result["drive_letter"])

    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_lba0_timeout_has_message_without_winerror(self):
        with mock.patch.object(winio, "drive_letter_present", return_value=True), \
             mock.patch.object(winio, "open_for_ioctl", return_value=1), \
             mock.patch.object(winio, "device_io_control", side_effect=OSError(5, "拒绝访问")), \
             mock.patch.object(winio, "read_overlapped", side_effect=TimeoutError("读取偏移 0 超时（>3s）")), \
             mock.patch.object(winio, "get_sector_size", return_value=512), \
             mock.patch.object(winio, "close_handle"):
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        self.assertFalse(result["online"])
        self.assertIsNone(result["lba0_winerror"])
        self.assertIn("超时", result["lba0_message"])


class TestHealthDiagnostics(unittest.TestCase):
    def test_describe_distinguishes_drive_letter_and_io_unresponsive(self):
        text = offline_check().describe()
        self.assertIn("盘符仍在", text)
        self.assertNotIn("盘符已消失", text)
        self.assertIn("LBA 0 失败", text)
        self.assertIn("超时", text)
        self.assertIn("设备 IO 无响应", text)
        self.assertIn("CHECK_VERIFY 失败", text)

        missing = HealthCheck(
            ok=False, method="drive_letter", winerror=2, online=False, verified=True,
            drive_letter=False,
        )
        self.assertIn("盘符已消失", missing.describe())
        self.assertNotIn("盘符仍在", missing.describe())

    def test_describe_online_via_lba0_mentions_both_probes(self):
        text = online_via_lba0_check().describe()
        self.assertIn("LBA 0 成功", text)
        self.assertIn("CHECK_VERIFY 失败", text)
        self.assertIn("设备在线", text)

    def test_win32_reader_health_check_passes_probe_details(self):
        reader = object.__new__(Win32Reader)
        reader._handle = 123
        reader.path = "\\\\.\\E:"
        payload = {
            "ok": False, "online": False, "verified": True, "method": "check_verify",
            "winerror": 5, "message": "[Errno 5] 拒绝访问。",
            "drive_letter": True,
            "check_verify_ok": False, "check_verify_winerror": 5,
            "check_verify_message": "[Errno 5] 拒绝访问。",
            "lba0_ok": False, "lba0_winerror": None, "lba0_message": "读取偏移 0 超时（>3s）",
        }
        with mock.patch.object(winio, "check_volume_ready", return_value=payload) as called:
            check = reader.health_check(timeout_s=1.0)
        called.assert_called_once_with("\\\\.\\E:", timeout_s=1.0)
        self.assertTrue(check.drive_letter)
        self.assertEqual(check.check_verify_winerror, 5)
        self.assertEqual(check.check_verify_message, "[Errno 5] 拒绝访问。")
        self.assertIsNone(check.lba0_winerror)
        self.assertEqual(check.lba0_message, "读取偏移 0 超时（>3s）")
        self.assertIn("盘符仍在", check.describe())


class TestOfflineConfirmation(unittest.TestCase):
    def _config(self) -> ScanConfig:
        return ScanConfig(
            block_size=1 << 20, retries=0, retry_delay_s=0, checkpoint_s=0,
            lost_after=3, gentle=True, cooldown_s=0, rescan_enabled=False,
            health_min_interval_s=0,
        )

    def _engine(self, name: str, reader):
        store = fresh_store(name)
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=reader.size)
        engine = ScanEngine(reader, store, scan_id, self._config())
        self.addCleanup(store.close)
        return engine

    def test_first_offline_then_online_retry_returns_escape_not_device_lost(self):
        reader = ScriptedHealthReader([offline_check(), online_via_lba0_check()])
        engine = self._engine("transient.db", reader)
        stats: dict = {}
        with mock.patch.object(scan, "OFFLINE_CONFIRM_DELAY_S", 0.0):
            action = engine._note_failure(0, 1117, stats)
        self.assertEqual(action, "escape", "复测恢复在线应判为可逃逸坏区，而不是 DeviceLost")
        self.assertEqual(reader.health_calls, 2)
        self.assertEqual(stats["health_online"], 1)
        self.assertEqual(stats.get("health_offline", 0), 0)
        self.assertEqual(stats["health_checks"], 1)

    def test_offline_requires_all_confirmation_retries_then_raises(self):
        reader = ScriptedHealthReader([offline_check()])
        engine = self._engine("persistent.db", reader)
        stats: dict = {}
        with mock.patch.object(scan, "OFFLINE_CONFIRM_DELAY_S", 0.0):
            with self.assertRaises(DeviceLost) as caught:
                engine._note_failure(0, 1117, stats)
        self.assertEqual(reader.health_calls, 1 + OFFLINE_CONFIRM_RETRIES)
        self.assertEqual(stats["health_offline"], 1)
        self.assertEqual(stats["health_checks"], 1)
        message = str(caught.exception)
        self.assertIn("盘符仍在", message)
        self.assertIn("疑似假死", message)


class TestInlineHealthThrottle(unittest.TestCase):
    def test_inline_block_does_not_health_check_every_bad_4k(self):
        size = 1 << 20
        source = work_dir("v132_health") / "inline_storm.img"
        work_dir("v132_health").mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"\xAB" * size)
        store = fresh_store("inline_storm.db")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        config = ScanConfig(
            block_size=512 << 10, retries=0, retry_delay_s=0, timeout_s=3.0,
            slow_ms=100_000, checkpoint_s=0, escape_after=100, escape_step=1 << 20,
            escape_max_step=8 << 20, forced_escape_step=4 << 20, probe_size=4096,
            lost_after=3, cooldown_s=0, rescan_enabled=False,
            health_min_interval_s=3600.0,
            inline_surgical=True, inline_surgical_step=4096,
            inline_surgical_max_bytes=1 << 20, inline_surgical_escape_after=8,
            inline_surgical_fail_stop=16, inline_surgical_pause_every=0,
            inline_surgical_pause_seconds=0.0,
        )
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = RecordingOnlineReader(FileReader(str(source)), bad_ranges=[(0, 512 << 10)])
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        store.close()
        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats["inline_surgical_events"], 1)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 16 * 4096)
        self.assertEqual(stats["bad_bytes"], 512 << 10)
        self.assertEqual(
            reader.health_calls, 1,
            "512K 失败时已确认在线；同一 inline 块内不应每个坏 4K 再健康检查",
        )


if __name__ == "__main__":
    unittest.main()
