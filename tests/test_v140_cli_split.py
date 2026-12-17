"""V1.4.0 CLI 结构最小拆分护栏：注册表、façade 旧名字、共享可变状态、GUI 入口。"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import (
    cli,
    cli_commands,
    cli_dispatch,
    cli_parser,
    cli_support,
    cli_wizard,
    eventlog,
)
from resilientdisk.paths import PathResolver

from helpers import work_dir


EXPECTED_COMMANDS = {
    "devices", "volumes", "bind", "scan", "check", "resume", "surgical",
    "verify", "scans", "info", "files", "cluster", "compare", "report",
    "visualize", "doctor", "wizard",
}

MINIMAL_ARGV = {
    "devices": ["devices"],
    "volumes": ["volumes"],
    "bind": ["bind"],
    "scan": ["scan", "--image", "x.img"],
    "check": ["check", "--image", "x.img"],
    "resume": ["resume"],
    "surgical": ["surgical", "1"],
    "verify": ["verify", "1"],
    "scans": ["scans"],
    "info": ["info", "1"],
    "files": ["files", "1"],
    "cluster": ["cluster", "1"],
    "compare": ["compare", "1", "2"],
    "report": ["report", "1"],
    "visualize": ["visualize", "1"],
    "doctor": ["doctor"],
    "wizard": ["wizard"],
}


class TestCliSplitRegistry(unittest.TestCase):
    def test_dispatch_registry_covers_all_17_subcommands_without_gui(self):
        self.assertEqual(set(cli_dispatch.DISPATCH), EXPECTED_COMMANDS)
        self.assertEqual(len(cli_dispatch.DISPATCH), 17)
        for name, handler in cli_dispatch.DISPATCH.items():
            self.assertTrue(callable(handler), name)
        # 无参数入口 cmd_gui 不在子命令注册表里。
        self.assertNotIn("gui", cli_dispatch.DISPATCH)
        self.assertNotIn(cli.cmd_gui, cli_dispatch.DISPATCH.values())
        self.assertIs(cli.DISPATCH, cli_dispatch.DISPATCH)
        self.assertEqual(
            set(cli.READ_ONLY_COMMANDS), {"devices", "volumes", "doctor"}
        )

    def test_parser_args_func_compatible_for_all_17(self):
        parser = cli.build_parser()
        for name in sorted(EXPECTED_COMMANDS):
            with self.subTest(command=name):
                parsed = parser.parse_args(MINIMAL_ARGV[name])
                self.assertEqual(parsed.command, name)
                # 显式 DISPATCH 与 argparse set_defaults(func=...) 指向同一函数对象。
                self.assertIs(parsed.func, cli_dispatch.DISPATCH[name])
                handler_name = cli_dispatch.DISPATCH[name].__name__
                self.assertIs(getattr(cli, handler_name), cli_dispatch.DISPATCH[name])

    def test_facade_reexports_legacy_names_and_implementation_modules(self):
        legacy = (
            "build_parser", "cmd_devices", "cmd_volumes", "cmd_bind", "cmd_scan",
            "cmd_check", "cmd_resume", "cmd_surgical", "cmd_verify", "cmd_scans",
            "cmd_info", "cmd_files", "cmd_cluster", "cmd_compare", "cmd_report",
            "cmd_visualize", "cmd_doctor", "cmd_wizard", "cmd_gui",
            "_cmd_wizard_command", "_scan_config", "_check_config",
            "_try_auto_reset", "_wait_for_device", "_run_engine_interruptible",
            "_device_lost_prompt", "_open_path", "_log_scan_start",
            "_new_report_dir", "_resolve_report_dir", "_timestamp",
            "_run_final_surgical", "_try_auto_reset", "_reopen_after_remap",
            "_reopen_with_grace", "reopen_reader", "reopen_target",
            "usbreset", "winio", "device_watch", "PathResolver", "DataRootError",
        )
        for name in legacy:
            self.assertTrue(hasattr(cli, name), name)
        # 位置：实现已真正移动到各模块，façade 只是重导出。
        self.assertIs(cli.build_parser, cli_parser.build_parser)
        self.assertEqual(cli.build_parser.__module__, "resilientdisk.cli_parser")
        self.assertEqual(cli.cmd_scan.__module__, "resilientdisk.cli_commands")
        self.assertEqual(cli.cmd_check.__module__, "resilientdisk.cli_commands")
        self.assertEqual(cli.cmd_wizard.__module__, "resilientdisk.cli_wizard")
        self.assertEqual(cli._wizard_body.__module__, "resilientdisk.cli_wizard")
        self.assertEqual(cli._scan_config.__module__, "resilientdisk.cli_support")
        self.assertEqual(cli._try_auto_reset.__module__, "resilientdisk.cli_support")
        self.assertEqual(cli.main.__module__, "resilientdisk.cli")
        for name in cli_support.__all__:
            self.assertIs(getattr(cli, name), getattr(cli_support, name), name)
        for name in cli_commands.__all__:
            self.assertIs(getattr(cli, name), getattr(cli_commands, name), name)
        for name in cli_wizard.__all__:
            self.assertIs(getattr(cli, name), getattr(cli_wizard, name), name)
        # 旧测试/GUI 直接引用的模块别名仍是同一对象（patch 嵌套属性继续生效）。
        self.assertIs(cli.usbreset, cli_support.usbreset)
        self.assertIs(cli.winio, cli_support.winio)
        self.assertIs(cli.time, cli_support.time)

    def test_shared_state_read_write_through_facade(self):
        saved = {
            name: getattr(cli_support, name)
            for name in (
                "_LAST_SCAN_ID", "_LAST_REPORT_DIR", "_GHOST_LETTER_HINT_SHOWN",
                "_MOUNTVOL_SCRUB_DONE", "_LEGACY_DB_HINT_SHOWN",
            )
        }
        try:
            sentinel_dir = work_dir("v140_split") / "report_dir"
            cli._LAST_SCAN_ID = 123
            cli._LAST_REPORT_DIR = sentinel_dir
            cli._GHOST_LETTER_HINT_SHOWN = True
            cli._MOUNTVOL_SCRUB_DONE = True
            cli._LEGACY_DB_HINT_SHOWN = True
            self.assertEqual(cli_support._LAST_SCAN_ID, 123)
            self.assertEqual(cli_support._LAST_REPORT_DIR, sentinel_dir)
            self.assertIs(cli_support._GHOST_LETTER_HINT_SHOWN, True)
            self.assertIs(cli_support._MOUNTVOL_SCRUB_DONE, True)
            self.assertIs(cli_support._LEGACY_DB_HINT_SHOWN, True)
            # 反向：实现模块改写状态后，旧入口立即读到新值。
            cli_support._LAST_SCAN_ID = 456
            cli_support._LAST_REPORT_DIR = Path("other_report")
            self.assertEqual(cli._LAST_SCAN_ID, 456)
            self.assertEqual(cli._LAST_REPORT_DIR, Path("other_report"))
        finally:
            for name, value in saved.items():
                setattr(cli, name, value)

    def test_monkeypatch_through_facade_reaches_implementation(self):
        with mock.patch.object(cli, "_can_prompt", return_value=False) as fake:
            self.assertIs(cli_support._can_prompt, fake)
            self.assertIs(cli_commands._can_prompt, fake)
            self.assertIs(cli_wizard._can_prompt, fake)
            self.assertIs(cli._can_prompt, fake)
        self.assertIsNot(cli_support._can_prompt, fake)
        # 旧测试同时 patch cli.reopen_reader / cli._read_line_with_timeout 的写法保持有效。
        with mock.patch.object(cli, "reopen_reader", return_value="reader") as reopen:
            self.assertIs(cli_support.reopen_reader, reopen)
            self.assertIs(cli_commands.reopen_reader, reopen)
        with mock.patch.object(cli, "_read_line_with_timeout", return_value="q") as read:
            self.assertIs(cli_support._read_line_with_timeout, read)
            self.assertFalse(cli._device_lost_prompt(3, 1024))


class TestCliSplitGuiState(unittest.TestCase):
    def setUp(self):
        self.case = work_dir("v140_split") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(
            os.environ,
            {
                "RESILIENTDISK_DATA": "",
                "RESILIENTDISK_LOG_DIR": "",
                "LOCALAPPDATA": str(self.case / "localappdata"),
            },
        )
        self._env.start()
        eventlog.shutdown()
        self._saved_state = {
            name: getattr(cli_support, name)
            for name in ("_LAST_SCAN_ID", "_LAST_REPORT_DIR", "_LEGACY_DB_HINT_SHOWN")
        }
        cli_support._LEGACY_DB_HINT_SHOWN = False

    def tearDown(self):
        eventlog.shutdown()
        for name, value in self._saved_state.items():
            setattr(cli_support, name, value)
        self._env.stop()

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_check_sets_gui_visible_last_report_dir_and_plan_only_clears_state(self):
        root = self.case / "data_root"
        image = self.case / "check.img"
        image.write_bytes(b"\x00" * (1 << 20))
        code, _stdout, stderr = self._run([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--data-dir", str(root),
        ])
        self.assertEqual(code, 0, stderr)
        report_dir = cli._LAST_REPORT_DIR
        self.assertIsNotNone(report_dir)
        self.assertEqual(report_dir, cli_support._LAST_REPORT_DIR)
        self.assertTrue(Path(report_dir).is_relative_to(root.resolve()))
        self.assertEqual(cli._LAST_SCAN_ID, 1)
        self.assertEqual(cli_support._LAST_SCAN_ID, 1)
        # GUI 工作线程结束后读取 cli._LAST_REPORT_DIR 的旧入口仍有效。
        self.assertEqual(getattr(cli, "_LAST_REPORT_DIR"), report_dir)

        # plan-only 仍在 cmd_scan 开头清空两个状态（老行为）。
        cli._LAST_SCAN_ID = 99
        cli._LAST_REPORT_DIR = Path("stale")
        code, _stdout, stderr = self._run([
            "scan", "--image", str(image), "--no-fs", "--plan-only",
            "--data-dir", str(root),
        ])
        self.assertEqual(code, 0, stderr)
        self.assertIsNone(cli._LAST_SCAN_ID)
        self.assertIsNone(cli._LAST_REPORT_DIR)
        self.assertIsNone(cli_support._LAST_SCAN_ID)
        self.assertIsNone(cli_support._LAST_REPORT_DIR)

    def test_wizard_last_scan_id_entry_still_shared_with_facade(self):
        volumes = [
            {
                "letter": "G", "root": "G:\\", "filesystem": "exFAT",
                "total_bytes": 1 << 20, "label": "TEST", "drive_type": "可移动",
            }
        ]
        calls = []

        def fake_main(argv):
            calls.append(list(argv))
            if argv[0] == "scan":
                cli._LAST_SCAN_ID = 42
            return 0

        out = io.StringIO()
        with mock.patch.object(cli.winio, "IS_WINDOWS", True), \
             mock.patch.object(cli.winio, "is_admin", return_value=True), \
             mock.patch.object(cli.winio, "list_volumes", return_value=volumes), \
             mock.patch("builtins.input", side_effect=["G", "2", "y"]), \
             mock.patch.object(cli, "main", side_effect=fake_main), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.cmd_wizard()
        self.assertEqual(code, 0)
        self.assertEqual(cli._LAST_SCAN_ID, 42)
        self.assertEqual(cli_support._LAST_SCAN_ID, 42)
        self.assertEqual(calls[0], ["scan", "--volume", "G", "--yes"])
        self.assertEqual(calls[1], ["visualize", "42", "--no-open"])

    def test_no_arg_main_still_calls_cmd_gui(self):
        with mock.patch.object(cli, "cmd_gui", return_value=0) as gui_entry:
            self.assertEqual(cli.main([]), 0)
        gui_entry.assert_called_once()
        with mock.patch.object(cli, "cmd_gui", return_value=9) as gui_entry:
            self.assertEqual(cli.main([]), 9)
        gui_entry.assert_called_once()


if __name__ == "__main__":
    unittest.main()
