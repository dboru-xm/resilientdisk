"""V1.3.0 回归：模式预设、check、resume 无参/--latest、GUI 逻辑层。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import types
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import cli, eventlog, gui, presets
from resilientdisk.check import (
    CONCLUSION_ATTENTION,
    CONCLUSION_BACKUP,
    CONCLUSION_HEALTHY,
    build_check_report,
    calculate_rates,
    classify_check,
    export_check_report,
)
from resilientdisk.scan import ScanConfig, build_plan
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import work_dir


def _fresh_store(name: str) -> Store:
    path = work_dir("v130") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def _run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestModePresets(unittest.TestCase):
    def test_presets_table_matches_five_modes(self):
        self.assertEqual(len(presets.MODE_PRESETS), 5)
        self.assertEqual(
            [item.label for item in presets.MODE_PRESETS],
            ["快速体检", "标准体检", "保守扫描", "温柔抢救", "极慢抢救（4K 起步）"],
        )
        expected = {
            "quick-check": ("check", 1 << 20, 10.0, 500, 0.0, False),
            "standard-check": ("check", 512 << 10, 10.0, 1000, 0.0, False),
            "conservative-scan": ("scan", 64 << 10, 10.0, 1500, 1.0, False),
            "gentle-rescue": ("scan", 512 << 10, 3.0, 1500, 1.5, True),
            "very-slow-rescue": ("scan", 4096, 3.0, 1500, 1.5, True),
        }
        for preset in presets.MODE_PRESETS:
            command, block, timeout, slow, cooldown, image = expected[preset.key]
            self.assertEqual(preset.command, command, preset.key)
            self.assertEqual(preset.block_size, block, preset.key)
            self.assertEqual(preset.timeout_s, timeout, preset.key)
            self.assertEqual(preset.slow_ms, slow, preset.key)
            self.assertEqual(preset.cooldown_s, cooldown, preset.key)
            self.assertEqual(preset.image_default, image, preset.key)
        gentle_args = presets.GENTLE_RESCUE.to_cli_args("G:")
        self.assertEqual(gentle_args[:3], ["scan", "--volume", "G:"])
        self.assertIn("--gentle", gentle_args)
        self.assertIn("--inline-surgical", gentle_args)
        self.assertIn("--final-surgical", gentle_args)
        very_slow_args = presets.VERY_SLOW_RESCUE.to_cli_args("G:", "x.img")
        self.assertEqual(very_slow_args[:3], ["scan", "--volume", "G:"])
        self.assertIn("--block-size", very_slow_args)
        self.assertEqual(very_slow_args[very_slow_args.index("--block-size") + 1], "4K")
        self.assertIn("--final-surgical", very_slow_args)
        self.assertEqual(very_slow_args[-2:], ["--make-image", "x.img"])

    def test_scan_conservative_config(self):
        parser = cli.build_parser()
        config = cli._scan_config(parser.parse_args(["scan", "--volume", "G", "--conservative"]))
        self.assertEqual(config.block_size, 64 << 10)
        self.assertEqual(config.timeout_s, 10.0)
        self.assertEqual(config.slow_ms, 1500)
        self.assertEqual(config.cooldown_s, 1.0)
        with_image = cli._scan_config(
            parser.parse_args(
                ["scan", "--volume", "G", "--conservative", "--make-image", "D:\\rescue\\g.img"]
            )
        )
        self.assertEqual(with_image.block_size, 64 << 10)
        self.assertEqual(with_image.timeout_s, 10.0)
        self.assertEqual(with_image.slow_ms, 1500)
        self.assertEqual(with_image.cooldown_s, 1.0)
        self.assertTrue(with_image.gentle)

    def test_very_slow_rescue_and_no_image(self):
        parser = cli.build_parser()
        args = parser.parse_args(
            [
                "scan", "--volume", "G", "--gentle", "--block-size", "4K",
                "--make-image", "D:\\rescue\\g.img",
            ]
        )
        config = cli._scan_config(args)
        self.assertEqual(config.block_size, 4096)
        self.assertEqual(config.timeout_s, 3.0)
        self.assertEqual(config.slow_ms, 1500)
        self.assertEqual(config.cooldown_s, 1.5)
        self.assertEqual(config.retries, 0)
        self.assertTrue(config.gentle)
        self.assertFalse(config.inline_surgical)

        # --no-image 优先于 --make-image：真实 scan 不创建镜像文件。
        case = work_dir("v130") / "no_image_case"
        if case.exists():
            shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True, exist_ok=True)
        image = case / "source.img"
        image.write_bytes(b"N" * (128 << 10))
        mirror = case / "should_not_exist.img"
        db = case / "no_image.db"
        try:
            code, _stdout, stderr = _run_main(
                [
                    "scan", "--image", str(image), "--no-fs", "--max-bytes", "64K",
                    "--make-image", str(mirror), "--no-image", "--yes", "--no-open",
                    "--no-export", "--db", str(db),
                ]
            )
            self.assertEqual(code, 0, stderr)
            self.assertFalse(mirror.exists())
            store = Store(db)
            try:
                self.assertNotIn("image_path", json.loads(store.get_scan(1)["config_json"]))
            finally:
                store.close()
        finally:
            eventlog.shutdown()


class TestCheckConfigAndThresholds(unittest.TestCase):
    def test_standard_check_parameters(self):
        args = cli.build_parser().parse_args(["check", "E:"])
        config = cli._check_config(args)
        self.assertEqual(config.block_size, 512 << 10)
        self.assertEqual(config.timeout_s, 10.0)
        self.assertEqual(config.slow_ms, 1000)
        self.assertEqual(config.cooldown_s, 0.0)
        self.assertEqual(config.retries, 0)
        self.assertFalse(config.rescan_enabled)
        self.assertFalse(config.inline_surgical)
        self.assertFalse(config.skip_bad_files)

    def test_quick_check_parameters(self):
        args = cli.build_parser().parse_args(["check", "E:", "--quick"])
        self.assertTrue(args.quick)
        config = cli._check_config(args)
        self.assertEqual(config.block_size, 1 << 20)
        self.assertEqual(config.timeout_s, 10.0)
        self.assertEqual(config.slow_ms, 500)
        self.assertEqual(config.cooldown_s, 0.0)
        self.assertFalse(config.rescan_enabled)
        self.assertFalse(config.inline_surgical)

    def test_check_conclusion_healthy(self):
        self.assertEqual(classify_check(1000, 0, 0), CONCLUSION_HEALTHY)
        # 慢块率 0.05%（< 0.1%）且无坏块：按健康阈值仍为健康。
        self.assertEqual(classify_check(1999, 1, 0), CONCLUSION_HEALTHY)
        rates = calculate_rates(1999, 1, 0)
        self.assertAlmostEqual(rates["checked_bytes"], 2000)
        self.assertAlmostEqual(rates["healthy_rate"] + rates["slow_rate"] + rates["bad_rate"], 1.0)

    def test_check_conclusion_attention_boundaries(self):
        # 0.1% 与 1% 两个边界均为“注意”（无坏块）。
        self.assertEqual(classify_check(9990, 10, 0), CONCLUSION_ATTENTION)
        self.assertEqual(classify_check(990, 10, 0), CONCLUSION_ATTENTION)
        self.assertAlmostEqual(calculate_rates(9990, 10, 0)["slow_percent"], 0.1)
        self.assertAlmostEqual(calculate_rates(990, 10, 0)["slow_percent"], 1.0)

    def test_check_conclusion_backup_for_bad_block(self):
        self.assertEqual(classify_check(1000, 0, 1), CONCLUSION_BACKUP)
        self.assertEqual(classify_check(1, 0, 1), CONCLUSION_BACKUP)

    def test_check_conclusion_backup_for_high_slow_rate(self):
        self.assertEqual(classify_check(989, 11, 0), CONCLUSION_BACKUP)
        self.assertEqual(classify_check(98, 2, 0), CONCLUSION_BACKUP)


class TestCheckReportsAndCli(unittest.TestCase):
    def setUp(self):
        self.base = work_dir("v130")
        self.case = self.base / self.id().rsplit(".", 1)[-1]
        if self.case.exists():
            shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        eventlog.shutdown()

    def test_check_report_rates_conclusion_top5_md_json(self):
        store = _fresh_store(self.id().rsplit(".", 1)[-1])
        try:
            sid = store.create_scan(
                "\\\\.\\E:", "volume", fs_type="FAT32", sector_size=512,
                cluster_size=512, total_bytes=1024 * 1024,
                config={"mode": "check", "check_preset": "standard-check"},
            )
            stats = {
                "healthy_bytes": 900_000, "slow_bytes": 80_000, "bad_bytes": 20_000,
                "planned_bytes": 1_000_000,
            }
            store.merge_stats(sid, stats)
            store.update_scan(sid, status="done", finished_at="2026-12-15T18:00:00+08:00")
            entries = []
            for index in range(6):
                entries.append(
                    types.SimpleNamespace(
                        path=f"/file{index}.bin", size=1024, allocated=1024,
                        mtime=0.0, runs=[(index * 2, 2)], system=False,
                    )
                )
            store.save_files(sid, entries)
            # 每个文件各有 512B 坏块（前 5 个进入 Top 5）；file5 也受影响但排第 6。
            for index in range(6):
                store.add_bad_block(sid, index * 1024, index * 1024 + 512, "bad")
            report = build_check_report(store, sid)
            self.assertEqual(report["conclusion"], CONCLUSION_BACKUP)
            self.assertEqual(report["rates"]["checked_bytes"], 1_000_000)
            self.assertEqual(report["rates"]["healthy_percent"], 90.0)
            self.assertEqual(report["rates"]["slow_percent"], 8.0)
            self.assertEqual(report["rates"]["bad_percent"], 2.0)
            self.assertEqual(len(report["top_files"]), 5)
            self.assertEqual(report["top_files"][0]["path"], "/file0.bin")
            self.assertEqual(report["top_files"][0]["bad_bytes"], 512)
            _, outputs = export_check_report(store, sid, self.case / "report")
            self.assertEqual({p.name for p in outputs.values()}, {"check-1-report.md", "check-1-report.json"})
            self.assertEqual(sorted(p.name for p in (self.case / "report").iterdir()),
                             ["check-1-report.json", "check-1-report.md"])
            md = outputs["markdown"].read_text(encoding="utf-8")
            payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
            self.assertIn("健康率", md)
            self.assertIn("慢块率", md)
            self.assertIn("坏块率", md)
            self.assertIn(CONCLUSION_BACKUP, md)
            self.assertIn("Top 5 受影响文件", md)
            self.assertIn("/file0.bin", md)
            self.assertNotIn("/file5.bin", md)
            self.assertEqual(payload["report_type"], "check")
            self.assertEqual(payload["conclusion"], CONCLUSION_BACKUP)
            self.assertEqual(len(payload["top_files"]), 5)
        finally:
            store.close()

    def test_check_cli_end_to_end_create_image_passthrough(self):
        image = self.case / "source.img"
        image.write_bytes(b"Z" * (1 << 20))
        mirror = self.case / "mirror.img"
        out_dir = self.case / "report"
        db = self.case / "check.db"
        code, stdout, stderr = _run_main(
            [
                "check", "--image", str(image), "--no-fs", "--max-bytes", "512K",
                "--yes", "--no-open", "--db", str(db), "--output-dir", str(out_dir),
                "--create-image", str(mirror),
            ]
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("结论: 健康", stdout)
        self.assertEqual(mirror.stat().st_size, 1 << 20)
        self.assertEqual(mirror.read_bytes()[: 512 << 10], image.read_bytes()[: 512 << 10])
        names = sorted(path.name for path in out_dir.iterdir())
        self.assertEqual(names, ["check-1-report.json", "check-1-report.md"])
        payload = json.loads((out_dir / "check-1-report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["mode"]["key"], "standard-check")
        self.assertEqual(payload["image_path"], str(mirror.resolve()))
        store = Store(db)
        try:
            row = store.get_scan(1)
            config = json.loads(row["config_json"])
            self.assertEqual(config["mode"], "check")
            self.assertEqual(config["check_preset"], "standard-check")
            self.assertEqual(Path(config["image_path"]), mirror.resolve())
            self.assertEqual(config["block_size"], 512 << 10)
            self.assertFalse(config["rescan_enabled"])
            self.assertFalse(config["inline_surgical"])
            self.assertEqual(store.bad_blocks(1), [])
        finally:
            store.close()

    def test_check_cli_quick_uses_default_check_timestamp_dir_and_no_image(self):
        image = self.case / "source.img"
        image.write_bytes(b"Y" * (1 << 20))
        db = self.case / "quick.db"
        previous = Path.cwd()
        try:
            os.chdir(self.case)
            code, stdout, stderr = _run_main(
                [
                    "check", "--image", str(image), "--no-fs", "--max-bytes", "64K",
                    "--quick", "--yes", "--no-open", "--db", str(db),
                ]
            )
        finally:
            os.chdir(previous)
        self.assertEqual(code, 0, stderr)
        dirs = list((self.case / "ResilientDisk_Reports").glob("check_*"))
        self.assertEqual(len(dirs), 1)
        self.assertRegex(dirs[0].name, r"^check_\d{8}_\d{6}")
        self.assertEqual(sorted(p.name for p in dirs[0].iterdir()),
                         ["check-1-report.json", "check-1-report.md"])
        self.assertIn("快速体检", (dirs[0] / "check-1-report.md").read_text(encoding="utf-8"))
        store = Store(db)
        try:
            row = store.get_scan(1)
            config = json.loads(row["config_json"])
            self.assertEqual(config["block_size"], 1 << 20)
            self.assertEqual(config["timeout_s"], 10.0)
            self.assertEqual(config["slow_ms"], 500)
            self.assertEqual(config["cooldown_s"], 0.0)
            self.assertNotIn("image_path", config)
            self.assertFalse(config["rescan_enabled"])
            self.assertFalse(config["inline_surgical"])
            self.assertEqual(store.list_unfinished_scans(), [])
        finally:
            store.close()


class TestResumeSelection(unittest.TestCase):
    def setUp(self):
        self.base = work_dir("v130_resume")
        self.case = self.base / self.id().rsplit(".", 1)[-1]
        if self.case.exists():
            shutil.rmtree(self.case, ignore_errors=True)
        self.case.mkdir(parents=True, exist_ok=True)
        self.db = self.case / "state.db"
        self.image = self.case / "source.img"
        self.image.write_bytes(b"R" * (1 << 20))

    def tearDown(self):
        eventlog.shutdown()

    def _add_scan(self, store, status, updated_at, with_plan=True, image_path=""):
        size = self.image.stat().st_size
        config = ScanConfig(
            block_size=64 << 10, retries=0, retry_delay_s=0, timeout_s=1.0,
            checkpoint_s=0, rescan_enabled=False,
        )
        data = {**config.to_dict(), "base": 0, "size": size, "raw_target": str(self.image)}
        data["report_dir"] = str(self.case / "reports")
        if image_path:
            data["image_path"] = image_path
        sid = store.create_scan(
            target=str(self.image.resolve()), target_kind="image", fs_type="FAT32",
            total_bytes=size, config=data,
        )
        if with_plan:
            store.save_plan(sid, build_plan(None, IntervalSet(), size, config).to_rows())
        store.update_scan(sid, status=status, updated_at=updated_at, error="")
        return sid

    def test_store_lists_and_latest_unfinished_by_activity(self):
        store = Store(self.db)
        try:
            done = self._add_scan(store, "done", "2026-12-15T20:00:00+08:00", with_plan=False)
            old = self._add_scan(store, "paused", "2026-12-10T10:00:00+08:00", with_plan=False)
            recent = self._add_scan(store, "device_lost", "2026-12-12T10:00:00+08:00", with_plan=False)
            running = self._add_scan(store, "running", "2026-12-11T10:00:00+08:00", with_plan=False)
            aborted = self._add_scan(store, "aborted", "2026-12-15T21:00:00+08:00", with_plan=False)
            rows = store.list_unfinished_scans()
            self.assertEqual([int(row["id"]) for row in rows], [recent, running, old])
            self.assertEqual(int(store.latest_unfinished_scan()["id"]), recent)
            self.assertNotIn(done, [int(row["id"]) for row in rows])
            self.assertNotIn(aborted, [int(row["id"]) for row in rows])
        finally:
            store.close()

    def test_resume_no_args_lists_unfinished_and_non_tty_errors(self):
        store = Store(self.db)
        try:
            old = self._add_scan(store, "paused", "2026-12-10T10:00:00+08:00", with_plan=False)
            recent = self._add_scan(
                store, "device_lost", "2026-12-12T10:00:00+08:00",
                with_plan=False, image_path="D:\\rescue\\E.img",
            )
            store.merge_stats(recent, {"planned_bytes": 1024, "scanned_bytes": 512})
            store.update_scan(recent, updated_at="2026-12-12T10:00:00+08:00")
        finally:
            store.close()
        args = cli.build_parser().parse_args(["resume", "--db", str(self.db)])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_can_prompt", return_value=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.cmd_resume(args)
        self.assertEqual(code, 2)
        text = out.getvalue()
        self.assertIn("scan_id", text)
        self.assertIn(str(old), text)
        self.assertIn(str(recent), text)
        self.assertIn("FAT32", text)
        self.assertIn("50.0%", text)
        self.assertIn("2026-12-12", text)
        self.assertIn("已建镜像", text)
        self.assertIn("是", text)
        self.assertIn("resume <id>", err.getvalue())
        self.assertIn("非交互", err.getvalue())

    def test_resume_no_args_tty_selects_scan(self):
        store = Store(self.db)
        try:
            old = self._add_scan(store, "paused", "2026-12-10T10:00:00+08:00")
            recent = self._add_scan(store, "paused", "2026-12-12T10:00:00+08:00")
        finally:
            store.close()
        args = cli.build_parser().parse_args(
            ["resume", "--db", str(self.db), "--no-export", "--no-image"]
        )
        with mock.patch.object(cli, "_can_prompt", return_value=True), \
             mock.patch("builtins.input", return_value="2") as keyboard, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.cmd_resume(args)
        self.assertEqual(code, 0)
        keyboard.assert_called_once()
        check = Store(self.db)
        try:
            self.assertEqual(check.get_scan(recent)["status"], "paused")
            self.assertEqual(check.get_scan(old)["status"], "done")
        finally:
            check.close()

    def test_resume_latest_selects_recent_unfinished_ignoring_done(self):
        store = Store(self.db)
        try:
            old = self._add_scan(store, "paused", "2026-12-10T10:00:00+08:00")
            done = self._add_scan(store, "done", "2026-12-15T10:00:00+08:00", with_plan=False)
            recent = self._add_scan(store, "device_lost", "2026-12-12T10:00:00+08:00")
        finally:
            store.close()
        args = cli.build_parser().parse_args(
            ["resume", "--latest", "--db", str(self.db), "--no-export", "--no-image"]
        )
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.cmd_resume(args)
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(args.scan_id, recent)
        check = Store(self.db)
        try:
            self.assertEqual(check.get_scan(recent)["status"], "done")
            self.assertEqual(check.get_scan(old)["status"], "paused")
            self.assertEqual(check.get_scan(done)["status"], "done")
        finally:
            check.close()

    def test_resume_latest_and_id_conflict(self):
        args = cli.build_parser().parse_args(
            ["resume", "1", "--latest", "--db", str(self.db)]
        )
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cli.cmd_resume(args)
        self.assertEqual(code, 2)
        self.assertIn("不能同时使用", err.getvalue())


class TestGuiLogic(unittest.TestCase):
    def test_gui_job_argv_maps_all_five_modes(self):
        # 标准体检：未勾镜像不带任何镜像参数；勾选后是 --create-image。
        self.assertEqual(
            gui.job_argv_for(presets.STANDARD_CHECK, "G", False),
            ["check", "G:", "--yes", "--no-open"],
        )
        self.assertEqual(
            gui.job_argv_for(presets.STANDARD_CHECK, "G", True, "D:\\rescue\\E.img"),
            ["check", "G:", "--create-image", "D:\\rescue\\E.img", "--yes", "--no-open"],
        )
        # 快速体检。
        self.assertEqual(
            gui.job_argv_for(presets.QUICK_CHECK, "G:", False),
            ["check", "G:", "--quick", "--yes", "--no-open"],
        )
        # 保守扫描：可选镜像，不勾则没有镜像参数。
        self.assertEqual(
            gui.job_argv_for(presets.CONSERVATIVE_SCAN, "G", False),
            ["scan", "--volume", "G:", "--conservative", "--yes", "--no-open"],
        )
        # 温柔抢救 / 极慢抢救：强制建镜像；极慢抢救带 4K 块。
        gentle = gui.job_argv_for(presets.GENTLE_RESCUE, "G", False, "D:\\rescue\\g.img")
        self.assertEqual(gentle[:4], ["scan", "--volume", "G:", "--gentle"])
        self.assertIn("--inline-surgical", gentle)
        self.assertIn("--final-surgical", gentle)
        self.assertEqual(
            gentle[gentle.index("--make-image") + 1], "D:\\rescue\\g.img"
        )
        self.assertEqual(gentle[-2:], ["--yes", "--no-open"])
        very_slow = gui.job_argv_for(presets.VERY_SLOW_RESCUE, "G", False, "D:\\rescue\\g.img")
        self.assertEqual(very_slow[:4], ["scan", "--volume", "G:", "--gentle"])
        self.assertEqual(very_slow[very_slow.index("--block-size") + 1], "4K")
        self.assertIn("--final-surgical", very_slow)
        self.assertNotIn("--inline-surgical", very_slow)
        self.assertEqual(
            very_slow[very_slow.index("--make-image") + 1], "D:\\rescue\\g.img"
        )
        self.assertEqual(very_slow[-2:], ["--yes", "--no-open"])
        # GUI 生成的参数必须是合法 CLI 参数，且模式字段映射到同一预设数值。
        for argv in (gentle, very_slow):
            parsed = cli.build_parser().parse_args(argv)
            config = cli._scan_config(parsed)
            preset = presets.GENTLE_RESCUE if argv is gentle else presets.VERY_SLOW_RESCUE
            self.assertEqual(config.block_size, preset.block_size)
            self.assertEqual(config.timeout_s, preset.timeout_s)
            self.assertEqual(config.slow_ms, preset.slow_ms)
            self.assertEqual(config.cooldown_s, preset.cooldown_s)

    def test_gui_image_lock_checkbox_rules_and_default_path(self):
        self.assertFalse(gui.effective_create_image(presets.STANDARD_CHECK, False))
        self.assertTrue(gui.effective_create_image(presets.STANDARD_CHECK, True))
        self.assertTrue(gui.effective_create_image(presets.QUICK_CHECK, True))
        self.assertFalse(gui.effective_create_image(presets.CONSERVATIVE_SCAN, False))
        self.assertTrue(gui.effective_create_image(presets.CONSERVATIVE_SCAN, True))
        # 抢救模式默认勾且不可取消：即使用户/调用方传 False 也强制为 True。
        self.assertTrue(gui.effective_create_image(presets.GENTLE_RESCUE, False))
        self.assertTrue(gui.effective_create_image(presets.VERY_SLOW_RESCUE, False))
        self.assertTrue(presets.GENTLE_RESCUE.image_locked)
        self.assertTrue(presets.VERY_SLOW_RESCUE.image_locked)
        from resilientdisk.paths import PathResolver

        self.assertRegex(
            gui.default_image_path(),
            r"ResilientDisk_Images[\\/]rescue_\d{8}_\d{6}\.img$",
        )
        self.assertTrue(
            gui.default_image_path().startswith(str(PathResolver.from_environment().images_dir))
        )
        with self.assertRaises(ValueError):
            gui.validate_image_path(r"H:\bad.img", "H")
        self.assertEqual(gui.validate_image_path(r"D:\rescue\good.img", "H"), r"D:\rescue\good.img")
        with self.assertRaises(ValueError):
            gui.job_argv_for(presets.GENTLE_RESCUE, "G", True, r"G:\same.img")
        with self.assertRaises(ValueError):
            gui.job_argv_for(presets.STANDARD_CHECK, "G", True, "")

    def test_default_entry_gui_fallback_and_wizard_command(self):
        self.assertIs(cli.build_parser().parse_args(["wizard"]).func, cli._cmd_wizard_command)
        real_import = __import__
        def no_tkinter(name, *args, **kwargs):
            if name == "tkinter":
                raise ImportError("模拟无 tkinter 环境")
            return real_import(name, *args, **kwargs)
        with mock.patch("builtins.__import__", side_effect=no_tkinter), \
             mock.patch.object(cli, "cmd_wizard", return_value=17) as wizard:
            self.assertEqual(cli.cmd_gui(), 17)
        wizard.assert_called_once()
        with mock.patch.object(cli, "cmd_wizard", return_value=0) as wizard:
            self.assertEqual(_run_main(["wizard"])[0], 0)
        wizard.assert_called_once()
        with mock.patch.object(cli, "cmd_gui", return_value=0) as gui_entry:
            self.assertEqual(cli.main([]), 0)
        gui_entry.assert_called_once()


if __name__ == "__main__":
    unittest.main()
