"""坏块空间聚类：把相邻/邻近的坏块合并成“坏块区域”，并关联受影响文件。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .util import IntervalSet, human_size


@dataclass
class BadCluster:
    start: int
    end: int
    blocks: int = 0
    slow_blocks: int = 0
    files: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return max(0, self.end - self.start)

    @property
    def mean_block_size(self) -> int:
        return self.size // max(1, self.blocks + self.slow_blocks)

    def describe(self) -> str:
        return (
            f"{human_size(self.size)} @ {human_size(self.start)}"
            f"（坏块 {self.blocks} 个 / 慢块 {self.slow_blocks} 个）"
        )

    def to_dict(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "size": self.size,
            "blocks": self.blocks,
            "slow_blocks": self.slow_blocks,
            "files": self.files,
        }


def cluster_blocks(blocks, gap: int = 0) -> list[BadCluster]:
    """合并相邻坏块；blocks 为 (start, end, state) 序列。"""
    items = []
    for block in blocks:
        if hasattr(block, "keys"):
            items.append((int(block["start"]), int(block["end"]), str(block["state"])))
        else:
            start, end, state = block
            items.append((int(start), int(end), str(state)))
    items.sort()
    clusters: list[BadCluster] = []
    for start, end, state in items:
        if end <= start:
            continue
        if clusters and start <= clusters[-1].end + max(0, gap):
            cluster = clusters[-1]
            cluster.end = max(cluster.end, end)
            if state == "bad":
                cluster.blocks += 1
            else:
                cluster.slow_blocks += 1
            continue
        clusters.append(
            BadCluster(start, end, blocks=1 if state == "bad" else 0, slow_blocks=0 if state == "bad" else 1)
        )
    return clusters


class IntervalIndex:
    """按起点排序 + 前缀最大终点，用于回答“哪些文件与某区间相交”。"""

    def __init__(self, intervals):
        self.items = sorted((s, e, path) for s, e, path in intervals if e > s)
        self.starts = [item[0] for item in self.items]
        self.prefix_max: list[int] = []
        best = 0
        for _s, e, _p in self.items:
            best = max(best, e)
            self.prefix_max.append(best)

    def query(self, start: int, end: int, limit: int = 100) -> list[str]:
        import bisect

        if end <= start:
            return []
        i = bisect.bisect_left(self.starts, end) - 1
        found: list[str] = []
        seen = set()
        while i >= 0:
            s, e, path = self.items[i]
            if self.prefix_max[i] <= start:
                break
            if e > start and path not in seen:
                found.append(path)
                seen.add(path)
                if len(found) >= limit:
                    break
            i -= 1
        return found


def attach_files(clusters: list[BadCluster], filemap, limit: int = 100) -> None:
    if filemap is None or not getattr(filemap, "entries", None):
        return
    index = IntervalIndex(
        (start, end, entry.path) for entry in filemap.entries for start, end in filemap.run_offsets(entry)
    )
    for cluster in clusters:
        cluster.files = index.query(cluster.start, cluster.end, limit=limit)


def file_impacts(files, bad: IntervalSet) -> list[dict]:
    """计算每个文件的坏块字节数与占比（files 为含 runs 列表的映射）。"""
    impacts = []
    for file in files:
        runs = file.get("runs") or []
        total = sum(e - s for s, e in runs)
        hit = sum(bad.intersect_len(s, e) for s, e in runs)
        if hit <= 0:
            continue
        impacts.append(
            {
                "path": file.get("path", ""),
                "size": file.get("size", 0),
                "bad_bytes": hit,
                "ratio": (hit / total) if total else 1.0,
            }
        )
    impacts.sort(key=lambda item: (-item["bad_bytes"], -item["size"]))
    return impacts
