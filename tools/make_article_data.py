#!/usr/bin/env python3
"""ResilientDisk 数据库报告生成器：把一次扫描的 SQLite 数据变成可直接粘进文章的 Markdown 表格。

**只读脚本**：以只读方式（优先 ``mode=ro``，必要时 ``query_only``）打开 ResilientDisk 数据库，
只执行 SELECT，不写库、不碰源设备、不修改核心扫描代码。

输出三块评测数据：

1. 受影响最严重的 Top 10 文件（按文件 runlist 与坏块区间求交集）；
2. 镜像完整度百分比（真数据 / 目标容量，含 Pass 1、Pass 2 找回、不可读、
   待补扫、跳过、未扫描的完整分解）；
3. 坏块聚类信息（按空间相邻合并成“坏块区域”，给出位置、大小、涉及文件）。

用法（任意目录均可运行；下面的相对路径以项目根目录 ``ResilientDisk/`` 为例）::

    # 指定数据库与 scan_id（scan_id 用 --list 查）
    python tools/make_article_data.py "%LOCALAPPDATA%\\ResilientDisk\\resilientdisk.db" --scan-id 10
    python tools/make_article_data.py "%LOCALAPPDATA%\\ResilientDisk\\resilientdisk.db" 10

    # 不写 --scan-id 时取最新一次扫描
    python tools/make_article_data.py data\\resilientdisk.db

    # 先看看有哪些扫描
    python tools/make_article_data.py resilientdisk.db --list

    # 聚类合并间隔 1 MB，Top 文件数 20，并写入 Markdown 文件
    python tools/make_article_data.py resilientdisk.db --scan-id 10 --gap 1M --top 20 --out 数据.md

统计口径：

* 文件→偏移：``files.runs`` 是 ``[LCN, 簇数]`` 列表，乘以 ``scans.cluster_size`` 得到字节区间；
  坏块区间来自 ``bad_blocks``（``state='bad'`` 才算不可读，``slow`` 是可读的慢块）。
* 坏块表在 Pass 2 结束后是“已剔除可读片段”的精确结果，因此坏块字节以数据库为准，
  不用 ``stats_json.bad_bytes``（后者含第一轮逃逸的保守估计）。
* 镜像完整度 = （Pass 1 真数据 + Pass 2 找回）/ 目标容量；分解项之和等于 100%。
* 数据库是 WAL 模式，且可能正被扫描进程写入：脚本先尝试纯只读打开，失败才退回
  ``query_only``；最后才会用 ``immutable`` 快照（此时可能读不到正在写入的 -wal）。
"""

from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["main", "open_database", "collect_scan", "render"]

REQUIRED_TABLES = ("scans", "files", "bad_blocks")

_UNITS = (("TB", 1 << 40), ("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10), ("B", 1))

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgtp]?)(?:i?b)?\s*$", re.IGNORECASE)
_SIZE_FACTORS = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40, "p": 1 << 50}


# ---- 格式化 -----------------------------------------------------------


def human_size(value: int | float | None) -> str:
    """与 resilientdisk.util.human_size 一致的中文友好容量格式。"""
    if value is None:
        return "—"
    number = float(value)
    sign = "-" if number < 0 else ""
    number = abs(number)
    for unit, factor in _UNITS:
        if number >= factor or factor == 1:
            if unit == "B":
                return f"{sign}{int(number)} B"
            scaled = number / factor
            text = f"{scaled:.2f}" if scaled < 10 else f"{scaled:.1f}"
            return f"{sign}{text.rstrip('0').rstrip('.')} {unit}"
    return f"{sign}{number:.0f} B"  # pragma: no cover


def human_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    total = int(round(max(0.0, float(seconds))))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days} 天 {hours:02d}:{minutes:02d}:{secs:02d}"
    if hours:
        return f"{hours} 小时 {minutes:02d} 分 {secs:02d} 秒"
    if minutes:
        return f"{minutes} 分 {secs:02d} 秒"
    return f"{secs} 秒"


def ratio_text(part: float, whole: float, digits: int = 2) -> str:
    if not whole:
        return "—"
    return f"{(part / whole) * 100:.{digits}f}%"


def parse_size(text: str | int | None, default: int = 0) -> int:
    """解析 ``1M`` / ``512K`` / ``0`` 形式的容量参数（kb=1024）。"""
    if text is None or text == "":
        return default
    if isinstance(text, int):
        return text
    match = _SIZE_RE.match(str(text))
    if not match:
        raise ValueError(f"无法解析容量参数: {text!r}（示例: 512K / 1M / 0）")
    return int(float(match.group(1)) * _SIZE_FACTORS[match.group(2).lower()])


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _short(text: str, limit: int = 160) -> str:
    """压成单行并截断，避免超长错误信息撑爆 Markdown 表格。"""
    flat = " ".join(str(text).split())
    if len(flat) <= limit:
        return flat
    return flat[: max(0, limit - 1)] + "…"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(item) for item in row) + " |")
    return lines


