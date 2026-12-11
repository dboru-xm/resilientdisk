#!/usr/bin/env python3
"""ResilientDisk 日志高光提取器：把长时间挂机的 ``logs/resilientdisk_*.log`` 变成一份 Markdown 评测战报。

**只读脚本**：不连设备、不改数据库、不修改核心扫描代码，只解析 ``eventlog`` 产出的
结构化日志，统计假死熔断、软复位、坏块与第二轮补扫的关键数据，直接打印到终端。

日志行格式（`resilientdisk/eventlog.py`）：:

    [12:00:01.123] [INFO] [START] 设备信息 target=\\\\.\\G: fs=exFAT size=...
    [12:06:00.000] [ERROR] [LOST] 触发掉盘熔断 winerror=21 consecutive_failures=3 lba=12345
    [12:06:00.500] [INFO] [RESET_START] 准备软复位目标设备 path=... reset_wait_s=15
    [12:06:02.500] [INFO] [RESET_SUCCESS] 设备已重新枚举并就绪 method=pnputil attempts=5
    [12:07:00.000] [WARN] [BAD_BLOCK] 坏块区间 lba_start=... lba_end=... bytes=...
    [13:00:00.000] [INFO] [END] 扫描结束 status=done elapsed_s=3600 rescued_bytes=...

用法（任意目录均可运行；下面的相对路径以项目根目录 ``ResilientDisk/`` 为例）::

    # 一个或多个日志文件
    python tools/extract_highlights.py logs/resilientdisk_20261210_220000.log
    python tools/extract_highlights.py logs/a.log logs/b.log

    # 整个目录 / 通配符（PowerShell 不会替你展开 *）
    python tools/extract_highlights.py logs/
    python tools/extract_highlights.py "logs/resilientdisk_2026*.log"

    # 输出到文件（终端仍打印；--top 可改“前 N 个假死 LBA”）
    python tools/extract_highlights.py logs/ --top 5 --out 战报.md

统计口径（写在战报末尾，避免把推断写成结论）：

* 日志时间戳只有 ``HH:MM:SS.mmm``，没有日期。跨零点的 24 小时挂机按**文件名里的
  ``resilientdisk_YYYYmmdd_HHMMSS``**（文件名被改过则退回文件 mtime）还原绝对日期，
  并处理跨天回绕；``[LOST]`` 的“前 N 个”按这个绝对时间排序。
* 总扫描时长取每个 ``scan_id`` 的 ``[END] elapsed_s``（引擎计时，续传后是累计值，
  因此按 scan_id 取最大值再求和）。日志墙钟跨度另外单列，其中包含人工拔插等待。
* ``[BAD_BLOCK]`` 是“状态跃迁”聚合行（一段连续坏区只落一行），所以“区间条数”
  不等于坏块个数；坏块个数看 ``blocks`` 字段之和。
* Pass 2（第二轮回头补扫）的找回量来自 ``[END]`` 的 ``rescued_bytes`` /
  ``rescan_bad_bytes``；日志不逐块记录补扫，因此只能拿到该次运行的累计值。
* 绝对 LBA = 扫描目标内的 ``lba`` + ``base / sector_size``（``base`` 为物理磁盘
  分区起始偏移，普通卷扫描时为 0）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob as globmod
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["main", "parse_log_file", "build_report"]

# ---- 日志解析 ---------------------------------------------------------

# 结构化日志行：`[HH:MM:SS.mmm] [LEVEL] [TAG] message key=value ...`
LOG_LINE_RE = re.compile(
    r"^\[(?P<stamp>\d{2}:\d{2}:\d{2}\.\d{3})\]\s*"
    r"\[\s*(?P<level>[A-Za-z]+)\s*\]\s*"
    r"\[(?P<tag>[^\]]+)\]\s?"
    r"(?P<rest>.*)$"
)

# 字段：key=value，value 可能是 eventlog._quote() 产生的双引号转义串。
# 注意 key 前必须是行首或空白，避免把消息里的文字误判成字段。
FIELD_RE = re.compile(r'(?:^|\s)(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>"(?:[^"\\]|\\.)*"|\S*)')

# `resilientdisk_YYYYmmdd_HHMMSS[_N].log`：日志文件名里带着绝对的创建时间。
# 兼容 V1.0 之前的旧文件名 `diskscope_YYYYmmdd_HHMMSS.log`。
FILE_STAMP_RE = re.compile(r"(?:resilientdisk|diskscope)_(\d{8})_(\d{6})")

_ESCAPES = {"\\": "\\", '"': '"', "r": "\r", "n": "\n", "t": "\t"}

# eventlog.py 里的错误码表（故意复制一份，脚本保持零依赖、可单独拷走）。
WINERROR_NAMES = {
    1: "ERROR_INVALID_FUNCTION",
    2: "ERROR_FILE_NOT_FOUND",
    5: "ERROR_ACCESS_DENIED",
    6: "ERROR_INVALID_HANDLE",
    21: "ERROR_NOT_READY",
    23: "ERROR_CRC",
    31: "ERROR_GEN_FAILURE",
    32: "ERROR_SHARING_VIOLATION",
    50: "ERROR_NOT_SUPPORTED",
    53: "ERROR_BAD_NETPATH",
    55: "ERROR_DEV_NOT_EXIST",
    87: "ERROR_INVALID_PARAMETER",
    995: "ERROR_OPERATION_ABORTED",
    997: "ERROR_IO_PENDING",
    1112: "ERROR_NO_MEDIA_IN_DRIVE",
    1117: "ERROR_IO_DEVICE",
    1167: "ERROR_DEVICE_NOT_CONNECTED",
    1617: "ERROR_DEVICE_HARDWARE_ERROR",
}

# 战报真正用到的标签：只保留这些事件，其余行照常解析/计数但不占内存。
# （长时间挂机时 RESET_POLLING / RESET_STEP 可能非常多，丢弃它们可把内存压住。）
TAGS_OF_INTEREST = {
    "START",
    "SCAN",
    "BAD_BLOCK",
    "LOST",
    "RESET_START",
    "RESET_POLLING",
    "RESET_SUCCESS",
    "RESET_FAIL",
    "END",
}


def _unquote(text: str) -> str:
    """还原 eventlog._quote() 的双引号转义；未加引号的值原样返回。"""
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return re.sub(
            r"\\(.)",
            lambda m: _ESCAPES.get(m.group(1), m.group(1)),
            text[1:-1],
        )
    return text


def parse_kv(rest: str) -> tuple[str, dict[str, str]]:
    """把 ``message key=value ...`` 拆成 (message, fields)。

    引号内的空格/等号不会被当成分隔符；value 为空（`key=`）时保留空串。
    """
    fields: dict[str, str] = {}
    first_start: int | None = None
    for match in FIELD_RE.finditer(rest):
        if first_start is None:
            first_start = match.start()
        fields[match.group("key")] = _unquote(match.group("value"))
    message = (rest[:first_start] if first_start is not None else rest).strip()
    return message, fields


@dataclass
class LogEvent:
    """一条日志事件。"""

    when: dt.datetime | None
    level: str
    tag: str
    message: str
    fields: dict[str, str]
    source: Path
    line_no: int

    def get(self, key: str, default: str | None = None) -> str | None:
        return self.fields.get(key, default)

    def get_int(self, key: str, default: int | None = None) -> int | None:
        value = self.fields.get(key)
        if value is None or value == "":
            return default
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float | None = None) -> float | None:
        value = self.fields.get(key)
        if value is None or value == "":
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default


@dataclass
class LogFileInfo:
    """单个日志文件的解析概况。"""

    path: Path
    anchor: dt.datetime
    anchor_from_name: bool
    first: dt.datetime | None = None
    last: dt.datetime | None = None
    total_lines: int = 0
    parsed_lines: int = 0
    malformed: int = 0


def _file_anchor(path: Path) -> tuple[dt.datetime, bool]:
    """日志文件的“绝对时间锚点”：优先文件名，其次 mtime。"""
    match = FILE_STAMP_RE.search(path.name)
    if match:
        try:
            return (
                dt.datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S"),
                True,
            )
        except ValueError:
            pass
    try:
        stamp = path.stat().st_mtime
    except OSError:
        stamp = dt.datetime.now().timestamp()
    return dt.datetime.fromtimestamp(stamp), False


def _time_of_day(stamp: str) -> dt.time:
    return dt.datetime.strptime(stamp, "%H:%M:%S.%f").time()


def _combine(day: dt.date, time_of_day: dt.time) -> dt.datetime:
    return dt.datetime.combine(day, time_of_day)


def parse_log_file(path: Path) -> tuple[LogFileInfo, list[LogEvent]]:
    """解析一个日志文件；坏行只计数，不影响整体解析。"""
    anchor, from_name = _file_anchor(path)
    info = LogFileInfo(path=path, anchor=anchor, anchor_from_name=from_name)
    events: list[LogEvent] = []
    current_day: dt.date | None = None
    previous: dt.time | None = None

    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        for line_no, raw in enumerate(handle, 1):
            info.total_lines += 1
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            match = LOG_LINE_RE.match(line)
            if not match:
                info.malformed += 1
                continue
            info.parsed_lines += 1
            try:
                clock = _time_of_day(match.group("stamp"))
            except ValueError:
                # 形如 [99:99:99.999] 的坏时间戳：计入坏行，不影响整份日志。
                info.parsed_lines -= 1
                info.malformed += 1
                continue

            # 第一行：在锚点日期 ±1 天里挑最接近锚点的那个日期。
            if current_day is None:
                candidates = [
                    anchor.date() + dt.timedelta(days=offset) for offset in (-1, 0, 1)
                ]
                current_day = min(
                    candidates,
                    key=lambda day: abs((_combine(day, clock) - anchor).total_seconds()),
                )

            # 后续行：时间大幅回退（超过 12 小时）视为跨零点。
            if previous is not None and (clock < previous) and (
                (_combine(current_day, previous) - _combine(current_day, clock)).total_seconds()
                > 12 * 3600
            ):
                current_day += dt.timedelta(days=1)

            when = _combine(current_day, clock)
            previous = clock
            if info.first is None:
                info.first = when
            info.last = when

            tag = match.group("tag").strip()
            if tag not in TAGS_OF_INTEREST:
                continue
            message, fields = parse_kv(match.group("rest"))
            events.append(
                LogEvent(
                    when=when,
                    level=match.group("level").strip().upper(),
                    tag=tag,
                    message=message,
                    fields=fields,
                    source=path,
                    line_no=line_no,
                )
            )

    # 文件内若一行都没解析出来，first/last 保持 None，墙钟跨度自然跳过。
    return info, events


# ---- 聚合 -------------------------------------------------------------


@dataclass
class ScanInfo:
    scan_id: int
    target: str = ""
    fs: str = ""
    status: str = ""
    exit_code: int | None = None
    elapsed_s: float | None = None
    bad_bytes: int | None = None
    escaped_bytes: int | None = None
    rescued_bytes: int | None = None
    rescan_bad_bytes: int | None = None
    finished: bool = False


@dataclass
class TargetInfo:
    target: str
    kind: str = ""
    letter: str = ""
    fs: str = ""
    size: int = 0
    sector_size: int = 0
    cluster_size: int = 0
    base: int = 0
    is_usb: bool | None = None


@dataclass
class Report:
    files: list[LogFileInfo] = field(default_factory=list)
    events: list[LogEvent] = field(default_factory=list)
    scans: dict[int, ScanInfo] = field(default_factory=dict)
    targets: dict[str, TargetInfo] = field(default_factory=dict)

    # ---- 派生统计 -------------------------------------------------
    def files_span(self) -> tuple[dt.datetime | None, dt.datetime | None]:
        starts = [f.first for f in self.files if f.first is not None]
        ends = [f.last for f in self.files if f.last is not None]
        return (min(starts) if starts else None, max(ends) if ends else None)

    def by_tag(self, tag: str) -> list[LogEvent]:
        return [event for event in self.events if event.tag == tag]

    def total_elapsed(self) -> float:
        """每个 scan_id 的引擎累计耗时取最大值，再求和（续传是累加值）。"""
        return sum(
            scan.elapsed_s or 0.0
            for scan in self.scans.values()
            if scan.elapsed_s is not None
        )

    def wall_span_seconds(self) -> float | None:
        start, end = self.files_span()
        if start is None or end is None:
            return None
        return max(0.0, (end - start).total_seconds())

    def target_context(self, scan_id: int | None) -> tuple[TargetInfo | None, int, int]:
        """返回 (目标信息, base, sector_size)；sector 未知时返回 0。"""
        scan = self.scans.get(scan_id) if scan_id is not None else None
        target = self.targets.get(scan.target) if scan else None
        if target is None and len(self.targets) == 1:
            target = next(iter(self.targets.values()))
        base = target.base if target else 0
        sector = target.sector_size if target else 0
        return target, base, sector


def build_report(infos: list[LogFileInfo], events: list[LogEvent]) -> Report:
    """把解析结果聚合成报告模型。"""
    report = Report(files=infos, events=events)

    # 事件按绝对时间排序（同一时间按文件名/行号稳定排序）。
    report.events.sort(
        key=lambda event: (
            event.when or dt.datetime.min,
            str(event.source),
            event.line_no,
        )
    )

    for event in report.events:
        tag = event.tag
        if tag == "START":
            target = event.get("target") or ""
            if not target:
                continue
            report.targets[target] = TargetInfo(
                target=target,
                kind=event.get("kind") or "",
                letter=event.get("letter") or "",
                fs=event.get("fs") or "",
                size=event.get_int("size") or 0,
                sector_size=event.get_int("sector_size") or 0,
                cluster_size=event.get_int("cluster_size") or 0,
                base=event.get_int("base") or 0,
                is_usb=(
                    True
                    if event.get("is_usb") == "true"
                    else (False if event.get("is_usb") == "false" else None)
                ),
            )
        elif tag == "SCAN":
            scan_id = event.get_int("scan_id")
            if scan_id is None:
                continue
            scan = report.scans.setdefault(scan_id, ScanInfo(scan_id=scan_id))
            scan.target = event.get("target") or scan.target
            target = report.targets.get(scan.target)
            if target is not None and not scan.fs:
                scan.fs = target.fs
        elif tag == "END":
            scan_id = event.get_int("scan_id")
            if scan_id is None:
                continue
            scan = report.scans.setdefault(scan_id, ScanInfo(scan_id=scan_id))
            scan.finished = True
            scan.status = event.get("status") or scan.status
            scan.exit_code = event.get_int("exit_code", scan.exit_code)
            elapsed = event.get_float("elapsed_s")
            if elapsed is not None:
                scan.elapsed_s = max(scan.elapsed_s or 0.0, elapsed)
            for key in (
                "bad_bytes",
                "escaped_bytes",
                "rescued_bytes",
                "rescan_bad_bytes",
            ):
                value = event.get_int(key)
                if value is not None:
                    setattr(scan, key, max(getattr(scan, key) or 0, value))

    # 补全 fs（[SCAN] 可能早于 [START] 出现在排序里）。
    for scan in report.scans.values():
        target = report.targets.get(scan.target)
        if target is not None and not scan.fs:
            scan.fs = target.fs
    return report


# ---- 格式化 -----------------------------------------------------------

_UNITS = (("TB", 1 << 40), ("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10), ("B", 1))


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
    """把秒数写成“3 小时 07 分 12 秒”，超过一天用“1 天 03:07:12”。"""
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


def seconds_text(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    return f"{seconds:,.1f} s"


def ratio_text(part: float, whole: float, digits: int = 1) -> str:
    if not whole:
        return "—"
    return f"{(part / whole) * 100:.{digits}f}%"


def _cell(text) -> str:
    """转义会破坏 Markdown 表格的字符。"""
    return str(text).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(item) for item in row) + " |")
    return lines


def _format_when(when: dt.datetime | None) -> str:
    if when is None:
        return "—"
    return when.strftime("%Y-%m-%d %H:%M:%S")


def _winerror_text(code: int | None, name: str | None = None) -> str:
    if code is None:
        return "—"
    symbol = name or WINERROR_NAMES.get(int(code), "")
    return f"{code}" + (f" {symbol}" if symbol else "")


# ---- 战报渲染 ---------------------------------------------------------


def render(report: Report, top: int = 5, title: str = "ResilientDisk 极限挂机实测 · 评测战报") -> str:
    """渲染 Markdown 战报。"""
    lines: list[str] = []
    lost_events = report.by_tag("LOST")
    reset_start = report.by_tag("RESET_START")
    reset_success = report.by_tag("RESET_SUCCESS")
    reset_fail = report.by_tag("RESET_FAIL")
    reset_polling = report.by_tag("RESET_POLLING")
    bad_events = report.by_tag("BAD_BLOCK")
    starts = report.by_tag("START")
    scans = report.scans
    total_elapsed = report.total_elapsed()
    wall = report.wall_span_seconds()
    parsed = sum(info.parsed_lines for info in report.files)
    malformed = sum(info.malformed for info in report.files)
    total_lines = sum(info.total_lines for info in report.files)

    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"> 生成时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(
        f"> 数据来源：{len(report.files)} 个日志文件 / {total_lines:,} 行"
        f"（已识别 {parsed:,} 行，未识别 {malformed:,} 行）"
    )
    if wall is None:
        lines.append("> ⚠️ 日志里没有任何带时间戳的行，时间相关指标不可用。")
    lines.append("")

    # ---- 〇、概览 --------------------------------------------------
    lines.append("## 〇、扫描任务概览")
    lines.append("")
    targets = list(report.targets.values())
    if targets:
        target_rows = []
        for target in targets:
            letter = f"{target.letter}:" if target.letter else "—"
            kind = {"volume": "卷", "disk": "物理磁盘", "image": "镜像"}.get(
                target.kind, target.kind or "—"
            )
            usb = "是" if target.is_usb else ("否" if target.is_usb is False else "未知")
            target_rows.append(
                [
                    f"`{target.target}`",
                    letter,
                    kind,
                    target.fs or "未知",
                    human_size(target.size),
                    f"{target.sector_size} B" if target.sector_size else "未知",
                    f"{human_size(target.cluster_size)}" if target.cluster_size else "未知",
                    usb,
                    human_size(target.base) if target.base else "0",
                ]
            )
        lines += _table(
            ["目标", "盘符", "类型", "文件系统", "容量", "扇区", "簇", "USB", "分区起始 base"],
            target_rows,
        )
        lines.append("")
    else:
        lines.append("> 日志中没有 `[START]` 行（可能是 `--plan-only` 或日志被截断）。")
        lines.append("")

    overview_rows: list[list[str]] = []
    span_start, span_end = report.files_span()
    overview_rows.append(
        [
            "日志覆盖时段",
            f"{_format_when(span_start)} → {_format_when(span_end)}"
            if span_start
            else "—",
        ]
    )
    overview_rows.append(["扫描任务数", f"{len(scans)} 个"])
    if scans:
        overview_rows.append(["scan_id", "、".join(f"#{sid}" for sid in sorted(scans))])
    overview_rows.append(
        ["会话（进程）数", f"{len(report.files)} 次（每次启动扫描/续传生成一个日志文件）"]
    )
    lines += _table(["项目", "数值"], overview_rows)
    lines.append("")

    if scans:
        scan_rows = []
        for scan_id in sorted(scans):
            scan = scans[scan_id]
            status = scan.status or ("已启动，无 [END]（运行中/被强杀）")
            scan_rows.append(
                [
                    f"#{scan_id}",
                    f"`{scan.target}`" if scan.target else "—",
                    scan.fs or "—",
                    status,
                    str(scan.exit_code) if scan.exit_code is not None else "—",
                    human_duration(scan.elapsed_s),
                    seconds_text(scan.elapsed_s),
                ]
            )
        lines += _table(
            ["扫描 #", "目标", "文件系统", "状态", "退出码", "引擎耗时", "秒"],
            scan_rows,
        )
        lines.append("")

    # ---- 一、总扫描时长 -------------------------------------------
    lines.append("## 一、总扫描时长")
    lines.append("")
    has_elapsed = any(scan.elapsed_s is not None for scan in scans.values())
    duration_rows = [
        [
            "**总扫描时长（引擎计时合计）**",
            f"**{human_duration(total_elapsed)}**" if has_elapsed else "—（无 `[END] elapsed_s`）",
            seconds_text(total_elapsed) if has_elapsed else "—",
        ]
    ]
    if wall is not None:
        duration_rows.append(
            ["日志墙钟跨度（首行 → 末行）", human_duration(wall), seconds_text(wall)]
        )
        if wall >= total_elapsed:
            duration_rows.append(
                [
                    "其中有效扫描占比",
                    ratio_text(total_elapsed, wall),
                    f"含拔插/等待的空白 {human_duration(wall - total_elapsed)}",
                ]
            )
        else:
            duration_rows.append(
                [
                    "其中有效扫描占比",
                    "—（>100%）",
                    "日志只保留了部分会话，墙钟跨度小于引擎累计耗时",
                ]
            )
    lines += _table(["指标", "时长", "数值"], duration_rows)
    lines.append("")
    if not has_elapsed:
        lines.append(
            "> 没有可用的 `[END] elapsed_s`（扫描未结束或日志被截断），"
            "上表只能给出墙钟跨度。"
        )
        lines.append("")
    else:
        lines.append(
            "> 口径：每个 `scan_id` 的 `elapsed_s` 是该次扫描的**累计**引擎耗时"
            "（续传会累加），因此按 scan_id 取最大值后求和；"
            "墙钟跨度还包含人工拔插、等待复位等非扫描时间。"
        )
        lines.append("")

    # ---- 二、假死熔断 ---------------------------------------------
    lines.append("## 二、假死熔断 `[LOST]`")
    lines.append("")
    if not lost_events:
        lines.append("本次日志中没有触发假死熔断（没有 `[LOST]` 行）。")
        lines.append("")
    else:
        codes: dict[int | None, int] = {}
        names: dict[int | None, str] = {}
        for event in lost_events:
            code = event.get_int("winerror")
            codes[code] = codes.get(code, 0) + 1
            name = event.get("winerror_name")
            if name:
                names[code] = name
        lost_scans = {
            event.get_int("scan_id") for event in lost_events if event.get_int("scan_id") is not None
        }
        gaps = []
        for previous, current in zip(lost_events, lost_events[1:]):
            if previous.when and current.when:
                gaps.append((current.when - previous.when).total_seconds())
        summary_rows = [
            ["**触发次数**", f"**{len(lost_events)} 次**"],
            ["涉及扫描任务", f"{len(lost_scans)} 个"],
            ["错误码种类", f"{len(codes)} 种"],
            [
                "首次 / 末次",
                f"{_format_when(lost_events[0].when)} / {_format_when(lost_events[-1].when)}",
            ],
        ]
        if gaps:
            gaps_sorted = sorted(gaps)
            summary_rows.append(
                [
                    "两次熔断间隔（含拔插等待）",
                    f"最短 {human_duration(gaps_sorted[0])} / "
                    f"中位 {human_duration(gaps_sorted[len(gaps_sorted) // 2])} / "
                    f"最长 {human_duration(gaps_sorted[-1])}",
                ]
            )
        lines += _table(["指标", "数值"], summary_rows)
        lines.append("")
        lines.append("**错误码分布**")
        lines.append("")
        code_rows = []
        for code, count in sorted(codes.items(), key=lambda item: (-item[1], item[0] or 0)):
            code_rows.append(
                [
                    _winerror_text(code, names.get(code)),
                    str(count),
                    ratio_text(count, len(lost_events)),
                ]
            )
        lines += _table(["错误码", "次数", "占比"], code_rows)
        lines.append("")
        reasons: dict[str, int] = {}
        for event in lost_events:
            reason = event.get("reason") or "（日志未记录原因）"
            reasons[reason] = reasons.get(reason, 0) + 1
        lines.append("**熔断原因**")
        lines.append("")
        lines += _table(
            ["原因", "次数"],
            [[reason, str(count)] for reason, count in sorted(reasons.items(), key=lambda i: -i[1])],
        )
        lines.append("")
        lines.append(
            "> 口径：`[LOST]` 表示“连续失败达到 `--lost-after` 或遇到设备级错误后，"
            "强制卷健康检查失败”，即假死熔断；同一段坏区不会重复计数。"
        )
        lines.append("")

    # ---- 三、软复位 -----------------------------------------------
    lines.append("## 三、软复位 `[RESET_*]`")
    lines.append("")
    if not (reset_start or reset_success or reset_fail):
        lines.append("本次日志中没有发生软复位尝试（`--no-auto-reset`，或掉盘后直接转人工拔插）。")
        lines.append("")
    else:
        success = len(reset_success)
        fail = len(reset_fail)
        # 一次 soft_reset 会落两条 [RESET_START]：入口的“准备软复位目标设备”
        # （带 path），以及真正下发命令的“执行复位命令”（带 cmd）。回退到
        # Hub/SetupAPI 时还会再加一条带 method 的 RESET_START。这里按“尝试”
        # 和“命令下发”分开统计，避免把一次复位算成两三次。
        path_attempts = [event for event in reset_start if event.get("path")]
        attempts = len(path_attempts) if path_attempts else len(reset_start)
        commands = [
            event for event in reset_start if event.get("cmd") or event.get("method")
        ]
        pending = max(0, attempts - success - fail)
        ready_times = [
            event.get_float("elapsed_s")
            for event in reset_success
            if event.get_float("elapsed_s") is not None
        ]
        poll_ok = sum(1 for event in reset_polling if event.get("ok") == "true")
        poll_bad = sum(1 for event in reset_polling if event.get("ok") == "false")
        reset_rows = [
            ["`[RESET_START]` 日志行合计", f"{len(reset_start)} 条"],
            ["软复位尝试（其中带 `path` 的入口行）", f"{attempts} 次"],
            ["复位命令下发（带 `cmd` / `method` 的行）", f"{len(commands)} 条"],
            ["软复位成功（`[RESET_SUCCESS]`）", f"{success} 次"],
            ["软复位失败（`[RESET_FAIL]`）", f"{fail} 次"],
            [
                "成功率（成功 /（成功+失败））",
                ratio_text(success, success + fail) if (success + fail) else "—",
            ],
        ]
        if pending:
            reset_rows.append(
                ["尝试后无结论（进程中断/强杀）", f"{pending} 次"]
            )
        if ready_times:
            reset_rows.append(
                ["复位后就绪平均耗时", f"{sum(ready_times) / len(ready_times):.2f} s"]
            )
            reset_rows.append(["复位后就绪最长耗时", f"{max(ready_times):.2f} s"])
        reset_rows.append(
            ["就绪探测", f"{len(reset_polling)} 次（成功 {poll_ok} / 未就绪 {poll_bad}）"]
        )
        lines += _table(["指标", "数值"], reset_rows)
        lines.append("")

        method_rows: dict[str, list[int]] = {}
        for event in reset_success:
            method = event.get("method") or "未知"
            method_rows.setdefault(method, [0, 0])[0] += 1
        for event in reset_fail:
            method = event.get("method") or (
                f"reason={event.get('reason')}" if event.get("reason") else "未知"
            )
            method_rows.setdefault(method, [0, 0])[1] += 1
        if method_rows:
            lines.append("**复位方式**")
            lines.append("")
            lines += _table(
                ["方式", "成功", "失败"],
                [
                    [method, str(counts[0]), str(counts[1])]
                    for method, counts in sorted(
                        method_rows.items(), key=lambda item: -(item[1][0] + item[1][1])
                    )
                ],
            )
            lines.append("")

        if reset_success:
            buckets = {"1 次（≤0.5 s）": 0, "2–5 次（≈1–2.5 s）": 0, "6–15 次（≈3–7.5 s）": 0, ">15 次（≈7.5 s 以上）": 0}
            for event in reset_success:
                attempts = event.get_int("attempts") or 1
                if attempts <= 1:
                    buckets["1 次（≤0.5 s）"] += 1
                elif attempts <= 5:
                    buckets["2–5 次（≈1–2.5 s）"] += 1
                elif attempts <= 15:
                    buckets["6–15 次（≈3–7.5 s）"] += 1
                else:
                    buckets[">15 次（≈7.5 s 以上）"] += 1
            lines.append("**恢复速度分布（就绪所需探测次数，0.5 s / 次）**")
            lines.append("")
            lines += _table(
                ["就绪所需探测次数", "次数"],
                [[label, str(count)] for label, count in buckets.items()],
            )
            lines.append("")

        if reset_fail:
            fail_rows: dict[str, int] = {}
            for event in reset_fail:
                code = event.get_int("last_winerror")
                if code is not None:
                    key = _winerror_text(code, event.get("winerror_name"))
                elif event.get("reason"):
                    key = f"未进入轮询（reason={event.get('reason')}）"
                elif event.get("method"):
                    key = f"未进入轮询（method={event.get('method')}）"
                else:
                    key = "未进入轮询 / 无错误码"
                fail_rows[key] = fail_rows.get(key, 0) + 1
            lines.append("**失败诊断（最后一次探测）**")
            lines.append("")
            lines += _table(
                ["最后 WinError / 原因", "次数"],
                [[key, str(count)] for key, count in sorted(fail_rows.items(), key=lambda i: -i[1])],
            )
            lines.append("")
        lines.append(
            "> 口径：`[RESET_START]` 是复位命令下发前的落点；`[RESET_FAIL]` 也会记录"
            "“没有可用复位路径 / 需要管理员权限”等前置拒绝，因此失败数可能多于"
            "下发数；成功率按“成功 /（成功+失败）”计算。"
        )
        lines.append("")

    # ---- 四、坏块与 Pass 2 ----------------------------------------
    lines.append("## 四、坏块 `[BAD_BLOCK]` 与第二轮补扫（Pass 2）")
    lines.append("")
    if not bad_events:
        lines.append("本次日志中没有 `[BAD_BLOCK]` 行。")
        lines.append("")
    else:
        total_bytes = 0
        total_blocks = 0
        unverified = 0
        unverified_bytes = 0
        biggest: LogEvent | None = None
        biggest_bytes = -1
        per_code: dict[int | None, int] = {}
        for event in bad_events:
            size = event.get_int("bytes") or 0
            total_bytes += size
            total_blocks += event.get_int("blocks") or 0
            if event.get("unverified") == "true":
                unverified += 1
                unverified_bytes += size
            if size > biggest_bytes:
                biggest_bytes = size
                biggest = event
            code = event.get_int("winerror")
            if code is not None:
                per_code[code] = per_code.get(code, 0) + 1
        bad_rows = [
            ["坏块区间条数（`[BAD_BLOCK]` 行）", f"{len(bad_events)} 条"],
            [
                "其中逃逸跳过（未逐 4K 验证）",
                f"{unverified} 条 / {human_size(unverified_bytes)}",
            ],
            ["坏块块数合计（`blocks` 之和）", f"{total_blocks:,} 块"],
            ["坏块总大小", human_size(total_bytes)],
            [
                "平均每区间",
                human_size(total_bytes / len(bad_events)) if bad_events else "—",
            ],
        ]
        if biggest is not None:
            bad_rows.append(
                [
                    "最大单区间",
                    f"{human_size(biggest_bytes)} @ 偏移 {human_size(biggest.get_int('offset') or 0)}"
                    f"（LBA {biggest.get_int('lba_start'):,}）",
                ]
            )
        lines += _table(["指标", "数值"], bad_rows)
        lines.append("")

        if per_code:
            lines.append("**坏块错误码分布**")
            lines.append("")
            lines += _table(
                ["错误码", "区间条数"],
                [
                    [_winerror_text(code), str(count)]
                    for code, count in sorted(per_code.items(), key=lambda i: -i[1])
                ],
            )
            lines.append("")

        pass2_rows: list[list[str]] = []
        finished_scans = [scan for scan in scans.values() if scan.finished]
        if finished_scans:
            rescued = sum(scan.rescued_bytes or 0 for scan in finished_scans)
            rescan_bad = sum(scan.rescan_bad_bytes or 0 for scan in finished_scans)
            escaped = sum(scan.escaped_bytes or 0 for scan in finished_scans)
            first_bad = sum(scan.bad_bytes or 0 for scan in finished_scans)
            pass2_rows = [
                [
                    "**Pass 2 找回数据（`rescued_bytes`）**",
                    f"**{human_size(rescued)}**",
                    f"{rescued:,} 字节",
                ],
                ["Pass 2 确认坏块（`rescan_bad_bytes`）", human_size(rescan_bad), f"{rescan_bad:,} 字节"],
                ["第一轮逃逸字节（`escaped_bytes`）", human_size(escaped), f"{escaped:,} 字节"],
                ["Pass 1 记录坏块字节（`bad_bytes`）", human_size(first_bad), f"{first_bad:,} 字节"],
                [
                    "逃逸区间找回率",
                    ratio_text(rescued, escaped) if escaped else "—",
                    "找回 / 第一轮逃逸",
                ],
            ]
        lines += _table(["Pass 2 指标（来自 `[END]`）", "数值", "字节"], pass2_rows) if pass2_rows else []
        if pass2_rows:
            lines.append("")
            lines.append(
                "> 口径：Pass 2 用 4 KB 步长重读第一轮“逃逸跳过”的区间，可读片段写回镜像"
                "并从坏块表剔除；`rescued_bytes` 是累计值（续传后取最大值）。"
                "日志不逐块记录补扫，故无法按块还原。"
            )
            lines.append("")
        else:
            lines.append(
                "> 日志里没有已结束（`[END]`）的扫描任务，"
                "因此无法给出 Pass 2 的找回量；需要扫描跑完或至少落过一次 `[END]`。"
            )
            lines.append("")

    # ---- 五、前 N 个假死 LBA --------------------------------------
    lines.append(f"## 五、前 {top} 个假死熔断的绝对 LBA")
    lines.append("")
    if not lost_events:
        lines.append("没有 `[LOST]` 行，本项为空。")
        lines.append("")
    else:
        rows = []
        for index, event in enumerate(lost_events[: max(1, top)], 1):
            scan_id = event.get_int("scan_id")
            target, base, sector = report.target_context(scan_id)
            relative_lba = event.get_int("lba")
            offset = event.get_int("offset")
            if relative_lba is None and offset is not None and sector:
                relative_lba = offset // sector
            if relative_lba is None:
                absolute_lba_text = "—"
            elif base and sector:
                absolute_lba_text = f"{relative_lba + base // sector:,}"
            else:
                absolute_lba_text = f"{relative_lba:,}"
            absolute_offset = (base + offset) if (base and offset is not None) else offset
            rows.append(
                [
                    str(index),
                    _format_when(event.when),
                    f"#{scan_id}" if scan_id is not None else "—",
                    absolute_lba_text,
                    f"{relative_lba:,}" if relative_lba is not None else "—",
                    f"{absolute_offset:,}" if absolute_offset is not None else "—",
                    _winerror_text(event.get_int("winerror"), event.get("winerror_name")),
                    str(event.get_int("consecutive_failures") or "—"),
                    str(event.get_int("pass_no") or "—"),
                    event.get("reason") or "—",
                ]
            )
        lines += _table(
            [
                "#",
                "时间",
                "扫描 #",
                "绝对 LBA",
                "目标内 LBA",
                "绝对字节偏移",
                "WinError",
                "连续失败",
                "Pass",
                "原因",
            ],
            rows,
        )
        lines.append("")
        if any(report.target_context(event.get_int("scan_id"))[1] for event in lost_events[:top]):
            lines.append(
                "> 绝对 LBA 已加上该目标的分区起始 `base / sector_size`；"
                "「目标内 LBA」就是日志里的 `lba` 字段。"
            )
            lines.append("")

    # ---- 六、口径说明 ---------------------------------------------
    lines.append("## 六、口径与数据来源说明")
    lines.append("")
    notes = [
        "数据来源：ResilientDisk `resilientdisk/eventlog.py` 产出的结构化日志，本脚本只做正则解析与统计，"
        "不接触源设备、不写数据库、不修改任何扫描代码。",
        "日志时间戳只含 `HH:MM:SS.mmm`；跨零点日期按文件名中的 `resilientdisk_YYYYmmdd_HHMMSS` 还原，"
        "文件名被改过时退回文件 mtime，因此跨天排序可能有分钟级误差。",
        "`[BAD_BLOCK]` 只在“坏块状态跃迁”时落一行（连续坏区聚合），"
        "所以区间条数 ≠ 坏块个数；坏块个数看 `blocks` 之和，字节数看 `bytes` 之和。",
        "标记 `unverified=true` 的区间是逃逸跳跃的保守估计，边界可能比真实坏区大；"
        "Pass 2 会回头按 4 KB 重读并在坏块表中剔除已确认可读片段。",
        "掉盘前后的同一坏区可能在日志里各落一行（续传会重读边界块），"
        "因此坏块区间条数是轻微高估。",
        "`[END]` 每完成一次运行落一行；`elapsed_s` / `rescued_bytes` / `rescan_bad_bytes` "
        "均为累计值，本脚本按 scan_id 取最大值，避免续传重复累加。",
        "日志只记录状态跃迁，不记录逐块读取；慢块明细只在 SQLite/报告里，"
        "如需文件级结论请用 `tools/make_article_data.py` 读取数据库。",
    ]
    lines += [f"- {note}" for note in notes]
    lines.append("")
    return "\n".join(lines)


# ---- CLI --------------------------------------------------------------


def expand_inputs(raw_args: list[str]) -> list[Path]:
    """展开命令行输入：文件、目录（取其中 *.log）、通配符。"""
    found: list[Path] = []
    for raw in raw_args:
        candidate = Path(raw).expanduser()
        if any(ch in raw for ch in "*?["):
            matches = sorted(Path(p) for p in globmod.glob(raw, recursive=True))
            found.extend(matches)
            continue
        if candidate.is_dir():
            found.extend(sorted(candidate.glob("*.log")))
            continue
        if candidate.exists():
            found.append(candidate)
            continue
        raise FileNotFoundError(f"找不到输入：{raw}")
    # 去重并保持稳定顺序
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in found:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(path)
    return unique


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="extract_highlights.py",
        description="从 ResilientDisk 结构化日志提取评测高光，打印 Markdown 战报（只读、零依赖）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python tools/extract_highlights.py logs/\n"
            '  python tools/extract_highlights.py "logs/resilientdisk_2026*.log" --top 5\n'
            "  python tools/extract_highlights.py a.log b.log --out 战报.md\n"
        ),
    )
    parser.add_argument("logs", nargs="+", metavar="LOG", help="日志文件、目录或通配符（可多个）")
    parser.add_argument(
        "--top", type=int, default=5, help="“前 N 个假死 LBA”取几条，默认 5"
    )
    parser.add_argument("--out", metavar="PATH", help="同时把战报写入该 Markdown 文件")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="在 stderr 打印每个文件的解析情况"
    )
    parser.add_argument("--title", default="ResilientDisk 极限挂机实测 · 评测战报", help="战报标题")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # pragma: no cover - 极端终端
        pass
    args = build_parser().parse_args(argv)

    try:
        paths = expand_inputs(args.logs)
    except FileNotFoundError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    if not paths:
        print("错误: 没有匹配到任何 .log 文件", file=sys.stderr)
        return 2

    infos: list[LogFileInfo] = []
    events: list[LogEvent] = []
    unreadable = 0
    for path in paths:
        try:
            info, file_events = parse_log_file(path)
        except OSError as exc:
            print(f"警告: 无法读取 {path}: {exc}", file=sys.stderr)
            unreadable += 1
            continue
        infos.append(info)
        events.extend(file_events)
        if args.verbose:
            print(
                f"[{path.name}] 行 {info.total_lines:,} / 识别 {info.parsed_lines:,}"
                f" / 坏行 {info.malformed:,} / 时段 {_format_when(info.first)}"
                f" → {_format_when(info.last)}"
                + ("" if info.anchor_from_name else "（日期由 mtime 推断）"),
                file=sys.stderr,
            )

    if not infos:
        print("错误: 所有输入文件都无法读取", file=sys.stderr)
        return 2
    if unreadable:
        print(f"警告: {unreadable} 个文件被跳过", file=sys.stderr)

    report = build_report(infos, events)
    if not report.events:
        print(
            "警告: 没有识别到任何结构化日志行，请确认这是 resilientdisk_*.log",
            file=sys.stderr,
        )

    markdown = render(report, top=max(1, args.top), title=args.title)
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


if __name__ == "__main__":
    raise SystemExit(main())

