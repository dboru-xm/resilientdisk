import time
import unittest

from resilientdisk import cli
from resilientdisk.readers import BlockReader, FileReader, ReadError
from resilientdisk.scan import ScanConfig, ScanEngine, build_plan
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


class DeadAfter(BlockReader):
    """前 N 次读取正常，之后所有读取失败（非 fatal 错误码）。"""

    def __init__(self, inner: BlockReader, after: int):
        self.inner = inner
        self.size = inner.size
        self.sector_size = inner.sector_size
        self.after = after
        self.reads = 0

    def read_at(self, offset, length, timeout_s=None):
        self.reads += 1
        if self.reads > self.after:
            raise ReadError("模拟设备不再响应", offset, length, winerror=1117)
        return self.inner.read_at(offset, length, timeout_s=timeout_s)

    def close(self):
        self.inner.close()


def fresh_store(name: str) -> Store:
    path = work_dir("gentle") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


class TestRescueConfigDefaults(unittest.TestCase):
    def _config(self, extra):
        args = cli.build_parser().parse_args(["scan", "--image", "x.img"] + extra)
        return cli._scan_config(args)

    def test_make_image_defaults_to_gentle(self):
        config = self._config(["--make-image", "y.img"])
        self.assertEqual(config.retries, 0)
        self.assertEqual(config.timeout_s, 3.0)
        self.assertEqual(config.block_size, 512 << 10)
        self.assertTrue(config.gentle)
        self.assertEqual(config.cooldown_s, 1.5)
        self.assertEqual(config.escape_after, 2)
        self.assertEqual(config.escape_step, 1 << 20)
        self.assertEqual(config.escape_max_step, 4 << 20)

    def test_explicit_cli_overrides_make_image_defaults(self):
        config = self._config(
            [
                "--make-image", "y.img",
                "--retries", "3",
                "--timeout", "20",
                "--block-size", "1M",
                "--no-gentle",
                "--cooldown", "0",
                "--escape-after", "5",
                "--escape-max-step", "8M",
            ]
        )
        self.assertEqual(config.retries, 3)
        self.assertEqual(config.timeout_s, 20.0)
        self.assertEqual(config.block_size, 1 << 20)
        self.assertFalse(config.gentle)
        self.assertEqual(config.cooldown_s, 0.0)
        self.assertEqual(config.escape_after, 5)
        self.assertEqual(config.escape_max_step, 8 << 20)

    def test_normal_scan_defaults_unchanged(self):
        config = self._config([])
        self.assertEqual(config.retries, 3)
        self.assertEqual(config.timeout_s, 30.0)
        self.assertEqual(config.block_size, 1 << 20)
        self.assertFalse(config.gentle)
        self.assertEqual(config.cooldown_s, 0.0)
        self.assertEqual(config.escape_max_step, 32 << 20)

    def test_gentle_flag_without_image(self):
        config = self._config(["--gentle"])
        self.assertTrue(config.gentle)
        self.assertEqual(config.cooldown_s, 1.5)
        self.assertEqual(config.retries, 3)
        self.assertEqual(config.timeout_s, 30.0)


class TestGentleEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = work_dir("gentle")
        cls.size = 32 << 20
        cls.image = cls.dir / "pattern.img"
        with open(cls.image, "wb") as handle:
            handle.write(b"\xAB" * cls.size)

    def _run(self, config, reader, name):
        store = fresh_store(name)
        scan_id = store.create_scan("pattern.img", "image", total_bytes=self.size)
        plan = build_plan(None, IntervalSet(), self.size, config)
        store.save_plan(scan_id, plan.to_rows())
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        return store, scan_id, stats

    def test_zero_retries_reads_once_and_records_bad(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            lost_after=100,
            escape_after=100,
        )
        reader = FaultyReader(FileReader(str(self.image)), bad_ranges=[(4 << 20, 5 << 20)])
        store, scan_id, stats = self._run(config, reader, "zero_retry")
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attempts"], 1)
        self.assertEqual(stats["retries"], 0)
        self.assertEqual(stats["bad_bytes"], 1 << 20)
        store.close()

    def test_gentle_cooldown_after_failure(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            lost_after=100,
            escape_after=100,
            gentle=True,
            cooldown_s=0.2,
        )
        reader = FaultyReader(FileReader(str(self.image)), bad_ranges=[(4 << 20, 5 << 20)])
        began = time.monotonic()
        store, _scan_id, stats = self._run(config, reader, "cooldown")
        elapsed = time.monotonic() - began
        self.assertEqual(stats["status"], "done")
        self.assertGreaterEqual(elapsed, 0.18)  # 至少一次 0.2s 冷却
        store.close()

    def test_gentle_never_does_health_read_or_stops_on_bad_region(self):
        config = ScanConfig(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            lost_after=3,
            escape_after=2,
            escape_step=1 << 20,
            escape_max_step=4 << 20,
            probe_size=4096,
            gentle=True,
            cooldown_s=0,
        )
        reader = DeadAfter(FileReader(str(self.image)), after=2)
        store, scan_id, stats = self._run(config, reader, "gentle_dead")
        self.assertEqual(stats["status"], "done")
        self.assertGreater(stats["escaped_bytes"], 0)
        self.assertEqual(store.get_scan(scan_id)["status"], "done")
        store.close()


if __name__ == "__main__":
    unittest.main()
