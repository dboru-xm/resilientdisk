"""扫描引擎：分块只读扫描、掉盘检测、断点续传、文件级跳过与高风险队列。

坐标约定：所有偏移都是“目标区域内的相对字节偏移”（卷/镜像/分区起点为 0），
LBA = offset // sector_size。

本版本新增：
  * ScanControl：全局停止标志 + IO 取消回调，供 Ctrl+C / 掉盘使用；
  * 连续失败熔断 + 健康位置回读，避免把整盘掉线当成普通坏块继续扫；
  * 连续坏块逃逸：指数跳跃 + 4K 试探，逃离坏区后恢复正常步进；
  * 可选 ImageWriter：抢救镜像双路缓冲写入。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from .image import ImageError
from .readers import DEVICE_HARD_WINERRORS, BlockReader, OffsetReader, ReadError, Win32Reader
from .store import Store
from .util import IntervalSet, human_size, now_iso
from . import eventlog

REGION_FILE = "file"
REGION_FREE = "free"
REGION_RISK = "risk"
REGION_SKIP = "skip"

REGION_LABELS = {
    REGION_FILE: "健康文件",
    REGION_FREE: "空闲/元数据",
    REGION_RISK: "高风险",
    REGION_SKIP: "跳过(黑名单)",
}


class DeviceLost(RuntimeError):
    """设备掉线/句柄失效；断点已保存，可重新插拔后 resume。"""

    def __init__(self, offset: int, message: str):
        super().__init__(message)
        self.offset = offset


class ScanStopped(RuntimeError):
    """用户中断（Ctrl+C）导致的停止。"""


class ScanControl:
    """跨线程停止信号。

    主线程收到 Ctrl+C 后调用 request_stop()：置位停止事件，并回调每个 reader 的
    cancel()（Win32Reader 会执行 CancelIoEx），让阻塞中的 ReadFile 立刻返回。
    """

    def __init__(self):
        self._stop = threading.Event()
        self._callbacks: list = []
        self._lock = threading.Lock()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def wait(self, timeout: float) -> bool:
        return self._stop.wait(timeout)

    def add_cancel_callback(self, callback) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def request_stop(self) -> None:
        self._stop.set()
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass


# V1.3.2：健康检查单次失败可能只是设备刚读完坏 4K 后的短暂不响应。
# 首次判 offline 后隔 0.5s 复测，最多再测 2 次；全部失败才算真离线。
OFFLINE_CONFIRM_RETRIES = 2
OFFLINE_CONFIRM_DELAY_S = 0.5


def confirmed_health_check(reader, timeout_s: float, control=None):
    """读健康检查，并在“已验证离线”时做短退避复测。

    只在第一次结果明确为离线时复测；在线结果立即返回（不多做任何 IO）。
    暂停等待可通过 ``control`` 被 Ctrl+C 打断。
    """
    check = reader.health_check(timeout_s=timeout_s)
    for _ in range(max(0, int(OFFLINE_CONFIRM_RETRIES))):
        if not (check.is_verified and check.is_online is False):
            break
        if control is not None:
            if control.stopped:
                raise ScanStopped()
            if control.wait(OFFLINE_CONFIRM_DELAY_S):
                raise ScanStopped()
        elif OFFLINE_CONFIRM_DELAY_S > 0:
            time.sleep(OFFLINE_CONFIRM_DELAY_S)
        check = reader.health_check(timeout_s=timeout_s)
    return check


@dataclass
class ScanConfig:
    block_size: int = 1 << 20
    rate_bps: int = 0
    timeout_s: float = 30.0
    retries: int = 3
    retry_delay_s: float = 1.0
    slow_ms: int = 300
    skip_free: bool = False
    skip_bad_files: bool = True
    max_bytes: int = 0
    start_offset: int = 0
    end_offset: int = 0
    checkpoint_s: float = 1.0
    # 连续坏块逃逸
    escape_after: int = 2
    escape_step: int = 1 << 20
    escape_max_step: int = 32 << 20
    probe_size: int = 4096
    # v1.1.0：连续失败后健康检查确认“设备仍在线”时，立刻按该步长跳跃
    # （实测散点坏区需要直接跳过 4MB/8MB，否则会逐块重试拖死主控）。
    forced_escape_step: int = 4 << 20
    # 掉盘熔断：连续失败 blocks 次后强制卷健康检查（IOCTL_STORAGE_CHECK_VERIFY /
    # LBA 0）；设备级错误码会立即检查。gentle 模式也保留这个检查，
    # 只是不再做“最近成功位置 4K 回读”，避免给濒死设备额外压力。
    lost_after: int = 3
    probe_timeout_s: float = 5.0
    # 两次健康检查之间的最小间隔：Pass 2 是 4K 步长，如果每个失败块都去
    # 打开卷做 CHECK_VERIFY，235MB 坏区会产生数万次探测，直接拖死主控。
    health_min_interval_s: float = 5.0
    # 极限温柔模式：不做回头健康读；失败/逃逸跳跃后强制冷却
    gentle: bool = False
    cooldown_s: float = 0.0
    # 第二轮回头补扫：逃逸跳过区间用极小步长/短超时重新啃一遍
    rescan_enabled: bool = True
    rescan_step: int = 4096
    rescan_timeout_s: float = 2.0
    rescan_retries: int = 0
    # V1.2.0：inline surgical —— 512K 失败且确认设备在线时，在失败块内临时降级到 4K。
    # 默认关闭（opt-in），保证 V1.1.1 行为不变；处理完当前块立刻回到 block_size。
    inline_surgical: bool = False
    inline_surgical_step: int = 4096
    inline_surgical_max_bytes: int = 1 << 20
    inline_surgical_escape_after: int = 8
    inline_surgical_fail_stop: int = 16
    inline_surgical_pause_every: int = 0
    inline_surgical_pause_seconds: float = 0.5

    def to_dict(self) -> dict:
        return {
            "block_size": self.block_size,
            "rate_bps": self.rate_bps,
            "timeout_s": self.timeout_s,
            "retries": self.retries,
            "retry_delay_s": self.retry_delay_s,
            "slow_ms": self.slow_ms,
            "skip_free": self.skip_free,
            "skip_bad_files": self.skip_bad_files,
            "max_bytes": self.max_bytes,
            "start_offset": self.start_offset,
            "end_offset": self.end_offset,
            "checkpoint_s": self.checkpoint_s,
            "escape_after": self.escape_after,
            "escape_step": self.escape_step,
            "escape_max_step": self.escape_max_step,
            "probe_size": self.probe_size,
            "forced_escape_step": self.forced_escape_step,
            "lost_after": self.lost_after,
            "probe_timeout_s": self.probe_timeout_s,
            "health_min_interval_s": self.health_min_interval_s,
            "gentle": self.gentle,
            "cooldown_s": self.cooldown_s,
            "rescan_enabled": self.rescan_enabled,
            "rescan_step": self.rescan_step,
            "rescan_timeout_s": self.rescan_timeout_s,
            "rescan_retries": self.rescan_retries,
            "inline_surgical": self.inline_surgical,
            "inline_surgical_step": self.inline_surgical_step,
            "inline_surgical_max_bytes": self.inline_surgical_max_bytes,
            "inline_surgical_escape_after": self.inline_surgical_escape_after,
            "inline_surgical_fail_stop": self.inline_surgical_fail_stop,
            "inline_surgical_pause_every": self.inline_surgical_pause_every,
            "inline_surgical_pause_seconds": self.inline_surgical_pause_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ScanConfig":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


@dataclass
class Region:
    start: int
    end: int
    kind: str
    label: str = ""
    index: int = 0

    @property
    def length(self) -> int:
        return max(0, self.end - self.start)


@dataclass
class Plan:
    regions: list[Region] = field(default_factory=list)
    target_start: int = 0
    target_end: int = 0
    planned_bytes: int = 0
    skipped_bytes: int = 0
    files_risky: int = 0
    files_skipped: int = 0
    truncated: bool = False
    risky_paths: set[str] = field(default_factory=set)

    def to_rows(self):
        for region in self.regions:
            yield region.start, region.end, region.kind, region.label, region.index


@dataclass
class BlockResult:
    state: str
    duration_ms: int
    attempts: int
    error: str
    winerror: int | None
    data: bytes | None
    timed_out: bool = False


class BadBlockLog:
    """把连续的坏块聚合成一条区间写日志（绝不逐块记录）。

    只有“坏块状态跃迁”才落一行 ``[BAD_BLOCK]``：新坏区开始的时候先不写，
    等遇到健康块/换区域/掉盘/扫描结束时再 flush，因此一段 100 个连续坏块
    只会产生一条 ``lba_start..lba_end`` 记录。
    """

    def __init__(self, sector_size: int):
        self.sector_size = max(1, int(sector_size or 512))
        self._cur: dict | None = None

    @property
    def pending(self) -> bool:
        return self._cur is not None

    def add(
        self,
        start: int,
        end: int,
        duration_ms: int = 0,
        attempts: int = 1,
        winerror: int | None = None,
        label: str = "",
        region_index: int | None = None,
        state: str = "bad",
    ) -> None:
        start, end = int(start), int(end)
        if end <= start:
            return
        cur = self._cur
        if (
            cur is not None
            and cur["end"] == start
            and cur["region_index"] == region_index
            and cur["state"] == state
        ):
            cur["end"] = end
            cur["blocks"] += 1
            cur["read_ms"] += max(0, int(duration_ms or 0))
            cur["attempts"] += max(1, int(attempts or 1))
            if cur["winerror"] is None:
                cur["winerror"] = winerror
            return
        self.flush()
        self._cur = {
            "start": start,
            "end": end,
            "blocks": 1,
            "read_ms": max(0, int(duration_ms or 0)),
            "attempts": max(1, int(attempts or 1)),
            "winerror": winerror,
            "label": label,
            "region_index": region_index,
            "state": state,
            "began": time.monotonic(),
        }

    def flush(self) -> None:
        cur = self._cur
        self._cur = None
        if cur is None or not eventlog.is_active():
            return
        sector = self.sector_size
        eventlog.warn(
            "BAD_BLOCK",
            "坏块区间",
            state=cur["state"],
            lba_start=cur["start"] // sector,
            lba_end=(cur["end"] - 1) // sector,
            offset=cur["start"],
            end_offset=cur["end"],
            bytes=cur["end"] - cur["start"],
            blocks=cur["blocks"],
            attempts=cur["attempts"],
            read_ms=cur["read_ms"],
            wall_ms=int((time.monotonic() - cur["began"]) * 1000),
            winerror=cur["winerror"],
            winerror_name=(
                eventlog.winerror_name(cur["winerror"]) if cur["winerror"] else None
            ),
            region_idx=cur["region_index"],
            label=cur["label"] or None,
        )


def build_plan(
    filemap,
    bad: IntervalSet,
    total_bytes: int,
    config: ScanConfig,
) -> Plan:
    """按“健康文件 → 空闲/元数据 → 高风险文件”的顺序生成扫描计划。

    完全落在坏块黑名单内的文件默认跳过（--no-skip-bad-files 可关闭）。
    """
    start = max(0, min(config.start_offset, total_bytes))
    end = total_bytes if not config.end_offset else max(start, min(config.end_offset, total_bytes))
    plan = Plan(target_start=start, target_end=end)
    normal: list[Region] = []
    risky: list[Region] = []
    covered: list[tuple[int, int]] = []

    if filemap is not None and filemap.entries:
        for entry in filemap.entries:
            runs = list(filemap.run_offsets(entry))
            clipped = []
            entry_bytes = 0
            for run_start, run_end in runs:
                s, e = max(run_start, start), min(run_end, end)
                if e > s:
                    clipped.append((s, e))
                    entry_bytes += e - s
            if not clipped:
                continue
            covered.extend(clipped)
            overlap = sum(bad.intersect_len(s, e) for s, e in clipped)
            if config.skip_bad_files and overlap >= entry_bytes:
                plan.files_skipped += 1
                plan.skipped_bytes += entry_bytes
                continue
            kind = REGION_RISK if overlap > 0 else REGION_FILE
            if kind == REGION_RISK:
                plan.files_risky += 1
                plan.risky_paths.add(entry.path)
            bucket = risky if kind == REGION_RISK else normal
            for s, e in clipped:
                bucket.append(Region(s, e, kind, entry.path))
    else:
        plan.files_risky = 0

    unattributed = list(IntervalSet(covered).gaps(start, end)) if covered else [(start, end)]
    free_regions = [Region(s, e, REGION_FREE, "") for s, e in unattributed]

    normal.sort(key=lambda r: r.start)
    free_regions.sort(key=lambda r: r.start)
    risky.sort(key=lambda r: r.start)
    ordered = normal + ([] if config.skip_free else free_regions) + risky

    if config.max_bytes > 0:
        allowed = config.max_bytes
        kept: list[Region] = []
        for region in ordered:
            if allowed <= 0:
                plan.truncated = True
                break
            if region.length > allowed:
                region = Region(region.start, region.start + allowed, region.kind, region.label)
                plan.truncated = True
            kept.append(region)
            allowed -= region.length
        ordered = kept

    for index, region in enumerate(ordered):
        region.index = index
    plan.regions = ordered
    plan.planned_bytes = sum(r.length for r in ordered)
    return plan


class ScanEngine:
    def __init__(
        self,
        reader: BlockReader,
        store: Store,
        scan_id: int,
        config: ScanConfig,
        progress=None,
        control: ScanControl | None = None,
        image=None,
    ):
        self.reader = reader
        self.store = store
        self.scan_id = scan_id
        self.config = config
        self.progress = progress
        self.control = control or ScanControl()
        self.control.add_cancel_callback(self._cancel_reader)
        self.image = image
        self.block_size = max(reader.sector_size, (config.block_size // reader.sector_size) * reader.sector_size)
        if self.block_size <= 0:
            self.block_size = reader.sector_size
        self._rate_bytes = 0
        self._rate_start = time.monotonic()
        self._stats: dict = {}
        self._scan_start = 0
        self._last_good_offset: int | None = None
        self._consecutive_failures = 0
        # V1.3.3：当前这串连续失败是否已经做过一次真实健康检查。
        # 成功读取 / 新一轮失败会清零；健康检查后置 True。
        # 作用：失败刚跨过 lost_after 阈值时，即使距上次检查不足
        # health_min_interval_s 也强制检查一次（不能被节流吞掉）；
        # 检查在线后，同一串失败内的后续阈值仍按 interval 节流，避免检查风暴。
        self._streak_health_checked = False
        # 用 -inf 保证开机不足 health_min_interval_s 时第一次检查也能执行。
        self._last_health_check_at = float("-inf")
        self._bad_streak = 0
        self._samples: list[tuple[float, int]] = []
        self._active_plan: Plan | None = None
        self._active_done = 0
        self._run_start = time.monotonic()
        self._elapsed_before = 0.0
        self._pass = 1
        # v1.0：冷却/等待是引擎主动睡眠，不属于设备 IO 时间；
        # 单独记账后从 elapsed/吞吐里扣除，避免把 --gentle 的 1.5s 冷却
        # 算成“扫描耗时”，也避免平均速度被冷却拖低。
        self._cooldown_total_s = 0.0
        self._bad_log = BadBlockLog(getattr(reader, "sector_size", 512))
        # V1.2.0 inline surgical 状态（仅当前进程/当前块）
        self._inline_block_streak = 0
        self._inline_successes_since_pause = 0
        self._inline_current_offset = 0

    # ---- 读取 -----------------------------------------------------
    def _reset_failure_streak(self) -> None:
        """读成功：连续失败清零，并认为下一串失败尚未做过阈值检查。"""
        self._consecutive_failures = 0
        self._streak_health_checked = False

    def _cancel_reader(self) -> None:
        try:
            self.reader.cancel()
        except Exception:
            pass

    def _probe_timeout(self) -> float:
        return max(0.5, min(float(self.config.timeout_s), float(self.config.probe_timeout_s)))

    def _cooldown(self) -> None:
        """失败/逃逸跳跃后的强制冷却；可被 Ctrl+C 立即打断。

        冷却时间单独累计到 ``_cooldown_total_s``，不计入设备 IO 耗时/吞吐。
        """
        seconds = float(self.config.cooldown_s or 0)
        if seconds <= 0:
            return
        began = time.monotonic()
        try:
            if self.control.wait(seconds):
                raise ScanStopped()
        finally:
            self._cooldown_total_s += time.monotonic() - began

    def _io_elapsed(self, elapsed: float) -> float:
        """从墙钟耗时里扣除引擎主动冷却时间（不低于 1ms）。"""
        return max(0.001, float(elapsed) - float(self._cooldown_total_s))

    def _inline_surgical_pause(self, stats: dict) -> None:
        """inline 4K 降级期间的主动暂停：计入冷却，不计入 IO 时间/吞吐。"""
        seconds = float(getattr(self.config, "inline_surgical_pause_seconds", 0.5) or 0.0)
        if seconds <= 0:
            return
        began = time.monotonic()
        try:
            time.sleep(seconds)
        finally:
            elapsed_pause = time.monotonic() - began
            self._cooldown_total_s += elapsed_pause
            stats["inline_surgical_cooldown_s"] = round(
                float(stats.get("inline_surgical_cooldown_s", 0) or 0) + elapsed_pause, 3
            )

    def _inline_surgical_eligible(self, result: BlockResult, length: int) -> bool:
        """是否满足 inline 降级前提：opt-in、非超时、介质/设备级错误码、块大于步长。"""
        if not bool(getattr(self.config, "inline_surgical", False)):
            return False
        if result.data is not None:
            return False
        if result.timed_out or result.winerror is None:
            return False
        step = max(1, int(getattr(self.config, "inline_surgical_step", 4096) or 4096))
        return int(length) > step

    def _throttle(self, nbytes: int) -> None:
        rate = self.config.rate_bps
        if rate <= 0:
            return
        self._rate_bytes += nbytes
        expected = self._rate_bytes / rate
        elapsed = time.monotonic() - self._rate_start
        if expected > elapsed:
            if self.control.wait(min(expected - elapsed, 0.5)):
                raise ScanStopped()

    def _log_lost(
        self,
        offset: int,
        winerror: int | None,
        reason: str,
        health: str | None = None,
        failures: int | None = None,
    ) -> None:
        """[LOST]：掉盘熔断时留下 WinError / 连续失败次数 / 当前 LBA。"""
        self._bad_log.flush()
        sector = max(1, int(getattr(self.reader, "sector_size", 512) or 512))
        offset = int(offset)
        last_good = self._last_good_offset
        consecutive = self._consecutive_failures if failures is None else int(failures)
        eventlog.error(
            "LOST", "触发掉盘熔断",
            scan_id=self.scan_id,
            lba=offset // sector,
            offset=offset,
            winerror=winerror,
            winerror_name=(eventlog.winerror_name(winerror) if winerror else None),
            consecutive_failures=max(1, int(consecutive)),
            bad_state="device_lost",
            pass_no=self._pass,
            reason=reason,
            target=getattr(self.reader, "label", None),
            last_good_lba=(last_good // sector if isinstance(last_good, int) else None),
            health=health,
        )

    def _read_block(
        self,
        offset: int,
        length: int,
        timeout_s: float | None = None,
        retries: int | None = None,
    ) -> BlockResult:
        """返回 (state, duration_ms, attempts, error, winerror, data)。

        timeout_s/retries 用于第二轮补扫：4K 步长 + 2s 短超时 + 不重试。
        """
        last_error = ""
        last_winerror: int | None = None
        duration_ms = 0
        attempts = 0
        last_timeout = False
        attempts_limit = max(1, int(self.config.retries if retries is None else retries))
        for attempt in range(1, attempts_limit + 1):
            if self.control.stopped:
                raise ScanStopped()
            attempts = attempt
            self._throttle(length)
            # 计时只覆盖 read_at() 本身：重试等待与 _cooldown() 都在计时区间之外，
            # 因此 duration_ms 是纯设备 IO 时间，不会把引擎主动睡眠算成“慢块”。
            began = time.perf_counter()
            try:
                data = self.reader.read_at(offset, length, timeout_s=timeout_s)
                duration_ms = int((time.perf_counter() - began) * 1000)
                if len(data) != length:
                    raise ReadError(
                        f"短读: 期望 {length} 字节，实际 {len(data)}", offset, length
                    )
                state = "slow" if duration_ms > self.config.slow_ms else "healthy"
                return BlockResult(state, duration_ms, attempts, "", None, data)
            except ReadError as exc:
                duration_ms = int((time.perf_counter() - began) * 1000)
                last_error = str(exc)
                last_winerror = exc.winerror
                last_timeout = bool(exc.timeout)
                if self.control.stopped:
                    raise ScanStopped()
                if exc.fatal:
                    self._log_lost(offset, exc.winerror, f"读取致命错误: {exc}")
                    raise DeviceLost(offset, f"设备在偏移 {offset} 处掉线: {exc}") from exc
                if not self.reader.is_present():
                    self._log_lost(offset, None, f"盘符已消失: {exc}")
                    raise DeviceLost(
                        offset, f"设备盘符已消失（偏移 {offset}），扫描已停止"
                    ) from exc
                if attempt < attempts_limit:
                    if self.control.wait(self.config.retry_delay_s * attempt):
                        raise ScanStopped()
            except OSError as exc:
                raise DeviceLost(offset, f"读取偏移 {offset} 时句柄失效: {exc}") from exc
        return BlockResult("bad", duration_ms, attempts, last_error, last_winerror, None, last_timeout)

    def _read_probe(self, offset: int, length: int) -> tuple[bytes | None, int, int | None]:
        """逃逸/健康探针：短超时、单次尝试，不写坏块表。"""
        if self.control.stopped:
            raise ScanStopped()
        began = time.perf_counter()
        try:
            data = self.reader.read_at(offset, length, timeout_s=self._probe_timeout())
            duration_ms = int((time.perf_counter() - began) * 1000)
            if len(data) != length:
                return None, duration_ms, None
            return data, duration_ms, None
        except ReadError as exc:
            duration_ms = int((time.perf_counter() - began) * 1000)
            if self.control.stopped:
                raise ScanStopped()
            if exc.fatal:
                self._log_lost(offset, exc.winerror, f"逃逸探测致命错误: {exc}")
                raise DeviceLost(offset, f"设备在逃逸探测时掉线: {exc}") from exc
            if not self.reader.is_present():
                self._log_lost(offset, None, f"逃逸探测时盘符已消失: {exc}")
                raise DeviceLost(offset, f"设备盘符已消失（偏移 {offset}），扫描已停止") from exc
            return None, duration_ms, exc.winerror
        except OSError as exc:
            self._log_lost(
                offset, getattr(exc, "winerror", None), f"逃逸探测时句柄失效: {exc}"
            )
            raise DeviceLost(offset, f"逃逸探测时句柄失效: {exc}") from exc

    def _device_alive(self, offset: int) -> bool:
        """在最近一次成功读取的位置回读 4K，判断设备是否真的不在了。

        若当前区域只是坏，健康位置应该还能读出来；如果健康位置也读不出来，
        才判定掉盘。这样不会把“连续几十 MB 坏区”误判成掉盘。
        """
        if self.control.stopped:
            # 用户中断导致的读失败不是掉盘；交给主循环按暂停处理。
            return True
        try:
            if not self.reader.is_present():
                return False
            probe_len = max(1, min(int(self.config.probe_size), 65536, int(self.reader.size)))
            target = self._last_good_offset
            if target is None:
                target = int(self._scan_start)
            target = max(0, min(int(target), int(self.reader.size) - probe_len))
            data = self.reader.read_at(target, probe_len, timeout_s=self._probe_timeout())
            return len(data) == probe_len
        except Exception:
            # 用户中断导致的读失败不是掉盘；否则健康回读失败即判定掉盘。
            return self.control.stopped

    def _health_check(self, offset: int, stats: dict):
        """强制做一次卷健康检查（CHECK_VERIFY + LBA 0），返回 HealthCheck。

        检查本身失败（抛异常）才直接熔断；``check.ok`` / ``check.online`` 的
        语义由 :meth:`_note_failure` 解释。
        """
        if self.control.stopped:
            raise ScanStopped()
        stats["health_checks"] = int(stats.get("health_checks", 0)) + 1
        self._last_health_check_at = time.monotonic()
        try:
            return confirmed_health_check(
                self.reader, timeout_s=self._probe_timeout(), control=self.control
            )
        except ScanStopped:
            raise
        except Exception as exc:
            self._log_lost(offset, getattr(exc, "winerror", None), f"卷健康检查异常: {exc}")
            raise DeviceLost(
                offset, f"卷健康检查异常（偏移 {offset}）：{exc}"
            ) from exc

    def _note_failure(
        self,
        offset: int,
        winerror: int | None,
        stats: dict,
        deep: bool = True,
        check_after: int | None = None,
        hard_immediate: bool = True,
        force_check: bool = False,
    ) -> str:
        """记录一次读取失败，并决定继续 / 强制逃逸 / 熔断。

        返回值：

        * ``"continue"``：还没到阈值，或无法验证设备状态（镜像/测试读取器）；
        * ``"escape"``：健康检查确认**设备仍在线**，只是遇到严重物理坏区，
          调用方必须立刻逃逸（4MB/8MB 跳跃），并且该区间会进入 Pass 2 补扫。

        只有健康检查确认设备真的离线（盘符消失，或 CHECK_VERIFY 与 LBA 0 全部
        失败）时才抛 :class:`DeviceLost`。这样修掉了 V1.0.1 实测里的死锁：
        散点坏区连续 3 块失败 → 旧代码直接熔断 → ``逃逸 0 B`` / ``补扫 0 B``。
        """
        if self.control.stopped:
            raise ScanStopped()
        self._consecutive_failures += 1
        streak = self._consecutive_failures
        hard = winerror in DEVICE_HARD_WINERRORS
        threshold = max(1, int(check_after if check_after is not None else self.config.lost_after))
        if not force_check and not (hard and hard_immediate) and streak < threshold:
            return "continue"
        # 时间节流：短时间内已经确认过设备状态，就不要反复打开卷。
        # V1.3.3：但一串新的连续失败第一次达到 lost_after 阈值时，即使
        # 上次健康检查还在 interval 内也必须真正检查一次；否则逃逸循环里
        # 的快速失败会在 5s 节流窗口内跑完整段尾部而从未确认设备是否离线。
        # 同一串失败已经检查过（_streak_health_checked=True）后，后续达到
        # 阈值仍按 interval 节流，保持 V1.1.0/V1.3.2 的检查次数语义。
        interval = max(0.0, float(getattr(self.config, "health_min_interval_s", 5.0)))
        if (
            not force_check
            and not (hard and hard_immediate)
            and interval > 0
            and (time.monotonic() - self._last_health_check_at) < interval
            and self._streak_health_checked
        ):
            return "continue"
        # 连续失败达到阈值（或设备级错误码）→ 强制健康检查。
        # 注意：gentle 模式也必须走这里，否则假死挂载会被当成坏块一路逃逸。
        check = self._health_check(offset, stats)
        verified = check.is_verified
        online = check.is_online
        self._consecutive_failures = 0
        self._streak_health_checked = True

        if verified and online:
            # 设备在线：这是严重物理坏区，不是掉盘。立刻逃逸，绝不熔断。
            stats["health_online"] = int(stats.get("health_online", 0)) + 1
            sector = max(1, int(getattr(self.reader, "sector_size", 512) or 512))
            eventlog.warn(
                "BAD_REGION", "健康检查确认设备在线：判定为物理坏区，立即逃逸（不熔断）",
                scan_id=self.scan_id,
                lba=int(offset) // sector,
                offset=int(offset),
                consecutive_failures=streak,
                winerror=winerror,
                winerror_name=(eventlog.winerror_name(winerror) if winerror else None),
                health=check.describe(),
                check_verify_ok=check.check_verify_ok,
                lba0_ok=check.lba0_ok,
                pass_no=self._pass,
                next_action="escape",
            )
            return "escape"

        if verified and online is False:
            # 盘符消失，或 CHECK_VERIFY 与 LBA 0 全部失败：真掉盘，熔断。
            stats["health_offline"] = int(stats.get("health_offline", 0)) + 1
            if check.drive_letter is True:
                lost_label = "盘符仍在但 IO 探活失败"
            elif check.drive_letter is False:
                lost_label = "盘符已消失"
            else:
                lost_label = "设备离线"
            self._log_lost(
                offset, winerror or check.winerror,
                f"健康检查确认设备离线：{lost_label}",
                health=check.describe(),
                failures=streak,
            )
            raise DeviceLost(
                offset,
                f"连续 {streak} 次读取失败，卷健康检查确认设备已离线/IO 无响应"
                f"（{check.describe()}）；疑似假死挂载/设备掉线，"
                f"已熔断暂停，请拔插设备后执行 resume。",
            )

        # 无法验证（镜像/测试读取器）：保留 V1.0 的兜底逻辑。
        # 温柔模式/第二轮补扫不做额外 4K 回读，避免给濒死设备主控增加压力。
        if self.config.gentle or not deep:
            return "continue"
        if not self._device_alive(offset):
            self._log_lost(
                offset, winerror,
                "连续读取失败且健康位置回读也失败",
                failures=streak,
            )
            raise DeviceLost(
                offset,
                f"连续读取失败，且健康位置回读也失败，判定设备已断开（偏移 {offset}）",
            )
        return "continue"

    # ---- 逃逸 -----------------------------------------------------
    def _record_escape(
        self,
        start: int,
        end: int,
        probes: int,
        began: float,
        region: Region,
        region_index: int,
        stats: dict,
    ) -> None:
        length = int(end) - int(start)
        if length <= 0:
            return
        duration_ms = int((time.perf_counter() - began) * 1000)
        stats["escaped_bytes"] = int(stats.get("escaped_bytes", 0)) + length
        stats["bad_bytes"] = int(stats.get("bad_bytes", 0)) + length
        stats["bad_blocks"] = int(stats.get("bad_blocks", 0)) + 1
        stats["escape_count"] = int(stats.get("escape_count", 0)) + 1
        sector = max(1, int(getattr(self.reader, "sector_size", 512) or 512))
        eventlog.warn(
            "BAD_BLOCK",
            "逃逸模式跳过的区间（未逐 4K 验证）",
            state="bad",
            lba_start=int(start) // sector,
            lba_end=(int(end) - 1) // sector,
            offset=int(start),
            end_offset=int(end),
            bytes=length,
            unverified=True,
            probes=max(1, int(probes)),
            duration_ms=duration_ms,
            region_idx=region_index,
            label=region.label or None,
        )
        self.store.add_bad_block(
            self.scan_id,
            start,
            end,
            "bad",
            duration_ms,
            max(1, int(probes)),
            "逃逸模式跳过：该区间未逐 4K 验证（坏区边界为保守估计）",
            region_index,
            region.label,
        )
        if self.image is not None:
            self.image.write_zeros(start, length)
        if self.config.rescan_enabled:
            # 记录待补扫区间：先快速跑完整个盘，结束后再回来用 4K 步长细啃。
            self.store.add_rescan_interval(
                self.scan_id, start, end, region_index, region.label, "逃逸跳过"
            )

    def _escape(
        self,
        region: Region,
        region_index: int,
        start: int,
        stats: dict,
        first_step: int | None = None,
    ) -> int:
        """从 start 开始跳跃探测；返回逃离坏区后的下一个偏移。

        ``first_step`` 用于“健康检查确认在线后的强制逃逸”：直接按
        4MB/8MB 起跳，而不是先试 1MB，尽快离开散点坏区。
        """
        sector = max(1, int(self.reader.sector_size))
        max_step = max(sector, int(self.config.escape_max_step))
        step = max(sector, int(first_step if first_step is not None else self.config.escape_step))
        step = min(step, max_step)
        probe_size = max(sector, int(self.config.probe_size))
        begin = time.perf_counter()
        pos = int(start)
        probes = 0
        last_update = time.monotonic()
        last_winerror: int | None = None
        last_target = int(start)

        def finish_all_failed() -> int:
            """逃逸探测全部失败、即将把剩余区间记为未验证坏区前的收尾。"""
            # V1.3.3：不能只依赖阈值检查。只要本轮逃逸没有出现过成功探测，
            # 退出前必须有一次真实的健康确认（即使期间检查过、但已隔了一段
            # 快速失败，也要在记录前再确认一次），离线则熔断，绝不把整段
            # 尾部当作未验证坏块记成 done。force_check 只做一次，不会按每个
            # 探测反复打开卷。
            if probes > 0:
                self._note_failure(
                    last_target,
                    last_winerror,
                    stats,
                    hard_immediate=False,
                    force_check=True,
                )
            self._record_escape(start, region.end, probes, begin, region, region_index, stats)
            return region.end

        while pos < region.end:
            if self.control.stopped:
                raise ScanStopped()
            target = min(pos + step, region.end)
            if target >= region.end:
                return finish_all_failed()
            probe_len = min(probe_size, region.end - target)
            if probe_len <= 0:
                return finish_all_failed()
            data, duration_ms, winerror = self._read_probe(target, probe_len)
            last_target = target
            # 每次跳跃试探后强制冷却；若此时被中断，本次试探不计入断点，
            # 续传会从逃逸起点重新开始，避免重复记录。
            self._cooldown()
            probes += 1
            stats["escape_probes"] = int(stats.get("escape_probes", 0)) + 1
            if data is not None:
                self._record_escape(start, target, probes, begin, region, region_index, stats)
                self._account_probe(target, probe_len, duration_ms, region, region_index, stats, data)
                self._last_good_offset = target
                self._reset_failure_streak()
                return target + probe_len
            # 逃逸过程中探测失败属于预期（还在坏区内）；真正的掉线仍会在这里
            # 熔断。反复打开卷的代价由 _note_failure 里的 5 秒时间节流兜住。
            self._note_failure(
                target, winerror, stats,
                hard_immediate=False,
            )
            last_winerror = winerror
            # 长距离逃逸时每秒刷新一次进度/ETA（跳过字节计入“已处理”）。
            now = time.monotonic()
            if now - last_update >= 1.0 and self._active_plan is not None:
                last_update = now
                approx = self._active_done + (target - start)
                elapsed = self._elapsed_before + (now - self._run_start)
                if elapsed > 0:
                    stats["rate_bps"] = int(approx / elapsed)
                self._report(stats, self._active_plan, region.label, approx)
            pos = target
            step = min(step * 2, max_step)

        # 理论上 while 内已经返回；保留兜底也走同样的“退出前健康确认”。
        return finish_all_failed()

    def _account_probe(
        self,
        offset: int,
        length: int,
        duration_ms: int,
        region: Region,
        region_index: int,
        stats: dict,
        data: bytes,
    ) -> None:
        stats["blocks"] = int(stats.get("blocks", 0)) + 1
        state = "slow" if duration_ms > self.config.slow_ms else "healthy"
        if state == "slow":
            stats["slow_bytes"] = int(stats.get("slow_bytes", 0)) + length
            stats["scanned_bytes"] = int(stats.get("scanned_bytes", 0)) + length
            stats["slow_blocks"] = int(stats.get("slow_blocks", 0)) + 1
            self.store.add_bad_block(
                self.scan_id, offset, offset + length, "slow", duration_ms, 1, "",
                region_index, region.label,
            )
        else:
            stats["healthy_bytes"] = int(stats.get("healthy_bytes", 0)) + length
            stats["scanned_bytes"] = int(stats.get("scanned_bytes", 0)) + length
        if self.image is not None:
            self.image.write(offset, data)

    # ---- 运行 -----------------------------------------------------
    def run(
        self,
        plan: Plan,
        resume_region: int = 0,
        resume_offset: int = 0,
        resume_pass: int = 1,
    ) -> dict:
        stats = dict(self.store.stats(self.scan_id) or {})
        for key in (
            "scanned_bytes", "healthy_bytes", "slow_bytes", "bad_bytes", "skipped_bytes",
            "blocks", "bad_blocks", "slow_blocks", "retries",
            "escaped_bytes", "escape_count", "escape_probes",
            "image_written_bytes", "health_checks",
            "rescanned_bytes", "rescued_bytes", "rescan_bad_bytes",
            "rescan_jobs", "rescan_done_jobs",
            "health_online", "health_offline", "forced_escapes",
            "inline_surgical_events", "inline_surgical_recovered_bytes",
            "inline_surgical_bad_bytes", "inline_surgical_cooldown_s",
            "inline_surgical_forced_escapes",
        ):
            stats.setdefault(key, 0)
        stats["planned_bytes"] = plan.planned_bytes
        stats["skipped_bytes"] = plan.skipped_bytes
        stats["files_skipped"] = plan.files_skipped
        stats["files_risky"] = plan.files_risky
        stats["regions_total"] = len(plan.regions)
        stats["target_bytes"] = plan.target_end - plan.target_start
        stats["truncated"] = plan.truncated
        self._scan_start = plan.target_start
        self._samples = []
        elapsed_before = float(stats.get("elapsed_s") or 0)
        run_start = time.monotonic()
        self._active_plan = plan
        self._run_start = run_start
        self._elapsed_before = elapsed_before
        self._pass = 2 if int(resume_pass or 1) >= 2 else 1
        last_checkpoint = run_start
        last_label = ""
        done_bytes = int(stats.get("scanned_bytes") or 0) + int(stats.get("bad_bytes") or 0)

        region_index = resume_region
        if region_index >= len(plan.regions):
            pos = plan.target_end
        else:
            region = plan.regions[region_index]
            pos = max(region.start, resume_offset) if resume_offset else region.start

        def save_paused(reason: str) -> dict:
            self.store.save_progress(
                self.scan_id, region_index, pos, stats, pass_no=self._pass
            )
            self.store.update_scan(self.scan_id, status="paused", error=reason)
            stats["status"] = "paused"
            return stats

        _inline_state_keys = (
            "inline_resume_active", "inline_resume_block_start",
            "inline_resume_block_end", "inline_resume_region",
            "inline_resume_block_scanned", "inline_resume_block_ok",
            "inline_resume_block_bad", "inline_resume_block_fail_streak",
        )

        def clear_inline_resume_state() -> None:
            # merge_stats() 是“按键覆盖”而不是删除，所以这里显式写回空状态，
            # 避免旧的 inline_resume_active=true 在续传时被重新读出来。
            stats["inline_resume_active"] = False
            stats["inline_resume_block_start"] = 0
            stats["inline_resume_block_end"] = 0
            stats["inline_resume_region"] = -1
            stats["inline_resume_block_scanned"] = 0
            stats["inline_resume_block_ok"] = 0
            stats["inline_resume_block_bad"] = 0
            stats["inline_resume_block_fail_streak"] = 0

        def run_inline(block_end: int, region: Region, region_index: int, resumed: bool = False) -> None:
            """对当前 512K 失败块内联降级到 4K；结束后 pos 到达 block_end。

            ``pos`` 在方法返回前始终指向“当前 4K 子偏移”；若中途掉盘/中断，
            外层 except 会用它作为 resume_offset，并在 stats 中保留
            ``inline_resume_*`` 状态，续传时直接从当前 4K 继续。
            """
            nonlocal pos, done_bytes, last_checkpoint, last_label
            last_label = region.label
            sector = max(1, int(self.reader.sector_size))
            step = max(sector, int(self.config.inline_surgical_step or 4096))
            step = max(sector, (step // sector) * sector)
            max_bytes = max(0, int(self.config.inline_surgical_max_bytes or 0))
            fail_stop = max(0, int(self.config.inline_surgical_fail_stop or 0))
            pause_every = max(0, int(self.config.inline_surgical_pause_every or 0))
            if resumed:
                block_start = int(stats.get("inline_resume_block_start", pos))
                state_done = int(stats.get("inline_resume_block_scanned", 0) or 0)
                state_ok = int(stats.get("inline_resume_block_ok", 0) or 0)
                state_bad = int(stats.get("inline_resume_block_bad", 0) or 0)
                fail_streak = int(stats.get("inline_resume_block_fail_streak", 0) or 0)
                eventlog.info(
                    "INLINE_SURGICAL", "续跑 4K 内联降级（从断点的当前 4K 继续）",
                    scan_id=self.scan_id, offset=int(pos),
                    block_start=block_start, block_end=int(block_end),
                    block_scanned_bytes=state_done,
                    block_recovered_bytes=state_ok,
                    block_bad_bytes=state_bad,
                )
            else:
                block_start = pos
                state_done = state_ok = state_bad = fail_streak = 0
                stats["inline_surgical_events"] = int(stats.get("inline_surgical_events", 0)) + 1
                eventlog.warn(
                    "INLINE_SURGICAL", "512K 读取失败且设备在线：进入 4K 内联降级",
                    scan_id=self.scan_id,
                    block_start=int(block_start), block_end=int(block_end),
                    block_bytes=int(block_end - block_start),
                    step=step, max_bytes=max_bytes or None,
                    fail_stop=fail_stop or None,
                    pause_every=pause_every or None,
                    events=stats.get("inline_surgical_events", 0),
                )
            stats["inline_resume_active"] = True
            stats["inline_resume_block_start"] = int(block_start)
            stats["inline_resume_block_end"] = int(block_end)
            stats["inline_resume_region"] = int(region_index)
            reason = "completed"
            new_region_idx = region_index
            while pos < block_end:
                self._inline_current_offset = pos
                if self.control.stopped:
                    raise ScanStopped()
                sub_len = min(step, block_end - pos)
                if max_bytes and (state_done + sub_len) > max_bytes:
                    reason = "max_bytes"
                    break
                result = self._read_block(pos, sub_len)
                stats["blocks"] = int(stats.get("blocks", 0)) + 1
                stats["retries"] = int(stats.get("retries", 0)) + (result.attempts - 1)
                read_ok = result.data is not None
                if read_ok:
                    self._reset_failure_streak()
                    self._last_good_offset = pos
                    if self.image is not None:
                        self.image.write(pos, result.data)
                    if result.state == "slow":
                        stats["slow_bytes"] = int(stats.get("slow_bytes", 0)) + sub_len
                        stats["slow_blocks"] = int(stats.get("slow_blocks", 0)) + 1
                        self.store.add_bad_block(
                            self.scan_id, pos, pos + sub_len, "slow",
                            result.duration_ms, max(1, int(result.attempts)), "",
                            new_region_idx, region.label,
                        )
                    else:
                        stats["healthy_bytes"] = int(stats.get("healthy_bytes", 0)) + sub_len
                    stats["scanned_bytes"] = int(stats.get("scanned_bytes", 0)) + sub_len
                    stats["inline_surgical_recovered_bytes"] = (
                        int(stats.get("inline_surgical_recovered_bytes", 0)) + sub_len
                    )
                    try:
                        self.store.record_recovered_range(
                            self.scan_id, pos, pos + sub_len, source="inline_surgical",
                            commit=False,
                        )
                    except Exception:
                        pass
                    state_ok += sub_len
                    fail_streak = 0
                else:
                    # 4K 也失败：先做设备状态检查；离线会抛 DeviceLost（当前 4K
                    # 不落坏块表，续传会重读当前 4K），在线则记为精确 4K 坏块。
                    # V1.3.2：进入 inline 前刚确认过在线，块内坏 4K 是常态；这里
                    # 不再对每个坏 4K 立即做健康检查（实测触发 51 次软复位），
                    # 而是沿用连续失败阈值 + health_min_interval_s 节流；
                    # 致命错误码仍在 _read_block 内直接熔断。
                    self._note_failure(
                        pos, result.winerror, stats, deep=False, hard_immediate=False
                    )
                    if self.image is not None:
                        self.image.write(pos, None, sub_len)
                    stats["bad_bytes"] = int(stats.get("bad_bytes", 0)) + sub_len
                    stats["bad_blocks"] = int(stats.get("bad_blocks", 0)) + 1
                    stats["inline_surgical_bad_bytes"] = (
                        int(stats.get("inline_surgical_bad_bytes", 0)) + sub_len
                    )
                    self.store.add_bad_block(
                        self.scan_id, pos, pos + sub_len, "bad",
                        result.duration_ms, max(1, int(result.attempts)),
                        "内联 4K 降级确认坏块", new_region_idx, region.label,
                    )
                    self._bad_log.add(
                        pos, pos + sub_len,
                        duration_ms=result.duration_ms,
                        attempts=max(1, int(result.attempts)),
                        winerror=result.winerror,
                        label=region.label,
                        region_index=new_region_idx,
                    )
                    state_bad += sub_len
                    fail_streak += 1
                state_done += sub_len
                pos += sub_len
                self._inline_current_offset = pos
                stats["inline_resume_block_scanned"] = state_done
                stats["inline_resume_block_ok"] = state_ok
                stats["inline_resume_block_bad"] = state_bad
                stats["inline_resume_block_fail_streak"] = fail_streak
                if read_ok:
                    self._inline_successes_since_pause += 1
                    if pause_every > 0 and self._inline_successes_since_pause >= pause_every:
                        self._inline_successes_since_pause = 0
                        self._inline_surgical_pause(stats)
                elif fail_stop and fail_streak >= fail_stop:
                    reason = "fail_stop"
                    break
                done_bytes = int(stats.get("scanned_bytes", 0)) + int(stats.get("bad_bytes", 0))
                now = time.monotonic()
                if now - last_checkpoint >= self.config.checkpoint_s:
                    last_checkpoint = now
                    self._checkpoint(
                        region_index, pos, stats, elapsed_before, run_start,
                        done_bytes, plan, last_label,
                    )
            # 正常退出循环（完成 / max_bytes / fail_stop）：把未降级的剩余部分
            # 直接标记为 bad（保守估计，未逐 4K 验证），交给后续 surgical。
            remaining = int(block_end - pos)
            if remaining > 0:
                self.store.add_bad_block(
                    self.scan_id, pos, block_end, "bad", 0, 1,
                    f"内联 4K 降级提前终止（{reason}），剩余部分未逐 4K 验证",
                    new_region_idx, region.label,
                )
                stats["bad_bytes"] = int(stats.get("bad_bytes", 0)) + remaining
                stats["bad_blocks"] = int(stats.get("bad_blocks", 0)) + 1
                if self.image is not None:
                    self.image.write(pos, None, remaining)
                self._bad_log.add(
                    pos, block_end, duration_ms=0, attempts=1,
                    winerror=None, label=region.label, region_index=new_region_idx,
                )
                pos = block_end
                self._inline_current_offset = pos
            clear_inline_resume_state()
            self._reset_failure_streak()
            self._bad_streak = 0
            done_bytes = int(stats.get("scanned_bytes", 0)) + int(stats.get("bad_bytes", 0))
            eventlog.info(
                "INLINE_SURGICAL", "4K 内联降级完成",
                scan_id=self.scan_id,
                block_start=int(block_start), block_end=int(block_end),
                block_recovered_bytes=state_ok,
                block_bad_bytes=state_bad,
                marked_bad_bytes=remaining,
                reason=reason,
                inline_surgical_events=stats.get("inline_surgical_events", 0),
                inline_surgical_recovered_bytes=stats.get("inline_surgical_recovered_bytes", 0),
                inline_surgical_bad_bytes=stats.get("inline_surgical_bad_bytes", 0),
                inline_surgical_cooldown_s=stats.get("inline_surgical_cooldown_s", 0),
            )
            # 与普通 512K 失败路径一致：处理完一次失败块后给主控一次冷却。
            self._cooldown()
            self._checkpoint(
                region_index, pos, stats, elapsed_before, run_start,
                done_bytes, plan, last_label,
            )

        try:
            if self._pass >= 2:
                # 掉盘/中断发生在第二轮：跳过第一轮，直接从补扫队列继续。
                region_index = len(plan.regions)
                pos = plan.target_end
                if self.config.rescan_enabled:
                    self._run_rescan(stats, plan)
                else:
                    # 用户用 --no-rescan 明确要求本次不再补扫：把剩余队列标记跳过。
                    for job in self.store.pending_rescans(self.scan_id):
                        self.store.update_rescan_job(
                            int(job["id"]), status="skipped", cursor=int(job["end"])
                        )
                    stats["rescan_complete"] = True
            else:
                while region_index < len(plan.regions):
                    region = plan.regions[region_index]
                    if pos < region.start:
                        pos = region.start
                    last_label = region.label
                    # V1.2.0：上次掉盘/中断发生在某个 512K 块的内联 4K 降级中途，
                    # 续传直接从断点的当前 4K 继续该块，不重新读 512K 头。
                    if stats.get("inline_resume_active"):
                        try:
                            resume_block_start = int(stats.get("inline_resume_block_start", 0))
                            resume_block_end = int(stats.get("inline_resume_block_end", 0))
                            resume_region_idx = int(stats.get("inline_resume_region", -1))
                        except (TypeError, ValueError):
                            resume_block_start = resume_block_end = 0
                            resume_region_idx = -1
                        if (
                            bool(self.config.inline_surgical)
                            and resume_region_idx == region_index
                            and resume_block_start <= pos < resume_block_end <= region.end
                        ):
                            self._inline_current_offset = pos
                            run_inline(
                                resume_block_end, region, region_index, resumed=True
                            )
                            self._inline_block_streak = 0
                            # 继续用 512K 步长处理该块之后的内容。
                        else:
                            clear_inline_resume_state()
                    while pos < region.end:
                        if self.control.stopped:
                            raise ScanStopped()
                        length = min(self.block_size, region.end - pos)
                        result = self._read_block(pos, length)
                        stats["blocks"] = int(stats["blocks"]) + 1
                        stats["retries"] = int(stats["retries"]) + (result.attempts - 1)
                        if result.state in ("healthy", "slow"):
                            self._reset_failure_streak()
                            self._bad_streak = 0
                            self._inline_block_streak = 0
                            self._last_good_offset = pos
                            # 坏区结束：把聚合好的坏块区间落一行日志。
                            if self._bad_log.pending:
                                self._bad_log.flush()
                            if result.state == "healthy":
                                stats["healthy_bytes"] = int(stats["healthy_bytes"]) + length
                            else:
                                stats["slow_bytes"] = int(stats["slow_bytes"]) + length
                                stats["slow_blocks"] = int(stats["slow_blocks"]) + 1
                                self.store.add_bad_block(
                                    self.scan_id, pos, pos + length, "slow",
                                    result.duration_ms, result.attempts, result.error,
                                    region_index, region.label,
                                )
                            stats["scanned_bytes"] = int(stats["scanned_bytes"]) + length
                            if self.image is not None:
                                self.image.write(pos, result.data)
                            pos += length
                        else:
                            # 先做掉盘判定：若判定失联则本块不落坏块表，续传时重读，
                            # 避免“记录一次 + 续传再记录一次”造成重复计数。
                            self._bad_streak += 1
                            inline_candidate = self._inline_surgical_eligible(result, length)
                            action = self._note_failure(
                                pos, result.winerror, stats,
                                force_check=inline_candidate,
                            )
                            if inline_candidate and action == "escape":
                                # V1.2.0 inline surgical：设备在线且是介质/设备级错误，
                                # 对当前失败块临时降级到 4K；处理完立刻回到 block_size。
                                self._inline_block_streak += 1
                                block_end = pos + length
                                self._inline_current_offset = pos
                                run_inline(block_end, region, region_index)
                                escape_after = max(
                                    0, int(self.config.inline_surgical_escape_after or 0)
                                )
                                if escape_after and self._inline_block_streak >= escape_after:
                                    self._inline_block_streak = 0
                                    if pos < region.end:
                                        done_bytes = (
                                            int(stats["scanned_bytes"]) + int(stats["bad_bytes"])
                                        )
                                        self._checkpoint(
                                            region_index, pos, stats, elapsed_before, run_start,
                                            done_bytes, plan, last_label,
                                        )
                                        self._active_done = done_bytes
                                        if self._bad_log.pending:
                                            self._bad_log.flush()
                                        stats["forced_escapes"] = (
                                            int(stats.get("forced_escapes", 0)) + 1
                                        )
                                        stats["inline_surgical_forced_escapes"] = (
                                            int(stats.get("inline_surgical_forced_escapes", 0)) + 1
                                        )
                                        pos = self._escape(
                                            region, region_index, pos, stats,
                                            first_step=int(self.config.forced_escape_step),
                                        )
                                        self._bad_streak = 0
                                        done_bytes = (
                                            int(stats["scanned_bytes"]) + int(stats["bad_bytes"])
                                        )
                                continue
                            # 未进入 inline：保持 V1.1.1 原有行为（超时/瞬时错误，
                            # 未确认在线，或未开启 --inline-surgical）。
                            self._inline_block_streak = 0
                            stats["bad_bytes"] = int(stats["bad_bytes"]) + length
                            stats["bad_blocks"] = int(stats["bad_blocks"]) + 1
                            self.store.add_bad_block(
                                self.scan_id, pos, pos + length, "bad",
                                result.duration_ms, result.attempts, result.error,
                                region_index, region.label,
                            )
                            self._bad_log.add(
                                pos,
                                pos + length,
                                duration_ms=result.duration_ms,
                                attempts=result.attempts,
                                winerror=result.winerror,
                                label=region.label,
                                region_index=region_index,
                            )
                            if self.image is not None:
                                self.image.write(pos, None, length)
                            # 本块已处理完，游标前移；此后中断续传不会重复记录本块。
                            pos += length
                            # 极限温柔：每次读取失败/超时后强制冷却，给主控喘息时间。
                            self._cooldown()
                            # 连续性坏块达到阈值，且当前区域后面还有足够空间时进入逃逸
                            remaining = region.end - pos
                            # v1.1.0：健康检查确认“设备在线”时（action == "escape"）
                            # 无论剩余空间多少都立即逃逸，并把区间留给 Pass 2 补扫。
                            forced = action == "escape"
                            if forced or (
                                self._bad_streak >= max(1, int(self.config.escape_after))
                                and remaining > int(self.config.escape_step)
                            ):
                                done_bytes = int(stats["scanned_bytes"]) + int(stats["bad_bytes"])
                                self._checkpoint(
                                    region_index, pos, stats, elapsed_before, run_start,
                                    done_bytes, plan, last_label,
                                )
                                self._active_done = done_bytes
                                # 已确认的坏块先落日志，逃逸区间单独记一条（未验证）。
                                if self._bad_log.pending:
                                    self._bad_log.flush()
                                if forced:
                                    stats["forced_escapes"] = int(stats.get("forced_escapes", 0)) + 1
                                pos = self._escape(
                                    region, region_index, pos, stats,
                                    first_step=(
                                        int(self.config.forced_escape_step) if forced else None
                                    ),
                                )
                                self._bad_streak = 0
                                done_bytes = int(stats["scanned_bytes"]) + int(stats["bad_bytes"])
                                continue
                        done_bytes = int(stats["scanned_bytes"]) + int(stats["bad_bytes"])
                        now = time.monotonic()
                        if now - last_checkpoint >= self.config.checkpoint_s:
                            last_checkpoint = now
                            self._checkpoint(
                                region_index, pos, stats, elapsed_before, run_start,
                                done_bytes, plan, last_label,
                            )
                    region_index += 1
                    if region_index < len(plan.regions):
                        pos = plan.regions[region_index].start
                    else:
                        pos = plan.target_end

                # 第一轮跑完（含逃逸跳过的健康数据），自动进入第二轮回头补扫。
                if self.config.rescan_enabled and self.store.pending_rescans(self.scan_id):
                    region_index = len(plan.regions)
                    pos = plan.target_end
                    self.store.update_scan(
                        self.scan_id,
                        resume_region=region_index,
                        resume_offset=0,
                        resume_pass=2,
                    )
                    self._run_rescan(stats, plan)
        except ScanStopped:
            if stats.get("inline_resume_active"):
                pos = self._inline_current_offset
            return save_paused("用户中断（Ctrl+C）")
        except KeyboardInterrupt:
            self.control.request_stop()
            if stats.get("inline_resume_active"):
                pos = self._inline_current_offset
            return save_paused("用户中断（Ctrl+C）")
        except DeviceLost as exc:
            if stats.get("inline_resume_active"):
                pos = self._inline_current_offset
            self.store.save_progress(
                self.scan_id, region_index, pos, stats, pass_no=self._pass
            )
            self.store.update_scan(self.scan_id, status="device_lost", error=str(exc))
            stats["status"] = "device_lost"
            raise
        except ImageError as exc:
            if stats.get("inline_resume_active"):
                pos = self._inline_current_offset
            self.store.save_progress(
                self.scan_id, region_index, pos, stats, pass_no=self._pass
            )
            self.store.update_scan(self.scan_id, status="aborted", error=f"镜像写入失败: {exc}")
            stats["status"] = "aborted"
            raise
        finally:
            # 收尾：把还没写入的坏块区间落一行日志（掉盘/中断时尤其重要）。
            self._bad_log.flush()
            if self.image is not None:
                try:
                    self.image.sync()
                    stats["image_written_bytes"] = int(self.image.written)
                except Exception as exc:
                    stats["image_error"] = str(exc)
                try:
                    self.store.merge_stats(
                        self.scan_id,
                        {
                            "image_written_bytes": stats.get("image_written_bytes", 0),
                            "image_error": stats.get("image_error", ""),
                        },
                    )
                except Exception:
                    pass

        elapsed = elapsed_before + (time.monotonic() - run_start)
        io_elapsed = self._io_elapsed(elapsed)
        stats["elapsed_s"] = round(elapsed, 2)
        stats["cooldown_s"] = round(self._cooldown_total_s, 2)
        stats["io_elapsed_s"] = round(io_elapsed, 2)
        overall_done = int(done_bytes) + int(stats.get("rescan_done_bytes") or 0)
        stats["rate_bps"] = int(overall_done / io_elapsed) if io_elapsed > 0 else 0
        stats["finished_at"] = now_iso()
        stats["status"] = "done"
        self.store.update_scan(
            self.scan_id,
            status="done",
            finished_at=stats["finished_at"],
            resume_region=len(plan.regions),
            resume_offset=0,
            resume_pass=self._pass,
        )
        self.store.merge_stats(self.scan_id, stats)
        self._report(stats, plan, last_label, done_bytes, forced_percent=100.0)
        return stats

    # ---- 第二轮回头补扫 -------------------------------------------
    def _flush_rescued(self, start: int | None, end: int | None) -> None:
        if start is None or end is None or int(end) <= int(start):
            return
        self.store.resolved_bad_range(
            self.scan_id, int(start), int(end), source="pass2"
        )

    def _run_rescan(self, stats: dict, plan: Plan) -> None:
        """回到逃逸区间，用 4K 步长 / 2s 超时一点点啃，健康数据写回镜像。"""
        jobs = self.store.pending_rescans(self.scan_id)
        if not jobs:
            return
        self._pass = 2
        self.store.update_scan(self.scan_id, status="running", error="", resume_pass=2)
        sector = max(1, int(self.reader.sector_size))
        step = max(sector, int(self.config.rescan_step))
        step = max(sector, (step // sector) * sector)
        timeout = max(0.5, float(self.config.rescan_timeout_s))
        retries = max(0, int(self.config.rescan_retries))
        total = 0
        for job in jobs:
            job_start = int(job["start"])
            cursor = max(job_start, int(job["cursor"] or job_start))
            total += max(0, int(job["end"]) - cursor)
        total = max(1, total)
        stats["rescan_total_bytes"] = total
        stats["rescan_jobs"] = len(jobs)
        stats["rescan_done_bytes"] = 0
        self._samples = []
        self._report(
            stats, plan, "第二轮回头补扫", 0,
            pass_no=2, pass_total=total, forced_percent=0.0,
        )
        done = 0
        last_report = time.monotonic()
        for job in jobs:
            job_id = int(job["id"])
            job_start = int(job["start"])
            job_end = int(job["end"])
            label = job["label"] or "逃逸区间"
            region_idx = int(job["region_idx"] if job["region_idx"] is not None else -1)
            pos = max(job_start, int(job["cursor"] or job_start))
            if pos >= job_end:
                self.store.update_rescan_job(job_id, status="done", cursor=job_end)
                continue
            rescued_start: int | None = None
            rescued_end: int | None = None
            recovered = int(job["recovered_bytes"] or 0)
            bad = int(job["bad_bytes"] or 0)
            last_save = time.monotonic()
            try:
                while pos < job_end:
                    if self.control.stopped:
                        raise ScanStopped()
                    length = min(step, job_end - pos)
                    result = self._read_block(
                        pos, length, timeout_s=timeout, retries=retries
                    )
                    if result.state in ("healthy", "slow"):
                        self._reset_failure_streak()
                        self._last_good_offset = pos
                        stats["rescued_bytes"] = int(stats["rescued_bytes"]) + length
                        recovered += length
                        if self._bad_log.pending:
                            self._bad_log.flush()
                        if self.image is not None:
                            self.image.write(pos, result.data)
                        if rescued_start is None:
                            rescued_start = pos
                        rescued_end = pos + length
                    else:
                        self._flush_rescued(rescued_start, rescued_end)
                        rescued_start = rescued_end = None
                        # 先做掉盘判定：若熔断，本 4K 不落坏块表/统计，续传会重读。
                        # 第二轮已经是 4K 短超时，不再做额外的“健康位置回读”。
                        self._note_failure(
                            pos, result.winerror, stats, deep=False, hard_immediate=False
                        )
                        bad += length
                        stats["rescan_bad_bytes"] = int(stats["rescan_bad_bytes"]) + length
                        if not self.store.bad_covered(self.scan_id, pos, pos + length):
                            self.store.add_bad_block(
                                self.scan_id, pos, pos + length, "bad",
                                result.duration_ms, max(1, int(result.attempts)),
                                "第二轮 4K 补扫确认坏块", region_idx, label,
                            )
                        self._bad_log.add(
                            pos,
                            pos + length,
                            duration_ms=result.duration_ms,
                            attempts=max(1, int(result.attempts)),
                            winerror=result.winerror,
                            label=label,
                            region_index=region_idx,
                        )
                    stats["rescanned_bytes"] = int(stats["rescanned_bytes"]) + length
                    done += length
                    pos += length
                    now = time.monotonic()
                    if now - last_save >= max(0.5, float(self.config.checkpoint_s)):
                        last_save = now
                        self.store.update_rescan_job(
                            job_id, cursor=pos, status="partial",
                            recovered_bytes=recovered, bad_bytes=bad,
                        )
                        elapsed = self._elapsed_before + (now - self._run_start)
                        io_elapsed = self._io_elapsed(elapsed)
                        if io_elapsed > 0:
                            overall = (
                                int(stats.get("scanned_bytes", 0))
                                + int(stats.get("bad_bytes", 0))
                                + done
                            )
                            stats["rate_bps"] = int(overall / io_elapsed)
                        stats["elapsed_s"] = round(elapsed, 2)
                        stats["cooldown_s"] = round(self._cooldown_total_s, 2)
                        stats["io_elapsed_s"] = round(io_elapsed, 2)
                        stats["rescan_done_bytes"] = done
                        self._report(
                            stats, plan, "第二轮回头补扫", done,
                            pass_no=2, pass_total=total,
                        )
                        last_report = now
                    elif now - last_report >= 1.0:
                        last_report = now
                        self._report(
                            stats, plan, "第二轮回头补扫", done,
                            pass_no=2, pass_total=total,
                        )
                self._flush_rescued(rescued_start, rescued_end)
                self.store.update_rescan_job(
                    job_id, cursor=job_end, status="done",
                    recovered_bytes=recovered, bad_bytes=bad,
                )
            except (ScanStopped, DeviceLost, ImageError):
                self._flush_rescued(rescued_start, rescued_end)
                self.store.update_rescan_job(
                    job_id, cursor=pos, status="partial",
                    recovered_bytes=recovered, bad_bytes=bad,
                )
                raise
        summary = self.store.rescan_summary(self.scan_id)
        stats["rescan_jobs"] = int(summary.get("jobs") or 0)
        stats["rescan_done_jobs"] = int(summary.get("done_jobs") or 0)
        stats["rescan_done_bytes"] = done
        stats["rescued_bytes"] = max(
            int(stats.get("rescued_bytes") or 0),
            int(summary.get("recovered_bytes") or 0),
        )
        bad_summary = self.store.bad_summary(self.scan_id)
        stats["verified_bad_bytes"] = int(bad_summary.get("bad_bytes") or 0)
        stats["rescan_complete"] = True
        self._report(
            stats, plan, "第二轮回头补扫", done,
            pass_no=2, pass_total=total, forced_percent=100.0,
        )

    def _checkpoint(self, region_index, offset, stats, elapsed_before, run_start, done_bytes, plan, label):
        elapsed = elapsed_before + (time.monotonic() - run_start)
        io_elapsed = self._io_elapsed(elapsed)
        stats["elapsed_s"] = round(elapsed, 2)
        stats["cooldown_s"] = round(self._cooldown_total_s, 2)
        stats["io_elapsed_s"] = round(io_elapsed, 2)
        stats["rate_bps"] = int(done_bytes / io_elapsed) if io_elapsed > 0 else 0
        self.store.save_progress(
            self.scan_id, region_index, offset, stats, pass_no=self._pass
        )
        self._report(stats, plan, label, done_bytes)

    def _report(
        self,
        stats,
        plan,
        label,
        done_bytes,
        forced_percent=None,
        pass_no: int = 1,
        pass_total: int | None = None,
    ):
        if not self.progress:
            return
        now = time.monotonic()
        self._samples.append((now, int(done_bytes)))
        cutoff = now - 8.0
        self._samples = [item for item in self._samples if item[0] >= cutoff]
        instant = 0.0
        if len(self._samples) >= 2:
            first_t, first_b = self._samples[0]
            span = now - first_t
            if span > 0.2:
                instant = max(0.0, (done_bytes - first_b) / span)
        if pass_no == 2:
            planned = max(1, int(pass_total or 1))
            percent = (
                forced_percent
                if forced_percent is not None
                else min(99.9, done_bytes * 100.0 / planned)
            )
        else:
            planned = max(1, plan.planned_bytes)
            percent = (
                forced_percent
                if forced_percent is not None
                else min(99.9, done_bytes * 100.0 / planned)
            )
        rate = float(stats.get("rate_bps") or 0)
        remaining = max(0, planned - done_bytes)
        eta = remaining / rate if rate > 0 else 0
        image_written = int(self.image.written) if self.image is not None else int(stats.get("image_written_bytes", 0))
        info = {
            "percent": percent,
            "done_bytes": done_bytes,
            "planned_bytes": planned,
            "rate_bps": rate,
            "instant_bps": instant,
            "eta_s": eta,
            "label": label,
            "pass": pass_no,
            "healthy_bytes": stats.get("healthy_bytes", 0),
            "slow_bytes": stats.get("slow_bytes", 0),
            "bad_bytes": stats.get("bad_bytes", 0),
            "escaped_bytes": stats.get("escaped_bytes", 0),
            "escape_count": stats.get("escape_count", 0),
            "rescued_bytes": stats.get("rescued_bytes", 0),
            "rescan_bad_bytes": stats.get("rescan_bad_bytes", 0),
            "image_written_bytes": image_written,
        }
        self.progress(info)


def reopen_reader(
    raw_target: str,
    target_kind: str,
    base: int = 0,
    size: int = 0,
    timeout_s: float = 30.0,
) -> BlockReader:
    """按扫描记录重新打开设备/镜像（掉盘重试与续传共用）。"""
    if target_kind == "image":
        from .readers import FileReader

        reader: BlockReader = FileReader(raw_target)
    else:
        reader = Win32Reader(raw_target, timeout_s=timeout_s)
    if base or size:
        return OffsetReader(reader, int(base), int(size) or (reader.size - int(base)))
    return reader


def reopen_target(row) -> BlockReader:
    """依据扫描记录重新打开设备/镜像（续传用）。"""
    import json

    config = json.loads(row["config_json"] or "{}")
    return reopen_reader(
        row["target"],
        row["target_kind"],
        int(config.get("base") or 0),
        int(config.get("size") or 0),
        float(config.get("timeout_s") or 30.0),
    )


def describe_plan(plan: Plan, filemap, sector_size: int) -> str:
    """生成可读的计划摘要（--plan-only）。"""
    lines = [
        f"目标范围: {human_size(plan.target_start)} - {human_size(plan.target_end)}（共 {human_size(plan.target_end - plan.target_start)}）",
        f"扫描区域: {len(plan.regions)} 个，计划读取 {human_size(plan.planned_bytes)}",
        f"文件: {len(filemap.entries) if filemap else 0} 个（高风险 {plan.files_risky}，跳过 {plan.files_skipped}）",
        f"跳过黑名单文件: {human_size(plan.skipped_bytes)}",
    ]
    if plan.truncated:
        lines.append("注意: 计划被 --max-bytes 截断，只覆盖部分范围")
    kinds = {}
    for region in plan.regions:
        entry = kinds.setdefault(region.kind, [0, 0])
        entry[0] += 1
        entry[1] += region.length
    for kind, (count, size) in kinds.items():
        lines.append(f"  {REGION_LABELS.get(kind, kind)}: {count} 段 / {human_size(size)}")
    lba = plan.planned_bytes // max(1, sector_size)
    lines.append(f"约 {lba} 个 LBA 扇区待读取")
    return "\n".join(lines)
