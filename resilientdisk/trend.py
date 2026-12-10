"""多次扫描的坏块趋势对比：稳定 / 扩大 / 缩小 / 位移 / 新增 / 消失。"""

from __future__ import annotations

from .util import human_size

STATUS_LABELS = {
    "stable": "稳定",
    "grown": "扩大",
    "shrunk": "缩小",
    "shifted": "位移",
    "new": "新增",
    "gone": "消失",
}


def compare_clusters(prev, cur, tolerance: int = 0) -> dict:
    """按区间重叠把两次扫描的坏块区域配对并分类。"""
    prev = list(prev)
    cur = list(cur)
    used: set[int] = set()
    items: list[dict] = []

    for current in cur:
        best_index = None
        best_overlap = 0
        for index, previous in enumerate(prev):
            if index in used:
                continue
            overlap = min(current.end, previous.end) - max(current.start, previous.start)
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        if best_index is None:
            items.append(
                {
                    "status": "new",
                    "cur_start": current.start,
                    "cur_end": current.end,
                    "cur_size": current.size,
                    "prev_start": None,
                    "prev_end": None,
                    "prev_size": 0,
                    "delta": current.size,
                }
            )
            continue
        used.add(best_index)
        previous = prev[best_index]
        if abs(current.start - previous.start) <= tolerance and abs(current.end - previous.end) <= tolerance:
            status = "stable"
        elif current.start >= previous.start and current.end <= previous.end:
            status = "shrunk"
        elif current.start <= previous.start and current.end >= previous.end and current.size > previous.size:
            status = "grown"
        else:
            status = "shifted"
        items.append(
            {
                "status": status,
                "cur_start": current.start,
                "cur_end": current.end,
                "cur_size": current.size,
                "prev_start": previous.start,
                "prev_end": previous.end,
                "prev_size": previous.size,
                "delta": current.size - previous.size,
            }
        )

    for index, previous in enumerate(prev):
        if index in used:
            continue
        items.append(
            {
                "status": "gone",
                "cur_start": None,
                "cur_end": None,
                "cur_size": 0,
                "prev_start": previous.start,
                "prev_end": previous.end,
                "prev_size": previous.size,
                "delta": -previous.size,
            }
        )

    order = {"new": 0, "grown": 1, "shrunk": 2, "shifted": 3, "stable": 4, "gone": 5}
    items.sort(key=lambda item: (order.get(item["status"], 9), item["cur_start"] or item["prev_start"] or 0))

    summary = {key: 0 for key in STATUS_LABELS}
    for item in items:
        summary[item["status"]] += 1
    summary["new_bytes"] = sum(item["delta"] for item in items if item["status"] == "new")
    summary["grown_bytes"] = sum(item["delta"] for item in items if item["status"] == "grown")
    summary["prev_bytes"] = sum(cluster.size for cluster in prev)
    summary["cur_bytes"] = sum(cluster.size for cluster in cur)
    summary["delta_bytes"] = summary["cur_bytes"] - summary["prev_bytes"]
    return {"items": items, "summary": summary}


def format_trend(result: dict) -> str:
    lines = []
    summary = result["summary"]
    lines.append(
        "对比结果: "
        + "，".join(
            f"{STATUS_LABELS[key]} {summary[key]}" for key in STATUS_LABELS
        )
    )
    lines.append(
        f"坏块总量: {human_size(summary['prev_bytes'])} → {human_size(summary['cur_bytes'])}"
        f"（变化 {summary['delta_bytes']:+d} 字节）"
    )
    for item in result["items"]:
        label = STATUS_LABELS.get(item["status"], item["status"])
        if item["status"] == "new":
            location = f"新增 @ {human_size(item['cur_start'])} 大小 {human_size(item['cur_size'])}"
        elif item["status"] == "gone":
            location = f"消失 @ {human_size(item['prev_start'])} 原大小 {human_size(item['prev_size'])}"
        else:
            location = (
                f"{human_size(item['prev_start'])}-{human_size(item['prev_end'])} → "
                f"{human_size(item['cur_start'])}-{human_size(item['cur_end'])}"
                f"（{item['delta']:+d} 字节）"
            )
        lines.append(f"  [{label}] {location}")
    return "\n".join(lines)
