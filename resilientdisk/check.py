"""V1.3.0 只读体检报告：三档结论、Top 5 受影响文件与下一步建议。

体检复用 ScanEngine 的单遍读取与数据库记录，但不运行 Pass 2、inline surgical
或显式 surgical；最终只写简化 Markdown + JSON，而不是完整 scan 报告。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .presets import check_preset
from .util import IntervalSet, human_size, now_iso, to_json

CONCLUSION_HEALTHY = "健康"
CONCLUSION_ATTENTION = "注意"
CONCLUSION_BACKUP = "建议尽快备份"

# 阈值以“已检查字节”为分母：slow_rate < 0.1% 健康；0.1% <= slow_rate <= 1% 注意；
# bad_bytes > 0 或 slow_rate > 1% 建议尽快备份。
HEALTHY_SLOW_RATE_LT = 0.001
ATTENTION_SLOW_RATE_LTE = 0.01

NEXT_STEPS = {
    CONCLUSION_HEALTHY: {
        "key": "continue_using",
        "title": "继续使用",
        "advice": "本次体检未发现坏块，慢块率低于 0.1%；可以继续使用，并保留重要数据备份、定期复查。",
        "actions": ["继续使用", "保留重要数据备份并定期只读体检"],
    },
    CONCLUSION_ATTENTION: {
        "key": "backup_then_replace",
        "title": "先备份再换盘",
        "advice": "设备已出现慢块或慢块率偏高；请先备份重要数据，再考虑更换设备。",
        "actions": ["先备份重要数据", "先备份再换盘", "如需保留原始结构，可用温柔抢救做镜像"],
    },
    CONCLUSION_BACKUP: {
        "key": "gentle_image",
        "title": "尽快备份，并可用温柔抢救做镜像",
        "advice": "已发现坏块或慢块率超过 1%；请立即停止写入源设备，先备份能读出的数据，并尽快换盘。",
        "actions": [
            "建议尽快备份重要数据并换盘",
            "不要格式化、不要 chkdsk /f、不要写源设备",
            "用温柔抢救做镜像（scan --gentle --make-image PATH），保留底层原始结构",
        ],
    },
}


def calculate_rates(healthy_bytes: int, slow_bytes: int, bad_bytes: int) -> dict:
    """按已检查字节（健康 + 慢 + 坏）计算三项比例。"""
    healthy = max(0, int(healthy_bytes or 0))
    slow = max(0, int(slow_bytes or 0))
    bad = max(0, int(bad_bytes or 0))
    checked = healthy + slow + bad

    def rate(value: int) -> float:
        return (value / checked) if checked else 0.0

    return {
        "checked_bytes": checked,
        "healthy_bytes": healthy,
        "slow_bytes": slow,
        "bad_bytes": bad,
        "healthy_rate": rate(healthy),
        "slow_rate": rate(slow),
        "bad_rate": rate(bad),
        "healthy_percent": rate(healthy) * 100.0,
        "slow_percent": rate(slow) * 100.0,
        "bad_percent": rate(bad) * 100.0,
    }


def classify_check(
    healthy_bytes: int = 0,
    slow_bytes: int = 0,
    bad_bytes: int = 0,
) -> str:
    """三档体检结论。

    * 健康：无坏块且慢块率 < 0.1%；
    * 注意：无坏块且 0.1% <= 慢块率 <= 1%；
    * 建议尽快备份：有坏块，或慢块率 > 1%。
    """
    rates = calculate_rates(healthy_bytes, slow_bytes, bad_bytes)
    if rates["checked_bytes"] <= 0:
        return "无法判断"
    if rates["bad_bytes"] > 0 or rates["slow_rate"] > ATTENTION_SLOW_RATE_LTE:
        return CONCLUSION_BACKUP
    if rates["slow_rate"] >= HEALTHY_SLOW_RATE_LT:
        return CONCLUSION_ATTENTION
    return CONCLUSION_HEALTHY


def _top_affected_files(store, scan_id: int, limit: int = 5) -> list[dict]:
    """返回受坏块/慢块影响最大的文件，按受影响字节降序、坏块字节降序。"""
    blocks = store.bad_blocks(scan_id)
    bad = IntervalSet((int(row["start"]), int(row["end"])) for row in blocks if row["state"] == "bad")
    slow = IntervalSet((int(row["start"]), int(row["end"])) for row in blocks if row["state"] == "slow")
    if not bad and not slow:
        return []
    rows = store.files(scan_id, limit=None, order_by="size DESC")
    if not rows:
        return []
    scan_row = store.get_scan(scan_id)
    # 文件 runs 以簇为单位；cluster_size=0（--no-fs / 未映射）时无法换算，直接空。
    cluster_size = int(scan_row["cluster_size"] or 0) if scan_row is not None else 0
    if cluster_size <= 0:
        return []
    impacts: list[dict] = []
    for row in rows:
        try:
            runs = json.loads(row["runs"] or "[]")
        except (TypeError, ValueError):
            runs = []
        byte_runs = [
            (int(lcn) * cluster_size, (int(lcn) + int(count)) * cluster_size)
            for lcn, count in runs
        ]
        bad_bytes = sum(bad.intersect_len(start, end) for start, end in byte_runs)
        slow_bytes = sum(slow.intersect_len(start, end) for start, end in byte_runs)
        affected = bad_bytes + slow_bytes
        if affected <= 0:
            continue
        allocated = int(row["allocated"] or 0) or sum(end - start for start, end in byte_runs)
        impacts.append(
            {
                "path": row["path"],
                "size": int(row["size"] or 0),
                "allocated": allocated,
                "bad_bytes": bad_bytes,
                "slow_bytes": slow_bytes,
                "affected_bytes": affected,
                "affected_ratio": (affected / allocated) if allocated else 0.0,
            }
        )
    impacts.sort(
        key=lambda item: (-item["affected_bytes"], -item["bad_bytes"], -item["size"], item["path"])
    )
    return impacts[:limit]


def _preset_for_scan(row, preset_key: str | None = None):
    if preset_key:
        from .presets import get_preset

        try:
            return get_preset(preset_key)
        except KeyError:
            pass
    config = {}
    try:
        config = json.loads(row["config_json"] or "{}")
    except (TypeError, ValueError):
        config = {}
    key = config.get("check_preset")
    if key:
        from .presets import get_preset

        try:
            return get_preset(key)
        except KeyError:
            pass
    return check_preset(bool(config.get("check_quick")))


def build_check_report(store, scan_id: int, preset_key: str | None = None) -> dict:
    """根据数据库中的单遍扫描记录汇总简化体检 JSON。"""
    row = store.get_scan(scan_id)
    if row is None:
        raise KeyError(f"扫描记录不存在: {scan_id}")
    stats = json.loads(row["stats_json"] or "{}")
    healthy = int(stats.get("healthy_bytes") or 0)
    slow = int(stats.get("slow_bytes") or 0)
    bad = int(stats.get("bad_bytes") or 0)
    rates = calculate_rates(healthy, slow, bad)
    conclusion = classify_check(healthy, slow, bad)
    next_step = NEXT_STEPS.get(
        conclusion,
        {
            "key": "incomplete",
            "title": "检查未完成，无法判断",
            "advice": "本次体检没有取得可判断的已检查字节，请重新运行体检。",
            "actions": ["确认设备已连接，并重新运行 resilientdisk check"],
        },
    )
    preset = _preset_for_scan(row, preset_key)
    top_files = _top_affected_files(store, scan_id, limit=5)
    complete = row["status"] == "done" and rates["checked_bytes"] > 0
    report = {
        "report_type": "check",
        "tool": {
            "name": "ResilientDisk",
            "version": __version__,
            "generated_at": now_iso(),
        },
        "scan": {
            "id": int(row["id"]),
            "target": row["target"],
            "target_kind": row["target_kind"],
            "label": row["label"],
            "fs_type": row["fs_type"],
            "total_bytes": int(row["total_bytes"] or 0),
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "status": row["status"],
            "error": row["error"],
        },
        "mode": {
            "key": preset.key,
            "label": preset.label,
            "command": preset.command,
            "quick": bool(preset.quick),
        },
        "complete": bool(complete),
        "conclusion": conclusion,
        "rates": rates,
        "thresholds": {
            "healthy_slow_rate_lt": HEALTHY_SLOW_RATE_LT,
            "attention_slow_rate_lte": ATTENTION_SLOW_RATE_LTE,
            "bad_bytes_zero": "无坏块",
        },
        "top_files": top_files,
        "next_step": next_step,
        "image_path": (
            json.loads(row["config_json"] or "{}").get("image_path")
            if row["config_json"]
            else None
        ),
        "notes": [
            "本报告是单遍只读体检的简化结论，不运行 Pass 2、inline surgical 或 surgical。",
            "健康率/慢块率/坏块率的分母是已检查字节（健康 + 慢块 + 坏块）；不同模式块大小、超时与慢块阈值不同。",
            "慢块仍可读；坏块字节为 0 时仍可能因慢块率超过 1% 而建议尽快备份。",
            "体检不是数据恢复证明；重要数据请先备份，任何情况下都不要写源设备或运行 chkdsk /f。",
        ],
    }
    return report


def check_report_paths(out_dir: str | Path, scan_id: int) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    return (
        out_dir / f"check-{int(scan_id)}-report.md",
        out_dir / f"check-{int(scan_id)}-report.json",
    )


def _md_cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_check_markdown(report: dict) -> str:
    scan = report["scan"]
    rates = report["rates"]
    step = report["next_step"]
    mode = report["mode"]
    lines = [
        f"# ResilientDisk 体检报告 #{scan['id']}",
        "",
        f"- 结论：**{report['conclusion']}**",
        f"- 目标：`{scan['target']}`（{scan['fs_type'] or '未知文件系统'} / {human_size(scan['total_bytes'])}）",
        f"- 体检模式：{mode['label']}（`{mode['key']}`）",
        f"- 状态：{scan['status']} / 已检查 {human_size(rates['checked_bytes'])}"
        + ("" if report["complete"] else " / ⚠️ 体检未完整完成，结论仅供参考"),
        f"- 开始/结束：{scan['started_at']} → {scan['finished_at'] or '未完成'}",
        "",
        "## 检查指标",
        "",
        "| 指标 | 比例 | 字节数 |",
        "|---|---|---|",
        f"| 健康率 | {rates['healthy_percent']:.3f}% | {human_size(rates['healthy_bytes'])} |",
        f"| 慢块率 | {rates['slow_percent']:.3f}% | {human_size(rates['slow_bytes'])} |",
        f"| 坏块率 | {rates['bad_percent']:.3f}% | {human_size(rates['bad_bytes'])} |",
        "",
        "> 比例分母为已检查字节（健康 + 慢块 + 坏块）。",
        "",
        "## 结论与下一步",
        "",
        f"**{report['conclusion']}** — {step['title']}",
        "",
        step["advice"],
        "",
    ]
    lines += [f"- {action}" for action in step["actions"]]
    lines += ["", "## Top 5 受影响文件", ""]
    if report["top_files"]:
        lines += [
            "| # | 文件 | 大小 | 坏块 | 慢块 | 受影响合计 | 占比 |",
            "|---|---|---|---|---|---|---|",
        ]
        for index, item in enumerate(report["top_files"][:5], 1):
            lines.append(
                f"| {index} | `{_md_cell(item['path'])}` | {human_size(item['size'])} | "
                f"{human_size(item['bad_bytes'])} | {human_size(item['slow_bytes'])} | "
                f"{human_size(item['affected_bytes'])} | {item['affected_ratio'] * 100:.1f}% |"
            )
    else:
        lines.append("未定位到受坏块/慢块影响的文件（可能是纯扇区扫描或没有文件映射）。")
    image_path = report.get("image_path")
    if image_path:
        lines += ["", f"- 同时创建的镜像：`{image_path}`"]
    lines += ["", "## 说明", ""]
    lines += [f"- {note}" for note in report["notes"]]
    return "\n".join(lines) + "\n"


def write_check_report(
    report: dict, out_dir: str | Path, scan_id: int | None = None
) -> dict[str, Path]:
    """写出简化 Markdown + JSON；不写 report.html 或完整 scan 报告。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sid = int(scan_id if scan_id is not None else report["scan"]["id"])
    md_path, json_path = check_report_paths(out_dir, sid)
    md_path.write_text(render_check_markdown(report), encoding="utf-8")
    json_path.write_text(to_json(report), encoding="utf-8")
    return {"markdown": md_path, "json": json_path}


def export_check_report(
    store, scan_id: int, out_dir: str | Path, preset_key: str | None = None
) -> tuple[dict, dict[str, Path]]:
    report = build_check_report(store, scan_id, preset_key=preset_key)
    return report, write_check_report(report, out_dir, scan_id)


__all__ = [
    "CONCLUSION_HEALTHY",
    "CONCLUSION_ATTENTION",
    "CONCLUSION_BACKUP",
    "HEALTHY_SLOW_RATE_LT",
    "ATTENTION_SLOW_RATE_LTE",
    "NEXT_STEPS",
    "calculate_rates",
    "classify_check",
    "build_check_report",
    "render_check_markdown",
    "check_report_paths",
    "write_check_report",
    "export_check_report",
]
