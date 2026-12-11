"""V1.0.1 回归：软复位熔断、mountvol 默认关闭、人工提示、容量防呆、镜像空间预检。"""

from __future__ import annotations

import contextlib
import io
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, reset
from resilientdisk.image import ImageError, check_image_target
from resilientdisk.store import Store

from helpers import work_dir


def _reset_args(**overrides):
    args = SimpleNamespace(
        auto_reset=True,
        auto_reset_attempts=1,
        auto_reset_wait=0,
        reset_wait=0,
        reset_fail_limit=1,
        timeout=5,
        mountvol_reset=False,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


@unittest.skipUnless(reset.IS_WINDOWS, "仅 Windows")
class TestNoMountvolDeadlockFastFail(unittest.TestCase):
    """V1.0.1：ACCESS_DENIED 死锁时默认不动挂载点，快速失败、保留盘符。"""

    def _probe_ad(self, _path):
        return {
            "ok": False,
            "method": "check_verify",
            "winerror": 5,
            "message": "[Errno 5] 拒绝访问。",
        }

    def test_default_does_not_dismount_and_fails_fast(self):
        calls = []
        with mock.patch.object(reset.winio, "is_admin", return_value=True), \
             mock.patch.object(reset, "restart_device", return_value=(True, "pnputil ok")), \
             mock.patch.object(reset, "_MOUNTVOL_GRACE_S", 0.2):
            began = time.monotonic()
            result = reset.soft_reset(
                "\\\\.\\E:",
                reset_wait_s=15,
                poll_interval_s=0.02,
                instance_id="USBSTOR\\DISK&VEN_TEST",
                allow_internal=True,
                probe=self._probe_ad,
                dismount=lambda letter: (calls.append(letter), (True, "ok"))[1],
            )
            elapsed = time.monotonic() - began
        self.assertFalse(result.ok)
        self.assertEqual(calls, [], "默认不应执行 mountvol /D")
        self.assertIn("未执行 mountvol", result.message)
        self.assertIn("物理", result.message)
        self.assertLess(elapsed, 3.0)
        self.assertLess(result.poll_attempts, 10)


class TestResetCircuitBreaker(unittest.TestCase):
    def test_first_failure_opens_circuit_and_skips_next(self):
        args = _reset_args()
        with mock.patch.object(
            cli.usbreset, "soft_reset",
            return_value=reset.ResetResult(False, "pnputil", "denied"),
        ) as soft:
            first = cli._try_auto_reset(args, "\\\\.\\E:", "volume", 0, 1 << 20)
            second = cli._try_auto_reset(args, "\\\\.\\E:", "volume", 0, 1 << 20)
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(soft.call_count, 1, "熔断后不得再次调用 soft_reset")
        self.assertTrue(args._auto_reset_circuit_open)
        self.assertEqual(args._auto_reset_failures, 1)

    def test_limit_zero_keeps_trying(self):
        args = _reset_args(reset_fail_limit=0)
        with mock.patch.object(
            cli.usbreset, "soft_reset",
            return_value=reset.ResetResult(False, "pnputil", "denied"),
        ) as soft:
            cli._try_auto_reset(args, "\\\\.\\E:", "volume", 0, 1 << 20)
            cli._try_auto_reset(args, "\\\\.\\E:", "volume", 0, 1 << 20)
        self.assertEqual(soft.call_count, 2)
        self.assertFalse(getattr(args, "_auto_reset_circuit_open", False))

    def test_dismount_flag_is_passed_through(self):
        args = _reset_args(mountvol_reset=True)
        with mock.patch.object(
            cli.usbreset, "soft_reset",
            return_value=reset.ResetResult(False, "pnputil", "denied"),
        ) as soft:
            cli._try_auto_reset(args, "\\\\.\\E:", "volume", 0, 1 << 20)
        self.assertTrue(soft.call_args.kwargs["dismount_enabled"])

        args2 = _reset_args()
        with mock.patch.object(
            cli.usbreset, "soft_reset",
            return_value=reset.ResetResult(False, "pnputil", "denied"),
        ) as soft2:
            cli._try_auto_reset(args2, "\\\\.\\E:", "volume", 0, 1 << 20)
        self.assertFalse(soft2.call_args.kwargs["dismount_enabled"])


class TestResetStats(unittest.TestCase):
    def test_skipped_and_circuit_are_recorded(self):
        directory = work_dir("v101_stats")
        db = directory / "stats.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db) + suffix)
            if candidate.exists():
                candidate.unlink()
        store = Store(db)
        scan_id = store.create_scan("\\\\.\\E:", "volume", total_bytes=1024)
        cli._record_reset_stats(store, scan_id, 1, False, circuit_open=True)
        cli._record_reset_stats(store, scan_id, 0, False, skipped=True)
        stats = store.stats(scan_id)
        store.close()
        self.assertEqual(stats["auto_reset_attempts"], 1)
        self.assertEqual(stats["auto_reset_success"], 0)
        self.assertEqual(stats["auto_reset_skipped"], 1)
        self.assertEqual(stats["auto_reset_circuit_broken"], 1)


class TestManualPromptHint(unittest.TestCase):
    def test_prompt_mentions_disk_management_and_letter(self):
        err = io.StringIO()
        with mock.patch.object(cli, "_read_line_with_timeout", return_value="q"), \
             mock.patch.object(cli, "_can_prompt", return_value=True), \
             contextlib.redirect_stderr(err):
            result = cli._device_lost_prompt(
                3, 1024, timeout_s=10, letter="E"
            )
        text = err.getvalue()
        self.assertFalse(result)
        self.assertIn("磁盘管理", text)
        self.assertIn("E:", text)
        self.assertIn("分配盘符", text)


class TestLargeTargetGuard(unittest.TestCase):
    def test_small_target_passes_silently(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertTrue(cli._warn_large_target(100 << 30, ask=False))
        self.assertEqual(err.getvalue(), "")

    def test_huge_target_refused_non_interactive(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            allowed = cli._warn_large_target(
                200 << 30,
                args=SimpleNamespace(yes=False, allow_large=False),
                ask=False,
            )
        self.assertFalse(allowed)
        self.assertIn("目标容量较大", err.getvalue())
        self.assertIn("专业分区工具", err.getvalue())

    def test_allow_large_skips_prompt(self):
        args = SimpleNamespace(yes=False, allow_large=True)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(cli._warn_large_target(200 << 30, args=args, ask=False))

    def test_parser_flags(self):
        parser = cli.build_parser()
        args = parser.parse_args(
            ["scan", "--image", "x.img", "--allow-large", "--reset-fail-limit", "0",
             "--mountvol-reset"]
        )
        self.assertTrue(args.allow_large)
        self.assertEqual(args.reset_fail_limit, 0)
        self.assertTrue(args.mountvol_reset)
        resume = parser.parse_args(["resume", "1"])
        self.assertEqual(resume.reset_fail_limit, 1)
        self.assertFalse(resume.mountvol_reset)


class TestImageSpacePreflight(unittest.TestCase):
    def test_insufficient_space_is_rejected(self):
        directory = work_dir("v101_image_space")
        target = directory / "space.img"
        usage = SimpleNamespace(total=1 << 40, used=1 << 40, free=100 << 20)
        with mock.patch("resilientdisk.image.shutil.disk_usage", return_value=usage):
            with self.assertRaises(ImageError) as ctx:
                check_image_target(target, 2 << 30, source_kind="")
        message = str(ctx.exception)
        self.assertIn("剩余空间不足", message)
        self.assertIn("预期", message)
        self.assertFalse(target.exists(), "预检失败时不能创建镜像文件")


class TestGhostLetterHint(unittest.TestCase):
    """V1.0.1 补充：幽灵盘符一键修复提示与产物。"""

    def setUp(self):
        cli._GHOST_LETTER_HINT_SHOWN = False

    def tearDown(self):
        cli._GHOST_LETTER_HINT_SHOWN = False

    def test_hint_printed_once_with_bat_name(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli._print_ghost_letter_hint()
            cli._print_ghost_letter_hint()
        text = err.getvalue()
        self.assertEqual(text.count("fix_drive_letter.bat"), 1)
        self.assertIn("一键修复", text)

    def test_manual_prompt_includes_ghost_letter_hint(self):
        err = io.StringIO()
        with mock.patch.object(cli, "_read_line_with_timeout", return_value="q"), \
             mock.patch.object(cli, "_can_prompt", return_value=True), \
             contextlib.redirect_stderr(err):
            cli._device_lost_prompt(3, 1024, timeout_s=10, letter="E")
        self.assertIn("fix_drive_letter.bat", err.getvalue())

    def test_bat_file_ships_with_expected_commands(self):
        root = Path(__file__).resolve().parents[1]
        bat = root / "fix_drive_letter.bat"
        self.assertTrue(bat.is_file(), "fix_drive_letter.bat 必须位于项目根目录")
        raw = bat.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "bat 不能带 UTF-8 BOM")
        self.assertIn(b"\r\n", raw, "bat 使用 CRLF 换行")
        text = raw.decode("utf-8", errors="replace")
        for needle in ("net session", "mountvol /R", "automount scrub",
                       "automount disable", "automount enable", "pause",
                       "设备管理器", "清理完成"):
            self.assertIn(needle, text)

    def test_build_script_copies_bat_next_to_exe(self):
        root = Path(__file__).resolve().parents[1]
        build = (root / "build_exe.bat").read_text(encoding="utf-8", errors="replace")
        self.assertIn(
            'copy /y "fix_drive_letter.bat" "dist\\resilientdisk\\fix_drive_letter.bat"',
            build,
        )


if __name__ == "__main__":
    unittest.main()
