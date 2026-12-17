"""V1.1.0 任务 4 与发布回归。

覆盖：
* ``winio.check_volume_ready`` 的新三态语义（CHECK_VERIFY 失败但 LBA 0 可读 = 在线）；
* 安全模式检测与 ``mountvol /R`` 自动/手动开关；
* README 三条最佳实践硬性文案；
* 版本号 1.1.0 同步。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import __version__, cli, reset, winio

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestVolumeHealthSemantics(unittest.TestCase):
    """check_verify 返回 ACCESS_DENIED、但 LBA 0 可读 → 设备在线（不熔断）。"""

    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_check_verify_denied_but_lba0_ok_is_online(self):
        denied = OSError(5, "拒绝访问")
        with mock.patch.object(winio, "drive_letter_present", return_value=True), \
             mock.patch.object(winio, "open_for_ioctl", return_value=1), \
             mock.patch.object(winio, "device_io_control", side_effect=denied), \
             mock.patch.object(winio, "read_overlapped", return_value=b"\x00" * 512), \
             mock.patch.object(winio, "get_sector_size", return_value=512), \
             mock.patch.object(winio, "close_handle"):
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        self.assertTrue(result["online"], "盘符在 + LBA0 可读 → 设备在线")
        self.assertTrue(result["ok"])
        self.assertFalse(result["check_verify_ok"])
        self.assertTrue(result["lba0_ok"])
        self.assertEqual(result["check_verify_winerror"], 5)
        self.assertEqual(result["method"], "lba0")

    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_both_probes_failed_is_offline(self):
        denied = OSError(5, "拒绝访问")
        with mock.patch.object(winio, "drive_letter_present", return_value=True), \
             mock.patch.object(winio, "open_for_ioctl", return_value=1), \
             mock.patch.object(winio, "device_io_control", side_effect=denied), \
             mock.patch.object(winio, "read_overlapped", side_effect=denied), \
             mock.patch.object(winio, "get_sector_size", return_value=512), \
             mock.patch.object(winio, "close_handle"):
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        self.assertFalse(result["online"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["lba0_ok"])

    @unittest.skipUnless(winio.IS_WINDOWS, "仅 Windows")
    def test_missing_drive_letter_is_offline_without_io(self):
        with mock.patch.object(winio, "drive_letter_present", return_value=False), \
             mock.patch.object(winio, "open_for_ioctl") as opened:
            result = winio.check_volume_ready("\\\\.\\E:", timeout_s=1.0)
        opened.assert_not_called()
        self.assertFalse(result["online"])
        self.assertEqual(result["method"], "drive_letter")
        self.assertEqual(result["winerror"], winio.ERROR_FILE_NOT_FOUND)


class TestSafeModeAndMountvolR(unittest.TestCase):
    def test_is_safe_mode_false_in_normal_boot(self):
        with mock.patch.object(winio, "_get_system_metrics", return_value=0):
            self.assertFalse(winio.is_safe_mode())

    def test_is_safe_mode_true_in_safe_boot(self):
        with mock.patch.object(winio, "_get_system_metrics", return_value=1):
            self.assertTrue(winio.is_safe_mode())
        with mock.patch.object(winio, "_get_system_metrics", return_value=2):
            self.assertTrue(winio.is_safe_mode())

    def test_auto_cleanup_skips_outside_safe_mode(self):
        with mock.patch.object(winio, "is_safe_mode", return_value=False), \
             mock.patch.object(reset, "mountvol_remove_stale") as remove:
            ok, message, executed = reset.auto_clean_stale_mounts()
        self.assertFalse(executed)
        self.assertIn("不是安全模式", message)
        remove.assert_not_called()

    def test_auto_cleanup_runs_in_safe_mode(self):
        with mock.patch.object(winio, "is_safe_mode", return_value=True), \
             mock.patch.object(reset, "mountvol_remove_stale", return_value=(True, "mountvol /R 成功")) as remove:
            ok, message, executed = reset.auto_clean_stale_mounts()
        self.assertTrue(executed)
        self.assertTrue(ok)
        self.assertIn("mountvol /R", message)
        remove.assert_called_once_with(dry_run=False)

    def test_mountvol_remove_stale_requires_admin(self):
        with mock.patch.object(winio, "is_admin", return_value=False):
            ok, message = reset.mountvol_remove_stale()
        self.assertFalse(ok)
        self.assertIn("管理员", message)

    def test_mountvol_remove_stale_dry_run(self):
        ok, message = reset.mountvol_remove_stale(dry_run=True)
        self.assertTrue(ok)
        self.assertIn("dry-run", message)

    def test_stale_cleanup_only_appended_on_failure(self):
        failure = reset.ResetResult(False, "pnputil", "denied")
        with mock.patch.object(reset, "auto_clean_stale_mounts", return_value=(True, "ok", True)):
            wrapped = reset._with_stale_cleanup(failure)
        self.assertIn("mountvol /R", wrapped.message)
        self.assertIn("安全模式", wrapped.message)

        success = reset.ResetResult(True, "pnputil", "ok")
        with mock.patch.object(reset, "auto_clean_stale_mounts") as cleanup:
            self.assertIs(reset._with_stale_cleanup(success), success)
        cleanup.assert_not_called()

    def test_manual_scrub_runs_once_per_run(self):
        cli._MOUNTVOL_SCRUB_DONE = False
        args = SimpleNamespace(mountvol_scrub=True)
        with mock.patch.object(reset, "mountvol_remove_stale", return_value=(True, "ok")) as remove:
            cli._maybe_scrub_stale_mounts(args)
            cli._maybe_scrub_stale_mounts(args)
        self.assertEqual(remove.call_count, 1)
        cli._MOUNTVOL_SCRUB_DONE = False

    def test_parser_exposes_mountvol_scrub(self):
        parser = cli.build_parser()
        for argv in (["scan", "--image", "x.img"], ["resume", "1"], ["surgical", "1"]):
            args = parser.parse_args(argv)
            self.assertTrue(hasattr(args, "mountvol_scrub"), argv)
            self.assertFalse(args.mountvol_scrub, argv)
        self.assertTrue(parser.parse_args(["scan", "--image", "x", "--mountvol-scrub"]).mountvol_scrub)


class TestReadmeBestPractices(unittest.TestCase):
    def setUp(self):
        self.text = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    def test_large_image_warning_is_explicit(self):
        self.assertIn(">128 GB", self.text)
        self.assertIn("警告", self.text)
        self.assertIn("不支持", self.text)

    def test_full_image_purpose_is_raw_structure(self):
        self.assertIn("底层结构属性", self.text)

    def test_hub_is_absolutely_forbidden(self):
        self.assertIn("绝对禁止", self.text)
        self.assertIn("扩展坞", self.text)
        self.assertIn("USB Hub", self.text)

    def test_surgical_is_documented(self):
        self.assertIn("surgical", self.text)
        self.assertIn("定点找回", self.text)


class TestVersion(unittest.TestCase):
    def test_version_is_1_4_1(self):
        self.assertEqual(__version__, "1.4.1")
        self.assertIn('version = "1.4.1"', (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version_info = (PROJECT_ROOT / "version_info.txt").read_text(encoding="utf-8")
        self.assertIn("filevers=(1, 4, 1, 0)", version_info)
        self.assertIn("ProductVersion', '1.4.1.0'", version_info)


if __name__ == "__main__":
    unittest.main()
