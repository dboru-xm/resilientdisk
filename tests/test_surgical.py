"""V1.1.0 任务 1 回归：4K 极限定点回扫（surgical）。"""

from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path

from resilientdisk import cli
from resilientdisk.image import ImageWriter
from resilientdisk.readers import BlockReader, FileReader, ReadError
from resilientdisk.scan import DeviceLost
from resilientdisk.store import Store
from resilientdisk.surgical import SurgicalConfig, SurgicalRunner, merge_bad_ranges

from helpers import work_dir

SIZE = 32 << 20


def fresh_store(name: str) -> Store:
    path = work_dir("surgical") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def pattern_image(name: str = "pattern.img") -> Path:
    path = work_dir("surgical") / name
    path.write_bytes(b"\xAB" * SIZE)
    return path


def new_scan(store: Store, target: str | None = None) -> int:
    resolved = target or str((work_dir("surgical") / "surgical_src.img").resolve())
    return store.create_scan(resolved, "image", total_bytes=SIZE)


class FatalAfter(BlockReader):
    """前 N 次读取正常，之后返回致命错误（模拟设备被拔掉）。"""

    def __init__(self, inner: BlockReader, after: int):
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


class BadRangeReader(BlockReader):
    """指定区间读取失败，用于验证“确认坏块”路径。"""

    def __init__(self, inner: BlockReader, bad_ranges=()):
        self.inner = inner
        self.size = inner.size
        self.sector_size = inner.sector_size
        self.bad_ranges = [tuple(item) for item in bad_ranges]

    def read_at(self, offset, length, timeout_s=None):
        for start, end in self.bad_ranges:
            if offset < end and offset + length > start:
                raise ReadError("模拟坏块", offset, length, winerror=23)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def close(self):
        self.inner.close()


class TestMergeRanges(unittest.TestCase):
    def test_merges_adjacent_and_overlapping(self):
        merged = merge_bad_ranges([(0, 4096), (4096, 8192), (6000, 9000)], align=512)
        self.assertEqual(merged, [(0, 9216)])

    def test_aligns_outward(self):
        merged = merge_bad_ranges([(100, 200)], align=4096)
        self.assertEqual(merged, [(0, 4096)])

    def test_keeps_separated_ranges(self):
        merged = merge_bad_ranges([(0, 4096), (1 << 20, (1 << 20) + 4096)], align=4096)
        self.assertEqual(len(merged), 2)


