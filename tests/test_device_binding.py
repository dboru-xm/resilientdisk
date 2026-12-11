import contextlib
import io
import unittest
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, device_watch, reset
from resilientdisk.readers import BlockReader
from resilientdisk.store import Store

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("device_binding") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


class TestDeviceBindingStore(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store("bindings")

    def tearDown(self):
        self.store.close()

    def test_save_get_update_and_delete(self):
        self.store.save_device_binding(
            "g:",
            target="\\\\.\\G:",
            disk_instance="USBSTOR\\DISK&VEN_TEST",
            usb_instance="USB\\VID_1&PID_2",
            hub_instance="USB\\ROOT_HUB30",
            disk_number=2,
            is_usb=True,
            label="TEST",
            filesystem="exFAT",
            total_bytes=123,
        )
        row = self.store.get_device_binding("G")
        self.assertIsNotNone(row)
        self.assertEqual(row["volume"], "G")
        self.assertEqual(row["disk_instance"], "USBSTOR\\DISK&VEN_TEST")
        self.assertEqual(row["is_usb"], 1)
        self.assertEqual(row["disk_number"], 2)
        self.assertEqual(len(self.store.list_device_bindings()), 1)

        self.store.save_device_binding("G", disk_instance="USBSTOR\\NEW", is_usb=True)
        self.assertEqual(
            self.store.get_device_binding("g")["disk_instance"], "USBSTOR\\NEW"
        )
        self.store.delete_device_binding("G:")
        self.assertIsNone(self.store.get_device_binding("G"))


class TestSetupApiInterfacePaths(unittest.TestCase):
    @unittest.skipUnless(reset.IS_WINDOWS, "仅 Windows")
    def test_interface_path_has_win32_prefix(self):
        """防止 SP_DEVICE_INTERFACE_DETAIL_DATA_W 字符串偏移回归。"""
        paths = [
            path
            for path, _devdata in reset._enumerate_interfaces(
                reset.GUID_DEVINTERFACE_VOLUME
            )
        ]
        self.assertTrue(paths)
        self.assertTrue(
            any(path.startswith("\\\\?\\") for path in paths),
            f"接口路径缺少 \\\\?\\ 前缀: {paths[:2]}",
        )


class TestVolumeLetter(unittest.TestCase):
    def test_volume_letter_variants(self):
        self.assertEqual(reset.volume_letter("\\\\.\\G:"), "G")
        self.assertEqual(reset.volume_letter("g:\\"), "G")
        self.assertEqual(reset.volume_letter("G"), "G")
        self.assertEqual(reset.volume_letter("\\\\.\\PhysicalDrive0"), "")
        self.assertEqual(reset.volume_letter("x.img"), "")


class TestPnputilGuard(unittest.TestCase):
    def test_non_usb_instance_refused(self):
        with mock.patch.object(reset.subprocess, "run") as run:
            ok, message = reset.restart_device(
                "SCSI\\DISK&VEN_NVME", allow_internal=False
            )
        self.assertFalse(ok)
        self.assertIn("安全护栏", message)
        run.assert_not_called()

    def test_requires_admin(self):
        with mock.patch.object(reset.winio, "is_admin", return_value=False), \
             mock.patch.object(reset.subprocess, "run") as run:
            ok, message = reset.restart_device("USBSTOR\\DISK&VEN_TEST")
        self.assertFalse(ok)
        self.assertIn("管理员", message)
        run.assert_not_called()

    def test_missing_device_node_refused(self):
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "device_exists", return_value=(False, 0)), \
             mock.patch.object(reset.subprocess, "run") as run:
            ok, message = reset.restart_device("USB\\VID_FAKE&PID_FAKE\\X")
        self.assertFalse(ok)
        self.assertIn("不存在", message)
        run.assert_not_called()

    def test_success_and_failure_codes(self):
        success = SimpleNamespace(returncode=0, stdout="restart ok", stderr="")
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "device_exists", return_value=(True, 1)), \
             mock.patch.object(reset.subprocess, "run", return_value=success):
            ok, message = reset.restart_device("USBSTOR\\DISK&VEN_TEST")
        self.assertTrue(ok)
        self.assertIn("成功", message)

        silent_noop = SimpleNamespace(
            returncode=0, stdout="No matching devices found", stderr=""
        )
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "device_exists", return_value=(True, 1)), \
             mock.patch.object(reset.subprocess, "run", return_value=silent_noop):
            ok, message = reset.restart_device("USBSTOR\\DISK&VEN_TEST")
        self.assertFalse(ok)
        self.assertIn("失败信息", message)

        failure = SimpleNamespace(returncode=5, stdout="", stderr="access denied")
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "device_exists", return_value=(True, 1)), \
             mock.patch.object(reset.subprocess, "run", return_value=failure):
            ok, message = reset.restart_device("USBSTOR\\DISK&VEN_TEST")
        self.assertFalse(ok)
        self.assertIn("返回码 5", message)

    def test_dry_run_does_not_call_subprocess(self):
        with mock.patch.object(reset.subprocess, "run") as run:
            ok, message = reset.restart_device(
                "USB\\VID_1&PID_2\\X", allow_internal=True, dry_run=True
            )
        self.assertTrue(ok)
        self.assertIn("dry-run", message)
        run.assert_not_called()


