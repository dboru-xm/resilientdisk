"""V1.3.3 回归：check 逃逸误判“坏块后 20GB 全判坏”、逃逸健康检查节流与体检口径。

现场（V1.3.2 check H: scan #9）：
* check 配置 escape_after=2 < lost_after=3、health_min_interval_s=5；
* 连续两次 1110 后未做健康检查就进入逃逸；逃逸探测 39ms 内全部快速失败；
* `_note_failure` 的时间节流把跨阈值健康检查吞掉，`_escape` 忽略返回值一路
  加倍步长到区域末尾，把 22.3GB 未验证尾部记成 bad，status=done、退出 0。

V1.3.3 不变量：
* 新的连续失败串第一次达到 lost_after 时必须真正健康检查（不受 interval 节流）；
* 同一串失败已经检查在线后，后续阈值仍按 interval 节流，避免检查风暴；
* 逃逸探测全失败时，记录逃逸区间前必须有最后一次真实健康确认；
* 离线 -> DeviceLost，DB device_lost，check CLI 退出 3，报告不是 done；
* 在线逃逸 + Pass 2 语义保持；
* check 报告把“已验证坏块”和“逃逸未验证跳过”分开，未完成时结论为无法判断。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import time
import unittest
from pathlib import Path
from unittest import mock

from resilientdisk import cli, eventlog, scan as scan_module
from resilientdisk.check import (
    CONCLUSION_BACKUP,
    CONCLUSION_HEALTHY,
    CONCLUSION_UNKNOWN,
    build_check_report,
    export_check_report,
    render_check_markdown,
)
from resilientdisk.readers import (
    DEVICE_HARD_WINERRORS,
    FATAL_WINERRORS,
    BlockReader,
    HealthCheck,
    ReadError,
)
from resilientdisk.scan import (
    OFFLINE_CONFIRM_RETRIES,
    DeviceLost,
    ScanConfig,
    ScanEngine,
    build_plan,
)
from resilientdisk.store import Store
from resilientdisk.util import IntervalSet

from helpers import work_dir


def fresh_store(name: str) -> Store:
    path = work_dir("v133_check_escape") / name
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def online_check() -> HealthCheck:
    return HealthCheck(
        ok=True, method="lba0", online=True, verified=True,
        check_verify_ok=False, lba0_ok=True, drive_letter=True,
        check_verify_winerror=5, check_verify_message="[Errno 5] 拒绝访问。",
    )


def offline_check() -> HealthCheck:
    return HealthCheck(
        ok=False, method="check_verify", winerror=5, message="[Errno 5] 拒绝访问。",
        online=False, verified=True, check_verify_ok=False, lba0_ok=False,
        drive_letter=True,
        check_verify_winerror=5, check_verify_message="[Errno 5] 拒绝访问。",
        lba0_winerror=21, lba0_message="ERROR_NOT_READY",
    )


def check_like_config(**overrides) -> ScanConfig:
    values = dict(
        block_size=512 << 10,
        retries=0,
        retry_delay_s=0.0,
        timeout_s=10.0,
        slow_ms=1000,
        checkpoint_s=0,
        escape_after=2,
        escape_step=1 << 20,
        escape_max_step=32 << 20,
        probe_size=4096,
        forced_escape_step=4 << 20,
        lost_after=3,
        probe_timeout_s=5.0,
        health_min_interval_s=3600.0,
        gentle=False,
        cooldown_s=0.0,
        rescan_enabled=False,
        rescan_step=4096,
        rescan_timeout_s=2.0,
        rescan_retries=0,
    )
    values.update(overrides)
    return ScanConfig(**values)


class ScriptedHealthReader(BlockReader):
    """read_at 失败/不参与；health_check 按脚本返回，记录调用次数。"""

    size = 16 << 20
    sector_size = 512

    def __init__(self, checks):
        self.checks = list(checks)
        self.health_calls = 0

    def read_at(self, offset, length, timeout_s=None):
        raise ReadError("测试器不应被读取", offset, length, winerror=23)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        return self.checks[min(self.health_calls - 1, len(self.checks) - 1)]


class DeadAfterOffsetReader(BlockReader):
    """dead_from 之前可读，之后所有 512K 读取与 4K 探测都抛指定 WinError。

    ``online_checks`` 控制前 N 次健康检查返回在线（模拟进入故障前刚做过
    一次在线健康检查），之后永远返回 verified-offline。
    """

    def __init__(
        self,
        size: int,
        dead_from: int,
        winerror: int = 23,
        online_checks: int = 0,
        always_online: bool = False,
    ):
        self.size = int(size)
        self.sector_size = 512
        self.dead_from = int(dead_from)
        self.winerror = int(winerror)
        self.online_checks = int(online_checks)
        self.always_online = bool(always_online)
        self.health_calls = 0
        self.read_offsets: list[int] = []
        self.probe_offsets: list[int] = []
        self.label = "synthetic-v133"

    def read_at(self, offset, length, timeout_s=None):
        self.read_offsets.append(int(offset))
        if int(length) <= 65536:
            self.probe_offsets.append(int(offset))
        if int(offset) + int(length) <= self.dead_from:
            return b"\x5A" * int(length)
        raise ReadError("模拟读取失败", offset, length, winerror=self.winerror)

    def health_check(self, timeout_s=None):
        self.health_calls += 1
        if self.always_online:
            return online_check()
        if self.online_checks > 0:
            self.online_checks -= 1
            return online_check()
        return offline_check()

    def close(self):
        return None


class TestEscapeHealthGate(unittest.TestCase):
    def _engine(self, name: str, reader, config: ScanConfig) -> tuple[Store, int, ScanEngine]:
        store = fresh_store(name)
        self.addCleanup(store.close)
        scan_id = store.create_scan("\\\\.\\X:", "volume", total_bytes=reader.size)
        engine = ScanEngine(reader, store, scan_id, config)
        return store, scan_id, engine

    def test_cross_threshold_check_not_swallowed_by_recent_health_check(self):
        # 模拟上一次在线健康检查发生在 interval 内（1 秒前），但当前是一串新失败。
        reader = ScriptedHealthReader([offline_check()])
        config = check_like_config(health_min_interval_s=5.0)
        store, _scan_id, engine = self._engine("threshold_offline.db", reader, config)
        engine._last_health_check_at = time.monotonic()
        stats = {"health_checks": 0}
        with mock.patch.object(scan_module, "OFFLINE_CONFIRM_DELAY_S", 0.0):
            self.assertEqual(engine._note_failure(0, 23, stats, hard_immediate=False), "continue")
            self.assertEqual(engine._note_failure(512 << 10, 23, stats, hard_immediate=False), "continue")
            self.assertEqual(reader.health_calls, 0, "未到阈值不应检查")
            with self.assertRaises(DeviceLost):
                engine._note_failure(1 << 20, 23, stats, hard_immediate=False)
        self.assertEqual(reader.health_calls, 1 + OFFLINE_CONFIRM_RETRIES)
        self.assertEqual(stats["health_checks"], 1)
        self.assertEqual(stats["health_offline"], 1)
        self.assertEqual(stats.get("health_online", 0), 0)

    def test_online_check_then_same_streak_thresholds_stay_throttled(self):
        reader = ScriptedHealthReader([online_check()])
        config = check_like_config(health_min_interval_s=3600.0, lost_after=3)
        _store, _scan_id, engine = self._engine("threshold_online_throttle.db", reader, config)
        stats = {"health_checks": 0}
        actions = [
            engine._note_failure(0, 23, stats, hard_immediate=False)
            for _ in range(6)
        ]
        self.assertEqual(actions[:3], ["continue", "continue", "escape"])
        self.assertEqual(actions[3:], ["continue", "continue", "continue"])
        self.assertEqual(reader.health_calls, 1, "同一串失败检查在线后不能每个失败都再检查")
        self.assertEqual(stats["health_checks"], 1)
        self.assertEqual(stats["health_online"], 1)

    def test_new_failure_burst_after_success_forces_new_threshold_check(self):
        reader = ScriptedHealthReader([online_check()])
        config = check_like_config(health_min_interval_s=3600.0, lost_after=3)
        _store, _scan_id, engine = self._engine("threshold_new_burst.db", reader, config)
        stats = {"health_checks": 0}
        for _ in range(3):
            engine._note_failure(0, 23, stats, hard_immediate=False)
        self.assertEqual(reader.health_calls, 1)
        # 模拟中间读到健康块：失败串清零，下一串失败跨阈值必须重新确认在线。
        engine._reset_failure_streak()
        for _ in range(3):
            engine._note_failure(4096, 23, stats, hard_immediate=False)
        self.assertEqual(reader.health_calls, 2)
        self.assertEqual(stats["health_checks"], 2)

    def test_fast_failure_offline_inside_escape_raises_without_recording_tail(self):
        size = 24 << 20
        dead_from = 2 << 20
        reader = DeadAfterOffsetReader(size, dead_from, winerror=23, online_checks=1)
        config = check_like_config()
        store, scan_id, engine = self._engine("escape_offline.db", reader, config)
        # 先用一次在线健康检查把 _last_health_check_at 设为近期（复刻真机现场）。
        with mock.patch.object(scan_module, "OFFLINE_CONFIRM_DELAY_S", 0.0):
            check = engine._health_check(0, {"health_checks": 0})
            self.assertTrue(check.is_online)
            plan = build_plan(None, IntervalSet(), size, config)
            store.save_plan(scan_id, plan.to_rows())
            with self.assertRaises(DeviceLost):
                engine.run(plan)
        row = store.get_scan(scan_id)
        stats = store.stats(scan_id)
        self.assertEqual(row["status"], "device_lost")
        self.assertEqual(stats.get("escaped_bytes", 0), 0, "离线时绝不能把尾部记录为逃逸坏区")
        self.assertLess(stats.get("bad_bytes", 0), 4 << 20, "只应记录真实失败的 512K 块")
        self.assertGreaterEqual(stats.get("health_offline", 0), 1)
        self.assertGreaterEqual(stats.get("health_checks", 0), 1)
        self.assertEqual(stats.get("scanned_bytes", 0), 2 << 20)
        # 掉盘后游标应停在逃逸起点前（3MB），续传会重读未确认区间。
        self.assertLess(int(row["resume_offset"]), 4 << 20)

    def test_media_changed_1110_is_hard_but_not_fatal_and_named(self):
        self.assertIn(1110, DEVICE_HARD_WINERRORS)
        self.assertNotIn(1110, FATAL_WINERRORS, "1110 可能瞬时媒体变化，不能无条件直接熔断")
        self.assertFalse(ReadError("媒体变化", 0, 512, winerror=1110).fatal)
        self.assertEqual(eventlog.winerror_name(1110), "ERROR_MEDIA_CHANGED")

    def test_media_changed_offline_raises_before_escape_tail(self):
        size = 24 << 20
        dead_from = 2 << 20
        reader = DeadAfterOffsetReader(size, dead_from, winerror=1110, online_checks=1)
        config = check_like_config()
        store, scan_id, engine = self._engine("media_changed_offline.db", reader, config)
        with mock.patch.object(scan_module, "OFFLINE_CONFIRM_DELAY_S", 0.0):
            check = engine._health_check(0, {"health_checks": 0})
            self.assertTrue(check.is_online)
            plan = build_plan(None, IntervalSet(), size, config)
            store.save_plan(scan_id, plan.to_rows())
            with self.assertRaises(DeviceLost):
                engine.run(plan)
        stats = store.stats(scan_id)
        self.assertEqual(store.get_scan(scan_id)["status"], "device_lost")
        self.assertEqual(stats.get("escaped_bytes", 0), 0)
        self.assertLess(stats.get("bad_bytes", 0), 4 << 20)
        self.assertGreaterEqual(stats.get("health_offline", 0), 1)

    def test_online_escape_all_probes_fail_still_records_escape_and_pass2(self):
        size = 16 << 20
        reader = DeadAfterOffsetReader(size, 1 << 20, winerror=23, always_online=True)
        config = check_like_config(
            escape_max_step=8 << 20,
            rescan_enabled=True,
            rescan_step=4096,
            rescan_timeout_s=1.0,
            rescan_retries=0,
        )
        store, scan_id, engine = self._engine("escape_online.db", reader, config)
        plan = build_plan(None, IntervalSet(), size, config)
        store.save_plan(scan_id, plan.to_rows())
        stats = engine.run(plan)
        self.assertEqual(stats["status"], "done")
        self.assertEqual(store.get_scan(scan_id)["status"], "done")
        self.assertGreater(stats["escaped_bytes"], 0)
        self.assertEqual(stats.get("health_offline", 0), 0)
        self.assertGreaterEqual(stats.get("health_online", 0), 1)
        self.assertTrue(stats.get("rescan_complete"))
        self.assertGreaterEqual(stats.get("rescan_jobs", 0), 1)
        # 逃逸阈值 + 退出前最终确认：只做少量检查，不是每个探针都检查。
        self.assertEqual(reader.health_calls, 2)
        self.assertLessEqual(stats.get("health_checks", 0), 2)


class TestCheckReportV133(unittest.TestCase):
    def setUp(self):
        self.base = work_dir("v133_check_escape") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.base, ignore_errors=True)
        self.base.mkdir(parents=True, exist_ok=True)

    def _new_scan(self, name: str, stats: dict, status: str = "done", error: str = ""):
        store = fresh_store(name)
        self.addCleanup(store.close)
        scan_id = store.create_scan(
            "\\\\.\\E:", "volume", fs_type="NTFS", sector_size=512,
            cluster_size=512, total_bytes=32 << 30,
            config={"mode": "check", "check_preset": "standard-check"},
        )
        store.merge_stats(scan_id, stats)
        store.update_scan(
            scan_id,
            status=status,
            error=error,
            finished_at="2026-12-16T18:00:00+08:00" if status == "done" else None,
        )
        return store, scan_id

    def test_done_check_separates_verified_bad_and_escaped_unverified(self):
        stats = {
            "healthy_bytes": 900_000,
            "slow_bytes": 0,
            "bad_bytes": 20_000,
            "escaped_bytes": 18_000,
            "scanned_bytes": 900_000,
            "planned_bytes": 1_000_000,
        }
        store, scan_id = self._new_scan("done_mixed.db", stats)
        report = build_check_report(store, scan_id)
        self.assertTrue(report["complete"])
        self.assertEqual(report["verified_bad_bytes"], 2_000)
        self.assertEqual(report["escaped_unverified_bytes"], 18_000)
        self.assertEqual(report["total_bad_bytes"], 20_000)
        self.assertEqual(report["rates"]["bad_bytes"], 2_000)
        self.assertEqual(report["rates"]["verified_bad_bytes"], 2_000)
        self.assertEqual(report["rates"]["escaped_unverified_bytes"], 18_000)
        self.assertEqual(report["rates"]["checked_bytes"], 902_000)
        self.assertAlmostEqual(
            report["rates"]["bad_percent"], 2_000 * 100.0 / 902_000
        )
        self.assertEqual(report["conclusion"], CONCLUSION_BACKUP)
        _payload, outputs = export_check_report(store, scan_id, self.base / "report")
        md = outputs["markdown"].read_text(encoding="utf-8")
        payload = json.loads(outputs["json"].read_text(encoding="utf-8"))
        self.assertIn("坏块率（已验证）", md)
        self.assertIn("逃逸未验证跳过", md)
        self.assertIn("不是已确认坏块", md)
        self.assertEqual(payload["escaped_unverified_bytes"], 18_000)
        self.assertEqual(payload["verified_bad_bytes"], 2_000)
        self.assertEqual(payload["total_bad_bytes"], 20_000)
        self.assertEqual(payload["rates"]["checked_bytes"], 902_000)

    def test_done_check_with_only_escaped_unverified_is_not_healthy(self):
        stats = {
            "healthy_bytes": 800_000,
            "slow_bytes": 0,
            "bad_bytes": 200_000,
            "escaped_bytes": 200_000,
            "scanned_bytes": 800_000,
        }
        store, scan_id = self._new_scan("done_escaped_only.db", stats)
        report = build_check_report(store, scan_id)
        self.assertTrue(report["complete"])
        self.assertEqual(report["verified_bad_bytes"], 0)
        self.assertEqual(report["total_bad_bytes"], 200_000)
        self.assertEqual(report["escaped_unverified_bytes"], 200_000)
        self.assertEqual(report["rates"]["bad_bytes"], 0)
        self.assertEqual(report["rates"]["checked_bytes"], 800_000)
        self.assertNotEqual(report["conclusion"], CONCLUSION_HEALTHY)
        self.assertEqual(report["conclusion"], CONCLUSION_BACKUP)
        self.assertEqual(report["next_step"]["key"], "verify_unverified_region")
        md = render_check_markdown(report)
        self.assertIn("体检报告", md)
        self.assertIn("逃逸未验证跳过", md)
        self.assertIn("请复查", md)

    def test_incomplete_device_lost_report_is_unknown_not_done(self):
        stats = {
            "healthy_bytes": 900_000,
            "slow_bytes": 0,
            "bad_bytes": 0,
            "escaped_bytes": 0,
            "scanned_bytes": 900_000,
        }
        store, scan_id = self._new_scan(
            "device_lost_check.db", stats, status="device_lost", error="设备掉线"
        )
        report = build_check_report(store, scan_id)
        self.assertFalse(report["complete"])
        self.assertEqual(report["scan"]["status"], "device_lost")
        self.assertEqual(report["conclusion"], CONCLUSION_UNKNOWN)
        self.assertEqual(report["next_step"]["key"], "incomplete")
        md = render_check_markdown(report)
        self.assertIn("体检未完整完成", md)
        self.assertIn("无法判断", md)
        self.assertNotIn("结论：**健康**", md)


class TestCheckCliV133(unittest.TestCase):
    def setUp(self):
        self.base = work_dir("v133_check_escape") / self.id().rsplit(".", 1)[-1]
        shutil.rmtree(self.base, ignore_errors=True)
        self.base.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        eventlog.shutdown()

    def test_check_cli_device_lost_exit3_report_not_done(self):
        size = 8 << 20
        # 第一次健康检查在线（模拟故障前刚检查过），随后逃逸中探测全失败且离线。
        reader = DeadAfterOffsetReader(
            size, 1 << 20, winerror=1110, online_checks=1
        )
        image = self.base / "synthetic.img"
        image.write_bytes(b"X" * 1024)
        db = self.base / "check.db"
        out_dir = self.base / "report"
        argv = [
            "check", "--image", str(image), "--no-fs", "--yes",
            "--no-open", "--db", str(db), "--output-dir", str(out_dir),
        ]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(
            cli, "_open_target", return_value=(reader, "image", str(image), 0, size)
        ), mock.patch.object(cli, "_can_prompt", return_value=False):
            # 离线复测的 0.5s×2 等待直接跳过，保持测试快速。
            with mock.patch.object(scan_module, "OFFLINE_CONFIRM_DELAY_S", 0.0):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(argv)
        stdout, stderr = out.getvalue(), err.getvalue()
        self.assertEqual(code, 3, stderr)
        self.assertIn("设备掉线", stderr)
        self.assertIn("结论: 无法判断", stdout)
        self.assertNotIn("结论: 健康", stdout)
        store = Store(db)
        try:
            row = store.get_scan(1)
            stats = store.stats(1)
            self.assertEqual(row["status"], "device_lost")
            self.assertEqual(stats.get("escaped_bytes", 0), 0)
            self.assertLess(stats.get("bad_bytes", 0), 2 << 20)
            self.assertGreaterEqual(stats.get("health_offline", 0), 1)
            self.assertGreaterEqual(stats.get("health_checks", 0), 2)
            # 没有“整段尾部”的未验证坏块行。
            self.assertFalse(any("逃逸模式" in (b["error"] or "") for b in store.bad_blocks(1)))
        finally:
            store.close()
        names = sorted(path.name for path in out_dir.iterdir())
        self.assertEqual(names, ["check-1-report.json", "check-1-report.md"])
        payload = json.loads((out_dir / "check-1-report.json").read_text(encoding="utf-8"))
        self.assertFalse(payload["complete"])
        self.assertEqual(payload["scan"]["status"], "device_lost")
        self.assertEqual(payload["conclusion"], CONCLUSION_UNKNOWN)
        self.assertEqual(payload["escaped_unverified_bytes"], 0)
        md = (out_dir / "check-1-report.md").read_text(encoding="utf-8")
        self.assertIn("体检未完整完成", md)
        self.assertIn("无法判断", md)
if __name__ == "__main__":
    unittest.main()
