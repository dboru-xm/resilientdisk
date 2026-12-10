import contextlib
import io
import signal
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import resilientdisk.cli as cli
from resilientdisk.scan import DeviceLost, Plan, ScanControl

from helpers import work_dir


class TestDevicePrompt(unittest.TestCase):
    def test_enter_retries_then_q_exits(self):
        with mock.patch("builtins.input", side_effect=["", "q"]):
            self.assertTrue(cli._device_lost_prompt(3, 1024))
            self.assertFalse(cli._device_lost_prompt(3, 1024))

    def test_wait_for_device_reopens_after_failure(self):
        reader = mock.Mock()
        args = SimpleNamespace(timeout=5)
        with mock.patch.object(cli, "_can_prompt", return_value=True), \
             mock.patch("builtins.input", side_effect=["", "", "q"]), \
             mock.patch.object(
                 cli, "reopen_reader", side_effect=[OSError("盘符不存在"), reader]
             ):
            result = cli._wait_for_device(args, "\\\\.\\G:", "volume", 0, 1024)
        self.assertIs(result, reader)

    def test_wait_for_device_non_tty_returns_none(self):
        with mock.patch.object(cli, "_can_prompt", return_value=False), \
             mock.patch.object(cli, "reopen_reader") as reopen:
            self.assertIsNone(cli._wait_for_device(SimpleNamespace(timeout=5), "x", "image", 0, 0))
        reopen.assert_not_called()


class TestAutoOpen(unittest.TestCase):
    def test_non_tty_does_not_call_startfile(self):
        with mock.patch.object(cli.os, "name", "nt"), \
             mock.patch.object(cli.sys, "stdout", mock.Mock(isatty=lambda: False)), \
             mock.patch("os.startfile", create=True) as startfile, \
             contextlib.redirect_stderr(io.StringIO()):
            cli._open_path(Path(work_dir("control") / "report.html"))
        startfile.assert_not_called()

    def test_no_open_flag_skips(self):
        args = SimpleNamespace(no_open=True)
        with mock.patch.object(cli.os, "name", "nt"), \
             mock.patch.object(cli.sys, "stdout", mock.Mock(isatty=lambda: True)), \
             mock.patch("os.startfile", create=True) as startfile, \
             contextlib.redirect_stderr(io.StringIO()):
            cli._open_path(Path("x"), args)
        startfile.assert_not_called()


class TestInterruptibleRunner(unittest.TestCase):
    def test_worker_error_propagates(self):
        class FakeEngine:
            control = ScanControl()
            image = None

            def run(self, plan):
                raise DeviceLost(0, "掉线")

        with self.assertRaises(DeviceLost):
            cli._run_engine_interruptible(FakeEngine(), Plan())

    def test_worker_result_returned(self):
        class FakeEngine:
            control = ScanControl()
            image = None

            def run(self, plan, **kwargs):
                return {"status": "done", "kwargs": kwargs}

        stats = cli._run_engine_interruptible(
            FakeEngine(), Plan(), resume_region=2, resume_offset=4096
        )
        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats["kwargs"]["resume_region"], 2)

    def test_ctrl_c_requests_stop_and_waits(self):
        class StoppableEngine:
            def __init__(self):
                self.control = ScanControl()
                self.image = None

            def run(self, plan):
                deadline = time.monotonic() + 5
                while not self.control.stopped and time.monotonic() < deadline:
                    time.sleep(0.01)
                if not self.control.stopped:
                    raise AssertionError("没有收到停止信号")
                return {"status": "paused"}

        engine = StoppableEngine()
        timer = threading.Timer(0.5, signal.raise_signal, (signal.SIGINT,))
        timer.start()
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                stats = cli._run_engine_interruptible(engine, Plan())
        finally:
            timer.cancel()
        self.assertEqual(stats["status"], "paused")


if __name__ == "__main__":
    unittest.main()