class TestSoftResetPriority(unittest.TestCase):
    def _ready(self, attempts=2):
        return reset.ReadyProbe(
            True, attempts, 0.5, {"ok": True, "method": "check_verify", "winerror": None}
        )

    def test_captured_instance_uses_pnputil_first(self):
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")) as restart, \
             mock.patch.object(reset, "_cycle_hub_port") as cycle, \
             mock.patch.object(reset, "wait_until_ready", return_value=self._ready()) as ready, \
             mock.patch.object(reset.time, "sleep"):
            result = reset.soft_reset(
                "\\\\.\\G:",
                reset_wait_s=0,
                instance_id="USBSTOR\\DISK&VEN_TEST",
                fallback_instance="USB\\VID_1&PID_2",
                allow_internal=True,
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.method, "pnputil")
        restart.assert_called_once_with(
            "USBSTOR\\DISK&VEN_TEST", allow_internal=True
        )
        cycle.assert_not_called()
        ready.assert_called_once()

    def test_pnputil_failure_falls_back_to_hub(self):
        target = reset.UsbTarget("USB\\VID_1&PID_2", "USB\\ROOT_HUB30", 3, "hub")
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(False, "pnputil failed")), \
             mock.patch.object(reset, "locate_usb_target", return_value=target), \
             mock.patch.object(reset, "_cycle_hub_port", return_value=(True, "hub ok")), \
             mock.patch.object(reset, "wait_until_ready", return_value=self._ready()), \
             mock.patch.object(reset.time, "sleep"):
            result = reset.soft_reset(
                "\\\\.\\G:", reset_wait_s=0, instance_id="USBSTOR\\DISK"
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.method, "hub_cycle")


