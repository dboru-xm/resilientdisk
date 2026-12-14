"""V1.1.0 任务 2 回归：健康检查在线 → 强制逃逸；离线 → 熔断。

现场问题（V1.0.1 实测 131 次假死）：散点物理坏区连续 3 块失败后，旧代码
把 ``IOCTL_STORAGE_CHECK_VERIFY`` 的 ``ACCESS_DENIED(5)`` 直接当成掉盘，
于是 ``逃逸 0 B``、``补扫 0 B``，Pass 2 永远没有机会执行。

新语义：盘符还在 + LBA 0 能读 → 设备在线，只是坏区，立刻 4MB/8MB 逃逸；
盘符消失 / CHECK_VERIFY 与 LBA 0 全部失败 → 才熔断。
"""

from __future__ import annotations

import time
import unittest

from resilientdisk.image import ImageWriter
from resilientdisk.readers import BlockReader, FileReader, HealthCheck, ReadError
from resilientdisk.scan import DeviceLost, ScanConfig, ScanEngine, build_plan
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("escape_online") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


class OnlineBadReader(BlockReader):
    """指定区间读取失败，但健康检查固定返回“设备在线”。

    这正是实测场景：CHECK_VERIFY 可能返回 ACCESS_DENIED，但盘符还在、
    LBA 0 仍可读——设备在线，只是当前区域是物理坏区。
    """

    def __init__(self, size: int, bad_ranges=(), online: bool = True):
        self.size = int(size)
        self.sector_size = 512
        self.bad_ranges = [tuple(item) for item in bad_ranges]
        self.online = bool(online)
        self.health_calls = 0
        self.probe_offsets: list[int] = []
        self.read_offsets: list[int] = []

    def read_at(self, offset, length, timeout_s=None):
        self.read_offsets.append(int(offset))
        if int(length) <= 65536:
            self.probe_offsets.append(int(offset))
        for start, end in self.bad_ranges:
            if offset < end and offset + length > start:
                raise ReadError("模拟物理坏区", offset, length, winerror=23)
        return b"\xCD" * int(length)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return HealthCheck(
            ok=self.online,
            method="check_verify",
            winerror=None if self.online else 5,
            message="" if self.online else "ERROR_ACCESS_DENIED",
            online=self.online,
            verified=True,
            check_verify_ok=False,   # 关键：CHECK_VERIFY 失败
            lba0_ok=self.online,     # 但 LBA 0 能读 → 在线
        )


class OnlineFaultyReader(FaultyReader):
    """真实数据 + 坏区间；健康检查声明“已验证在线”。"""

    def health_check(self, timeout_s=None):
        return HealthCheck(
            ok=True, method="check_verify", online=True, verified=True,
            check_verify_ok=True, lba0_ok=True,
        )


class TestHealthCheckSemantics(unittest.TestCase):
    def test_online_true_even_when_check_verify_failed(self):
        check = HealthCheck(
            ok=False, method="check_verify", winerror=5,
            online=True, verified=True, check_verify_ok=False, lba0_ok=True,
        )
        self.assertTrue(check.is_verified)
        self.assertTrue(check.is_online)
        self.assertIn("设备在线", check.describe())
        self.assertIn("WinError 5", check.describe())

    def test_offline_when_both_probes_failed(self):
        check = HealthCheck(
            ok=False, method="check_verify", winerror=5,
            online=False, verified=True, check_verify_ok=False, lba0_ok=False,
        )
        self.assertFalse(check.is_online)
        self.assertIn("设备不在线", check.describe())

    def test_default_health_check_is_unverified(self):
        check = HealthCheck()
        self.assertFalse(check.is_verified)
        self.assertIsNone(check.is_online, "未验证时应返回 None，交给旧的 4K 回读兜底")


