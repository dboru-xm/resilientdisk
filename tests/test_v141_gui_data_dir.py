"""V1.4.1 GUI 数据根目录选择/新建逻辑与源盘只读护栏测试（纯逻辑，不创建 Tk 窗口）。"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, eventlog, gui, presets
from resilientdisk.paths import PathResolver

from helpers import work_dir


class FakeVar:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class TestGuiDataDirectoryLogic(unittest.TestCase):
    def setUp(self):
        self.case = work_dir("v141_gui") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(
            os.environ, {"RESILIENTDISK_DATA": "", "RESILIENTDISK_LOG_DIR": ""}
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def test_job_argv_without_data_dir_keeps_v140_shape(self):
        self.assertEqual(
            gui.job_argv_for(presets.STANDARD_CHECK, "G", False),
            ["check", "G:", "--yes", "--no-open"],
        )
        self.assertEqual(
            gui.job_argv_for(presets.QUICK_CHECK, "G:", False),
            ["check", "G:", "--quick", "--yes", "--no-open"],
        )
        self.assertEqual(
            gui.job_argv_for(presets.CONSERVATIVE_SCAN, "G", False),
            ["scan", "--volume", "G:", "--conservative", "--yes", "--no-open"],
        )

    def test_job_argv_adds_data_dir_for_check_and_scan(self):
        root = str(self.case / "data_root")
        check_argv = gui.job_argv_for(
            presets.STANDARD_CHECK, "G", False, data_dir=root
        )
        self.assertEqual(
            check_argv,
            ["check", "G:", "--data-dir", root, "--yes", "--no-open"],
        )
        scan_argv = gui.job_argv_for(
            presets.GENTLE_RESCUE, "G", True, "D:\\rescue\\g.img", data_dir=root
        )
        self.assertEqual(scan_argv[scan_argv.index("--data-dir") + 1], root)
        self.assertEqual(scan_argv[-2:], ["--yes", "--no-open"])
        # GUI 生成的参数必须仍能被 CLI parser 接受（data_dir 参数位置不破坏其他选项）。
        parsed = cli.build_parser().parse_args(check_argv)
        self.assertEqual(parsed.data_dir, root)
        self.assertEqual(parsed.command, "check")
        parsed_scan = cli.build_parser().parse_args(scan_argv)
        self.assertEqual(parsed_scan.data_dir, root)
        self.assertEqual(parsed_scan.make_image, "D:\\rescue\\g.img")

    def test_default_image_and_report_paths_follow_selected_root(self):
        root = self.case / "selected_root"
        image = gui.default_image_path("20261217_200000", data_root=root)
        self.assertEqual(
            Path(image),
            root.resolve() / "ResilientDisk_Images" / "rescue_20261217_200000.img",
        )
        report = gui.default_report_dir(
            prefix="check", timestamp="20261217_200000", data_root=root
        )
        self.assertEqual(
            Path(report),
            root.resolve() / "ResilientDisk_Reports" / "check_20261217_200000",
        )
        self.assertFalse((root / "ResilientDisk_Images").exists())
        self.assertFalse((root / "ResilientDisk_Reports").exists())

    def test_validate_data_dir_rejects_empty_source_drive_and_file(self):
        with self.assertRaises(ValueError) as caught:
            gui.validate_data_dir("", "G")
        self.assertIn("请填写数据目录", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            gui.validate_data_dir(r"G:\ResilientDisk_Data", "G")
        self.assertIn("源盘 G:", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            gui.validate_data_dir(r"H:\ResilientDisk_Data", "H:")
        self.assertIn("源盘 H:", str(caught.exception))
        a_file = self.case / "not_a_dir.txt"
        a_file.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            gui.validate_data_dir(str(a_file), "G")
        self.assertIn("不是文件夹", str(caught.exception))
        safe = str(self.case / "safe_root")
        self.assertEqual(gui.validate_data_dir(safe, "G"), safe)
        self.assertEqual(gui.validate_data_dir(safe), safe)

    def test_validate_data_dir_does_not_create_or_write(self):
        root = self.case / "not_created_yet"
        self.assertEqual(gui.validate_data_dir(str(root), "G"), str(root))
        self.assertFalse(root.exists())

    def _fake_app(self, data_root: str):
        app = object.__new__(gui._WizardApp)
        app.root = object()
        app._busy = False
        app.volumes = [
            {"letter": "G", "root": "G:\\", "filesystem": "exFAT", "total_bytes": 1 << 20}
        ]
        app.volume_combo = SimpleNamespace(current=lambda: 0)
        app.data_root_var = FakeVar(data_root)
        app.image_var = FakeVar(False)
        app.image_path_var = FakeVar(str(self.case / "unused.img"))
        app.preset = presets.STANDARD_CHECK
        return app

    def test_new_data_dir_button_creates_directory_and_updates_entry(self):
        parent = self.case / "existing_parent"
        parent.mkdir()
        new_root = parent / "new_data_root"
        app = self._fake_app(str(parent))
        with mock.patch(
            "tkinter.simpledialog.askstring", return_value=str(new_root)
        ), mock.patch.object(gui, "messagebox", mock.Mock()):
            app._new_data_dir()
        self.assertEqual(app.data_root_var.get(), str(new_root.resolve()))
        for directory in (
            new_root,
            new_root / "logs",
            new_root / "ResilientDisk_Reports",
            new_root / "ResilientDisk_Images",
            new_root / "scans",
        ):
            self.assertTrue(directory.is_dir(), directory)
        self.assertFalse((new_root / "resilientdisk.db").exists())

    def test_start_passes_selected_data_dir_to_cli_job(self):
        root = self.case / "fresh_root"
        app = self._fake_app(str(root))
        app._start_job = mock.Mock()
        with mock.patch.object(gui.winio, "is_admin", return_value=True), mock.patch.object(
            gui, "messagebox", mock.Mock()
        ):
            app._start()
        self.assertTrue(root.is_dir())
        app._start_job.assert_called_once()
        argv, _title = app._start_job.call_args.args
        self.assertEqual(argv[argv.index("--data-dir") + 1], str(root.resolve()))
        self.assertEqual(argv[0], "check")
        self.assertEqual(app.data_root_var.get(), str(root.resolve()))

    def test_start_rejects_data_root_on_source_drive_before_creating(self):
        app = self._fake_app(r"G:\ResilientDisk_Data_ShouldNotExist")
        app._start_job = mock.Mock()
        with mock.patch.object(gui.winio, "is_admin", return_value=True), mock.patch.object(
            gui, "messagebox", mock.Mock()
        ) as box:
            app._start()
        app._start_job.assert_not_called()
        box.showwarning.assert_called_once()
        self.assertIn("源盘 G:", box.showwarning.call_args.args[1])
        self.assertFalse(Path(r"G:\ResilientDisk_Data_ShouldNotExist").exists())


class TestCliDataRootSourceGuard(unittest.TestCase):
    def test_source_letter_helper_scope(self):
        self.assertEqual(
            cli._source_volume_letter_for_command("scan", SimpleNamespace(volume="G:")), "G"
        )
        self.assertEqual(
            cli._source_volume_letter_for_command("check", SimpleNamespace(volume="H")), "H"
        )
        self.assertEqual(
            cli._source_volume_letter_for_command("bind", SimpleNamespace(volume="E:")), "E"
        )
        self.assertEqual(
            cli._source_volume_letter_for_command("resume", SimpleNamespace(volume="H:")), ""
        )
        self.assertEqual(
            cli._source_volume_letter_for_command("scan", SimpleNamespace(volume=None)), ""
        )

    def test_cli_rejects_data_root_on_source_drive_before_writable_probe(self):
        eventlog.shutdown()
        cases = (
            ["scan", "--volume", "R", "--no-fs", "--plan-only"],
            ["check", "R:", "--yes", "--no-open"],
            ["bind", "--volume", "R"],
        )
        for base in cases:
            with self.subTest(command=base[0]):
                argv = base + ["--data-dir", r"R:\rd_v141_should_not_be_created"]
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(
                    PathResolver,
                    "ensure_writable",
                    side_effect=AssertionError("source-drive guard must run before ensure_writable"),
                ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(argv)
                self.assertEqual(code, 2)
                self.assertIn("不能位于待操作的源盘 R:", err.getvalue())
                self.assertIn("--data-dir", err.getvalue())
        self.assertFalse(Path(r"R:\rd_v141_should_not_be_created").exists())
        eventlog.shutdown()


if __name__ == "__main__":
    unittest.main()