class TestSurgicalRunner(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("surgical")
        self.source = pattern_image("surgical_src.img")

    def _image(self, name: str) -> Path:
        path = self.dir / name
        if path.exists():
            path.unlink()
        return path

    def test_recovers_readable_bad_range_and_trims_db(self):
        store = fresh_store("recover")
        scan_id = new_scan(store)
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad", error="测试坏块")
        out = self._image("recover.img")
        writer = ImageWriter(out, SIZE)
        reader = FileReader(str(self.source))
        runner = SurgicalRunner(reader, store, scan_id, SurgicalConfig(), image=writer)
        stats = runner.run()
        reader.close()
        writer.close()
        self.assertEqual(stats["surgical_recovered_bytes"], 1 << 20)
        self.assertEqual(stats["surgical_bad_bytes"], 0)
        self.assertTrue(stats["surgical_complete"])
        self.assertFalse(store.bad_blocks(scan_id, state="bad"))
        data = out.read_bytes()
        self.assertEqual(data[4 << 20 : (4 << 20) + 4], b"\xAB" * 4)
        store.close()

    def test_keeps_truly_bad_blocks(self):
        store = fresh_store("bad")
        scan_id = new_scan(store)
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad")
        out = self._image("bad.img")
        writer = ImageWriter(out, SIZE)
        reader = BadRangeReader(FileReader(str(self.source)), bad_ranges=[(4 << 20, 5 << 20)])
        runner = SurgicalRunner(reader, store, scan_id, SurgicalConfig(), image=writer)
        stats = runner.run()
        reader.close()
        writer.close()
        self.assertEqual(stats["surgical_recovered_bytes"], 0)
        self.assertEqual(stats["surgical_bad_bytes"], 1 << 20)
        self.assertTrue(store.bad_covered(scan_id, 4 << 20, (4 << 20) + 4096))
        store.close()

    def test_max_bytes_stops_and_resume_continues(self):
        store = fresh_store("resume")
        scan_id = new_scan(store)
        store.add_bad_block(scan_id, 0, 2 << 20, "bad")
        store.add_bad_block(scan_id, 8 << 20, 10 << 20, "bad")
        out = self._image("resume.img")
        writer = ImageWriter(out, SIZE)
        reader = FileReader(str(self.source))
        first = SurgicalRunner(
            reader, store, scan_id,
            SurgicalConfig(max_bytes=1 << 20, cooldown_s=0), image=writer,
        ).run()
        self.assertFalse(first["surgical_complete"])
        self.assertEqual(first["surgical_recovered_bytes"], 1 << 20)
        pending = store.pending_surgicals(scan_id, str(out.resolve()))
        self.assertTrue(pending, "达到上限后必须保留未完成任务")
        # 重新执行同一条命令 = 断点续传
        second = SurgicalRunner(reader, store, scan_id, SurgicalConfig(), image=writer).run()
        reader.close()
        writer.close()
        self.assertTrue(second["surgical_complete"])
        self.assertGreaterEqual(second["surgical_recovered_bytes"], 3 << 20)
        self.assertFalse(store.bad_blocks(scan_id, state="bad"))
        store.close()

    def test_device_lost_saves_cursor(self):
        store = fresh_store("lost")
        scan_id = new_scan(store)
        store.add_bad_block(scan_id, 4 << 20, 6 << 20, "bad")
        out = self._image("lost.img")
        writer = ImageWriter(out, SIZE)
        reader = FatalAfter(FileReader(str(self.source)), after=4)
        with self.assertRaises(DeviceLost):
            SurgicalRunner(
                reader, store, scan_id,
                SurgicalConfig(step=4096, cooldown_s=0, health_min_interval_s=0),
                image=writer,
            ).run()
        reader.close()
        writer.close()
        job = store.surgical_jobs(scan_id)[0]
        self.assertEqual(job["status"], "partial")
        self.assertGreater(int(job["cursor"]), 4 << 20)
        self.assertGreater(int(job["recovered_bytes"]), 0)
        store.close()

    def test_changed_image_rebuilds_queue(self):
        store = fresh_store("rebuild")
        scan_id = new_scan(store)
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad")
        created = store.ensure_surgical_queue(scan_id, "old.img", [(4 << 20, 5 << 20)])
        self.assertEqual(created, 1)
        rebuilt = store.ensure_surgical_queue(scan_id, "new.img", [(4 << 20, 5 << 20)])
        self.assertEqual(rebuilt, 1)
        self.assertEqual(len(store.surgical_jobs(scan_id, "new.img")), 1)
        self.assertEqual(store.surgical_jobs(scan_id, "old.img"), [])
        store.close()

    def test_no_bad_blocks_is_immediately_complete(self):
        store = fresh_store("empty")
        scan_id = new_scan(store)
        stats = SurgicalRunner(FileReader(str(self.source)), store, scan_id).run()
        self.assertTrue(stats["surgical_complete"])
        self.assertEqual(stats["surgical_recovered_bytes"], 0)
        store.close()


class TestSurgicalCli(unittest.TestCase):
    def test_parser_defaults(self):
        args = cli.build_parser().parse_args(["surgical", "7"])
        self.assertEqual(args.scan_id, 7)
        self.assertEqual(args.step, "4K")
        self.assertEqual(args.timeout, 3.0)
        self.assertEqual(args.retries, 0)
        self.assertTrue(args.auto_reset)
        self.assertEqual(args.reset_fail_limit, 1)

    def test_end_to_end_writes_image_and_report(self):
        directory = work_dir("surgical_cli")
        db = directory / "cli.db"
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db) + suffix)
            if candidate.exists():
                candidate.unlink()
        store = Store(db)
        source = directory / "cli_src.img"
        source.write_bytes(b"\xAB" * SIZE)
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=SIZE)
        store.add_bad_block(scan_id, 4 << 20, 5 << 20, "bad")
        store.update_config(scan_id, timeout_s=3.0)
        store.close()

        out = directory / "cli_out.img"
        if out.exists():
            out.unlink()
        report_dir = directory / "reports"
        args = cli.build_parser().parse_args(
            [
                "surgical", str(scan_id),
                "--db", str(db),
                "--image", str(out),
                "--output-dir", str(report_dir),
                "--no-open", "--yes",
            ]
        )
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            code = cli.cmd_surgical(args)
        self.assertEqual(code, 0)
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_bytes()[4 << 20 : (4 << 20) + 4], b"\xAB" * 4)
        check = Store(db)
        stats = check.stats(scan_id)
        self.assertEqual(stats["surgical_recovered_bytes"], 1 << 20)
        self.assertTrue(stats["surgical_complete"])
        self.assertFalse(check.bad_blocks(scan_id, state="bad"))
        md = report_dir / f"scan-{scan_id}-report.md"
        self.assertTrue(md.is_file())
        self.assertIn("定点找回", md.read_text(encoding="utf-8"))
        check.close()


if __name__ == "__main__":
    unittest.main()