def _row_dict(row) -> dict:
    """把 ``sqlite3.Row`` 转成普通 dict。

    注意：``sqlite3.Row`` 只有下标访问，**没有 ``.get()``**（v0.4.2 向导崩溃的根因）；
    本脚本所有行对象都先经过这里，后续才能安全使用 ``.get()``。
    """
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    return {key: row[key] for key in row.keys()}


# ---- SQLite 连接 ------------------------------------------------------


def _open_once(target: str, uri: bool, busy_s: float) -> sqlite3.Connection:
    conn = sqlite3.connect(target, uri=uri, timeout=max(0.1, float(busy_s)))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = %d" % int(max(100, busy_s * 1000)))
    # 连接级只读护栏：任何误写的 SQL 都会直接报错，而不是改库。
    conn.execute("PRAGMA query_only = ON")
    # 真正触碰数据库文件（触发 WAL/-shm 打开），失败要能在这里暴露。
    conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
    names = {
        _row_dict(row).get("name")
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = [name for name in REQUIRED_TABLES if name not in names]
    if missing:
        raise sqlite3.DatabaseError(
            f"缺少表 {', '.join(missing)}，这不是 ResilientDisk 数据库或版本过旧"
        )
    return conn


def open_database(path: str | Path, busy_s: float = 5.0) -> tuple[sqlite3.Connection, str]:
    """以尽可能只读的方式打开数据库，返回 (连接, 读取方式说明)。

    WAL 数据库在纯只读模式下需要已有的 ``-shm``，所以按以下顺序退让：
    1. ``mode=ro``：不写任何文件（最理想）；
    2. 普通连接 + ``PRAGMA query_only=ON``：只允许 SELECT（可能创建/打开 -shm）；
    3. ``mode=ro&immutable=1``：完全不动文件，但可能读不到正在写入的 -wal。
    """
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"数据库不存在或不是文件: {resolved}")

    attempts: list[tuple[str, bool, str]] = [
        (resolved.as_uri() + "?mode=ro", True, "纯只读（mode=ro）"),
        (str(resolved), False, "只读查询（query_only）"),
        (resolved.as_uri() + "?mode=ro&immutable=1", True, "immutable 快照（不读 -wal）"),
    ]
    errors: list[str] = []
    for target, uri, label in attempts:
        try:
            return _open_once(target, uri, busy_s), label
        except sqlite3.Error as exc:
            errors.append(f"{label}: {exc}")
    detail = "；".join(errors)
    raise sqlite3.DatabaseError(f"无法以只读方式打开数据库：{detail}")


# ---- 数据模型 ---------------------------------------------------------


@dataclass
class FileEntry:
    path: str
    size: int
    allocated: int
    runs: list[tuple[int, int]]
    risky: bool
    system: bool


@dataclass
class BadBlock:
    start: int
    end: int
    state: str
    duration_ms: int
    attempts: int
    error: str
    label: str
    created_at: str

    @property
    def size(self) -> int:
        return max(0, self.end - self.start)


@dataclass
class RescanJob:
    start: int
    end: int
    cursor: int
    status: str
    recovered_bytes: int
    bad_bytes: int
    label: str

    @property
    def remaining(self) -> int:
        return max(0, self.end - max(self.start, self.cursor))


@dataclass
class ScanData:
    scan: dict
    config: dict
    stats: dict
    sector_size: int
    cluster_size: int
    total_bytes: int
    bad_blocks: list[BadBlock] = field(default_factory=list)
    files: list[FileEntry] = field(default_factory=list)
    rescan_jobs: list[RescanJob] = field(default_factory=list)
    file_count: int = 0

    @property
    def target(self) -> str:
        return str(self.scan.get("target") or "")

    @property
    def scan_id(self) -> int:
        return int(self.scan.get("id") or 0)


@dataclass
class Cluster:
    start: int
    end: int
    bad_blocks: int = 0
    slow_blocks: int = 0
    bad_bytes: int = 0
    slow_bytes: int = 0
    files: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return max(0, self.end - self.start)


# ---- 读取 -------------------------------------------------------------


def _load_scan_rows(conn: sqlite3.Connection, scan_id: int | None) -> dict:
    if scan_id is None:
        row = conn.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            raise LookupError("数据库里没有任何扫描记录")
        return _row_dict(row)
    row = conn.execute("SELECT * FROM scans WHERE id = ?", (int(scan_id),)).fetchone()
    if row is None:
        raise LookupError(f"扫描记录不存在: #{scan_id}")
    return _row_dict(row)