class TestForceEscape(unittest.TestCase):
    def _config(self, **overrides):
        values = dict(
            block_size=1 << 20,
            retries=0,
            retry_delay_s=0,
            checkpoint_s=0,
            escape_after=100,
            escape_step=1 << 20,
            escape_max_step=8 << 20,
            forced_escape_step=4 << 20,
            probe_size=4096,
            lost_after=3,
            cooldown_s=0,
            rescan_enabled=True,
            rescan_step=4096,
            rescan_timeout_s=1.0,
            rescan_retries=0,
            health_min_interval_s=0,
        )
        values.update(overrides)
        return ScanConfig(**values)

    def test_online_device_forces_escape_instead_of_circuit_break(self):
        size = 32 << 20
        config = self._config()
        store = fresh_store("online_escape")
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = OnlineBadReader(size, bad_ranges=[(0, 3 << 20)])
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["status"], "done", "设备在线时绝不能熔断")
        self.assertGreaterEqual(stats["forced_escapes"], 1)
        self.assertGreater(stats["escaped_bytes"], 0)
        self.assertGreaterEqual(stats["health_online"], 1)
        self.assertEqual(stats["health_offline"], 0)
        # 强制的第一跳必须是 4M（从 3M 跳到 7M），不是 1M。
        self.assertIn((3 << 20) + (4 << 20), reader.probe_offsets)
        # 逃逸区间必须进入 Pass 2 补扫队列。
        self.assertTrue(store.pending_rescans(scan_id) or stats.get("rescan_jobs"))
        store.close()

    def test_offline_device_still_circuit_breaks(self):
        size = 16 << 20
        config = self._config(rescan_enabled=False)
        store = fresh_store("offline_break")
        scan_id = store.create_scan("\\\\.\\Y:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = OnlineBadReader(size, bad_ranges=[(0, size)], online=False)
        with self.assertRaises(DeviceLost) as caught:
            ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertIn("疑似假死", str(caught.exception))
        self.assertEqual(store.get_scan(scan_id)["status"], "device_lost")
        store.close()

    def test_forced_escape_step_is_configurable_to_8m(self):
        size = 32 << 20
        config = self._config(forced_escape_step=8 << 20)
        store = fresh_store("online_8m")
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = OnlineBadReader(size, bad_ranges=[(0, 3 << 20)])
        ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertIn((3 << 20) + (8 << 20), reader.probe_offsets)
        store.close()

    def test_pass2_recovers_island_after_forced_escape(self):
        size = 32 << 20
        source = work_dir("escape_online") / "pattern_escape.img"
        source.write_bytes(b"\xAB" * size)
        config = self._config(forced_escape_step=4 << 20)
        store = fresh_store("online_pass2")
        scan_id = store.create_scan("pattern.img", "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        out = work_dir("escape_online") / "escape-out.img"
        if out.exists():
            out.unlink()
        writer = ImageWriter(out, size)
        reader = OnlineFaultyReader(
            FileReader(str(source)), bad_ranges=[(8 << 20, 10 << 20), (12 << 20, 24 << 20)]
        )
        stats = ScanEngine(reader, store, scan_id, config, image=writer).run(plan)
        reader.close()
        writer.close()
        self.assertEqual(stats["status"], "done")
        self.assertGreaterEqual(stats["rescued_bytes"], 1 << 20)
        data = out.read_bytes()
        self.assertEqual(data[10 << 20 : (10 << 20) + 4], b"\xAB" * 4)
        self.assertEqual(data[20 << 20 : (20 << 20) + 4], b"\x00" * 4)
        store.close()

    def test_health_check_is_throttled_by_interval(self):
        """Pass 2 是 4K 步长：不能每 3 个失败就打开一次卷。"""
        size = 1 << 20
        config = self._config(health_min_interval_s=60.0, lost_after=1)
        store = fresh_store("throttle")
        scan_id = store.create_scan("\\\\.\\Z:", "volume", total_bytes=size)
        engine = ScanEngine(OnlineBadReader(size), store, scan_id, config)
        stats = {"health_checks": 0}
        first = engine._note_failure(0, 23, stats)
        second = engine._note_failure(4096, 23, stats)
        self.assertEqual(first, "escape")
        self.assertEqual(second, "continue")
        self.assertEqual(stats["health_checks"], 1)
        store.close()

    def test_parser_exposes_forced_escape_step(self):
        from resilientdisk import cli

        args = cli.build_parser().parse_args(
            ["scan", "--image", "x.img", "--forced-escape-step", "8M"]
        )
        config = cli._scan_config(args)
        self.assertEqual(config.forced_escape_step, 8 << 20)
        default = cli._scan_config(
            cli.build_parser().parse_args(["scan", "--image", "x.img"])
        )
        self.assertEqual(default.forced_escape_step, 4 << 20)


if __name__ == "__main__":
    unittest.main()
