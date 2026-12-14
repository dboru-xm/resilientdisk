"""报告导出：JSON / CSV / Markdown。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from . import __version__
from .cluster import IntervalIndex, cluster_blocks, file_impacts
from .util import IntervalSet, human_size, iso_time, now_iso, to_json

_STATUS_TEXT = {
    "done": "完成",
    "running": "扫描中",
    "paused": "已暂停",
    "device_lost": "设备掉线",
    "aborted": "已中止",
}

BOUNDARY_NOTES = [
    "本报告只包含只读扫描得到的精确数据：坏块/慢块的位置与耗时来自实际读取。",
    "扫描结果受块大小、超时、重试次数与设备当时状态影响，不同次扫描可能不同。",
    "标记为“逃逸模式跳过”的坏区是保守估计：该区间未逐 4K 验证，边界可能比实际坏区略大。",
    "第二轮回头补扫会用 4KB 步长重新验证逃逸区间；确认可读的片段已从坏块表剔除，"
    "并回写到镜像对应位置。补扫未能恢复的 4KB 片段仍保留为坏块。",
    "统计口径：rescued_bytes 是 Pass 2（第一轮逃逸区间的自动补扫）找回的字节；"
    "surgical_recovered_bytes 是显式 surgical 命令对 bad_blocks 的 4K 定点重扫找回的字节；"
    "inline_surgical_recovered_bytes 是 V1.2.0 扫描期间 512K 失败后在线降级到 4K 找回的字节。"
    "三类独立记账、互不包含，也不重复计入；"
    "深度找回合计 = rescued_bytes + surgical_recovered_bytes + inline_surgical_recovered_bytes。",
    "4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象。",
    "文件→LBA 映射来自当前文件系统元数据；已删除文件的残留映射（阶段三）不在本报告内。",
    "所有偏移均为目标区域（卷/分区/镜像）内的相对字节偏移，LBA = 偏移 // 扇区大小。",
]


def _scan_row(store, scan_id: int):
    row = store.get_scan(scan_id)
    if row is None:
        raise KeyError(f"扫描记录不存在: {scan_id}")
    return row


def _load_files(store, scan_id: int, cluster_size: int, max_files: int = 0) -> tuple[list[dict], bool]:
    rows = store.files(scan_id, limit=max_files or None, order_by="size DESC")
    if max_files:
        risky = store.files(scan_id, limit=200, risky_only=True, order_by="size DESC")
        known = {row["path"] for row in rows}
        rows.extend(row for row in risky if row["path"] not in known)
    files = []
    for row in rows:
        runs = []
        for lcn, count in json.loads(row["runs"] or "[]"):
            runs.append((int(lcn) * cluster_size, (int(lcn) + int(count)) * cluster_size))
        files.append(
            {
                "path": row["path"],
                "size": int(row["size"]),
                "allocated": int(row["allocated"]),
                "mtime": float(row["mtime"] or 0),
                "runs": runs,
                "risky": bool(row["risky"]),
                "system": bool(row["system"]),
            }
        )
    total = store.file_count(scan_id)
    return files, total > len(files)


def collect(store, scan_id: int, gap: int = 0, max_files: int = 20_000) -> dict:
    """汇总一次扫描的全部报告数据（可视化也复用此结构）。"""
    row = _scan_row(store, scan_id)
    stats = json.loads(row["stats_json"] or "{}")
    config = json.loads(row["config_json"] or "{}")
    sector_size = int(row["sector_size"] or 512)
    cluster_size = int(row["cluster_size"] or 0)

    blocks = store.bad_blocks(scan_id)
    block_items = [
        {
            "start": int(b["start"]),
            "end": int(b["end"]),
            "state": b["state"],
            "duration_ms": int(b["duration_ms"] or 0),
            "attempts": int(b["attempts"] or 1),
            "error": b["error"] or "",
            "label": b["label"] or "",
            "created_at": b["created_at"] or "",
            "lba": int(b["start"]) // sector_size,
        }
        for b in blocks
    ]
    clusters = cluster_blocks(
        [(b["start"], b["end"], b["state"]) for b in block_items], gap=gap
    )
    files, files_truncated = _load_files(store, scan_id, cluster_size, max_files)
    if files:
        index = IntervalIndex(
            (s, e, file["path"]) for file in files for s, e in file["runs"]
        )
        for cluster in clusters:
            cluster.files = index.query(cluster.start, cluster.end, limit=50)

    bad_intervals = IntervalSet((b["start"], b["end"]) for b in block_items if b["state"] == "bad")
    impacts = file_impacts(files, bad_intervals)
    impact_by_path = {item["path"]: item for item in impacts}
    for file in files:
        impact = impact_by_path.get(file["path"])
        file["bad_bytes"] = impact["bad_bytes"] if impact else 0
        file["bad_ratio"] = impact["ratio"] if impact else 0.0

    summary = {
        "bad_bytes": sum(b["end"] - b["start"] for b in block_items if b["state"] == "bad"),
        "slow_bytes": sum(b["end"] - b["start"] for b in block_items if b["state"] == "slow"),
        "bad_blocks": sum(1 for b in block_items if b["state"] == "bad"),
        "slow_blocks": sum(1 for b in block_items if b["state"] == "slow"),
        "cluster_count": len(clusters),
        "cluster_bytes": sum(c.size for c in clusters),
        "files_total": store.file_count(scan_id),
        "files_listed": len(files),
        "files_truncated": files_truncated,
        "files_affected": len(impacts),
        "max_cluster": max((c.size for c in clusters), default=0),
    }
    return {
        "tool": {"name": "ResilientDisk", "version": __version__, "generated_at": now_iso()},
        "scan": {
            "id": int(row["id"]),
            "target": row["target"],
            "target_kind": row["target_kind"],
            "label": row["label"],
            "fs_type": row["fs_type"],
            "sector_size": sector_size,
            "cluster_size": cluster_size,
            "total_bytes": int(row["total_bytes"]),
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "status": row["status"],
            "error": row["error"],
        },
        "config": config,
        "stats": stats,
        "summary": summary,
        "rescan": store.rescan_summary(scan_id),
        "surgical": store.surgical_summary(scan_id),
        "recovery_accounting": {
            "rescued_bytes": {
                "value": int(stats.get("rescued_bytes") or 0),
                "source": "Pass 2 自动补扫（第一轮逃逸区间）",
                "field": "stats.rescued_bytes",
            },
            "surgical_recovered_bytes": {
                "value": int(stats.get("surgical_recovered_bytes") or 0),
                "source": "显式 surgical 命令对 bad_blocks 的 4K 定点重扫",
                "field": "stats.surgical_recovered_bytes",
            },
            "inline_surgical_recovered_bytes": {
                "value": int(stats.get("inline_surgical_recovered_bytes") or 0),
                "source": "V1.2.0 扫描期间 512K 失败且设备在线时的内联 4K 降级",
                "field": "stats.inline_surgical_recovered_bytes",
            },
            "combined_bytes": int(stats.get("rescued_bytes") or 0)
            + int(stats.get("surgical_recovered_bytes") or 0)
            + int(stats.get("inline_surgical_recovered_bytes") or 0),
            "note": "三类找回独立记账、互不包含，也不重复计入；深度找回合计为三者之和。",
        },
        "bad_blocks": block_items,
        "clusters": [c.to_dict() for c in clusters],
        "files": files,
        "file_impacts": impacts[:500],
        "warnings": stats.get("warnings", []) or [],
        "boundary_notes": BOUNDARY_NOTES,
    }


def export_json(store, scan_id: int, path: str | Path, gap: int = 0) -> Path:
    data = collect(store, scan_id, gap=gap)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_json(data), encoding="utf-8")
    return path


def _write_csv(path: Path, header: list[str], rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def export_csv(store, scan_id: int, out_dir: str | Path, gap: int = 0) -> dict[str, Path]:
    data = collect(store, scan_id, gap=gap)
    out_dir = Path(out_dir)
    sector_size = data["scan"]["sector_size"]
    outputs = {}
    outputs["bad_blocks"] = _write_csv(
        out_dir / f"scan-{scan_id}-bad_blocks.csv",
        ["start", "end", "lba", "state", "size", "file", "duration_ms", "attempts", "created_at", "error"],
        [
            [b["start"], b["end"], b["start"] // sector_size, b["state"], b["end"] - b["start"],
             b["label"], b["duration_ms"], b["attempts"], b["created_at"], b["error"]]
            for b in data["bad_blocks"]
        ],
    )
    outputs["clusters"] = _write_csv(
        out_dir / f"scan-{scan_id}-clusters.csv",
        ["start", "end", "size", "bad_blocks", "slow_blocks", "files"],
        [
            [c["start"], c["end"], c["size"], c["blocks"], c["slow_blocks"], " | ".join(c["files"])]
            for c in data["clusters"]
        ],
    )
    outputs["files"] = _write_csv(
        out_dir / f"scan-{scan_id}-files.csv",
        ["path", "size", "allocated", "bad_bytes", "bad_ratio", "risky"],
        [
            [f["path"], f["size"], f["allocated"], f["bad_bytes"], f"{f['bad_ratio']:.4f}", int(f["risky"])]
            for f in data["files"]
        ],
    )
    return outputs


def _md_cell(text: str) -> str:
    """转义会破坏 Markdown 表格的字符。"""
    return str(text).replace("|", "\\|").replace("\n", " ")


def export_markdown(store, scan_id: int, path: str | Path, gap: int = 0, top: int = 30) -> Path:
    data = collect(store, scan_id, gap=gap)
    scan = data["scan"]
    summary = data["summary"]
    stats = data["stats"]
    rescued = int(stats.get("rescued_bytes") or 0)
    surgical = int(stats.get("surgical_recovered_bytes") or 0)
    inline = int(stats.get("inline_surgical_recovered_bytes") or 0)
    lines = [
        f"# ResilientDisk 扫描报告 #{scan['id']}",
        "",
        f"- 目标：`{scan['target']}`（{scan['target_kind']}）",
        f"- 文件系统：{scan['fs_type'] or '未知'}",
        f"- 容量：{human_size(scan['total_bytes'])} / 扇区 {scan['sector_size']} B / 簇 {human_size(scan['cluster_size'])}",
        f"- 时间：{scan['started_at']} → {scan['finished_at'] or '未完成'}",
        f"- 状态：{_STATUS_TEXT.get(scan['status'], scan['status'])}"
        + (f"（{scan['error']}）" if scan["error"] else ""),
        "",
        "## 扫描统计",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 计划读取 | {human_size(stats.get('planned_bytes'))} |",
        f"| 实际读取 | {human_size(stats.get('scanned_bytes'))} |",
        f"| 健康 | {human_size(stats.get('healthy_bytes'))} |",
        f"| 缓慢 | {human_size(stats.get('slow_bytes'))} |",
        f"| 不可读（补扫后确认） | {human_size(summary['bad_bytes'])} |",
        f"| 补扫找回 | {human_size(stats.get('rescued_bytes'))} |",
        f"| 第二轮确认坏块 | {human_size(stats.get('rescan_bad_bytes'))} |",
        f"| 定点找回（4K 手术） | {human_size(stats.get('surgical_recovered_bytes'))} |",
        f"| 内联找回（扫描内 512K→4K 降级） | {human_size(inline)} |",
        f"| 深度找回合计 | {human_size(rescued + surgical + inline)}"
        f"（补扫 {human_size(rescued)} / 定点 {human_size(surgical)} / 内联 {human_size(inline)}） |",
        f"| 跳过黑名单文件 | {human_size(stats.get('skipped_bytes'))} |",
        f"| 平均速度 | {human_size(stats.get('rate_bps'))}/s |",
        f"| 耗时 | {stats.get('elapsed_s', 0)} s |",
        f"| 坏块/慢块 | {summary['bad_blocks']} / {summary['slow_blocks']} |",
        f"| 坏块/慢块区域 | {summary['cluster_count']} 个，共 {human_size(summary['cluster_bytes'])} |",
        f"| 受影响文件 | {summary['files_affected']} / {summary['files_total']} |",
        "",
        "> 统计口径：`rescued_bytes` 是 Pass 2（第一轮逃逸区间的自动补扫）找回的字节；"
        "`surgical_recovered_bytes` 是显式 `surgical` 命令对 `bad_blocks` 的 4K 定点重扫找回的字节；"
        "`inline_surgical_recovered_bytes` 是扫描期间 512K 失败后在线降级到 4K 找回的字节。"
        "三类独立记账、互不包含，也不重复计入；"
        "深度找回合计 = `rescued_bytes` + `surgical_recovered_bytes` + `inline_surgical_recovered_bytes`。",
        "",
        *(
            [
                f"> 文件列表已截断：仅列出 {summary['files_listed']} / {summary['files_total']} 个文件"
                "（按大小与风险排序），完整列表请使用 JSON 报告或查询数据库。",
                "",
            ]
            if summary["files_truncated"]
            else []
        ),
        "## 坏块 / 慢块区域",
        "",
        "> 4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象。",
        "",
    ]
    if data["clusters"]:
        lines += ["| # | 起始 | 结束 | 大小 | 坏块 | 慢块 | 涉及文件 |", "|---|---|---|---|---|---|---|"]
        for index, cluster in enumerate(data["clusters"], 1):
            files = "<br>".join(_md_cell(item) for item in cluster["files"][:5]) or "-"
            if len(cluster["files"]) > 5:
                files += f"<br>… 另 {len(cluster['files']) - 5} 个"
            lines.append(
                f"| {index} | {human_size(cluster['start'])} | {human_size(cluster['end'])} | "
                f"{human_size(cluster['size'])} | {cluster['blocks']} | {cluster['slow_blocks']} | {files} |"
            )
    else:
        lines.append("本次扫描没有发现坏块区域。")

    lines += ["", "## 受影响文件 Top", ""]
    if data["file_impacts"]:
        lines += ["| 文件 | 大小 | 坏块字节 | 占比 |", "|---|---|---|---|"]
        for impact in data["file_impacts"][:top]:
            lines.append(
                f"| `{_md_cell(impact['path'])}` | {human_size(impact['size'])} | "
                f"{human_size(impact['bad_bytes'])} | {impact['ratio'] * 100:.1f}% |"
            )
    else:
        lines.append("没有文件受到坏块影响。")

    if data["warnings"]:
        lines += ["", "## 解析提示", ""]
        lines += [f"- {warning}" for warning in data["warnings"]]

    lines += [
        "",
        "## 统计口径",
        "",
        "| 类别 | 字段 | 触发方式 | 口径说明 |",
        "|---|---|---|---|",
        "| 补扫找回 | `rescued_bytes` | Pass 2 自动补扫 | 第一轮逃逸区间进入 `rescan_queue`，第一轮结束后按 4K 自动补扫找回 |",
        "| 定点找回 | `surgical_recovered_bytes` | 显式 `surgical` 命令 | 用户对 `bad_blocks` 做 4K 定点回扫找回，可按偏移/文件过滤 |",
        "| 内联找回 | `inline_surgical_recovered_bytes` | V1.2.0 扫描内 `--inline-surgical` | 扫描时 512K 块失败且设备在线，仅对该块临时降级 4K 找回 |",
        "",
        "> 三类找回独立记账、互不包含，也不重复计入；"
        "深度找回合计 = 三者之和。",
        "",
        "## 边界声明",
        "",
    ]
    lines += [f"- {note}" for note in data["boundary_notes"]]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def export_all(store, scan_id: int, out_dir: str | Path, gap: int = 0, formats=("json", "csv", "md")) -> dict[str, Path]:
    out_dir = Path(out_dir)
    outputs: dict[str, Path] = {}
    if "json" in formats:
        outputs["json"] = export_json(store, scan_id, out_dir / f"scan-{scan_id}-report.json", gap=gap)
    if "csv" in formats:
        for key, path in export_csv(store, scan_id, out_dir, gap=gap).items():
            outputs[f"csv_{key}"] = path
    if "md" in formats:
        outputs["markdown"] = export_markdown(store, scan_id, out_dir / f"scan-{scan_id}-report.md", gap=gap)
    return outputs
