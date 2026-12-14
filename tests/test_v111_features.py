"""V1.1.1 回归：续传累计口径、主动冷却、过滤重扫、报告口径。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from resilientdisk import cli, eventlog, report, surgical, viz
from resilientdisk.readers import BlockReader, FileReader, ReadError
from resilientdisk.scan import DeviceLost
from resilientdisk.store import Store
from resilientdisk.surgical import (
    SurgicalConfig,
    SurgicalFilterError,
    SurgicalRunner,
    build_filter_key,
    filter_bad_ranges,
    load_file_runs,
)

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("v111") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def source_file(name: str, size: int) -> Path:
    path = work_dir("v111") / name
    with open(path, "wb") as handle:
        handle.write(b"\xAB" * size)
    return path


class FatalAfterReader(BlockReader):
    """前 N 次读取正常，之后模拟设备掉线。"""

    def __init__(self, inner, after: int):
        self.inner = inner
        self.size = inner.size
        self.sector_size = inner.sector_size
        self.after = int(after)
        self.reads = 0

    def read_at(self, offset, length, timeout_s=None):
        self.reads += 1
        if self.reads > self.after:
            raise ReadError("模拟设备移除", offset, length, winerror=1167)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def is_present(self):
        return self.reads <= self.after

    def close(self):
        self.inner.close()


class TestResumeProgress(unittest.TestCase):
    """续传时百分比/累计是累计口径，本次字节与均速/ETA 是会话口径。"""

    def test_resume_progress_uses_cumulative_percent_and_session_bytes(self):
        size = 16 << 20
        source = source_file("progress_src.img", size)
        store = fresh_store("progress")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        store.add_bad_block(scan_id, 0, 2 << 20, "bad")
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad")

        first_reader = FileReader(str(source))
        first = SurgicalRunner(
            first_reader, store, scan_id,
            SurgicalConfig(max_bytes=1 << 20, cooldown_s=0),
        ).run()
        first_reader.close()
        self.assertFalse(first["surgical_complete"])
        self.assertEqual(first["surgical_recovered_bytes"], 1 << 20)
        self.assertEqual(first["surgical_cumulative_done"], 1 << 20)

        seen: list[dict] = []
        reader = FileReader(str(source))
        second = SurgicalRunner(
            reader, store, scan_id, SurgicalConfig(),
            progress=lambda info: seen.append(dict(info)),
        ).run()
        reader.close()
        self.assertTrue(second["surgical_complete"])
        self.assertEqual(second["surgical_recovered_bytes"], 3 << 20)
        self.assertEqual(second["surgical_cumulative_done"], 3 << 20)
        self.assertEqual(second["surgical_cumulative_recovered"], 3 << 20)
        self.assertEqual(second["surgical_cumulative_bad"], 0)
        self.assertEqual(second["surgical_scanned_bytes"], 3 << 20)

        # 续传会话的第一帧：百分比是累计（1MB / 3MB），本次进度从 0 B 开始。
        start = seen[0]
        self.assertEqual(start["cumulative_done_bytes"], 1 << 20)
        self.assertEqual(start["cumulative_total_bytes"], 3 << 20)
        self.assertEqual(start["cumulative_recovered_bytes"], 1 << 20)
        self.assertEqual(start["done_bytes"], 0)
        self.assertEqual(start["session_done_bytes"], 0)
        self.assertEqual(start["planned_bytes"], 2 << 20)
        self.assertAlmostEqual(start["percent"], 100.0 / 3.0, places=2)
        self.assertNotAlmostEqual(start["percent"], 0.0, places=2)
        self.assertEqual(start["rate_basis"], "session")
        self.assertEqual(start["eta_basis"], "session")
        self.assertEqual(seen[-1]["percent"], 100.0)

        # 终端进度行同时显示累计/本次，并标注均速/ETA 只按本次会话。
        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            printer = cli.ProgressPrinter()
            printer(start)
        line = buf.getvalue()
        self.assertIn("定点", line)
        self.assertIn("累计 1 MB / 3 MB", line)
        self.assertIn("（本次 0 B）", line)
        self.assertIn("本次均速", line)
        self.assertIn("本次剩余", line)
        self.assertIn("均速/ETA 按本次会话", line)
        self.assertIn("找回(累计) 1 MB", line)
        store.close()


class TestSurgicalCumulativeLogs(unittest.TestCase):
    def test_checkpoint_and_end_log_carry_cumulative_fields(self):
        size = 64 << 10
        source = source_file("log_src.img", size)
        store = fresh_store("logs")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        store.add_bad_block(scan_id, 0, size, "bad")
        log_dir = work_dir("v111") / "logs"
        eventlog.shutdown()
        eventlog.start(path=log_dir)
        reader = FatalAfterReader(FileReader(str(source)), after=4)
        try:
            with self.assertRaises(DeviceLost):
                SurgicalRunner(
                    reader, store, scan_id,
                    SurgicalConfig(step=4096, cooldown_s=0, health_min_interval_s=0),
                ).run()
            stats = store.stats(scan_id)
            cli._log_surgical_end(scan_id, "device_lost", stats, 3)
            eventlog.flush(timeout=3.0)
            logger = eventlog.get()
            log_text = logger.path.read_text(encoding="utf-8")
        finally:
            reader.close()
            store.close()
            eventlog.shutdown()
        checkpoint = next(
            line for line in log_text.splitlines() if "[SURGICAL_CHECKPOINT]" in line
        )
        done = 4 * 4096
        self.assertIn(f"surgical_cumulative_done={done}", checkpoint)
        self.assertIn(f"surgical_cumulative_recovered={done}", checkpoint)
        self.assertIn("surgical_cumulative_bad=0", checkpoint)
        end_line = next(line for line in log_text.splitlines() if "[END]" in line)
        self.assertIn(f"surgical_cumulative_done={done}", end_line)
        self.assertIn(f"surgical_cumulative_recovered={done}", end_line)
        self.assertIn("surgical_cumulative_bad=0", end_line)
        self.assertIn("status=device_lost", end_line)


class TestProactivePause(unittest.TestCase):
    def test_pause_every_and_seconds_are_excluded_from_io_elapsed(self):
        size = 64 << 10
        source = source_file("pause_src.img", size)
        store = fresh_store("pause")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        store.add_bad_block(scan_id, 0, size, "bad")
        clock = {"now": 0.0}
        sleeps: list[float] = []

        def fake_monotonic() -> float:
            return clock["now"]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(float(seconds))
            clock["now"] += float(seconds)

        reader = FileReader(str(source))
        with mock.patch.object(surgical.time, "monotonic", fake_monotonic), \
             mock.patch.object(surgical.time, "sleep", fake_sleep):
            stats = SurgicalRunner(
                reader, store, scan_id,
                SurgicalConfig(pause_every=2, pause_seconds=1.0, cooldown_s=0),
            ).run()
        reader.close()

        blocks = size // 4096
        self.assertEqual(sleeps, [1.0] * (blocks // 2))
        self.assertEqual(stats["surgical_scanned_bytes"], size)
        self.assertEqual(stats["surgical_recovered_bytes"], size)
        self.assertEqual(stats["surgical_cumulative_done"], size)
        self.assertAlmostEqual(stats["surgical_cooldown_s"], float(blocks // 2), places=2)
        self.assertAlmostEqual(stats["surgical_elapsed_s"], float(blocks // 2), places=2)
        self.assertLessEqual(stats["surgical_io_elapsed_s"], 0.05)
        self.assertLess(
            stats["surgical_io_elapsed_s"],
            stats["surgical_elapsed_s"] - float(blocks // 2) + 0.5,
        )
        self.assertEqual(stats["surgical_session_done_bytes"], size)
        self.assertEqual(stats["surgical_rate_basis"], "session")
        self.assertEqual(stats["surgical_eta_basis"], "session")
        self.assertGreater(stats["surgical_session_rate_bps"], 0)
        store.close()

    def test_pause_is_disabled_by_default(self):
        self.assertEqual(SurgicalConfig().pause_every, 0)
        self.assertEqual(SurgicalConfig().pause_seconds, 2.0)
        args = cli.build_parser().parse_args(["surgical", "7"])
        self.assertEqual(args.surgical_pause_every, 0)
        self.assertEqual(args.surgical_pause_seconds, 2.0)
        args = cli.build_parser().parse_args(
            [
                "surgical", "7", "--surgical-pause-every", "64",
                "--surgical-pause-seconds", "1.0",
            ]
        )
        self.assertEqual(args.surgical_pause_every, 64)
        self.assertEqual(args.surgical_pause_seconds, 1.0)


class TestSurgicalFilters(unittest.TestCase):
    def test_offset_window_keeps_only_intersected_bad_blocks(self):
        size = 8 << 20
        source = source_file("offset_src.img", size)
        store = fresh_store("offset")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        store.add_bad_block(scan_id, 0, 1 << 20, "bad")
        store.add_bad_block(scan_id, 2 << 20, 3 << 20, "bad")
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad")
        reader = FileReader(str(source))
        first = SurgicalRunner(
            reader, store, scan_id,
            SurgicalConfig(
                step=4096,
                offset_start=(2 << 20) + (512 << 10),
                offset_end=4 << 20,
            ),
        ).run()
        self.assertTrue(first["surgical_complete"])
        self.assertEqual(first["surgical_recovered_bytes"], 512 << 10)
        jobs = store.surgical_jobs(scan_id, "")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(
            (int(jobs[0]["start"]), int(jobs[0]["end"])),
            ((2 << 20) + (512 << 10), 3 << 20),
        )
        self.assertTrue(store.bad_covered(scan_id, 0, 1 << 20))
        self.assertTrue(store.bad_covered(scan_id, 2 << 20, (2 << 20) + (512 << 10)))
        self.assertFalse(store.bad_covered(scan_id, 2 << 20, 3 << 20))
        self.assertTrue(store.bad_covered(scan_id, 4 << 20, 5 << 20))

        # 带过滤的命令完成后，不带过滤再跑一次：重建队列，把剩下的坏块扫完。
        second = SurgicalRunner(reader, store, scan_id, SurgicalConfig()).run()
        reader.close()
        self.assertTrue(second["surgical_complete"])
        self.assertEqual(second["surgical_recovered_bytes"], 3 << 20)
        self.assertEqual(second["surgical_cumulative_recovered"], 3 << 20)
        self.assertFalse(store.bad_blocks(scan_id, state="bad"))
        store.close()

    def test_file_filter_uses_runlist_and_unfiltered_resume_continues(self):
        size = 8 << 20
        source = source_file("file_src.img", size)
        store = fresh_store("byfile")
        scan_id = store.create_scan(
            str(source.resolve()), "image", total_bytes=size, cluster_size=4096
        )
        store.add_bad_block(scan_id, 0, 512 << 10, "bad")
        store.add_bad_block(scan_id, 1 << 20, 2 << 20, "bad")
        store.add_bad_block(scan_id, 3 << 20, 4 << 20, "bad")
        store.add_bad_block(scan_id, 6 << 20, 7 << 20, "bad")
        store.save_files(
            scan_id,
            [
                SimpleNamespace(
                    path="\\A.MOV", size=1 << 20, allocated=1 << 20, mtime=0,
                    runs=[(256, 256)], risky=False, system=False,
                ),
                SimpleNamespace(
                    path="\\B.MOV", size=3 << 19, allocated=3 << 19, mtime=0,
                    runs=[(0, 128), (768, 256)], risky=False, system=False,
                ),
            ],
        )
        runs, matched = load_file_runs(store, scan_id, 4096, "a.mov")
        self.assertEqual(matched, ["\\A.MOV"])
        self.assertEqual(runs, [(1 << 20, 2 << 20)])
        # 路径后缀匹配（FAT/NTFS 路径大小写不敏感）。
        runs_b, matched_b = load_file_runs(store, scan_id, 4096, "B.MOV")
        self.assertEqual(matched_b, ["\\B.MOV"])
        self.assertEqual(runs_b, [(0, 512 << 10), (3 << 20, 4 << 20)])
        with self.assertRaises(SurgicalFilterError):
            load_file_runs(store, scan_id, 4096, "\\NOPE.MOV")

        reader = FileReader(str(source))
        filtered = SurgicalRunner(
            reader, store, scan_id, SurgicalConfig(file="\\A.MOV")
        ).run()
        self.assertEqual(filtered["surgical_recovered_bytes"], 1 << 20)
        self.assertFalse(store.bad_covered(scan_id, 1 << 20, 2 << 20))
        self.assertTrue(store.bad_covered(scan_id, 0, 512 << 10))
        self.assertTrue(store.bad_covered(scan_id, 3 << 20, 4 << 20))
        self.assertTrue(store.bad_covered(scan_id, 6 << 20, 7 << 20))
        jobs = store.surgical_jobs(scan_id, "")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["filter_key"], "file:\\a.mov")

        rest = SurgicalRunner(reader, store, scan_id, SurgicalConfig()).run()
        reader.close()
        self.assertTrue(rest["surgical_complete"])
        self.assertEqual(rest["surgical_cumulative_recovered"], (7 << 19))
        self.assertFalse(store.bad_blocks(scan_id, state="bad"))
        self.assertEqual(store.surgical_jobs(scan_id, "")[0]["filter_key"], "")
        store.close()

    def test_filter_bad_ranges_and_key_helpers(self):
        bad = [(0, 1 << 20), (2 << 20, 3 << 20), (4 << 20, 5 << 20)]
        limited = filter_bad_ranges(
            bad, total_bytes=8 << 20, step=4096,
            offset_start=0, offset_end=4 << 20,
        )
        self.assertEqual(limited, [(0, 1 << 20), (2 << 20, 3 << 20)])
        # 文件 Runlist 与偏移窗口取交集，按 4K 向外对齐。
        by_file = filter_bad_ranges(
            bad, total_bytes=8 << 20, step=4096,
            offset_start=(2 << 20) + 100, offset_end=6 << 20,
            file_runs=[(2 << 20, 3 << 20), (4 << 20, 5 << 20)],
        )
        self.assertEqual(by_file, [(2 << 20, 3 << 20), (4 << 20, 5 << 20)])
        with self.assertRaises(SurgicalFilterError):
            filter_bad_ranges(bad, total_bytes=8 << 20, offset_start=5 << 20, offset_end=1 << 20)
        self.assertEqual(build_filter_key(), "")
        self.assertEqual(
            build_filter_key(offset_start=1 << 20, total_bytes=8 << 20, matched_paths=None),
            "offset:1048576:8388608",
        )
        self.assertIn("file:", build_filter_key(matched_paths=["\\A.MOV"]))

    def test_filter_change_rebuilds_queue(self):
        store = fresh_store("rebuild_filter")
        scan_id = store.create_scan("x.img", "image", total_bytes=8 << 20)
        self.assertEqual(
            store.ensure_surgical_queue(scan_id, "x.img", [(0, 4096)], filter_key="f1"), 1
        )
        self.assertEqual(
            store.ensure_surgical_queue(scan_id, "x.img", [(0, 4096)], filter_key="f1"), 0
        )
        self.assertEqual(
            store.ensure_surgical_queue(scan_id, "x.img", [(4096, 8192)], filter_key="f2"), 1
        )
        jobs = store.surgical_jobs(scan_id, "x.img")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["filter_key"], "f2")
        self.assertEqual((int(jobs[0]["start"]), int(jobs[0]["end"])), (4096, 8192))
        self.assertEqual(
            store.ensure_surgical_queue(scan_id, "x.img", [(0, 4096)], filter_key=""), 1
        )
        self.assertEqual(store.surgical_jobs(scan_id, "x.img")[0]["filter_key"], "")
        store.close()

    def test_parser_exposes_filter_options(self):
        args = cli.build_parser().parse_args(
            [
                "surgical", "7", "--offset-start", "64M", "--offset-end", "128M",
                "--file", "\\DCIM\\A.MOV",
            ]
        )
        self.assertEqual(args.offset_start, "64M")
        self.assertEqual(args.offset_end, "128M")
        self.assertEqual(args.file, "\\DCIM\\A.MOV")


class TestReportWording(unittest.TestCase):
    def setUp(self):
        store = fresh_store("report")
        self.scan_id = store.create_scan(
            "x.img", "image", total_bytes=16 << 20, sector_size=512, cluster_size=4096
        )
        store.add_bad_block(self.scan_id, 0, 4096, "bad")
        store.merge_stats(
            self.scan_id,
            {"rescued_bytes": 0, "surgical_recovered_bytes": 2 << 20},
        )
        self.store = store
        self.dir = work_dir("v111")

    def tearDown(self):
        self.store.close()

    def test_html_merges_cards_and_explains_cluster_count(self):
        page = viz.render_html(self.store, self.scan_id)
        self.assertIn("深度找回合计", page)
        self.assertIn("补扫 0 B / 定点 2 MB", page)
        self.assertNotIn('class="k">补扫找回<', page)
        self.assertNotIn('class="k">定点找回<', page)
        hint = "4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象"
        self.assertIn(hint, page)
        heading = page.index("坏块/慢块区域 (")
        hint_at = page.index(hint)
        cluster_table = page.index("<th>涉及文件</th>")
        self.assertLess(heading, hint_at)
        self.assertLess(hint_at, cluster_table)

    def test_markdown_and_json_distinguish_recovery_fields(self):
        md_path = report.export_markdown(
            self.store, self.scan_id, self.dir / "wording.md"
        )
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("rescued_bytes", md)
        self.assertIn("surgical_recovered_bytes", md)
        self.assertIn("独立记账", md)
        self.assertIn("深度找回合计", md)
        self.assertIn("补扫 0 B / 定点 2 MB", md)

        json_path = report.export_json(
            self.store, self.scan_id, self.dir / "wording.json"
        )
        text = json_path.read_text(encoding="utf-8")
        self.assertIn("rescued_bytes", text)
        self.assertIn("surgical_recovered_bytes", text)
        data = json.loads(text)
        accounting = data["recovery_accounting"]
        self.assertEqual(accounting["rescued_bytes"]["value"], 0)
        self.assertEqual(accounting["surgical_recovered_bytes"]["value"], 2 << 20)
        self.assertEqual(accounting["combined_bytes"], 2 << 20)
        self.assertIn("独立记账", accounting["note"])
        self.assertTrue(
            any(
                "rescued_bytes" in note and "surgical_recovered_bytes" in note
                for note in data["boundary_notes"]
            )
        )


if __name__ == "__main__":
    unittest.main()
