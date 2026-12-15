"""4K 极限定点回扫（``resilientdisk surgical``，V1.1.0 起；V1.1.1 修补）。

背景：实测中外部脚本用 4K 步长从 235 MB 坏块里找回了 24 MB 数据，但脚本用原生
``os.read``，遇到 Windows ``Errno 22``（ERROR_BAD_ARGUMENTS / 缓冲区或偏移未对齐）
会直接卡死。本模块把这件事做进工具内部：

* 复用 :class:`resilientdisk.readers.Win32Reader`（扇区对齐、4K 缓冲、重叠 IO、
  逐次超时）——不会再出现 ``Errno 22`` 卡死；
* 复用与 ``scan`` 相同的健康检查/熔断链路：设备真的掉线时抛
  :class:`resilientdisk.scan.DeviceLost`，由 CLI 执行软复位或人工拔插提示；
* 命中已知坏块后，逐 4K 重读；读出来的数据写回 ``.img`` 的对应偏移，
  并把数据库 ``bad_blocks`` 里已确认可读的区间裁剪掉（与 Pass 2 同一套逻辑）；
* 队列游标落库，Ctrl+C / 掉盘后重新执行同一命令即可断点续传。

只读约束不变：源设备句柄仍然只有 ``GENERIC_READ``，唯一的写操作是目标 ``.img``。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from . import eventlog
from .readers import BlockReader, ReadError
from .scan import DeviceLost, ScanControl, ScanStopped, confirmed_health_check
from .store import Store
from .util import human_size

DEFAULT_STEP = 4096


class SurgicalFilterError(ValueError):
    """``--offset-start/--offset-end/--file`` 过滤参数无法解析。"""


@dataclass
class SurgicalConfig:
    """定点回扫参数。默认值按真实濒死设备调过（短超时、零重试、带冷却）。"""

    step: int = DEFAULT_STEP
    timeout_s: float = 3.0
    retries: int = 0
    retry_delay_s: float = 0.5
    # 4K 定点回扫面对的本就是“读不出来的块”，每个失败都冷却会让 235MB 坏区
    # 多花几十分钟；默认不冷却，可用 --cooldown 显式开启。
    cooldown_s: float = 0.0
    checkpoint_s: float = 1.0
    max_bytes: int = 0
    health_min_interval_s: float = 5.0
    # V1.1.1：每成功读取 N 个块后主动暂停 S 秒让主控喘息（默认关闭）。
    pause_every: int = 0
    pause_seconds: float = 2.0
    # V1.1.1：只重扫指定字节区间 / 指定文件 Runlist 相交的坏块。
    offset_start: int | None = None
    offset_end: int | None = None
    file: str = ""

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "timeout_s": self.timeout_s,
            "retries": self.retries,
            "retry_delay_s": self.retry_delay_s,
            "cooldown_s": self.cooldown_s,
            "checkpoint_s": self.checkpoint_s,
            "max_bytes": self.max_bytes,
            "health_min_interval_s": self.health_min_interval_s,
            "pause_every": self.pause_every,
            "pause_seconds": self.pause_seconds,
            "offset_start": self.offset_start,
            "offset_end": self.offset_end,
            "file": self.file,
        }


@dataclass
class SurgicalRead:
    data: bytes | None
    duration_ms: int
    attempts: int
    winerror: int | None


def merge_bad_ranges(starts: list[tuple[int, int]], align: int = 512) -> list[tuple[int, int]]:
    """把 ``bad_blocks`` 的区间按首尾相接合并，并按 ``align`` 向外取整。

    返回 ``(start, end)`` 列表（升序、互不重叠）。坏块行本身可能互相重叠
    （逃逸区间 + 精确坏块），合并后按 4K 读取不会重复劳动。
    """
    align = max(1, int(align))
    spans: list[tuple[int, int]] = []
    for start, end in sorted((int(s), int(e)) for s, e in starts if int(e) > int(s)):
        start = (start // align) * align
        end = ((end + align - 1) // align) * align
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return spans


def _normalize_file_path(text: str) -> str:
    value = str(text or "").strip().replace("/", "\\")
    if value and not value.startswith("\\"):
        value = "\\" + value
    return value


def load_file_runs(
    store: Store, scan_id: int, cluster_size: int, path: str
) -> tuple[list[tuple[int, int]], list[str]]:
    """把 ``--file`` 的文件 Runlist 换成字节区间。

    返回 ``(runs, matched_paths)``；``runs`` 是 ``(start, end)`` 列表。
    路径先按 ``\\`` 归一、忽略大小写做全路径精确匹配；找不到时再按
    “路径后缀”匹配（允许只写 ``DCIM\\A.MOV`` 或文件名）。
    """
    needle = _normalize_file_path(path)
    if not needle or needle == "\\":
        raise SurgicalFilterError("--file 路径不能为空")
    rows = store.files(int(scan_id))
    lower = needle.lower()
    matches = [
        (row, _normalize_file_path(row["path"]))
        for row in rows
        if _normalize_file_path(row["path"]).lower() == lower
    ]
    if not matches:
        suffix = "\\" + needle.lstrip("\\").lower()
        matches = [
            (row, _normalize_file_path(row["path"]))
            for row in rows
            if _normalize_file_path(row["path"]).lower().endswith(suffix)
        ]
    if not matches:
        raise SurgicalFilterError(
            f"files 表中没有匹配的文件: {path}"
            f"（可用 `resilientdisk files {int(scan_id)} --grep <关键词>` 查看已保存路径）"
        )
    cluster = int(cluster_size or 0)
    runs: list[tuple[int, int]] = []
    matched_paths: list[str] = []
    for row, row_path in matches:
        matched_paths.append(row_path)
        try:
            raw_runs = json.loads(row["runs"] or "[]")
        except (TypeError, ValueError):
            raw_runs = []
        for item in raw_runs:
            try:
                lcn, count = int(item[0]), int(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if lcn < 0 or count <= 0:
                continue
            if cluster <= 0:
                raise SurgicalFilterError(
                    "该扫描没有记录簇大小（cluster_size），无法把文件 Runlist 换算为字节区间"
                )
            runs.append((lcn * cluster, (lcn + count) * cluster))
    return sorted(set(runs)), sorted(set(matched_paths))


def filter_bad_ranges(
    bad_ranges,
    *,
    total_bytes: int = 0,
    step: int = DEFAULT_STEP,
    offset_start: int | None = None,
    offset_end: int | None = None,
    file_runs=None,
) -> list[tuple[int, int]]:
    """按偏移区间与文件 Runlist 过滤坏块，再按 ``step`` 向外对齐合并。

    ``file_runs`` 为 ``None`` 表示不按文件过滤；``offset_end`` 为 ``None``
    表示到目标末尾。偏移区间是目标区域内的相对字节偏移（半开区间）。
    """
    total = max(0, int(total_bytes or 0))
    if offset_start is not None and int(offset_start) < 0:
        raise SurgicalFilterError("--offset-start 不能为负数")
    if offset_end is not None and int(offset_end) < 0:
        raise SurgicalFilterError("--offset-end 不能为负数")
    lo = max(0, int(offset_start)) if offset_start is not None else 0
    hi = int(offset_end) if offset_end is not None else (total if total > 0 else None)
    if total > 0:
        lo = min(lo, total)
        hi = min(hi, total) if hi is not None else total
    if hi is not None and hi <= lo:
        if offset_start is not None or offset_end is not None:
            raise SurgicalFilterError(
                "--offset-end 必须大于 --offset-start，且范围不能超出目标容量"
            )
        return []
    spans: list[tuple[int, int]] = []
    for start, end in bad_ranges:
        start, end = int(start), int(end)
        if end <= start:
            continue
        start = max(start, lo)
        if hi is not None:
            end = min(end, hi)
        if end <= start:
            continue
        if file_runs is None:
            spans.append((start, end))
            continue
        for run_start, run_end in file_runs:
            hit_start = max(start, int(run_start))
            hit_end = min(end, int(run_end))
            if hit_end > hit_start:
                spans.append((hit_start, hit_end))
    merged = merge_bad_ranges(spans, align=max(1, int(step)))
    if total > 0:
        merged = [(max(0, s), min(total, e)) for s, e in merged if e > 0 and s < total]
        merged = [(s, e) for s, e in merged if e > s]
    return merged


def build_filter_key(
    *,
    offset_start: int | None = None,
    offset_end: int | None = None,
    total_bytes: int = 0,
    matched_paths: list[str] | None = None,
) -> str:
    """为队列重建生成稳定的过滤签名；无过滤返回空字符串。"""
    parts: list[str] = []
    if offset_start is not None or offset_end is not None:
        total = max(0, int(total_bytes or 0))
        lo = max(0, int(offset_start)) if offset_start is not None else 0
        hi = int(offset_end) if offset_end is not None else (total if total > 0 else None)
        if total > 0:
            lo = min(lo, total)
            hi = min(hi, total) if hi is not None else total
        parts.append(f"offset:{lo}:{'' if hi is None else hi}")
    if matched_paths is not None:
        parts.append("file:" + "|".join(sorted({p.lower() for p in matched_paths})))
    return ";".join(parts)


def cumulative_fields(stats: dict) -> dict:
    """日志/报告统一使用的累计口径字段。"""
    stats = stats or {}
    return {
        "surgical_cumulative_done": int(
            stats.get("surgical_cumulative_done", stats.get("surgical_scanned_bytes", 0)) or 0
        ),
        "surgical_cumulative_recovered": int(
            stats.get("surgical_cumulative_recovered", stats.get("surgical_recovered_bytes", 0)) or 0
        ),
        "surgical_cumulative_bad": int(
            stats.get("surgical_cumulative_bad", stats.get("surgical_bad_bytes", 0)) or 0
        ),
    }


class SurgicalRunner:
    """对一次扫描的坏块区间做 4K 定点回扫。"""

    def __init__(
        self,
        reader: BlockReader,
        store: Store,
        scan_id: int,
        config: SurgicalConfig | None = None,
        image=None,
        progress=None,
        control: ScanControl | None = None,
        label: str = "",
    ):
        self.reader = reader
        self.store = store
        self.scan_id = int(scan_id)
        self.config = config or SurgicalConfig()
        self.image = image
        self.progress = progress
        self.control = control or ScanControl()
        self.control.add_cancel_callback(self._cancel_reader)
        self.label = label or getattr(reader, "label", "")
        sector = max(1, int(getattr(reader, "sector_size", 512) or 512))
        step = max(sector, int(self.config.step))
        self.step = max(sector, (step // sector) * sector)
        self.image_path = str(getattr(image, "path", "") or "")
        self._consecutive_failures = 0
        self._last_health_at = float("-inf")
        self._samples: list[tuple[float, int]] = []
        self._run_start = time.monotonic()
        self._cooldown_total_s = 0.0
        self._session_done_bytes = 0
        self._prior_scanned_bytes = 0
        self._cumulative_total_bytes = 0
        self._successes_since_pause = 0
        self._filter_key = ""

    # ---- 基础 -----------------------------------------------------
    def _cancel_reader(self) -> None:
        try:
            self.reader.cancel()
        except Exception:
            pass

    def _cooldown(self) -> None:
        seconds = float(self.config.cooldown_s or 0)
        if seconds <= 0:
            return
        began = time.monotonic()
        try:
            if self.control.wait(seconds):
                raise ScanStopped()
        finally:
            self._cooldown_total_s += time.monotonic() - began

    def _proactive_pause(self) -> None:
        """成功读取 N 个块后主动让主控喘息；暂停时间记入冷却，不计入 io_elapsed。"""
        seconds = float(self.config.pause_seconds or 0)
        if seconds <= 0:
            return
        began = time.monotonic()
        try:
            time.sleep(seconds)
        finally:
            self._cooldown_total_s += time.monotonic() - began
        if self.control.stopped:
            raise ScanStopped()

    def _read(self, offset: int, length: int) -> SurgicalRead:
        """单次定点读取（带有限重试）；致命错误/盘符消失抛 DeviceLost。"""
        last_error: int | None = None
        attempts = 0
        duration_ms = 0
        limit = max(1, int(self.config.retries) + 1)
        for attempt in range(1, limit + 1):
            if self.control.stopped:
                raise ScanStopped()
            attempts = attempt
            began = time.perf_counter()
            try:
                data = self.reader.read_at(
                    offset, length, timeout_s=max(0.5, float(self.config.timeout_s))
                )
                duration_ms = int((time.perf_counter() - began) * 1000)
                if len(data) != length:
                    raise ReadError(
                        f"短读: 期望 {length} 字节，实际 {len(data)}", offset, length
                    )
                return SurgicalRead(data, duration_ms, attempts, None)
            except ReadError as exc:
                duration_ms = int((time.perf_counter() - began) * 1000)
                last_error = exc.winerror
                if self.control.stopped:
                    raise ScanStopped()
                if exc.fatal:
                    raise DeviceLost(
                        offset, f"设备在 4K 定点回扫时掉线（偏移 {offset}）: {exc}"
                    ) from exc
                if not self.reader.is_present():
                    raise DeviceLost(
                        offset, f"设备盘符已消失（偏移 {offset}），定点回扫已停止"
                    ) from exc
                if attempt < limit and self.control.wait(self.config.retry_delay_s * attempt):
                    raise ScanStopped()
            except OSError as exc:
                raise DeviceLost(offset, f"读取偏移 {offset} 时句柄失效: {exc}") from exc
        return SurgicalRead(None, duration_ms, attempts, last_error)

    def _check_health(self, offset: int, stats: dict) -> None:
        """坏块本来就该读不出来：只有“设备离线”才熔断。"""
        now = time.monotonic()
        interval = max(0.0, float(self.config.health_min_interval_s))
        if interval and (now - self._last_health_at) < interval:
            return
        self._last_health_at = now
        stats["health_checks"] = int(stats.get("health_checks", 0)) + 1
        try:
            check = confirmed_health_check(
                self.reader,
                timeout_s=max(0.5, float(self.config.timeout_s)),
                control=self.control,
            )
        except ScanStopped:
            raise
        except Exception as exc:
            raise DeviceLost(offset, f"卷健康检查异常（偏移 {offset}）：{exc}") from exc
        online = check.is_online
        if check.is_verified and online is False:
            sector = max(1, int(getattr(self.reader, "sector_size", 512) or 512))
            eventlog.error(
                "LOST", "定点回扫时健康检查确认设备离线",
                scan_id=self.scan_id, lba=int(offset) // sector, offset=int(offset),
                winerror=check.winerror, health=check.describe(), reason="surgical",
            )
            raise DeviceLost(
                offset,
                f"4K 定点回扫时卷健康检查确认设备已离线"
                f"（{check.describe()}）；断点已保存，请拔插后重新执行 surgical。",
            )
        self._consecutive_failures = 0

    # ---- 队列 -----------------------------------------------------
    def prepare(self) -> list:
        """准备/复用 surgical 队列，返回待处理任务行。"""
        rows = self.store.bad_blocks(self.scan_id, state="bad")
        raw_ranges = [(int(row["start"]), int(row["end"])) for row in rows]
        total_bytes = 0
        cluster_size = 0
        try:
            scan = self.store.get_scan(self.scan_id)
            total_bytes = int(scan["total_bytes"] or 0) if scan is not None else 0
            cluster_size = int(scan["cluster_size"] or 0) if scan is not None else 0
        except Exception:
            total_bytes = 0
            cluster_size = 0
        file_runs = None
        matched_paths = None
        if self.config.file:
            file_runs, matched_paths = load_file_runs(
                self.store, self.scan_id, cluster_size, self.config.file
            )
        ranges = filter_bad_ranges(
            raw_ranges,
            total_bytes=total_bytes,
            step=max(1, self.step),
            offset_start=self.config.offset_start,
            offset_end=self.config.offset_end,
            file_runs=file_runs,
        )
        filter_key = build_filter_key(
            offset_start=self.config.offset_start,
            offset_end=self.config.offset_end,
            total_bytes=total_bytes,
            matched_paths=matched_paths,
        ) if (
            self.config.offset_start is not None
            or self.config.offset_end is not None
            or matched_paths is not None
        ) else ""
        self._filter_key = filter_key
        created = self.store.ensure_surgical_queue(
            self.scan_id, self.image_path, ranges, filter_key=filter_key
        )
        jobs = self.store.pending_surgicals(self.scan_id, self.image_path)
        if created:
            eventlog.info(
                "SURGICAL", "已创建 4K 定点回扫队列",
                scan_id=self.scan_id, jobs=created,
                step=self.step, image=self.image_path or None,
                filter=filter_key or None,
                matched_file=matched_paths[0] if matched_paths else None,
                pause_every=self.config.pause_every or None,
                pause_seconds=self.config.pause_seconds,
            )
        return jobs

    # ---- 主循环 ---------------------------------------------------
    def run(self) -> dict:
        stats = dict(self.store.stats(self.scan_id) or {})
        for key in (
            "surgical_scanned_bytes", "surgical_recovered_bytes", "surgical_bad_bytes",
            "surgical_jobs", "surgical_done_jobs", "health_checks",
        ):
            stats.setdefault(key, 0)
        stats["surgical_step"] = self.step
        stats["surgical_image"] = self.image_path or stats.get("image_path") or ""
        self._prior_scanned_bytes = int(stats.get("surgical_scanned_bytes", 0) or 0)
        jobs = self.prepare()
        if not jobs:
            stats["surgical_complete"] = True
            stats.setdefault("surgical_elapsed_s", 0.0)
            stats["surgical_cumulative_total_bytes"] = self._prior_scanned_bytes
            self._sync_cumulative_fields(stats)
            self.store.merge_stats(self.scan_id, stats)
            eventlog.info(
                "SURGICAL", "没有待定点回扫的坏块（已完成或无需回扫）",
                scan_id=self.scan_id, filter=self._filter_key or None,
            )
            return stats

        total = 0
        for job in jobs:
            cursor = max(int(job["start"]), int(job["cursor"] or job["start"]))
            total += max(0, int(job["end"]) - cursor)
        total = max(1, total)
        stats["surgical_total_bytes"] = total
        stats["surgical_jobs"] = len(self.store.surgical_jobs(self.scan_id, self.image_path))
        stats["surgical_done_bytes"] = 0
        self._session_done_bytes = 0
        self._cumulative_total_bytes = self._prior_scanned_bytes + total
        stats["surgical_cumulative_total_bytes"] = self._cumulative_total_bytes
        self._sync_cumulative_fields(stats)
        self._report(stats, 0, total)
        eventlog.info(
            "SURGICAL", "开始 4K 定点回扫（进度/找回为累计口径；均速/ETA 按本次会话计算）",
            scan_id=self.scan_id, jobs=len(jobs), pending_bytes=total,
            prior_scanned_bytes=self._prior_scanned_bytes,
            cumulative_total_bytes=self._cumulative_total_bytes,
            step=self.step, timeout_s=self.config.timeout_s,
            retries=self.config.retries, image=self.image_path or None,
            filter=self._filter_key or None,
            pause_every=self.config.pause_every or None,
            pause_seconds=self.config.pause_seconds,
            rate_basis="session", eta_basis="session",
        )

        done = 0
        budget = max(0, int(self.config.max_bytes or 0))
        pause_every = max(0, int(self.config.pause_every or 0))
        last_report = time.monotonic()
        job_id = 0
        pos = 0
        recovered = 0
        bad = 0
        recovered_start: int | None = None
        recovered_end: int | None = None
        try:
            for job in jobs:
                job_id = int(job["id"])
                job_start = int(job["start"])
                job_end = int(job["end"])
                pos = max(job_start, int(job["cursor"] or job_start))
                if pos >= job_end:
                    self.store.update_surgical_job(job_id, status="done", cursor=job_end)
                    continue
                recovered = int(job["recovered_bytes"] or 0)
                bad = int(job["bad_bytes"] or 0)
                recovered_start = None
                recovered_end = None
                last_save = time.monotonic()
                while pos < job_end:
                    if self.control.stopped:
                        raise ScanStopped()
                    if budget and done >= budget:
                        # --max-bytes 抽样：保留剩余任务，等待下一次续跑。
                        self._flush_recovered(recovered_start, recovered_end)
                        self.store.update_surgical_job(
                            job_id, cursor=pos, status="partial",
                            recovered_bytes=recovered, bad_bytes=bad,
                        )
                        stats["surgical_complete"] = False
                        stats["surgical_stopped_reason"] = "达到 --max-bytes 上限"
                        self._merge_running_stats(stats)
                        self._report(stats, done, total)
                        eventlog.info(
                            "SURGICAL_CHECKPOINT", "达到 --max-bytes 上限，已保存断点",
                            scan_id=self.scan_id, reason="max_bytes", cursor=int(pos),
                            recovered_bytes=int(recovered), bad_bytes=int(bad),
                            rate_basis="session", eta_basis="session",
                            **cumulative_fields(stats),
                        )
                        return stats
                    length = min(self.step, job_end - pos)
                    result = self._read(pos, length)
                    stats["surgical_scanned_bytes"] = (
                        int(stats.get("surgical_scanned_bytes", 0)) + length
                    )
                    if result.data is not None:
                        self._consecutive_failures = 0
                        if self.image is not None:
                            self.image.write(pos, result.data)
                        stats["surgical_recovered_bytes"] = (
                            int(stats.get("surgical_recovered_bytes", 0)) + length
                        )
                        recovered += length
                        if recovered_start is None:
                            recovered_start = pos
                        recovered_end = pos + length
                    else:
                        self._flush_recovered(recovered_start, recovered_end)
                        recovered_start = recovered_end = None
                        stats["surgical_bad_bytes"] = (
                            int(stats.get("surgical_bad_bytes", 0)) + length
                        )
                        bad += length
                        self._consecutive_failures += 1
                        if self._consecutive_failures >= 3:
                            self._check_health(pos, stats)
                        self._cooldown()
                    done += length
                    pos += length
                    self._session_done_bytes = done
                    if result.data is not None and pause_every > 0:
                        self._successes_since_pause += 1
                        if self._successes_since_pause >= pause_every:
                            self._successes_since_pause = 0
                            self._proactive_pause()
                    now = time.monotonic()
                    if now - last_save >= max(0.2, float(self.config.checkpoint_s)):
                        last_save = now
                        self._flush_recovered(recovered_start, recovered_end)
                        recovered_start = recovered_end = None
                        self.store.update_surgical_job(
                            job_id, cursor=pos, status="partial",
                            recovered_bytes=recovered, bad_bytes=bad,
                        )
                        stats["surgical_done_bytes"] = done
                        self._merge_running_stats(stats)
                        if now - last_report >= 1.0:
                            last_report = now
                            self._report(stats, done, total)
                    elif now - last_report >= 1.0:
                        last_report = now
                        self._report(stats, done, total)
                self._flush_recovered(recovered_start, recovered_end)
                recovered_start = recovered_end = None
                self.store.update_surgical_job(
                    job_id, cursor=job_end, status="done",
                    recovered_bytes=recovered, bad_bytes=bad,
                )
        except (ScanStopped, DeviceLost, KeyboardInterrupt) as exc:
            self._flush_recovered(recovered_start, recovered_end)
            self._save_partial(job_id, pos, recovered, bad)
            if self.image is not None:
                try:
                    self.image.sync()
                except Exception:
                    pass
            stats["surgical_done_bytes"] = done
            self._finalize_stats(stats, complete=False)
            self.store.merge_stats(self.scan_id, stats)
            eventlog.warn(
                "SURGICAL_CHECKPOINT", "定点回扫中断，已保存断点",
                scan_id=self.scan_id, reason=type(exc).__name__,
                cursor=int(pos), recovered_bytes=int(recovered), bad_bytes=int(bad),
                rate_basis="session", eta_basis="session", **cumulative_fields(stats),
            )
            if isinstance(exc, KeyboardInterrupt):
                raise ScanStopped() from None
            raise

        if self.image is not None:
            try:
                self.image.sync()
            except Exception as exc:
                stats["image_error"] = str(exc)
        stats["surgical_done_bytes"] = done
        self._finalize_stats(stats, complete=True)
        self.store.merge_stats(self.scan_id, stats)
        self._report(stats, done, total, forced_percent=100.0)
        eventlog.info(
            "SURGICAL", "4K 定点回扫完成",
            scan_id=self.scan_id,
            recovered_bytes=stats.get("surgical_cumulative_recovered", 0),
            bad_bytes=stats.get("surgical_cumulative_bad", 0),
            scanned_bytes=stats.get("surgical_cumulative_done", 0),
            elapsed_s=stats.get("surgical_elapsed_s", 0),
            rate_basis="session", eta_basis="session",
            **cumulative_fields(stats),
        )
        return stats

    # ---- 统计/收尾 -------------------------------------------------
    def _flush_recovered(self, start: int | None, end: int | None) -> None:
        """把一段连续可读区间从 bad_blocks 里裁剪掉（已确认可读）。"""
        if start is None or end is None or int(end) <= int(start):
            return
        try:
            self.store.resolved_bad_range(
                self.scan_id, int(start), int(end), source="surgical"
            )
        except Exception:
            pass

    def _save_partial(self, job_id: int, pos: int, recovered: int, bad: int) -> None:
        try:
            self.store.update_surgical_job(
                job_id, cursor=int(pos), status="partial",
                recovered_bytes=int(recovered), bad_bytes=int(bad),
            )
        except Exception:
            pass

    def _merge_running_stats(self, stats: dict) -> None:
        elapsed = max(0.001, time.monotonic() - self._run_start)
        io_elapsed = max(0.001, elapsed - self._cooldown_total_s)
        stats["surgical_elapsed_s"] = round(elapsed, 2)
        stats["surgical_io_elapsed_s"] = round(io_elapsed, 2)
        stats["surgical_cooldown_s"] = round(self._cooldown_total_s, 2)
        stats["surgical_session_done_bytes"] = int(self._session_done_bytes)
        # 均速只用“本次会话已扫字节 / 本次会话 IO 耗时”，累计字节不参与。
        session_rate = int(self._session_done_bytes / io_elapsed)
        stats["surgical_session_rate_bps"] = session_rate
        stats["surgical_rate_bps"] = session_rate
        stats["surgical_rate_basis"] = "session"
        stats["surgical_eta_basis"] = "session"
        self._sync_cumulative_fields(stats)
        try:
            self.store.merge_stats(self.scan_id, stats)
        except Exception:
            pass

    def _sync_cumulative_fields(self, stats: dict) -> None:
        stats.update(cumulative_fields({
            "surgical_cumulative_done": int(stats.get("surgical_scanned_bytes", 0) or 0),
            "surgical_cumulative_recovered": int(stats.get("surgical_recovered_bytes", 0) or 0),
            "surgical_cumulative_bad": int(stats.get("surgical_bad_bytes", 0) or 0),
        }))

    def _finalize_stats(self, stats: dict, complete: bool) -> None:
        summary = self.store.surgical_summary(self.scan_id, self.image_path)
        stats["surgical_jobs"] = int(summary.get("jobs") or 0)
        stats["surgical_done_jobs"] = int(summary.get("done_jobs") or 0)
        stats["surgical_recovered_bytes"] = max(
            int(stats.get("surgical_recovered_bytes") or 0),
            int(summary.get("recovered_bytes") or 0),
        )
        stats["surgical_bad_bytes"] = max(
            int(stats.get("surgical_bad_bytes") or 0),
            int(summary.get("bad_bytes") or 0),
        )
        stats["surgical_complete"] = bool(complete and not summary.get("pending_jobs"))
        self._merge_running_stats(stats)

    def _report(self, stats: dict, done: int, total: int, forced_percent=None) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        self._samples.append((now, int(done)))
        cutoff = now - 8.0
        self._samples = [item for item in self._samples if item[0] >= cutoff]
        instant = 0.0
        if len(self._samples) >= 2:
            first_t, first_b = self._samples[0]
            span = now - first_t
            if span > 0.2:
                instant = max(0.0, (done - first_b) / span)
        cumulative_done = int(stats.get("surgical_scanned_bytes", 0) or 0)
        cumulative_total = int(
            stats.get("surgical_cumulative_total_bytes", 0)
            or self._cumulative_total_bytes
            or (cumulative_done + max(0, int(total) - int(done)))
        )
        percent = (
            float(forced_percent)
            if forced_percent is not None
            else min(99.9, cumulative_done * 100.0 / max(1, cumulative_total))
        )
        rate = float(stats.get("surgical_session_rate_bps") or 0)
        remaining = max(0, total - done)
        self.progress(
            {
                "percent": percent,
                "done_bytes": done,
                "planned_bytes": total,
                "cumulative_done_bytes": cumulative_done,
                "cumulative_total_bytes": cumulative_total,
                "cumulative_recovered_bytes": int(stats.get("surgical_recovered_bytes", 0)),
                "cumulative_bad_bytes": int(stats.get("surgical_bad_bytes", 0)),
                "session_done_bytes": done,
                "session_total_bytes": total,
                "rate_bps": rate,
                "rate_basis": "session",
                "eta_basis": "session",
                "instant_bps": instant,
                "eta_s": remaining / rate if rate > 0 else 0,
                "label": self.label,
                "pass": 3,
                "recovered_bytes": int(stats.get("surgical_recovered_bytes", 0)),
                "surgical_bad_bytes": int(stats.get("surgical_bad_bytes", 0)),
                "surgical_io_elapsed_s": float(stats.get("surgical_io_elapsed_s", 0) or 0),
                "surgical_cooldown_s": float(stats.get("surgical_cooldown_s", 0) or 0),
                "image_written_bytes": int(getattr(self.image, "written", 0) or 0),
            }
        )


def format_summary(stats: dict) -> str:
    """终端一行摘要。"""
    return (
        f"定点找回 {human_size(stats.get('surgical_recovered_bytes'))}"
        f"（扫描 {human_size(stats.get('surgical_scanned_bytes'))}"
        f"，仍坏 {human_size(stats.get('surgical_bad_bytes'))}"
        f"，任务 {stats.get('surgical_done_jobs', 0)}/{stats.get('surgical_jobs', 0)}）"
    )
