import os
import unittest
from pathlib import Path

from resilientdisk.image import ImageError, ImageWriter
from resilientdisk.readers import BlockReader, FileReader, ReadError
from resilientdisk.scan import (
    DeviceLost,
    ScanConfig,
    ScanControl,
    ScanEngine,
    build_plan,
)
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("rescue") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def patterned_image(path: Path, size: int, byte: int = 0xAB) -> None:
    with open(path, "wb") as handle:
        handle.write(bytes([byte]) * size)


class DeadAfter(BlockReader):
    """前 N 次读取正常，之后整盘失败（非 fatal 错误码，用于验证健康回读熔断）。"""

    def __init__(self, inner: BlockReader, after: int):
        self.inner = inner
        self.size = inner.size
        self.sector_size = inner.sector_size
        self.after = after
        self.reads = 0

    def read_at(self, offset, length, timeout_s=None):
        self.reads += 1
        if self.reads > self.after:
            raise ReadError("模拟整盘失效", offset, length, winerror=23)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def close(self):
        self.inner.close()


class StopAfterRead(FileReader):
    def __init__(self, path, control: ScanControl):
        super().__init__(path)
        self.control = control

    def read_at(self, offset, length, timeout_s=None):
        data = super().read_at(offset, length, timeout_s=timeout_s)
        self.control.request_stop()
        return data


class TestImageWriter(unittest.TestCase):
    def setUp(self):
        self.dir = work_dir("rescue")
        self.path = self.dir / "image-test.img"
        for suffix in ("",):
            candidate = Path(str(self.path) + suffix)
            if candidate.exists():
                candidate.unlink()

    def tearDown(self):
        if self.path.exists():
            self.path.unlink()

    def test_preallocate_and_zero_fill(self):
        size = 8 << 20
        writer = ImageWriter(self.path, size)
        self.assertEqual(self.path.stat().st_size, size)
        writer.write(0, b"A" * (1 << 20))
        writer.write_zeros(2 << 20, 1 << 20)
        writer.sync()
        self.assertEqual(writer.written, 2 << 20)
        writer.close()
        data = self.path.read_bytes()
        self.assertEqual(len(data), size)
        self.assertEqual(data[:4], b"AAAA")
        self.assertEqual(data[1 << 20 : (1 << 20) + 4], b"\x00\x00\x00\x00")
        self.assertEqual(data[2 << 20 : (2 << 20) + 4], b"\x00\x00\x00\x00")

    def test_resume_does_not_truncate(self):
        size = 4 << 20
        writer = ImageWriter(self.path, size)
        writer.write(0, b"A" * (1 << 20))
        writer.close()
        writer = ImageWriter(self.path, size, resume=True)
        writer.write(1 << 20, b"B" * (1 << 20))
        writer.close()
        data = self.path.read_bytes()
        self.assertEqual(len(data), size)
        self.assertEqual(data[:4], b"AAAA")
        self.assertEqual(data[1 << 20 : (1 << 20) + 4], b"BBBB")

    def test_refuse_to_overwrite_without_flag(self):
        writer = ImageWriter(self.path, 1 << 20)
        writer.write(0, b"x")
        writer.close()
        with self.assertRaises(ImageError):
            ImageWriter(self.path, 1 << 20)
        replacement = ImageWriter(self.path, 1 << 20, overwrite=True)
        replacement.close()
        self.assertEqual(self.path.stat().st_size, 1 << 20)


class TestRescueScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("rescue")
        cls.size = 32 << 20
        cls.image_path = cls.dir / "pattern.img"
        patterned_image(cls.image_path, cls.size)

    def _plan_and_store(self, config, name):
        store = fresh_store(name)
        scan_id = store.create_scan("pattern.img", "image", total_bytes=self.size)
        plan = build_plan(None, IntervalSet(), self.size, config)
        store.save_plan(scan_id, plan.to_rows())
        return store, scan_id, plan

    def test_escape_skips_large_bad_region(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=1,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=4 << 20,
            probe_size=4096,
            lost_after=100,
        )
        store, scan_id, plan = self._plan_and_store(config, "escape")
        reader = FaultyReader(FileReader(str(self.image_path)), bad_ranges=[(8 << 20, 24 << 20)])
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreater(stats["escaped_bytes"], 0)
        self.assertGreaterEqual(stats["bad_bytes"], 16 << 20)
        self.assertLessEqual(stats["bad_bytes"], 18 << 20)
        rows = store.bad_blocks(scan_id)
        self.assertTrue(any("逃逸模式" in (row["error"] or "") for row in rows))
        store.close()

    def test_escape_image_zeros_bad_and_keeps_good_data(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=1,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=4 << 20,
            probe_size=4096,
            lost_after=100,
        )
        store, scan_id, plan = self._plan_and_store(config, "escape_img")
        out = self.dir / "escape-out.img"
        if out.exists():
            out.unlink()
        writer = ImageWriter(out, self.size)
        reader = FaultyReader(FileReader(str(self.image_path)), bad_ranges=[(8 << 20, 24 << 20)])
        stats = ScanEngine(reader, store, scan_id, config, image=writer).run(plan)
        reader.close()
        writer.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreater(stats["image_written_bytes"], 0)
        with open(out, "rb") as handle:
            self.assertEqual(handle.read(4), b"\xAB\xAB\xAB\xAB")
            handle.seek(1 << 20)
            self.assertEqual(handle.read(4), b"\xAB\xAB\xAB\xAB")
            handle.seek(20 << 20)
            self.assertEqual(handle.read(4), b"\x00\x00\x00\x00")
            handle.seek(31 << 20)
            self.assertEqual(handle.read(4), b"\xAB\xAB\xAB\xAB")
        store.close()

    def test_device_lost_after_consecutive_failures(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=1,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=100,
            lost_after=3,
        )
        store, scan_id, plan = self._plan_and_store(config, "dead")
        reader = DeadAfter(FileReader(str(self.image_path)), after=2)
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        row = store.get_scan(scan_id)
        self.assertEqual(row["status"], "device_lost")
        self.assertEqual(row["resume_offset"], 4 << 20)
        # 判定掉盘的那一块不落坏块表，续传时会重读，避免重复计数。
        self.assertEqual(len(store.bad_blocks(scan_id)), 2)
        store.close()

    def test_stop_saves_paused_offset(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=1,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=100,
            lost_after=100,
        )
        store, scan_id, plan = self._plan_and_store(config, "stop")
        control = ScanControl()
        reader = StopAfterRead(str(self.image_path), control)
        stats = ScanEngine(reader, store, scan_id, config, control=control).run(plan)
        reader.close()
        self.assertEqual(stats["status"], "paused")
        row = store.get_scan(scan_id)
        self.assertEqual(row["status"], "paused")
        self.assertEqual(row["resume_offset"], 1 << 20)
        store.close()


if __name__ == "__main__":
    unittest.main()