class TestDeviceWatchPolling(unittest.TestCase):
    def test_wait_detects_new_volume_by_polling(self):
        volumes = {"C": {"letter": "C"}, "D": {"letter": "D"}}
        new = {"C": {"letter": "C"}, "D": {"letter": "D"}, "G": {"letter": "G"}}
        calls = {"n": 0}

        def fake_map():
            calls["n"] += 1
            return new if calls["n"] >= 3 else volumes

        with mock.patch.object(device_watch._DeviceWatcher, "start", return_value=False), \
             mock.patch.object(device_watch, "_volume_map", side_effect=fake_map):
            found = device_watch.wait_for_insertion(
                timeout_s=2.0,
                baseline={"C", "D"},
                require_letter="G",
                settle_s=0.0,
                poll_s=0.01,
            )
        self.assertEqual([item["letter"] for item in found], ["G"])

    def test_wait_timeout_returns_empty(self):
        with mock.patch.object(device_watch._DeviceWatcher, "start", return_value=False), \
             mock.patch.object(
                 device_watch, "_volume_map",
                 return_value={"C": {"letter": "C"}},
             ):
            found = device_watch.wait_for_insertion(
                timeout_s=0.15, baseline={"C"}, settle_s=0.0, poll_s=0.01
            )
        self.assertEqual(found, [])

    def test_capture_binding_saves_row(self):
        store = fresh_store("capture")
        volume = {
            "letter": "G",
            "path": "\\\\.\\G:",
            "label": "TEST",
            "filesystem": "exFAT",
            "total_bytes": 100,
        }
        info = {
            "target": "\\\\.\\G:",
            "disk_instance": "USBSTOR\\DISK&VEN_TEST",
            "usb_instance": "USB\\VID_1&PID_2",
            "hub_instance": "USB\\ROOT_HUB30",
            "disk_number": 2,
            "is_usb": True,
        }
        with mock.patch.object(reset, "disk_instance_for_volume", return_value=info):
            row = device_watch.capture_binding(volume, store)
        self.assertEqual(row["volume"], "G")
        self.assertEqual(row["disk_instance"], "USBSTOR\\DISK&VEN_TEST")
        self.assertTrue(row["is_usb"])
        store.close()


class TestCliBindingIntegration(unittest.TestCase):
    def test_auto_reset_uses_captured_instance(self):
        store = mock.Mock()
        store.get_device_binding.return_value = {
            "is_usb": 1,
            "disk_instance": "USBSTOR\\DISK&VEN_TEST",
            "usb_instance": "USB\\VID_1&PID_2",
        }
        args = SimpleNamespace(
            auto_reset=True,
            auto_reset_attempts=1,
            auto_reset_wait=0,
            timeout=5,
        )
        reader = mock.Mock(spec=BlockReader)
        result = reset.ResetResult(True, "pnputil", "ok", None)
        with mock.patch.object(cli.usbreset, "soft_reset", return_value=result) as soft, \
             mock.patch.object(cli, "reopen_reader", return_value=reader), \
             mock.patch.object(cli.time, "sleep"), \
             contextlib.redirect_stderr(io.StringIO()):
            reopened = cli._try_auto_reset(
                args, "\\\\.\\G:", "volume", 0, 1 << 20, scan_id=1, store=store
            )
        self.assertIs(reopened, reader)
        soft.assert_called_once_with(
            "\\\\.\\G:",
            reset_wait_s=0.0,
            poll_interval_s=0.5,
            instance_id="USBSTOR\\DISK&VEN_TEST",
            fallback_instance="USB\\VID_1&PID_2",
            allow_internal=True,
            dismount_enabled=False,
        )

    def test_non_usb_binding_is_not_restarted(self):
        store = mock.Mock()
        store.get_device_binding.return_value = {
            "is_usb": 0,
            "disk_instance": "SCSI\\DISK",
            "usb_instance": "",
        }
        args = SimpleNamespace(
            auto_reset=True,
            auto_reset_attempts=1,
            auto_reset_wait=0,
            timeout=5,
        )
        with mock.patch.object(cli.usbreset, "soft_reset") as soft, \
             contextlib.redirect_stderr(io.StringIO()):
            reopened = cli._try_auto_reset(
                args, "\\\\.\\C:", "volume", 0, 1 << 20, scan_id=1, store=store
            )
        self.assertIsNone(reopened)
        soft.assert_not_called()

    def test_bind_test_restart_refuses_non_usb(self):
        row = {"volume": "C", "is_usb": 0, "disk_instance": "SCSI\\DISK"}
        with mock.patch.object(cli.usbreset, "restart_device") as restart, \
             contextlib.redirect_stderr(io.StringIO()):
            code = cli._bind_test_restart(row, SimpleNamespace(yes=True))
        self.assertEqual(code, 2)
        restart.assert_not_called()


if __name__ == "__main__":
    unittest.main()
