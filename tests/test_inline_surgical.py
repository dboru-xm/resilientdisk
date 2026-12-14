"""V1.2.0 任务 1 回归：scan 内联 4K 降级（--inline-surgical）。"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import cli, scan
from resilientdisk.image import ImageWriter
from resilientdisk.readers import FileReader, HealthCheck, ReadError
from resilientdisk.scan import DeviceLost, ScanConfig, ScanEngine, build_plan
from resilientdisk.store import Store
from resilientdisk.synth import FaultyReader
from resilientdisk.util import IntervalSet

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("inline_surgical") / f"{name}.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def source_file(name: str, size: int) -> Path:
    path = work_dir("inline_surgical") / name
    with open(path, "wb") as handle:
        handle.write(b"\xAB" * size)
    return path


class InlineReader(FaultyReader):
    """可记录读取序列、可切换在线/离线健康检查的故障注入读取器。"""

    def __init__(self, inner, bad_ranges=(), online: bool = True, fatal_after=None):
        super().__init__(inner, bad_ranges=bad_ranges, fatal_after=fatal_after)
        self.online = bool(online)
        self.health_calls = 0
        self.reads_log: list[tuple[int, int]] = []

    def read_at(self, offset, length, timeout_s=None):
        self.reads_log.append((int(offset), int(length)))
        return super().read_at(offset, length, timeout_s=timeout_s)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return HealthCheck(
            ok=self.online, method="check_verify",
            online=self.online, verified=True,
            check_verify_ok=self.online, lba0_ok=self.online,
        )


class TimeoutBlockReader(InlineReader):
    """指定区间读取超时（winerror=None, timeout=True），用于验证不触发 inline。"""

    def __init__(self, inner, timeout_ranges=(), online: bool = True):
        super().__init__(inner, bad_ranges=(), online=online)
        self.timeout_ranges = [tuple(item) for item in timeout_ranges]

    def read_at(self, offset, length, timeout_s=None):
        self.reads_log.append((int(offset), int(length)))
        for start, end in self.timeout_ranges:
            if offset < end and offset + length > start:
                self.reads += 1
                raise ReadError("模拟读取超时", offset, length, timeout=True)
        return FaultyReader.read_at(self, offset, length, timeout_s=timeout_s)


def make_config(**overrides) -> ScanConfig:
    values = dict(
        block_size=512 << 10,
        retries=0,
        retry_delay_s=0,
        timeout_s=3.0,
        slow_ms=100_000,
        checkpoint_s=0,
        escape_after=100,
        escape_step=1 << 20,
        escape_max_step=8 << 20,
        forced_escape_step=4 << 20,
        probe_size=4096,
        lost_after=3,
        cooldown_s=0,
        rescan_enabled=False,
        rescan_step=4096,
        rescan_timeout_s=1.0,
        rescan_retries=0,
        health_min_interval_s=0,
        inline_surgical=True,
        inline_surgical_step=4096,
        inline_surgical_max_bytes=1 << 20,
        inline_surgical_escape_after=8,
        inline_surgical_fail_stop=16,
        inline_surgical_pause_every=0,
        inline_surgical_pause_seconds=0.5,
    )
    values.update(overrides)
    return ScanConfig(**values)


class TestInlineSurgical(unittest.TestCase):
    def _prepare(self, name: str, size: int, config: ScanConfig, bad_ranges):
        source = source_file(f"{name}.img", size)
        store = fresh_store(name)
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=bad_ranges, online=True
        )
        return source, store, scan_id, plan, reader

    def test_512k_failure_online_downgrades_to_4k_partial_success(self):
        size = 2 << 20
        config = make_config()
        source, store, scan_id, plan, reader = self._prepare(
            "partial", size, config, [(8192, 12288)]
        )
        out = work_dir("inline_surgical") / "partial_out.img"
        if out.exists():
            out.unlink()
        writer = ImageWriter(out, size)
        stats = ScanEngine(reader, store, scan_id, config, image=writer).run(plan)
        writer.close()
        reader.close()

        self.assertEqual(stats["status"], "done")
        self.assertEqual(stats["inline_surgical_events"], 1)
        self.assertEqual(stats["inline_surgical_recovered_bytes"], (512 << 10) - 4096)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 4096)
        self.assertEqual(stats["bad_bytes"], 4096)
        self.assertEqual(stats["healthy_bytes"], size - 4096)
        self.assertEqual(stats["healthy_bytes"] + stats["bad_bytes"], size)
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(
            [(int(row["start"]), int(row["end"])) for row in rows], [(8192, 12288)]
        )
        self.assertIn("内联 4K 降级确认坏块", rows[0]["error"])
        recovered = store.recovered_ranges(scan_id, source="inline_surgical")
        self.assertGreater(len(recovered), 0)
        self.assertEqual(
            sum(int(row["end"]) - int(row["start"]) for row in recovered),
            (512 << 10) - 4096,
        )
        data = out.read_bytes()
        self.assertEqual(data[8192:12288], b"\x00" * 4096)
        self.assertEqual(data[12288:12292], b"\xAB\xAB\xAB\xAB")
        # 进入降级的是当前块内的 4K 子读；处理完立刻回到 512K。
        self.assertEqual(reader.reads_log[0], (0, 512 << 10))
        self.assertIn((512 << 10, 512 << 10), reader.reads_log)
        sub_reads = [length for _offset, length in reader.reads_log if length == 4096]
        self.assertEqual(len(sub_reads), (512 << 10) // 4096)
        store.close()

    def test_offline_device_raises_before_inline(self):
        size = 1 << 20
        config = make_config(lost_after=1)
        source = source_file("offline.img", size)
        store = fresh_store("offline")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(0, size)], online=False
        )
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        stats = store.stats(scan_id)
        self.assertEqual(store.get_scan(scan_id)["status"], "device_lost")
        self.assertEqual(int(stats.get("inline_surgical_events", 0) or 0), 0)
        self.assertEqual(store.bad_blocks(scan_id), [])
        self.assertGreaterEqual(reader.health_calls, 1)
        store.close()

    def test_timeout_failure_does_not_trigger_inline(self):
        size = 1 << 20
        config = make_config(health_min_interval_s=5.0)
        source = source_file("timeout.img", size)
        store = fresh_store("timeout")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = TimeoutBlockReader(
            FileReader(str(source)), timeout_ranges=[(0, 512 << 10)], online=True
        )
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(int(stats.get("inline_surgical_events", 0) or 0), 0)
        self.assertEqual(int(stats.get("inline_surgical_recovered_bytes", 0) or 0), 0)
        self.assertEqual(stats["bad_bytes"], 512 << 10)
        self.assertEqual(
            [length for _offset, length in reader.reads_log if length == 4096], []
        )
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(len(rows), 1)
        self.assertEqual((int(rows[0]["start"]), int(rows[0]["end"])), (0, 512 << 10))
        store.close()

    def test_max_bytes_stops_downgrade_and_marks_rest_bad(self):
        size = 1 << 20
        config = make_config(inline_surgical_max_bytes=8192)
        source = source_file("maxbytes.img", size)
        store = fresh_store("maxbytes")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(0, 512 << 10)], online=True
        )
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["inline_surgical_events"], 1)
        self.assertEqual(stats["inline_surgical_recovered_bytes"], 0)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 8192)
        self.assertEqual(stats["bad_bytes"], 512 << 10)
        sub_reads = [length for _offset, length in reader.reads_log if length == 4096]
        self.assertEqual(len(sub_reads), 2, "max-bytes=8K 只允许 2 个 4K 子读")
        rows = store.bad_blocks(scan_id, state="bad")
        # 两个精确 4K 坏块 + 一段未逐 4K 验证的剩余部分。
        self.assertEqual(len(rows), 3)
        self.assertEqual((int(rows[-1]["start"]), int(rows[-1]["end"])), (8192, 512 << 10))
        self.assertIn("max_bytes", rows[-1]["error"])
        # 512K 块处理完回到 512K 步长继续后面的健康块。
        self.assertIn((512 << 10, 512 << 10), reader.reads_log)
        store.close()

    def test_fail_stop_stops_after_consecutive_4k_failures(self):
        size = 1 << 20
        config = make_config(inline_surgical_fail_stop=4)
        source = source_file("failstop.img", size)
        store = fresh_store("failstop")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(0, 512 << 10)], online=True
        )
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["inline_surgical_events"], 1)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 4 * 4096)
        self.assertEqual(stats["bad_bytes"], 512 << 10)
        sub_reads = [length for _offset, length in reader.reads_log if length == 4096]
        self.assertEqual(len(sub_reads), 4, "fail-stop=4 只允许 4 个连续失败的 4K 子读")
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(len(rows), 5)
        self.assertEqual(
            (int(rows[-1]["start"]), int(rows[-1]["end"])), (4 * 4096, 512 << 10)
        )
        self.assertIn("fail_stop", rows[-1]["error"])
        store.close()

    def test_consecutive_inline_blocks_trigger_forced_escape_and_pass2_queue(self):
        size = 16 << 20
        config = make_config(
            block_size=512 << 10,
            inline_surgical_escape_after=2,
            forced_escape_step=4 << 20,
            rescan_enabled=True,
            rescan_step=1 << 20,
        )
        source = source_file("escape.img", size)
        store = fresh_store("escape")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(0, size)], online=True
        )
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(stats["inline_surgical_events"], 2)
        self.assertEqual(stats["inline_surgical_forced_escapes"], 1)
        self.assertGreaterEqual(stats["forced_escapes"], 1)
        self.assertGreater(stats["escaped_bytes"], 0)
        jobs = store.rescan_jobs(scan_id)
        self.assertTrue(jobs)
        self.assertTrue(
            any(int(job["start"]) == (1 << 20) for job in jobs),
            "两个 512K 块降级后应从 1MB 起强制逃逸并进入 Pass 2 队列",
        )
        store.close()

    def test_default_off_matches_v111_behavior(self):
        size = 1 << 20
        config = make_config(
            inline_surgical=False,
            lost_after=3,
            health_min_interval_s=5.0,
        )
        self.assertFalse(ScanConfig().inline_surgical)
        self.assertEqual(ScanConfig().inline_surgical_pause_every, 0)
        self.assertEqual(ScanConfig().inline_surgical_pause_seconds, 0.5)
        source = source_file("default_off.img", size)
        store = fresh_store("default_off")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(8192, 12288)], online=True
        )
        stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        self.assertEqual(int(stats.get("inline_surgical_events", 0) or 0), 0)
        self.assertEqual(int(stats.get("inline_surgical_recovered_bytes", 0) or 0), 0)
        self.assertEqual(stats["bad_bytes"], 512 << 10)
        rows = store.bad_blocks(scan_id, state="bad")
        self.assertEqual(len(rows), 1)
        self.assertEqual((int(rows[0]["start"]), int(rows[0]["end"])), (0, 512 << 10))
        self.assertEqual(reader.health_calls, 0, "默认关闭时不应触发在线降级健康检查")
        store.close()

    def test_device_loss_mid_inline_saves_sub_offset_and_resume_continues_from_4k(self):
        size = 1 << 20
        config = make_config()
        source, store, scan_id, plan, reader = self._prepare(
            "resume", size, config, [(8192, 12288)]
        )
        reader.fatal_after = 8
        with self.assertRaises(DeviceLost):
            ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        row = store.get_scan(scan_id)
        self.assertEqual(row["status"], "device_lost")
        # 初始 512K 失败 + 7 个 4K 子读，第 8 个 4K 子读掉线；断点是当前 4K 偏移。
        resume_offset = int(row["resume_offset"])
        self.assertEqual(resume_offset, 7 * 4096)
        self.assertEqual(resume_offset % 4096, 0)
        saved = store.stats(scan_id)
        self.assertTrue(saved.get("inline_resume_active"))
        self.assertEqual(saved.get("inline_resume_block_start"), 0)
        self.assertEqual(saved.get("inline_resume_block_end"), 512 << 10)
        self.assertEqual(saved.get("inline_surgical_events"), 1)
        self.assertEqual(saved.get("inline_surgical_recovered_bytes"), 6 * 4096)
        self.assertEqual(saved.get("inline_surgical_bad_bytes"), 4096)
        self.assertEqual(
            [(int(r["start"]), int(r["end"])) for r in store.bad_blocks(scan_id)],
            [(8192, 12288)],
        )

        reader2 = InlineReader(
            FileReader(str(source)), bad_ranges=[(8192, 12288)], online=True
        )
        stats = ScanEngine(reader2, store, scan_id, config).run(
            plan,
            resume_region=int(row["resume_region"]),
            resume_offset=resume_offset,
            resume_pass=int(row["resume_pass"]),
        )
        reader2.close()
        # 续传的第一笔读取必须是从当前 4K 子偏移继续，而不是重读 512K 头。
        self.assertEqual(reader2.reads_log[0], (resume_offset, 4096))
        self.assertNotIn((0, 512 << 10), reader2.reads_log)
        self.assertIn((512 << 10, 512 << 10), reader2.reads_log)
        self.assertEqual(stats["inline_surgical_events"], 1, "续传不能重复计事件")
        self.assertEqual(stats["inline_surgical_recovered_bytes"], (512 << 10) - 4096)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 4096)
        self.assertEqual(stats["bad_bytes"], 4096)
        self.assertEqual(stats["healthy_bytes"], size - 4096)
        self.assertFalse(store.stats(scan_id).get("inline_resume_active"))
        recovered = store.recovered_ranges(scan_id, source="inline_surgical")
        self.assertEqual(
            sum(int(r["end"]) - int(r["start"]) for r in recovered),
            (512 << 10) - 4096,
        )
        store.close()

    def test_inline_pause_enters_cooldown_not_io_elapsed(self):
        size = 64 << 10
        config = make_config(
            block_size=64 << 10,
            inline_surgical_pause_every=2,
            inline_surgical_pause_seconds=1.0,
        )
        source = source_file("pause.img", size)
        store = fresh_store("pause")
        scan_id = store.create_scan(str(source.resolve()), "image", total_bytes=size)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        reader = InlineReader(
            FileReader(str(source)), bad_ranges=[(0, 4096)], online=True
        )
        clock = {"now": 0.0}
        sleeps: list[float] = []

        def fake_monotonic() -> float:
            return clock["now"]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(float(seconds))
            clock["now"] += float(seconds)

        with mock.patch.object(scan.time, "monotonic", fake_monotonic), \
             mock.patch.object(scan.time, "sleep", fake_sleep):
            stats = ScanEngine(reader, store, scan_id, config).run(plan)
        reader.close()
        # 64K 块里 1 个 4K 失败、15 个 4K 成功；每 2 个成功暂停 1s -> 7 次。
        self.assertEqual(sleeps, [1.0] * 7)
        self.assertEqual(stats["inline_surgical_events"], 1)
        self.assertEqual(stats["inline_surgical_recovered_bytes"], 15 * 4096)
        self.assertEqual(stats["inline_surgical_bad_bytes"], 4096)
        self.assertAlmostEqual(stats["inline_surgical_cooldown_s"], 7.0, places=2)
        self.assertAlmostEqual(stats["elapsed_s"], 7.0, places=2)
        self.assertAlmostEqual(stats["cooldown_s"], 7.0, places=2)
        self.assertLessEqual(stats["io_elapsed_s"], 0.05)
        self.assertLess(stats["io_elapsed_s"], stats["elapsed_s"] - 6.0)
        store.close()


class TestInlineCli(unittest.TestCase):
    def test_parser_defaults_and_overrides(self):
        parser = cli.build_parser()
        default = cli._scan_config(parser.parse_args(["scan", "--image", "x.img"]))
        self.assertFalse(default.inline_surgical)
        self.assertEqual(default.inline_surgical_step, 4096)
        self.assertEqual(default.inline_surgical_max_bytes, 1 << 20)
        self.assertEqual(default.inline_surgical_escape_after, 8)
        self.assertEqual(default.inline_surgical_fail_stop, 16)
        self.assertEqual(default.inline_surgical_pause_every, 0)
        self.assertEqual(default.inline_surgical_pause_seconds, 0.5)
        args = parser.parse_args(
            [
                "scan", "--image", "x.img", "--inline-surgical",
                "--inline-surgical-step", "8K",
                "--inline-surgical-max-bytes", "256K",
                "--inline-surgical-escape-after", "3",
                "--inline-surgical-fail-stop", "5",
                "--inline-surgical-pause-every", "64",
                "--inline-surgical-pause-seconds", "1.0",
            ]
        )
        config = cli._scan_config(args)
        self.assertTrue(config.inline_surgical)
        self.assertEqual(config.inline_surgical_step, 8192)
        self.assertEqual(config.inline_surgical_max_bytes, 256 << 10)
        self.assertEqual(config.inline_surgical_escape_after, 3)
        self.assertEqual(config.inline_surgical_fail_stop, 5)
        self.assertEqual(config.inline_surgical_pause_every, 64)
        self.assertEqual(config.inline_surgical_pause_seconds, 1.0)
        # ScanConfig 序列化往返保留 inline 参数（resume 从 config_json 恢复）。
        restored = ScanConfig.from_dict(config.to_dict())
        self.assertTrue(restored.inline_surgical)
        self.assertEqual(restored.inline_surgical_fail_stop, 5)

    def test_scan_help_documents_inline_surgical(self):
        parser = cli.build_parser()
        subparsers = next(
            action for action in parser._actions
            if getattr(action, "choices", None) and "scan" in action.choices
        )
        help_text = subparsers.choices["scan"].format_help()
        for option in (
            "--inline-surgical", "--inline-surgical-step",
            "--inline-surgical-max-bytes", "--inline-surgical-escape-after",
            "--inline-surgical-fail-stop", "--inline-surgical-pause-every",
            "--inline-surgical-pause-seconds",
        ):
            self.assertIn(option, help_text)


if __name__ == "__main__":
    unittest.main()
