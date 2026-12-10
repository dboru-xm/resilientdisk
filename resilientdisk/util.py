"""通用工具：容量格式化、区间集合、分块与时间处理。"""

from __future__ import annotations

import bisect
import datetime as _dt
import json
import re

VERSION = "0.1.0"

_UNITS = [
    ("TB", 1 << 40),
    ("GB", 1 << 30),
    ("MB", 1 << 20),
    ("KB", 1 << 10),
    ("B", 1),
]


def human_size(n: int | float | None) -> str:
    """把字节数格式化为人类可读形式，例如 1.5 MB。"""
    if n is None:
        return "-"
    n = float(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for unit, factor in _UNITS:
        if n >= factor or factor == 1:
            if unit == "B":
                return f"{sign}{int(n)} B"
            value = n / factor
            text = f"{value:.2f}" if value < 10 else f"{value:.1f}"
            return f"{sign}{text.rstrip('0').rstrip('.')} {unit}"
    return f"{sign}{n:.0f} B"  # pragma: no cover


_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgtp]?)(?:i?b)?\s*$", re.IGNORECASE)
_SIZE_FACTORS = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40, "p": 1 << 50}


def parse_size(text: str | int | None, default: int | None = None) -> int | None:
    """解析 "1M"/"512K"/"4096" 形式的容量参数。"""
    if text is None or text == "":
        return default
    if isinstance(text, int):
        return text
    m = _SIZE_RE.match(str(text))
    if not m:
        raise ValueError(f"无法解析容量参数: {text!r}（示例: 512K / 1M / 4G）")
    return int(float(m.group(1)) * _SIZE_FACTORS[m.group(2).lower()])


def align_up(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    return ((value + alignment - 1) // alignment) * alignment


def align_down(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    return (value // alignment) * alignment


def iter_chunks(start: int, end: int, size: int):
    """按固定长度切分 [start, end)，最后一块可能更短。"""
    pos = start
    while pos < end:
        stop = min(pos + size, end)
        yield pos, stop
        pos = stop


def merge_intervals(intervals, gap: int = 0):
    """合并相邻/重叠区间，gap 表示允许的间隔（<= gap 视为连续）。"""
    items = sorted((int(s), int(e)) for s, e in intervals if e > s)
    if not items:
        return []
    merged = [list(items[0])]
    for s, e in items[1:]:
        last = merged[-1]
        if s <= last[1] + max(0, gap):
            if e > last[1]:
                last[1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


class IntervalSet:
    """有序、互不重叠的区间集合，用于坏块黑名单与覆盖查询。"""

    __slots__ = ("_starts", "_items")

    def __init__(self, intervals=None, gap: int = 0):
        self._items: list[tuple[int, int]] = []
        self._starts: list[int] = []
        if intervals:
            self.add_all(intervals, gap=gap)

    def add_all(self, intervals, gap: int = 0) -> None:
        merged = merge_intervals(list(self._items) + [(int(s), int(e)) for s, e in intervals], gap=gap)
        self._items = merged
        self._starts = [s for s, _ in merged]

    def add(self, start: int, end: int) -> None:
        self.add_all([(start, end)])

    def copy(self) -> "IntervalSet":
        other = IntervalSet()
        other._items = list(self._items)
        other._starts = list(self._starts)
        return other

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def __eq__(self, other) -> bool:
        return isinstance(other, IntervalSet) and self._items == other._items

    @property
    def total(self) -> int:
        return sum(e - s for s, e in self._items)

    def _index_before(self, pos: int) -> int:
        """最后一个 start <= pos 的下标，没有则 -1。"""
        return bisect.bisect_right(self._starts, pos) - 1

    def contains(self, start: int, end: int) -> bool:
        """区间 [start,end) 是否被完全覆盖。"""
        if end <= start:
            return True
        i = self._index_before(start)
        return i >= 0 and self._items[i][1] >= end

    def overlaps(self, start: int, end: int) -> bool:
        if end <= start:
            return False
        i = self._index_before(start)
        if i >= 0 and self._items[i][1] > start:
            return True
        j = i + 1
        return j < len(self._items) and self._items[j][0] < end

    def intersect_len(self, start: int, end: int) -> int:
        if end <= start:
            return 0
        total = 0
        i = max(0, self._index_before(start))
        while i < len(self._items):
            s, e = self._items[i]
            if s >= end:
                break
            total += max(0, min(e, end) - max(s, start))
            i += 1
        return total

    def clipped(self, start: int, end: int):
        """返回与 [start,end) 相交的区间（裁剪到范围内）。"""
        i = max(0, self._index_before(start))
        while i < len(self._items):
            s, e = self._items[i]
            if s >= end:
                break
            if e > start:
                yield max(s, start), min(e, end)
            i += 1

    def gaps(self, start: int, end: int):
        """返回 [start,end) 中未被覆盖的部分。"""
        pos = start
        for s, e in self.clipped(start, end):
            if s > pos:
                yield pos, s
            pos = max(pos, e)
        if pos < end:
            yield pos, end

    def subtract(self, start: int, end: int) -> "IntervalSet":
        result = IntervalSet()
        for s, e in self._items:
            if e <= start or s >= end:
                result.add(s, e)
                continue
            if s < start:
                result.add(s, start)
            if e > end:
                result.add(end, e)
        return result


def filetime_to_unix(value: int) -> float | None:
    """Windows FILETIME(100ns, 1601 起) 转 Unix 秒。"""
    if not value:
        return None
    seconds = value / 10_000_000 - 11_644_473_600
    if seconds <= 0:
        return None
    return seconds


def iso_time(ts: float | None) -> str:
    if not ts:
        return ""
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def json_default(obj):
    if isinstance(obj, (bytes, bytearray)):
        return obj.hex()
    if isinstance(obj, IntervalSet):
        return list(obj)
    if isinstance(obj, _dt.datetime):
        return obj.isoformat()
    raise TypeError(f"不可序列化类型: {type(obj)!r}")


def to_json(obj, compact: bool = False) -> str:
    return json.dumps(
        obj,
        ensure_ascii=False,
        default=json_default,
        indent=None if compact else 2,
        separators=(",", ":") if compact else None,
    )


def read_json(text: str, default=None):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default if default is not None else {}
