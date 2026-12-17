"""V1.4.0 可携带数据根目录（PathResolver）单元测试 + CLI/GUI 集成测试。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, eventlog, gui, paths
from resilientdisk.paths import DataRootError, PathResolver
from resilientdisk.store import Store

from helpers import work_dir


class _EnvCase(unittest.TestCase):
    def setUp(self):
        self.case = work_dir("v140_paths") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self.localappdata = self.case / "localappdata"
        self.localappdata.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(
            os.environ,
            {
                "RESILIENTDISK_DATA": "",
                "RESILIENTDISK_LOG_DIR": "",
                "LOCALAPPDATA": str(self.localappdata),
            },
        )
        self._env.start()
        self._old_hint = getattr(cli, "_LEGACY_DB_HINT_SHOWN", False)
        if hasattr(cli, "_LEGACY_DB_HINT_SHOWN"):
            cli._LEGACY_DB_HINT_SHOWN = False
        eventlog.shutdown()

    def tearDown(self):
        eventlog.shutdown()
        if hasattr(cli, "_LEGACY_DB_HINT_SHOWN"):
            cli._LEGACY_DB_HINT_SHOWN = self._old_hint
        self._env.stop()

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _run_exit(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                cli.main(argv)
        return int(caught.exception.code or 0), out.getvalue(), err.getvalue()


class TestPathResolver(_EnvCase):
    def test_source_default_root_is_cwd_and_all_paths_under_root(self):
        source = self.case / "source_cwd"
        source.mkdir()
        previous = Path.cwd()
        try:
            os.chdir(source)
            with mock.patch.object(paths.sys, "frozen", False, create=True):
                resolver = PathResolver.resolve(env={})
        finally:
            os.chdir(previous)
        self.assertEqual(resolver.root, source.resolve())
        self.assertEqual(resolver.root_source, "default")
        self.assertEqual(resolver.db_path, resolver.root / "resilientdisk.db")
        self.assertEqual(resolver.data_dir, resolver.root)
        self.assertEqual(resolver.scans_dir, resolver.root / "scans")
        self.assertEqual(resolver.reports_dir, resolver.root / "ResilientDisk_Reports")
        self.assertEqual(resolver.images_dir, resolver.root / "ResilientDisk_Images")
        self.assertEqual(resolver.logs_dir, resolver.root / "logs")
        self.assertEqual(
            resolver.plan_path(7), resolver.root / "scans" / "7" / "plan.jsonl"
        )
        for path in (
            resolver.db_path,
            resolver.scans_dir,
            resolver.reports_dir,
            resolver.images_dir,
            resolver.logs_dir,
        ):
            self.assertTrue(path.is_relative_to(resolver.root), path)

    def test_frozen_default_root_is_exe_directory_even_if_cwd_differs(self):
        exe = self.case / "pkg" / "resilientdisk.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        other_cwd = self.case / "other_cwd"
        other_cwd.mkdir()
        previous = Path.cwd()
        try:
            os.chdir(other_cwd)
            with mock.patch.object(paths.sys, "frozen", True, create=True), mock.patch.object(
                paths.sys, "executable", str(exe)
            ):
                self.assertEqual(paths.default_data_root(), exe.parent.resolve())
                resolver = PathResolver.resolve(env={})
        finally:
            os.chdir(previous)
        self.assertEqual(resolver.root, exe.parent.resolve())
        self.assertNotEqual(resolver.root, other_cwd.resolve())
        self.assertEqual(resolver.db_path, resolver.root / "resilientdisk.db")
        for path in (
            resolver.scans_dir,
            resolver.reports_dir,
            resolver.images_dir,
            resolver.logs_dir,
        ):
            self.assertTrue(path.is_relative_to(resolver.root), path)

    def test_priority_cli_data_dir_over_env_over_default(self):
        cli_dir = self.case / "cli_root"
        env_dir = self.case / "env_root"
        default = self.case / "cwd_root"
        args = SimpleNamespace(data_dir=str(cli_dir), db=None, output_dir=None)
        resolver = PathResolver.resolve(
            args, env={paths.ENV_DATA: str(env_dir)}, cwd=default
        )
        self.assertEqual(resolver.root, cli_dir.resolve())
        self.assertEqual(resolver.root_source, "cli")
        env_resolver = PathResolver.resolve(
            SimpleNamespace(data_dir=None, db=None, output_dir=None),
            env={paths.ENV_DATA: str(env_dir)},
            cwd=default,
        )
        self.assertEqual(env_resolver.root, env_dir.resolve())
        self.assertEqual(env_resolver.root_source, "env")
        default_resolver = PathResolver.resolve(env={}, frozen=False, cwd=default)
        self.assertEqual(default_resolver.root, default.resolve())
        self.assertEqual(default_resolver.root_source, "default")

    def test_db_override_keeps_parent_as_data_dir(self):
        root = self.case / "root"
        db_dir = self.case / "old_db_dir"
        db = db_dir / "custom.db"
        resolver = PathResolver.resolve(
            SimpleNamespace(
                data_dir=str(root), db=str(db), output_dir=None
            ),
            env={},
            cwd=self.case,
        )
        self.assertTrue(resolver.db_overridden)
        self.assertEqual(resolver.root, root.resolve())
        self.assertEqual(resolver.db_path, db.resolve())
        self.assertEqual(resolver.data_dir, db_dir.resolve())
        self.assertEqual(resolver.scans_dir, db_dir.resolve() / "scans")
        self.assertEqual(resolver.plan_path(1), db_dir.resolve() / "scans" / "1" / "plan.jsonl")
        # --db only overrides DB + plans(data_dir); reports/images/logs still use root.
        self.assertEqual(resolver.reports_dir, root.resolve() / "ResilientDisk_Reports")
        self.assertEqual(resolver.images_dir, root.resolve() / "ResilientDisk_Images")
        self.assertEqual(resolver.logs_dir, root.resolve() / "logs")

    def test_output_dir_and_log_env_overrides(self):
        root = self.case / "root"
        out = self.case / "single_out"
        logs = self.case / "custom_logs"
        resolver = PathResolver.resolve(
            SimpleNamespace(data_dir=str(root), db=None, output_dir=str(out)),
            env={paths.ENV_LOG_DIR: str(logs)},
        )
        self.assertEqual(resolver.output_dir, out.resolve())
        self.assertEqual(resolver.logs_dir, logs.resolve())
        self.assertTrue(resolver.log_overridden)
        # 单次报告覆盖与日志覆盖不改变其他默认路径。
        self.assertEqual(resolver.reports_dir, root.resolve() / "ResilientDisk_Reports")
        self.assertEqual(resolver.images_dir, root.resolve() / "ResilientDisk_Images")
        self.assertEqual(resolver.db_path, root.resolve() / "resilientdisk.db")
        plain = PathResolver.resolve(
            SimpleNamespace(data_dir=str(root), db=None, output_dir=None), env={}
        )
        self.assertEqual(plain.logs_dir, root.resolve() / "logs")
        self.assertFalse(plain.log_overridden)

    def test_ensure_writable_creates_layout_and_reports_unwritable(self):
        root = self.case / "writable_root"
        resolver = PathResolver.resolve(
            SimpleNamespace(data_dir=str(root), db=None, output_dir=None), env={}
        ).ensure_writable()
        self.assertEqual(resolver.root, root.resolve())
        for directory in (
            root,
            root / "scans",
            root / "ResilientDisk_Reports",
            root / "ResilientDisk_Images",
            root / "logs",
        ):
            self.assertTrue(directory.is_dir(), directory)
        self.assertEqual(list(root.glob(".resilientdisk_write_test_*")), [])

        bad_root = self.case / "unwritable_root"
        bad_root.mkdir()
        bad = PathResolver.resolve(
            SimpleNamespace(data_dir=str(bad_root), db=None, output_dir=None), env={}
        )
        with mock.patch.object(
            paths, "_probe_writable_directory", side_effect=PermissionError("denied")
        ):
            with self.assertRaises(DataRootError) as caught:
                bad.ensure_writable()
        self.assertIn("--data-dir", str(caught.exception))
        self.assertEqual(list(bad_root.iterdir()), [])

    def test_legacy_hint_text_does_not_open_or_modify_old_db(self):
        old_dir = self.localappdata / "ResilientDisk"
        old_dir.mkdir(parents=True)
        old_db = old_dir / "resilientdisk.db"
        old_db.write_bytes(b"not-even-sqlite")
        new_root = self.case / "new_root"
        resolver = PathResolver.resolve(
            SimpleNamespace(data_dir=str(new_root), db=None, output_dir=None), env={}
        )
        text = resolver.legacy_db_hint_text()
        self.assertIn(str(old_db), text)
        self.assertIn("--data-dir", text)
        self.assertIn("--db", text)
        # 只是存在性提示，不读/不改旧文件、也不在新位置创建任何东西。
        self.assertEqual(old_db.read_bytes(), b"not-even-sqlite")
        self.assertFalse(new_root.exists())
        (new_root).mkdir(parents=True)
        (new_root / "resilientdisk.db").write_bytes(b"")
        self.assertEqual(resolver.legacy_db_hint_text(), "")
        # --db 显式覆盖时不做旧 AppData 提示。
        overridden = PathResolver.resolve(
            SimpleNamespace(
                data_dir=str(new_root), db=str(self.case / "x.db"), output_dir=None
            ),
            env={},
        )
        self.assertEqual(overridden.legacy_db_hint_text(), "")


class TestCliDataRootIntegration(_EnvCase):
    def _make_image(self, name="source.img", size=1 << 20) -> Path:
        image = self.case / name
        image.write_bytes(b"\x00" * size)
        return image

    def test_version_and_help_do_not_write_or_require_writable_root(self):
        never = self.case / "never_created"
        code, stdout, stderr = self._run_exit(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("ResilientDisk", stdout + stderr)
        code, _out, _err = self._run_exit(["--data-dir", str(never), "--version"])
        self.assertEqual(code, 0)
        code, _out, err = self._run_exit(["check", "--data-dir", str(never), "--help"])
        self.assertEqual(code, 0, err)
        code, _out, err = self._run_exit(["scan", "--data-dir", str(never), "--help"])
        self.assertEqual(code, 0, err)
        self.assertFalse(never.exists(), "--version/--help 不得创建数据根目录")

    def test_readonly_root_exits_2_with_data_dir_hint(self):
        image = self._make_image()
        root = self.case / "readonly_root"
        root.mkdir()
        argv = [
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--data-dir", str(root),
        ]
        with mock.patch.object(
            paths, "_probe_writable_directory", side_effect=PermissionError("denied")
        ):
            code, _out, err = self._run(argv)
        self.assertEqual(code, 2)
        self.assertIn("请用 --data-dir 指定可写目录", err)
        self.assertEqual(list(root.iterdir()), [], "提前失败不得落 DB/报告/镜像/日志")
        # 模拟目录是一个普通文件（无法作为根目录）同样应尽早退出 2 并给提示。
        not_a_dir = self.case / "not_a_dir"
        not_a_dir.write_text("x", encoding="utf-8")
        code, _out, err = self._run([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--data-dir", str(not_a_dir),
        ])
        self.assertEqual(code, 2)
        self.assertIn("请用 --data-dir 指定可写目录", err)

    def test_check_persists_db_plan_reports_images_logs_under_data_dir(self):
        image = self._make_image()
        root = self.case / "root"
        env_root = self.case / "env_root_should_lose"
        other_cwd = self.case / "other_cwd"
        other_cwd.mkdir()
        with mock.patch.dict(os.environ, {"RESILIENTDISK_DATA": str(env_root)}):
            previous = Path.cwd()
            try:
                os.chdir(other_cwd)
                code, stdout, stderr = self._run([
                    "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
                    "--data-dir", str(root),
                ])
            finally:
                os.chdir(previous)
        self.assertEqual(code, 0, stderr)
        self.assertIn("结论: 健康", stdout)
        self.assertTrue((root / "resilientdisk.db").is_file())
        self.assertTrue((root / "scans" / "1" / "plan.jsonl").is_file())
        report_dirs = list((root / "ResilientDisk_Reports").glob("check_*"))
        self.assertEqual(len(report_dirs), 1)
        self.assertTrue((report_dirs[0] / "check-1-report.json").is_file())
        self.assertTrue((report_dirs[0] / "check-1-report.md").is_file())
        self.assertTrue((root / "logs").is_dir())
        self.assertTrue(list((root / "logs").glob("resilientdisk_*.log")))
        self.assertTrue((root / "ResilientDisk_Images").is_dir())
        # --data-dir 优先于 RESILIENTDISK_DATA；CWD 不落盘。
        self.assertFalse(env_root.exists())
        for name in (
            "resilientdisk.db", "ResilientDisk_Reports", "ResilientDisk_Images", "logs",
        ):
            self.assertFalse((other_cwd / name).exists(), name)
        payload = json.loads(
            (report_dirs[0] / "check-1-report.json").read_text(encoding="utf-8")
        )
        self.assertEqual(payload["report_type"], "check")
        self.assertEqual(payload["scan"]["status"], "done")
        store = Store(root / "resilientdisk.db")
        try:
            row = store.get_scan(1)
            config = json.loads(row["config_json"])
            report_from_db = Path(config["report_dir"])
            self.assertTrue(report_from_db.is_relative_to(root.resolve()), report_from_db)
            self.assertEqual(report_from_db, report_dirs[0].resolve())
            self.assertEqual(row["plan_path"], "scans\\1\\plan.jsonl")
        finally:
            store.close()

    def test_db_and_output_dir_overrides_remain_compatible(self):
        image = self._make_image()
        root = self.case / "root"
        db_dir = self.case / "legacy_db_dir"
        db = db_dir / "legacy.db"
        out = self.case / "single_out"
        code, _stdout, stderr = self._run([
            "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
            "--data-dir", str(root), "--db", str(db), "--output-dir", str(out),
        ])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(db.is_file())
        self.assertTrue((db_dir / "scans" / "1" / "plan.jsonl").is_file())
        self.assertEqual(
            sorted(p.name for p in out.iterdir()),
            ["check-1-report.json", "check-1-report.md"],
        )
        self.assertTrue(list((root / "logs").glob("resilientdisk_*.log")))
        self.assertFalse((root / "resilientdisk.db").exists())
        self.assertFalse((root / "scans" / "1").exists())
        self.assertEqual(list((root / "ResilientDisk_Reports").glob("check_*")), [])

    def test_log_dir_env_override_remains_compatible(self):
        image = self._make_image()
        root = self.case / "root"
        custom_logs = self.case / "custom_logs"
        with mock.patch.dict(
            os.environ, {"RESILIENTDISK_LOG_DIR": str(custom_logs)}
        ):
            code, _stdout, stderr = self._run([
                "check", "--image", str(image), "--no-fs", "--yes", "--no-open",
                "--data-dir", str(root),
            ])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(list(custom_logs.glob("resilientdisk_*.log")))
        self.assertFalse((root / "logs").exists())
        self.assertTrue((root / "resilientdisk.db").is_file())

    def test_legacy_appdata_db_not_auto_merged_and_hint_once(self):
        old_dir = self.localappdata / "ResilientDisk"
        old_dir.mkdir(parents=True)
        old_store = Store(old_dir / "resilientdisk.db")
        try:
            old_store.create_scan("LEGACY_TARGET", "image", total_bytes=1)
        finally:
            old_store.close()
        new_root = self.case / "new_root"
        code, stdout, stderr = self._run(["scans", "--data-dir", str(new_root)])
        self.assertEqual(code, 0, stderr)
        self.assertNotIn("LEGACY_TARGET", stdout + stderr)
        self.assertIn(str(old_dir / "resilientdisk.db"), stderr)
        self.assertIn("不会自动迁移或合并", stderr)
        self.assertIn("--data-dir", stderr)
        new_store = Store(new_root / "resilientdisk.db")
        try:
            self.assertEqual(new_store.list_scans(), [])
        finally:
            new_store.close()
        # 同一进程第二次不再重复提示（旧库仍不会被自动读取/合并）。
        code, stdout2, stderr2 = self._run(["scans", "--data-dir", str(new_root)])
        self.assertEqual(code, 0, stderr2)
        self.assertNotIn(str(old_dir), stderr2)
        self.assertNotIn("LEGACY_TARGET", stdout2 + stderr2)

    def test_gui_default_paths_follow_resolver_env_not_cwd(self):
        root = self.case / "gui_root"
        other_cwd = self.case / "other_cwd"
        other_cwd.mkdir()
        with mock.patch.dict(os.environ, {"RESILIENTDISK_DATA": str(root)}):
            previous = Path.cwd()
            try:
                os.chdir(other_cwd)
                image = gui.default_image_path("20261217_120000")
                report = gui.default_report_dir(
                    prefix="check", timestamp="20261217_120000"
                )
                with mock.patch.object(cli, "_timestamp", return_value="20261217_120000"):
                    cli_report = cli._new_report_dir(prefix="check")
            finally:
                os.chdir(previous)
        self.assertEqual(
            Path(image),
            root.resolve() / "ResilientDisk_Images" / "rescue_20261217_120000.img",
        )
        self.assertEqual(
            Path(report),
            root.resolve() / "ResilientDisk_Reports" / "check_20261217_120000",
        )
        self.assertEqual(Path(cli_report), Path(report))
        self.assertFalse((other_cwd / "ResilientDisk_Images").exists())
        self.assertFalse((other_cwd / "ResilientDisk_Reports").exists())


if __name__ == "__main__":
    unittest.main()