def _parse_json(text, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


def collect_scan(conn: sqlite3.Connection, scan_id: int | None = None) -> ScanData:
    """读取一次扫描的全部报告数据（只读 SELECT）。"""
    scan = _load_scan_rows(conn, scan_id)
    scan_id = int(scan["id"])
    config = _parse_json(scan.get("config_json"), {})
    stats = _parse_json(scan.get("stats_json"), {})
    sector_size = int(scan.get("sector_size") or 512) or 512
    cluster_size = int(scan.get("cluster_size") or 0)
    total_bytes = int(scan.get("total_bytes") or 0)

    data = ScanData(
        scan=scan,
        config=config if isinstance(config, dict) else {},
        stats=stats if isinstance(stats, dict) else {},
        sector_size=sector_size,
        cluster_size=cluster_size,
        total_bytes=total_bytes,
    )

    for row in conn.execute(
        "SELECT * FROM bad_blocks WHERE scan_id = ? ORDER BY start", (scan_id,)
    ):
        item = _row_dict(row)
        data.bad_blocks.append(
            BadBlock(
                start=int(item.get("start") or 0),
                end=int(item.get("end") or 0),
                state=str(item.get("state") or ""),
                duration_ms=int(item.get("duration_ms") or 0),
                attempts=int(item.get("attempts") or 1),
                error=str(item.get("error") or ""),
                label=str(item.get("label") or ""),
                created_at=str(item.get("created_at") or ""),
            )
        )

    file_count = conn.execute(
        "SELECT COUNT(*) AS n FROM files WHERE scan_id = ?", (scan_id,)
    ).fetchone()
    data.file_count = int(_row_dict(file_count).get("n") or 0)

    # 只读 SELECT：文件可能很多，但这样能保证 Top 文件统计完整（不做 LIMIT 截断）。
    for row in conn.execute("SELECT * FROM files WHERE scan_id = ?", (scan_id,)):
        item = _row_dict(row)
        runs: list[tuple[int, int]] = []
        for run in _parse_json(item.get("runs"), []) or []:
            try:
                lcn, count = int(run[0]), int(run[1])
            except (TypeError, ValueError, IndexError):
                continue
            if count <= 0:
                continue
            runs.append((lcn * cluster_size, (lcn + count) * cluster_size))
        data.files.append(
            FileEntry(
                path=str(item.get("path") or ""),
                size=int(item.get("size") or 0),
                allocated=int(item.get("allocated") or 0),
                runs=runs,
                risky=bool(item.get("risky")),
                system=bool(item.get("system")),
            )
        )

    try:
        rows = conn.execute(
            "SELECT * FROM rescan_queue WHERE scan_id = ? ORDER BY start", (scan_id,)
        )
    except sqlite3.Error:
        rows = []
    for row in rows:
        item = _row_dict(row)
        data.rescan_jobs.append(
            RescanJob(
                start=int(item.get("start") or 0),
                end=int(item.get("end") or 0),
                cursor=int(item.get("cursor") or 0),
                status=str(item.get("status") or ""),
                recovered_bytes=int(item.get("recovered_bytes") or 0),
                bad_bytes=int(item.get("bad_bytes") or 0),
                label=str(item.get("label") or ""),
            )
        )
    return data


# ---- 区间运算 ---------------------------------------------------------


class MergedIntervals:
    """有序、互不重叠的区间集合，用于坏块交集查询。"""

    def __init__(self, intervals):
        items = sorted(
            (int(start), int(end)) for start, end in intervals if int(end) > int(start)
        )
        merged: list[list[int]] = []
        for start, end in items:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        self.items = [(start, end) for start, end in merged]
        self.starts = [start for start, _ in self.items]

    def __bool__(self) -> bool:
        return bool(self.items)

    @property
    def total(self) -> int:
        return sum(end - start for start, end in self.items)

    def intersect_len(self, start: int, end: int) -> int:
        if end <= start or not self.items:
            return 0
        index = max(0, bisect.bisect_right(self.starts, start) - 1)
        total = 0
        while index < len(self.items):
            item_start, item_end = self.items[index]
            if item_start >= end:
                break
            total += max(0, min(item_end, end) - max(item_start, start))
            index += 1
        return total

    def overlaps(self, start: int, end: int) -> int:
        """与 [start,end) 相交的合并区间个数。"""
        if end <= start or not self.items:
            return 0
        index = max(0, bisect.bisect_right(self.starts, start) - 1)
        count = 0
        while index < len(self.items):
            item_start, item_end = self.items[index]
            if item_start >= end:
                break
            if item_end > start:
                count += 1
            index += 1
        return count

    def first_start(self, start: int, end: int) -> int | None:
        if end <= start or not self.items:
            return None
        index = max(0, bisect.bisect_right(self.starts, start) - 1)
        while index < len(self.items):
            item_start, item_end = self.items[index]
            if item_start >= end:
                return None
            if item_end > start:
                return item_start
            index += 1
        return None


class FileIndex:
    """按起点排序 + 前缀最大终点，用于回答“某个坏块区域涉及哪些文件”。"""

    def __init__(self, entries: list[FileEntry]):
        self.items = sorted(
            (start, end, entry.path)
            for entry in entries
            for start, end in entry.runs
            if end > start
        )
        self.starts = [item[0] for item in self.items]
        self.prefix_max: list[int] = []
        best = 0
        for _start, end, _path in self.items:
            best = max(best, end)
            self.prefix_max.append(best)

    def query(self, start: int, end: int, limit: int = 50) -> list[str]:
        if end <= start or not self.items:
            return []
        index = bisect.bisect_left(self.starts, end) - 1
        found: list[str] = []
        seen: set[str] = set()
        while index >= 0:
            item_start, item_end, path = self.items[index]
            if self.prefix_max[index] <= start:
                break
            if item_end > start and path not in seen:
                found.append(path)
                seen.add(path)
                if len(found) >= limit:
                    break
            index -= 1
        return found


def cluster_blocks(
    blocks: list[BadBlock], gap: int = 0, include_slow: bool = False
) -> list[Cluster]:
    """按空间相邻（``<= gap`` 字节）合并坏块，生成“坏块区域”。

    默认只合并 ``state='bad'``（真正读不出来的块）。慢块是可读数据，
    如果把 1600 多个慢块也合并进来，会得到一个覆盖大半个盘的“坏块区域”，
    对文章没有解释力；需要时可以加 ``--include-slow``。
    """
    clusters: list[Cluster] = []
    for block in sorted(blocks, key=lambda item: (item.start, item.end)):
        if block.size <= 0:
            continue
        if block.state != "bad" and not include_slow:
            continue
        if clusters and block.start <= clusters[-1].end + max(0, gap):
            cluster = clusters[-1]
            cluster.end = max(cluster.end, block.end)
        else:
            cluster = Cluster(block.start, block.end)
            clusters.append(cluster)
        if block.state == "bad":
            cluster.bad_blocks += 1
            cluster.bad_bytes += block.size
        else:
            cluster.slow_blocks += 1
            cluster.slow_bytes += block.size
    return clusters


def file_impacts(files: list[FileEntry], bad: MergedIntervals, limit: int = 10) -> list[dict]:
    """按坏块字节数排序，返回受影响最严重的文件。"""
    impacts: list[dict] = []
    for entry in files:
        if not entry.runs:
            continue
        hit = sum(bad.intersect_len(start, end) for start, end in entry.runs)
        if hit <= 0:
            continue
        allocated = sum(end - start for start, end in entry.runs)
        base = allocated or entry.size or 0
        first_hit = None
        for start, end in entry.runs:
            first_hit = bad.first_start(start, end)
            if first_hit is not None:
                break
        impacts.append(
            {
                "path": entry.path,
                "size": entry.size,
                "allocated": allocated,
                "bad_bytes": hit,
                "ratio": (hit / base) if base else 1.0,
                "bad_intervals": sum(bad.overlaps(start, end) for start, end in entry.runs),
                "first_bad": first_hit,
                "risky": entry.risky,
                "system": entry.system,
            }
        )
    impacts.sort(key=lambda item: (-item["bad_bytes"], -item["ratio"], -item["size"]))
    return impacts[:limit]


# ---- 统计 -------------------------------------------------------------


@dataclass
class Metrics:
    total_bytes: int
    real_data: int
    rescued: int
    unreadable: int
    pending: int
    skipped: int
    unscanned: int
    bad_bytes: int
    slow_bytes: int
    bad_count: int
    slow_count: int
    scanned: int
    elapsed_s: float | None
    rate_bps: int | None
    image_path: str
    image_written: int
    denominator: int
    denominator_label: str
    overflow: int = 0

    @property
    def completeness(self) -> float:
        if not self.denominator:
            return 0.0
        return min(1.0, max(0.0, self.real_data / self.denominator))


def compute_metrics(data: ScanData) -> Metrics:
    stats = data.stats
    bad_blocks = [block for block in data.bad_blocks if block.state == "bad"]
    slow_blocks = [block for block in data.bad_blocks if block.state == "slow"]
    bad_bytes = sum(block.size for block in bad_blocks)
    slow_bytes = sum(block.size for block in slow_blocks)

    def as_int(key: str) -> int:
        try:
            return int(stats.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    scanned = as_int("scanned_bytes")
    skipped = as_int("skipped_bytes")

    # Pass 2 的找回/确认坏块：优先用 rescan_queue 的实时累计值，缺失时退回 stats。
    queue_recovered = sum(job.recovered_bytes for job in data.rescan_jobs)
    queue_bad = sum(job.bad_bytes for job in data.rescan_jobs)
    rescued = queue_recovered or as_int("rescued_bytes")
    rescan_bad = queue_bad or as_int("rescan_bad_bytes")
    if rescan_bad and bad_bytes < rescan_bad:
        # bad_blocks 尚未落库的极端情况：以队列计数兜底，避免完整度 >100%。
        bad_bytes = rescan_bad
    pending = sum(job.remaining for job in data.rescan_jobs if job.status in ("pending", "partial"))

    total = data.total_bytes
    denominator = total
    denominator_label = "目标容量（total_bytes）"
    if denominator <= 0:
        denominator = int(data.scan.get("plan_bytes") or 0) or (scanned + bad_bytes + skipped)
        denominator_label = "计划读取（total_bytes 缺失，退回 plan_bytes）"

    real_data = max(0, scanned + rescued)
    unreadable = max(0, bad_bytes)
    # 分解项：真数据 + 不可读 + 待补扫 + 跳过 + 未扫描 = 目标容量。
    # 个别 exFAT 卷的扫描计划会略微超出设备容量（scanned_bytes > total_bytes），
    # 这里按容量裁剪并记录 overflow，保证分解项之和严格等于分母。
    overflow = max(0, real_data + unreadable + pending + skipped - denominator)
    excess = overflow
    if excess:
        for key in ("real_data", "skipped", "unreadable", "pending"):
            if excess <= 0:
                break
            current = {
                "real_data": real_data,
                "skipped": skipped,
                "unreadable": unreadable,
                "pending": pending,
            }[key]
            cut = min(current, excess)
            if key == "real_data":
                real_data -= cut
            elif key == "skipped":
                skipped -= cut
            elif key == "unreadable":
                unreadable -= cut
            else:
                pending -= cut
            excess -= cut
    unscanned = max(0, denominator - real_data - unreadable - pending - skipped)

    elapsed = stats.get("elapsed_s")
    try:
        elapsed_s = float(elapsed) if elapsed is not None else None
    except (TypeError, ValueError):
        elapsed_s = None
    rate = stats.get("rate_bps")
    try:
        rate_bps = int(rate) if rate else None
    except (TypeError, ValueError):
        rate_bps = None

    return Metrics(
        total_bytes=total,
        real_data=real_data,
        rescued=rescued,
        unreadable=unreadable,
        pending=pending,
        skipped=skipped,
        unscanned=unscanned,
        bad_bytes=bad_bytes,
        slow_bytes=slow_bytes,
        bad_count=len(bad_blocks),
        slow_count=len(slow_blocks),
        scanned=scanned,
        elapsed_s=elapsed_s,
        rate_bps=rate_bps,
        image_path=str(data.config.get("image_path") or ""),
        image_written=as_int("image_written_bytes"),
        denominator=denominator,
        denominator_label=denominator_label,
        overflow=overflow,
    )


# ---- 渲染 -------------------------------------------------------------

_STATUS_TEXT = {
    "done": "完成",
    "running": "扫描中",
    "paused": "已暂停",
    "device_lost": "设备掉线（熔断）",
    "aborted": "已中止",
}


def render(
    data: ScanData,
    metrics: Metrics,
    clusters: list[Cluster],
    impacts: list[dict],
    top: int = 10,
    gap: int = 0,
    read_mode: str = "",
    title: str | None = None,
    include_slow: bool = False,
) -> str:
    scan = data.scan
    scan_id = data.scan_id
    lines: list[str] = []
    heading = title or f"ResilientDisk 扫描数据 · scan #{scan_id}"
    lines.append(f"# {heading}")
    lines.append("")
    lines.append(f"> 生成时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if read_mode:
        lines.append(f"> 数据库读取方式：{read_mode}；只执行 SELECT，不写库")
    lines.append("")

    # ---- 概览 ------------------------------------------------------
    lines.append("## 一、扫描概览")
    lines.append("")
    status = _STATUS_TEXT.get(str(scan.get("status") or ""), str(scan.get("status") or "—"))
    error_text = str(scan.get("error") or "")
    if error_text:
        status += "（" + _short(error_text, 120) + "）"
    kind = {"volume": "卷", "disk": "物理磁盘", "image": "镜像"}.get(
        str(scan.get("target_kind") or ""), str(scan.get("target_kind") or "—")
    )
    overview_rows = [
        ["扫描 #", str(scan_id)],
        ["目标", f"`{scan.get('target') or '—'}`"],
        ["类型", kind],
        ["文件系统", str(scan.get("fs_type") or "未知")],
        ["卷标 / 标签", str(scan.get("label") or "—")],
        ["容量", human_size(data.total_bytes or metrics.denominator)],
        [
            "扇区 / 簇",
            f"{data.sector_size} B / "
            + (human_size(data.cluster_size) if data.cluster_size else "未知（未解析文件系统）"),
        ],
        [
            "时间",
            f"{scan.get('started_at') or '—'} → {scan.get('finished_at') or '未结束'}",
        ],
        ["状态", status],
        ["耗时", human_duration(metrics.elapsed_s)],
        [
            "平均速度",
            f"{human_size(metrics.rate_bps)}/s" if metrics.rate_bps else "—",
        ],
        ["抢救镜像", f"`{metrics.image_path}`" if metrics.image_path else "未创建"],
        [
            "镜像写入",
            human_size(metrics.image_written) if metrics.image_written else "—",
        ],
    ]
    lines += _table(["项目", "数值"], overview_rows)
    lines.append("")

    config = data.config
    if config:
        param_rows = []
        for key, label in (
            ("block_size", "块大小"),
            ("timeout_s", "单次超时"),
            ("retries", "重试次数"),
            ("slow_ms", "慢块阈值"),
            ("lost_after", "掉盘阈值（连续失败）"),
            ("escape_after", "逃逸阈值（连续坏块）"),
            ("escape_max_step", "逃逸最大步长"),
            ("gentle", "极限温柔模式"),
            ("cooldown_s", "失败冷却"),
            ("rescan_enabled", "第二轮补扫"),
            ("rescan_step", "补扫步长"),
            ("rescan_timeout_s", "补扫超时"),
        ):
            if key not in config:
                continue
            value = config.get(key)
            if isinstance(value, bool):
                value = "是" if value else "否"
            elif key in ("block_size", "escape_max_step", "rescan_step"):
                value = human_size(value)
            elif key in ("timeout_s", "cooldown_s", "rescan_timeout_s"):
                value = f"{float(value):g} s"
            elif key == "slow_ms":
                value = f"{float(value):g} ms"
            param_rows.append([label, str(value)])
        if param_rows:
            lines.append("**扫描参数**")
            lines.append("")
            lines += _table(["参数", "取值"], param_rows)
            lines.append("")

    # ---- Top 10 文件 ----------------------------------------------
    lines.append(f"## 二、受影响最严重的 Top {top} 文件")
    lines.append("")
    if not data.files:
        lines.append(
            "> 数据库里没有文件映射（`files` 表为空）：可能使用了 `--no-fs`、"
            "文件系统解析失败，或扫描尚未写入文件表。"
        )
        lines.append("")
    elif data.cluster_size <= 0:
        lines.append(
            f"> 映射到 {len(data.files)} 个文件，但 `cluster_size=0`（未解析文件系统），"
            "无法把文件簇号换算成字节偏移，因此不能计算文件级受影响程度。"
        )
        lines.append("")
    elif not impacts:
        lines.append("没有文件与确认坏块相交（`state='bad'`）。")
        lines.append("")
    else:
        affected = sum(1 for entry in data.files if entry.runs)
        rows = []
        for index, impact in enumerate(impacts, 1):
            flags = []
            if impact["system"]:
                flags.append("系统")
            if impact["risky"]:
                flags.append("高风险")
            first_bad = impact["first_bad"]
            rows.append(
                [
                    str(index),
                    f"`{impact['path']}`",
                    human_size(impact["size"]),
                    human_size(impact["allocated"]),
                    human_size(impact["bad_bytes"]),
                    f"{impact['ratio'] * 100:.1f}%",
                    str(impact["bad_intervals"]),
                    f"{(first_bad // data.sector_size):,}" if first_bad is not None else "—",
                    "、".join(flags) or "—",
                ]
            )
        lines += _table(
            [
                "#",
                "文件路径",
                "文件大小",
                "已分配",
                "坏块字节",
                "受影响比例",
                "命中坏区间",
                "首个坏块 LBA",
                "标记",
            ],
            rows,
        )
        lines.append("")
        total_hit = sum(impact["bad_bytes"] for impact in impacts)
        lines.append(
            f"> 共 {metrics.bad_count} 个确认坏块（{human_size(metrics.bad_bytes)}），"
            f"有 runlist 的文件 {affected} 个；上表 {len(impacts)} 个文件合计命中 "
            f"{human_size(total_hit)}（占全部坏块 {ratio_text(total_hit, metrics.bad_bytes)}）。"
        )
        lines.append(
            "> 排序依据：坏块字节数降序；同分按受影响比例、文件大小降序。"
            "“受影响比例” = 坏块字节 / 文件已分配字节（runlist 长度之和）。"
        )
        lines.append("")

    # ---- 镜像完整度 -------------------------------------------------
    lines.append("## 三、镜像完整度")
    lines.append("")
    if metrics.denominator:
        lines.append(
            f"**镜像完整度：{metrics.completeness * 100:.2f}%**"
            f"（可用数据 {human_size(metrics.real_data)} / "
            f"{human_size(metrics.denominator)}，分母为{metrics.denominator_label}）"
        )
    else:
        lines.append("**镜像完整度：无法计算**（目标容量与计划读取字节均为 0）")
    lines.append("")
    completeness_rows = [
        [
            "Pass 1 真数据（健康 + 慢块）",
            human_size(metrics.scanned),
            ratio_text(metrics.scanned, metrics.denominator),
        ],
        [
            "Pass 2 找回（逃逸区间重读成功）",
            human_size(metrics.rescued),
            ratio_text(metrics.rescued, metrics.denominator),
        ],
        [
            "确认不可读（Pass 2 后，`state='bad'`）",
            human_size(metrics.unreadable),
            ratio_text(metrics.unreadable, metrics.denominator),
        ],
        [
            "待补扫（Pass 2 队列未完成）",
            human_size(metrics.pending),
            ratio_text(metrics.pending, metrics.denominator),
        ],
        [
            "跳过（命中历史坏块黑名单的文件）",
            human_size(metrics.skipped),
            ratio_text(metrics.skipped, metrics.denominator),
        ],
        [
            "未扫描（中断 / 未覆盖）",
            human_size(metrics.unscanned),
            ratio_text(metrics.unscanned, metrics.denominator),
        ],
    ]
    lines += _table(["分解项", "字节", "占目标容量"], completeness_rows)
    lines.append("")
    lines.append(
        "> 完整度 =（Pass 1 真数据 + Pass 2 找回）/ 目标容量。"
        "坏块表在 Pass 2 后已剔除“确认可读”的 4 KB 片段，"
        "因此这里用 `bad_blocks` 的实测字节，而不是 `stats_json.bad_bytes`"
        "（后者含第一轮逃逸的保守估计，会低估完整度）。"
    )
    lines.append("")
    if metrics.overflow:
        lines.append(
            f"> 注意：扫描记录的数据量比目标容量多出 {human_size(metrics.overflow)}"
            "（扫描计划略微越过设备末尾，常见于 exFAT 的簇对齐），"
            "已按容量裁剪后再计算完整度，避免出现 >100%。"
        )
        lines.append("")

    if metrics.slow_bytes:
        lines.append(
            f"> 另有慢块 {metrics.slow_count} 个 / {human_size(metrics.slow_bytes)}："
            "这些数据**可读**（已计入真数据），只是单块耗时超过阈值，属于“濒死设备的可读区间”。"
        )
        lines.append("")

    # ---- 坏块聚类 ---------------------------------------------------
    lines.append("## 四、坏块聚类")
    lines.append("")
    if not clusters:
        lines.append(
            "本次扫描没有可聚类的坏块（`state='bad'`）。"
            if not include_slow
            else "本次扫描没有坏块或慢块，无需聚类。"
        )
        lines.append("")
    else:
        file_index = FileIndex(data.files)
        for cluster in clusters:
            cluster.files = file_index.query(cluster.start, cluster.end, limit=20)
        total_cover = sum(cluster.size for cluster in clusters)
        biggest = max(clusters, key=lambda item: item.size)
        scope = "坏块 + 慢块" if include_slow else "仅坏块（`state='bad'`）"
        summary_rows = [
            ["坏块区间（`state='bad'`）", f"{metrics.bad_count} 个 / {human_size(metrics.bad_bytes)}"],
            ["慢块区间（`state='slow'`）", f"{metrics.slow_count} 个 / {human_size(metrics.slow_bytes)}"],
            [
                "聚簇范围 / 合并间隔",
                f"{scope} / "
                + (human_size(gap) if gap else "0（仅合并相邻或重叠）"),
            ],
            ["聚簇数量", f"{len(clusters)} 个"],
            ["簇覆盖总长度", human_size(total_cover)],
            [
                "最大簇",
                f"{human_size(biggest.size)} @ 偏移 {human_size(biggest.start)}"
                f"（占容量 {ratio_text(biggest.size, metrics.denominator)}）",
            ],
            [
                "平均簇大小",
                human_size(total_cover / len(clusters)) if clusters else "—",
            ],
            [
                "坏块空间密度（坏块字节 / 簇覆盖）",
                ratio_text(metrics.bad_bytes, total_cover) if total_cover else "—",
            ],
        ]
        lines += _table(["指标", "数值"], summary_rows)
        lines.append("")

        lines.append(f"**Top {min(top, len(clusters))} 坏块区域**")
        lines.append("")
        rows = []
        for index, cluster in enumerate(
            sorted(clusters, key=lambda item: (-item.bad_bytes, -item.size, item.start))[:top], 1
        ):
            files_text = "<br>".join(_cell(path) for path in cluster.files[:3]) or "—"
            if len(cluster.files) > 3:
                files_text += f"<br>… 另 {len(cluster.files) - 3} 个"
            rows.append(
                [
                    str(index),
                    f"{cluster.start // data.sector_size:,}",
                    f"{cluster.start:,} – {cluster.end:,}",
                    human_size(cluster.size),
                    ratio_text(cluster.size, metrics.denominator),
                    str(cluster.bad_blocks),
                    str(cluster.slow_blocks),
                    files_text,
                ]
            )
        lines += _table(
            [
                "#",
                "起始 LBA",
                "偏移（字节，起 – 止）",
                "区间大小",
                "占容量",
                "坏块",
                "慢块",
                "涉及文件（前 3）",
            ],
            rows,
        )
        lines.append("")
        if data.files:
            matched = sum(1 for cluster in clusters if cluster.files)
            lines.append(
                f"> {matched} / {len(clusters)} 个簇关联到了映射文件；"
                "“涉及文件”只统计 runlist 与该簇相交的文件。"
            )
        else:
            lines.append("> 没有文件映射，无法把坏块簇关联到文件。")
        lines.append("")

    # ---- 口径 -------------------------------------------------------
    lines.append("## 五、口径与数据来源")
    lines.append("")
    notes = [
        "数据来源：ResilientDisk SQLite（`scans` / `files` / `bad_blocks` / `rescan_queue`），"
        "本脚本只执行 SELECT，不写数据库、不接触源设备。",
        "坏块/慢块位置来自实际读取；文件→偏移来自当前文件系统元数据（NTFS MFT / FAT 簇链），"
        "因此只反映扫描当时的文件布局。",
        "`state='bad'` 才是不可读；`state='slow'` 是可读但超时的块，不计入损失。",
        "Pass 2 结束后坏块表会剔除“确认可读”的 4 KB 片段，"
        "所以 `bad_blocks` 的字节数小于第一轮 `stats_json.bad_bytes`。",
        "文件“受影响比例”按 runlist 已分配字节计算，可能大于文件逻辑大小"
        "（NTFS 簇对齐 / 稀疏文件中未分配的区间）。",
        "数据库是 WAL 模式且可能正被扫描写入；若使用 `immutable` 快照读取，"
        "可能看不到最新写入，请以扫描结束后的结果为准。",
    ]
    lines += [f"- {note}" for note in notes]
    lines.append("")
    return "\n".join(lines)


# ---- CLI --------------------------------------------------------------


def render_scan_list(conn: sqlite3.Connection) -> str:
    rows = []
    for row in conn.execute("SELECT * FROM scans ORDER BY id"):
        item = _row_dict(row)
        stats = _parse_json(item.get("stats_json"), {})
        elapsed = stats.get("elapsed_s") if isinstance(stats, dict) else None
        rows.append(
            [
                f"#{item.get('id')}",
                f"`{item.get('target') or '—'}`",
                str(item.get("fs_type") or "—"),
                human_size(item.get("total_bytes")),
                _STATUS_TEXT.get(str(item.get("status") or ""), str(item.get("status") or "—")),
                str(item.get("started_at") or "—"),
                str(item.get("finished_at") or "—"),
                human_duration(float(elapsed) if elapsed else None),
            ]
        )
    lines = ["# ResilientDisk 数据库中的扫描记录", ""]
    lines += _table(
        ["scan_id", "目标", "文件系统", "容量", "状态", "开始", "结束", "耗时（引擎）"],
        rows,
    )
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="make_article_data.py",
        description="从 ResilientDisk SQLite 生成评测用 Markdown 数据（Top 文件 / 镜像完整度 / 坏块聚类）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            '  python tools/make_article_data.py "%LOCALAPPDATA%\\ResilientDisk\\resilientdisk.db" --list\n'
            "  python tools/make_article_data.py resilientdisk.db --scan-id 10\n"
            "  python tools/make_article_data.py resilientdisk.db 10 --gap 1M --top 20\n"
        ),
    )
    parser.add_argument("db", metavar="DB", help="ResilientDisk SQLite 数据库路径")
    parser.add_argument(
        "scan_id_pos",
        nargs="?",
        type=int,
        metavar="SCAN_ID",
        help="可选的位置参数，等价于 --scan-id（例如：make_article_data.py db 10）",
    )
    parser.add_argument(
        "--scan-id", type=int, default=None, help="要导出的扫描 id；省略时取最新一次扫描"
    )
    parser.add_argument(
        "--list", action="store_true", help="只列出数据库里的扫描记录与 scan_id"
    )
    parser.add_argument(
        "--top", type=int, default=10, help="Top 文件 / 坏块区域条数，默认 10"
    )
    parser.add_argument(
        "--gap",
        default="0",
        help="坏块聚类合并间隔（字节，支持 512K/1M），默认 0 表示只合并相邻/重叠区间",
    )
    parser.add_argument(
        "--include-slow",
        action="store_true",
        help="聚类时把慢块（可读但超时）也算进来；默认只聚类真正不可读的坏块",
    )
    parser.add_argument("--out", metavar="PATH", help="同时把 Markdown 写入该文件")
    parser.add_argument("--title", default=None, help="报告标题")
    parser.add_argument(
        "--busy-timeout", type=float, default=5.0, help="SQLite 忙等待秒数，默认 5"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # pragma: no cover - 极端终端
        pass
    args = build_parser().parse_args(argv)
    scan_id = args.scan_id if args.scan_id is not None else args.scan_id_pos

    try:
        gap = max(0, parse_size(args.gap, 0))
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    try:
        conn, read_mode = open_database(args.db, busy_s=args.busy_timeout)
    except (FileNotFoundError, sqlite3.DatabaseError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    try:
        if args.list:
            print(render_scan_list(conn))
            return 0

        try:
            data = collect_scan(conn, scan_id)
        except LookupError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            try:
                print("\n可用的 scan_id：", file=sys.stderr)
                for row in conn.execute("SELECT id, target, status FROM scans ORDER BY id"):
                    item = _row_dict(row)
                    print(
                        f"  #{item['id']}  {item.get('target')}  {item.get('status')}",
                        file=sys.stderr,
                    )
            except sqlite3.Error:
                pass
            return 2

        metrics = compute_metrics(data)
        clusters = cluster_blocks(data.bad_blocks, gap=gap, include_slow=args.include_slow)
        impacts = file_impacts(
            data.files,
            MergedIntervals(
                (block.start, block.end)
                for block in data.bad_blocks
                if block.state == "bad"
            ),
            limit=max(1, args.top),
        )
        markdown = render(
            data,
            metrics,
            clusters,
            impacts,
            top=max(1, args.top),
            gap=gap,
            read_mode=read_mode,
            title=args.title,
            include_slow=args.include_slow,
        )
        print(markdown)
        if args.out:
            out_path = Path(args.out).expanduser()
            try:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(markdown + "\n", encoding="utf-8", newline="\n")
                print(f"\n已写入: {out_path}", file=sys.stderr)
            except OSError as exc:
                print(f"错误: 写入 {out_path} 失败: {exc}", file=sys.stderr)
                return 2
        return 0
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


if __name__ == "__main__":
    raise SystemExit(main())

