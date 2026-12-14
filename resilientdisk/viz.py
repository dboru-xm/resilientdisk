"""自包含 HTML 可视化：一维条带视图 + 二维文件-块关系图 + 坏块区域表。

不依赖任何网络资源与前端框架，单个 HTML 文件即可离线打开。
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from . import __version__
from .report import collect
from .scan import REGION_SKIP
from .store import Store
from .util import human_size, merge_intervals, now_iso

# 页面配色（与 JS 中的取色保持一致）
COLOR_SCANNED = "#047857"
COLOR_PENDING = "#1f2937"
COLOR_SKIPPED = "#7c2d12"
COLOR_SLOW = "#f59e0b"
COLOR_BAD = "#ef4444"


def _scan_ranges(store: Store, scan_id: int, total: int, status: str):
    """从扫描计划与断点游标推导：已扫描 / 待扫描 / 跳过 的区间。"""
    row = store.get_scan(scan_id)
    plan = store.load_plan(scan_id) if row else []
    coverage: list[tuple[int, int]] = []
    pending: list[tuple[int, int]] = []
    skipped: list[tuple[int, int]] = []
    if not plan:
        if status == "done":
            coverage = [(0, total)]
        else:
            pending = [(0, total)]
        return coverage, pending, skipped
    resume_region = int(row["resume_region"] or 0)
    resume_offset = int(row["resume_offset"] or 0)
    for start, end, kind, _label, index in plan:
        if kind == REGION_SKIP:
            skipped.append((start, end))
            continue
        if status == "done" or index < resume_region:
            coverage.append((start, end))
        elif index == resume_region:
            if resume_offset > start:
                coverage.append((start, min(resume_offset, end)))
            if resume_offset < end:
                pending.append((max(resume_offset, start), end))
        else:
            pending.append((start, end))
    if resume_offset <= 0 and resume_region == 0 and status != "done":
        pending = [(s, e) for s, e in pending if e > s]
    return merge_intervals(coverage), merge_intervals(pending), merge_intervals(skipped)


def build_payload(store: Store, scan_id: int, gap: int = 0, max_files: int = 80, max_bad: int = 20_000) -> dict:
    data = collect(store, scan_id, gap=gap, max_files=max_files * 4)
    row = store.get_scan(scan_id)
    total = int(row["total_bytes"] or 0)
    status = row["status"] or ""
    coverage, pending, skipped = _scan_ranges(store, scan_id, total, status)
    # 完成的扫描没有待扫描区，可以按视图像素级分辨率合并以控制 HTML 体积；
    # 未完成的扫描保留精确断点边界，避免把“未扫描”误画成“已扫描”。
    if status == "done":
        downsample_gap = max(1, total // 4000)
        coverage = merge_intervals(coverage, gap=downsample_gap)
        skipped = merge_intervals(skipped, gap=downsample_gap)

    files = sorted(data["files"], key=lambda item: (-item["bad_bytes"], -item["size"]))[:max_files]
    file_rows = [
        [file["path"], file["size"], file["bad_bytes"], [[s, e] for s, e in file["runs"]]] for file in files
    ]
    bad = [
        [block["start"], block["end"], block["duration_ms"], block["attempts"], block["error"], block["label"]]
        for block in data["bad_blocks"]
        if block["state"] == "bad"
    ][:max_bad]
    slow = [
        [block["start"], block["end"], block["duration_ms"], block["attempts"], block["error"], block["label"]]
        for block in data["bad_blocks"]
        if block["state"] == "slow"
    ][:max_bad]
    clusters = [
        [cluster["start"], cluster["end"], cluster["blocks"], cluster["slow_blocks"], cluster["files"]]
        for cluster in data["clusters"]
    ]
    return {
        "scan": data["scan"],
        "stats": data["stats"],
        "summary": data["summary"],
        "total": total,
        "sector": data["scan"]["sector_size"],
        "coverage": [list(item) for item in coverage],
        "pending": [list(item) for item in pending],
        "skipped": [list(item) for item in skipped],
        "bad": bad,
        "slow": slow,
        "clusters": clusters,
        "files": file_rows,
        "fileTotal": data["summary"]["files_total"],
        "warnings": data["warnings"],
        "notes": data["boundary_notes"],
        "generated": now_iso(),
    }


def _json_for_script(value) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _cards(scan: dict, summary: dict, stats: dict, status_text: str) -> str:
    rescued = int(stats.get("rescued_bytes") or 0)
    surgical = int(stats.get("surgical_recovered_bytes") or 0)
    inline = int(stats.get("inline_surgical_recovered_bytes") or 0)
    sub_parts = [f"补扫 {human_size(rescued)}", f"定点 {human_size(surgical)}"]
    if inline > 0:
        sub_parts.append(f"内联 {human_size(inline)}")
    items = [
        ("容量", human_size(scan["total_bytes"]), ""),
        ("文件系统", scan["fs_type"] or "未知", ""),
        ("状态", status_text, ""),
        ("已读取", human_size(stats.get("scanned_bytes")), ""),
        ("健康", human_size(stats.get("healthy_bytes")), ""),
        ("缓慢", human_size(stats.get("slow_bytes")), ""),
        ("不可读", human_size(summary.get("bad_bytes")), ""),
        (
            "深度找回合计",
            human_size(rescued + surgical + inline),
            " / ".join(sub_parts),
        ),
        *(
            [("内联找回", human_size(inline), "")]
            if inline > 0
            else []
        ),
        ("坏块/慢块区域", f"{summary['cluster_count']} 个", ""),
        ("受影响文件", f"{summary['files_affected']} / {summary['files_total']}", ""),
    ]
    return "\n".join(
        f'<div class="card"><span class="k">{html.escape(k)}</span>'
        f'<span class="v">{html.escape(str(v))}</span>'
        + (f'<span class="sub">{html.escape(sub)}</span>' if sub else "")
        + "</div>"
        for k, v, sub in items
    )


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{TITLE}}</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: #060b16; color: #e2e8f0;
    font: 14px/1.5 "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
  }
  .wrap { max-width: 1240px; margin: 0 auto; padding: 26px 20px 60px; }
  header h1 { margin: 0 0 6px; font-size: 22px; letter-spacing: .5px; }
  header .sub { color: #94a3b8; font-size: 13px; word-break: break-all; }
  .badge {
    display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px;
    background: #1e293b; color: #cbd5e1; margin-left: 6px;
  }
  .badge.done { background: #064e3b; color: #6ee7b7; }
  .badge.running, .badge.paused, .badge.device_lost { background: #78350f; color: #fcd34d; }
  .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(148px, 1fr)); gap: 10px; margin: 20px 0 8px; }
  .card { background: #0f172a; border: 1px solid #1e293b; border-radius: 10px; padding: 10px 12px; }
  .card .k { display: block; color: #94a3b8; font-size: 12px; }
  .card .v { display: block; font-size: 17px; font-weight: 600; margin-top: 2px; }
  .card .sub { display: block; color: #94a3b8; font-size: 11px; margin-top: 2px; }
  section { margin-top: 28px; }
  h2 { font-size: 16px; margin: 0 0 10px; font-weight: 600; }
  h2 small { color: #64748b; font-weight: 400; margin-left: 8px; }
  .viz-wrap { position: relative; background: #0b1220; border: 1px solid #1e293b; border-radius: 12px; padding: 10px 12px 12px; }
  canvas { display: block; width: 100%; border-radius: 8px; cursor: crosshair; }
  canvas.dragging { cursor: grabbing; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
  button {
    background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 7px;
    padding: 5px 11px; font-size: 12px; cursor: pointer;
  }
  button:hover { background: #273449; }
  .range { color: #94a3b8; font-size: 12px; margin-left: auto; font-variant-numeric: tabular-nums; }
  .filter {
    flex: 1 1 260px; max-width: 380px; background: #0b1220; color: #e2e8f0;
    border: 1px solid #334155; border-radius: 7px; padding: 6px 10px; font-size: 12.5px;
  }
  .filter::placeholder { color: #64748b; }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; color: #94a3b8; font-size: 12px; margin-top: 10px; }
  .legend i { display: inline-block; width: 11px; height: 11px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }
  #tip, #mapTip {
    position: absolute; display: none; pointer-events: none; z-index: 20; max-width: 340px;
    background: rgba(2, 6, 23, .96); border: 1px solid #334155; border-radius: 8px;
    padding: 8px 10px; font-size: 12px; line-height: 1.55; box-shadow: 0 8px 24px rgba(0,0,0,.5);
  }
  #tip b { color: #fbbf24; }
  .table-wrap { max-height: 420px; overflow: auto; border: 1px solid #1e293b; border-radius: 10px; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid #16202f; vertical-align: top; }
  th { position: sticky; top: 0; background: #0f172a; color: #94a3b8; font-weight: 500; z-index: 1; }
  tbody tr { cursor: pointer; }
  tbody tr:hover { background: #111c2e; }
  tbody tr.sel { background: #1c2a3f; }
  td.path { font-family: Consolas, "Cascadia Mono", monospace; word-break: break-all; }
  td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .notes { color: #94a3b8; font-size: 12.5px; }
  .hint { color: #94a3b8; font-size: 12.5px; margin: -2px 0 10px; }
  .notes li { margin-bottom: 4px; }
  .warn { background: #2a1a06; border: 1px solid #78350f; border-radius: 10px; padding: 10px 14px; color: #fcd34d; font-size: 12.5px; }
  .warn ul { margin: 6px 0 0; padding-left: 18px; }
  #fileInfo { color: #94a3b8; font-size: 12.5px; margin-bottom: 8px; min-height: 18px; }
  footer { margin-top: 34px; color: #475569; font-size: 12px; border-top: 1px solid #1e293b; padding-top: 14px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>ResilientDisk 扫描报告 <span class="badge {{STATUS_CLASS}}">#{{SCAN_ID}} · {{STATUS_TEXT}}</span></h1>
    <div class="sub">{{TARGET}}<br>{{SUBTITLE}}</div>
  </header>

  <div class="cards">{{CARDS}}</div>

  <section>
    <h2>一维条带视图 <small>横轴为字节偏移，滚轮缩放、拖动平移</small></h2>
    <div class="viz-wrap" id="stripWrap">
      <div class="toolbar">
        <button id="zoomIn">放大</button>
        <button id="zoomOut">缩小</button>
        <button id="resetView">重置</button>
        <button id="focusBad">聚焦坏块</button>
        <span class="range" id="rangeLabel"></span>
      </div>
      <canvas id="strip" height="170"></canvas>
      <div class="legend">
        <span><i style="background:{{COLOR_PENDING}}"></i>未扫描</span>
        <span><i style="background:{{COLOR_SCANNED}}"></i>已扫描</span>
        <span><i style="background:{{COLOR_SKIPPED}}"></i>跳过(黑名单)</span>
        <span><i style="background:{{COLOR_SLOW}}"></i>慢块</span>
        <span><i style="background:{{COLOR_BAD}}"></i>坏块</span>
      </div>
      <div id="tip"></div>
    </div>
  </section>

  <section>
    <h2>二维文件-块关系 <small>每行一个文件，红色竖带为坏块穿透</small></h2>
    <div class="viz-wrap" id="mapWrap">
      <div class="toolbar">
        <input id="filter" class="filter" type="search" placeholder="按路径过滤文件">
        <span class="range" id="fileCount"></span>
      </div>
      <div id="fileInfo">悬停或点击文件行查看详情</div>
      <canvas id="map"></canvas>
      <div id="mapTip" class="tip"></div>
    </div>
  </section>

  <section>
    <h2>文件影响 <small>按坏块字节排序，最多显示 {{MAX_FILES}} 个</small></h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>文件</th><th>大小</th><th>坏块</th><th>占比</th></tr></thead>
        <tbody id="fileBody"></tbody>
      </table>
    </div>
  </section>

  <section>
    <h2>坏块/慢块区域 ({{CLUSTER_COUNT}})</h2>
    <p class="hint">4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象</p>
    <div class="table-wrap">
      <table>
        <thead><tr><th>#</th><th>起始</th><th>结束</th><th>大小</th><th>坏块</th><th>慢块</th><th>涉及文件</th></tr></thead>
        <tbody>{{CLUSTER_ROWS}}</tbody>
      </table>
    </div>
  </section>

  {{WARNINGS}}

  {{ACCOUNTING}}

  <section>
    <h2>边界声明</h2>
    <ul class="notes">{{NOTES}}</ul>
  </section>

  <footer>
    ResilientDisk {{VERSION}} · 生成于 {{GENERATED}} · 只读扫描，不写入源设备 · 报告与数据仅保存在本地
  </footer>
</div>

<script>
const D = {{DATA}};
(function () {
  "use strict";
  const total = Math.max(1, D.total || 1);
  const sector = D.sector || 512;
  const view = { start: 0, end: total };
  const strip = document.getElementById("strip");
  const map = document.getElementById("map");
  const tip = document.getElementById("tip");
  const mapTip = document.getElementById("mapTip");
  const fileInfo = document.getElementById("fileInfo");
  const fileBody = document.getElementById("fileBody");
  const rangeLabel = document.getElementById("rangeLabel");
  const filterInput = document.getElementById("filter");
  const fileCount = document.getElementById("fileCount");
  let visible = D.files.slice();
  let selected = -1;
  let hoverRow = -1;
  let mapRowH = 10;
  let mapTop = 14;

  function fmt(n) {
    if (n === null || n === undefined) return "—";
    n = Number(n);
    const abs = Math.abs(n);
    if (abs < 1024) return n + " B";
    const units = ["KB", "MB", "GB", "TB", "PB"];
    let value = abs, index = -1;
    do { value /= 1024; index++; } while (value >= 1024 && index < units.length - 1);
    const text = value >= 100 ? value.toFixed(0) : value >= 10 ? value.toFixed(1) : value.toFixed(2);
    return (n < 0 ? "-" : "") + text + " " + units[index];
  }
  function lba(offset) {
    return Math.floor(offset / sector).toLocaleString("zh-CN");
  }
  function span() { return Math.max(1, view.end - view.start); }
  function px(v, width) { return (v - view.start) / span() * width; }
  function offsetAt(x, width) {
    const ratio = Math.max(0, Math.min(width, x)) / width;
    return view.start + ratio * span();
  }
  function lookup(list, value) {
    let lo = 0, hi = list.length - 1, found = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (list[mid][0] <= value) { found = list[mid]; lo = mid + 1; }
      else { hi = mid - 1; }
    }
    return found && found[1] >= value ? found : null;
  }
  function ctxOf(canvas, height) {
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(320, canvas.clientWidth || canvas.parentNode.clientWidth || 800);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx: ctx, width: width, height: height };
  }
  function drawRanges(ctx, list, y, h, color, width) {
    ctx.fillStyle = color;
    for (let i = 0; i < list.length; i++) {
      const item = list[i];
      if (item[1] < view.start || item[0] > view.end) continue;
      const x1 = px(item[0], width);
      const x2 = px(item[1], width);
      ctx.fillRect(x1, y, Math.max(0.8, x2 - x1), h);
    }
  }

  function drawStrip() {
    const height = 170;
    const out = ctxOf(strip, height);
    const ctx = out.ctx, width = out.width;
    const top = 30, bottom = height - 26, band = bottom - top;
    ctx.fillStyle = "#0b1220"; ctx.fillRect(0, 0, width, height);
    ctx.fillStyle = "#0f172a"; ctx.fillRect(0, top, width, band);
    drawRanges(ctx, D.pending, top, band, "#1f2937", width);
    drawRanges(ctx, D.coverage, top, band, "{{COLOR_SCANNED}}", width);
    drawRanges(ctx, D.skipped, top, band, "{{COLOR_SKIPPED}}", width);
    drawRanges(ctx, D.slow, top, band, "{{COLOR_SLOW}}", width);
    drawRanges(ctx, D.bad, top, band, "{{COLOR_BAD}}", width);

    ctx.strokeStyle = "#334155"; ctx.lineWidth = 1;
    ctx.strokeRect(0.5, top + 0.5, width - 1, band - 1);
    ctx.fillStyle = "#64748b"; ctx.font = "11px system-ui, sans-serif"; ctx.textBaseline = "top";
    for (let i = 0; i <= 5; i++) {
      const ratio = i / 5;
      const x = ratio * width;
      const value = view.start + ratio * span();
      ctx.fillRect(x, top - 4, 1, 4);
      const label = fmt(value);
      ctx.fillText(label, Math.min(width - 56, Math.max(0, x - 18)), top - 20);
    }
    ctx.fillStyle = "#475569";
    ctx.fillText("0%", 2, bottom + 6);
    ctx.fillText("100%", width - 30, bottom + 6);
  }

  function drawMap() {
    const files = visible;
    const count = files.length;
    mapRowH = count ? Math.max(4, Math.min(16, Math.floor(520 / count))) : 10;
    const height = Math.max(150, mapTop + count * mapRowH + 14);
    const out = ctxOf(map, height);
    const ctx = out.ctx, width = out.width;
    ctx.fillStyle = "#0b1220"; ctx.fillRect(0, 0, width, height);
    ctx.fillStyle = "#0f172a"; ctx.fillRect(0, mapTop, width, height - mapTop);

    for (let i = 0; i < count; i++) {
      const y = mapTop + i * mapRowH;
      const runs = files[i][3];
      if (i === selected) ctx.fillStyle = "#fbbf24";
      else if (i === hoverRow) ctx.fillStyle = "#7dd3fc";
      else ctx.fillStyle = "#0ea5e9";
      for (let r = 0; r < runs.length; r++) {
        const run = runs[r];
        if (run[1] < view.start || run[0] > view.end) continue;
        const x1 = px(run[0], width), x2 = px(run[1], width);
        ctx.fillRect(x1, y + 0.5, Math.max(0.8, x2 - x1), Math.max(1, mapRowH - 1.5));
      }
    }

    for (let i = 0; i < D.bad.length; i++) {
      const block = D.bad[i];
      if (block[1] < view.start || block[0] > view.end) continue;
      const x1 = px(block[0], width), x2 = px(block[1], width);
      ctx.fillStyle = "rgba(239,68,68,0.26)";
      ctx.fillRect(x1, mapTop, Math.max(1, x2 - x1), height - mapTop);
      ctx.fillStyle = "#ef4444";
      ctx.fillRect(x1, mapTop - 4, Math.max(1, x2 - x1), 3);
    }
    for (let i = 0; i < D.slow.length; i++) {
      const block = D.slow[i];
      if (block[1] < view.start || block[0] > view.end) continue;
      const x1 = px(block[0], width), x2 = px(block[1], width);
      ctx.fillStyle = "rgba(245,158,11,0.18)";
      ctx.fillRect(x1, mapTop, Math.max(1, x2 - x1), height - mapTop);
    }

    if (selected >= 0 && files[selected]) {
      const y = mapTop + selected * mapRowH;
      ctx.strokeStyle = "#fbbf24"; ctx.lineWidth = 1;
      ctx.strokeRect(0.5, y + 0.5, width - 1, Math.max(2, mapRowH - 1));
      const text = files[selected][0];
      ctx.font = "11px Consolas, monospace"; ctx.textBaseline = "middle";
      const w = Math.min(ctx.measureText(text).width + 10, width - 8);
      ctx.fillStyle = "rgba(2,6,23,0.88)";
      ctx.fillRect(3, y, w, Math.max(2, mapRowH));
      ctx.fillStyle = "#fbbf24";
      ctx.fillText(text, 7, y + mapRowH / 2, w - 8);
    }
  }

  function updateRange() {
    rangeLabel.textContent = fmt(view.start) + " – " + fmt(view.end) + " · LBA " + lba(view.start) + " – " + lba(view.end);
  }

  function render() {
    drawStrip();
    drawMap();
    updateRange();
  }

  function setView(start, end) {
    let width = Math.min(total, Math.max(4096, end - start));
    if (width >= total) { view.start = 0; view.end = total; }
    else {
      let s = Math.max(0, Math.min(total - width, start));
      view.start = s; view.end = s + width;
    }
    render();
  }

  function zoom(factor, center) {
    const current = span();
    let width = Math.max(4096, Math.min(total, current / factor));
    let start = center - (center - view.start) * (width / current);
    setView(start, start + width);
  }

  function showTip(target, contents, ev) {
    const host = target.parentNode.getBoundingClientRect();
    target.innerHTML = contents;
    target.style.display = "block";
    target.style.left = Math.min(host.width - 300, Math.max(8, ev.clientX - host.left + 14)) + "px";
    target.style.top = Math.max(8, ev.clientY - host.top + 14) + "px";
  }

  function hideTip(target) { target.style.display = "none"; }

  function stateAt(value) {
    const bad = lookup(D.bad, value);
    if (bad) return { label: "坏块", cls: "#ef4444", block: bad };
    const slow = lookup(D.slow, value);
    if (slow) return { label: "慢块", cls: "#f59e0b", block: slow };
    if (lookup(D.skipped, value)) return { label: "跳过(黑名单)", cls: "#7c2d12" };
    if (lookup(D.coverage, value)) return { label: "已扫描", cls: "#047857" };
    return { label: "未扫描", cls: "#334155" };
  }

  strip.addEventListener("mousemove", function (ev) {
    const rect = strip.getBoundingClientRect();
    const value = offsetAt(ev.clientX - rect.left, rect.width);
    const state = stateAt(value);
    let text = "<b>" + fmt(value) + "</b> · LBA " + lba(value) + "<br>状态：" + state.label;
    if (state.block) {
      text += "<br>区间 " + fmt(state.block[0]) + " – " + fmt(state.block[1])
        + "<br>耗时 " + state.block[2] + " ms · 尝试 " + state.block[3] + " 次"
        + (state.block[5] ? "<br>文件：" + escapeHtml(state.block[5]) : "")
        + (state.block[4] ? "<br><span style='color:#f87171'>" + escapeHtml(state.block[4]) + "</span>" : "");
    }
    showTip(tip, text, ev);
  });
  strip.addEventListener("mouseleave", function () { hideTip(tip); });

  map.addEventListener("mousemove", function (ev) {
    const rect = map.getBoundingClientRect();
    const y = ev.clientY - rect.top;
    const index = Math.floor((y - mapTop) / mapRowH);
    const file = visible[index];
    if (!file) { hideTip(mapTip); fileInfo.textContent = "悬停或点击文件行查看详情"; return; }
    if (index !== hoverRow) { hoverRow = index; drawMap(); }
    const ratio = file[1] ? (file[2] / file[1] * 100).toFixed(1) : "0.0";
    fileInfo.innerHTML = "<b style='color:#fbbf24'>" + escapeHtml(file[0]) + "</b> · "
      + fmt(file[1]) + " · 坏块 " + fmt(file[2]) + " (" + ratio + "%) · " + file[3].length + " 个区间";
    showTip(mapTip, "<b>" + fmt(file[1]) + "</b> · 坏块 " + fmt(file[2])
      + "<br>" + escapeHtml(file[0]), ev);
  });
  map.addEventListener("mouseleave", function () {
    hoverRow = -1; hideTip(mapTip); drawMap();
  });
  map.addEventListener("click", function (ev) {
    const rect = map.getBoundingClientRect();
    const index = Math.floor((ev.clientY - rect.top - mapTop) / mapRowH);
    if (visible[index]) select(index);
  });

  function escapeHtml(text) {
    return String(text).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function select(index) {
    selected = index;
    const rows = fileBody.querySelectorAll("tr");
    rows.forEach(function (row, i) { row.classList.toggle("sel", i === index); });
    render();
    const file = visible[index];
    if (file) {
      fileInfo.innerHTML = "<b style='color:#fbbf24'>" + escapeHtml(file[0]) + "</b> · 大小 " + fmt(file[1])
        + " · 坏块 " + fmt(file[2]) + " · 区间 " + file[3].length + " 个";
    }
  }

  function attachNavigation(canvas) {
    let dragging = false, dragSpan = 1, startX = 0, startView = 0;
    canvas.addEventListener("wheel", function (ev) {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      zoom(ev.deltaY < 0 ? 1.4 : 1 / 1.4, offsetAt(ev.clientX - rect.left, rect.width));
    }, { passive: false });
    canvas.addEventListener("mousedown", function (ev) {
      dragging = true; dragSpan = span(); startX = ev.clientX; startView = view.start;
      canvas.classList.add("dragging");
    });
    window.addEventListener("mousemove", function (ev) {
      if (!dragging) return;
      const rect = canvas.getBoundingClientRect();
      const delta = (ev.clientX - startX) / Math.max(1, rect.width) * dragSpan;
      setView(startView - delta, startView - delta + dragSpan);
    });
    window.addEventListener("mouseup", function () {
      dragging = false;
      canvas.classList.remove("dragging");
    });
  }

  document.getElementById("zoomIn").addEventListener("click", function () { zoom(1.6, (view.start + view.end) / 2); });
  document.getElementById("zoomOut").addEventListener("click", function () { zoom(1 / 1.6, (view.start + view.end) / 2); });
  document.getElementById("resetView").addEventListener("click", function () { setView(0, total); });
  document.getElementById("focusBad").addEventListener("click", function () {
    const blocks = D.bad.concat(D.slow);
    if (!blocks.length) return;
    let start = Infinity, end = -Infinity;
    blocks.forEach(function (block) { start = Math.min(start, block[0]); end = Math.max(end, block[1]); });
    const pad = Math.max((end - start) * 0.12, 4096);
    setView(Math.max(0, start - pad), Math.min(total, end + pad));
  });

  function rebuildTable() {
    fileBody.innerHTML = "";
    visible.forEach(function (file, index) {
      const row = document.createElement("tr");
      row.innerHTML = "<td class='path'></td><td class='num'></td><td class='num'></td><td class='num'></td>";
      row.children[0].textContent = file[0];
      row.children[1].textContent = fmt(file[1]);
      row.children[2].textContent = file[2] ? fmt(file[2]) : "—";
      row.children[3].textContent = file[1] ? (file[2] / file[1] * 100).toFixed(1) + "%" : "—";
      row.addEventListener("click", function () { select(index); });
      fileBody.appendChild(row);
    });
    if (fileCount) fileCount.textContent = "显示 " + visible.length + " / " + D.files.length + " 个文件";
  }

  if (filterInput) {
    filterInput.addEventListener("input", function () {
      const query = filterInput.value.trim().toLowerCase();
      visible = query ? D.files.filter(function (file) { return file[0].toLowerCase().indexOf(query) >= 0; }) : D.files.slice();
      selected = -1;
      rebuildTable();
      render();
    });
  }
  rebuildTable();

  attachNavigation(strip);
  attachNavigation(map);
  window.addEventListener("resize", render);
  render();
})();
</script>
</body>
</html>
"""


def render_html(store: Store, scan_id: int, gap: int = 0, max_files: int = 80) -> str:
    data = build_payload(store, scan_id, gap=gap, max_files=max_files)
    scan = data["scan"]
    status = scan["status"]
    status_text = {
        "done": "扫描完成",
        "running": "扫描中",
        "paused": "已暂停",
        "device_lost": "设备掉线",
        "aborted": "已中止",
    }.get(status, status)
    cluster_rows = []
    for index, cluster in enumerate(data["clusters"], 1):
        files = " / ".join(html.escape(path) for path in cluster[4][:4]) or "—"
        if len(cluster[4]) > 4:
            files += f" … 另 {len(cluster[4]) - 4} 个"
        cluster_rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                index,
                human_size(cluster[0]),
                human_size(cluster[1]),
                human_size(cluster[1] - cluster[0]),
                cluster[2],
                cluster[3],
                files,
            )
        )
    subtitle_parts = [
        f"扫描 #{scan['id']}",
        f"扇区 {scan['sector_size']} B",
        f"簇 {human_size(scan['cluster_size'])}" if scan["cluster_size"] else "",
        scan["started_at"],
    ]
    warnings_html = ""
    if data["warnings"]:
        items = "".join(f"<li>{html.escape(text)}</li>" for text in data["warnings"])
        warnings_html = f"<div class='warn'><b>解析提示</b><ul>{items}</ul></div>"
    notes = "\n".join(f"<li>{html.escape(text)}</li>" for text in data["notes"])
    stats_payload = data["stats"]
    rescued = int(stats_payload.get("rescued_bytes") or 0)
    surgical = int(stats_payload.get("surgical_recovered_bytes") or 0)
    inline = int(stats_payload.get("inline_surgical_recovered_bytes") or 0)
    accounting_items = [
        "<code>rescued_bytes</code>（Pass 2 自动补扫）：第一轮逃逸区间进入补扫队列后，"
        "第一轮结束自动按 4K 补扫找回的字节。",
        "<code>surgical_recovered_bytes</code>（显式 surgical 4K 定点回扫）："
        "用户显式执行 <code>surgical</code> 命令对 <code>bad_blocks</code> 重扫找回的字节。",
        "<code>inline_surgical_recovered_bytes</code>（V1.2.0 内联 4K 降级）："
        "扫描期间 512K 块失败且三态健康检查确认设备在线时，仅对该块临时降级到 4K 找回的字节。",
        "三类找回独立记账、互不包含，也不重复计入；"
        f"深度找回合计 = {human_size(rescued)} + {human_size(surgical)} + {human_size(inline)}"
        f" = <b>{human_size(rescued + surgical + inline)}</b>。",
    ]
    accounting_html = (
        '<section>\n    <h2>统计口径</h2>\n    <ul class="notes">'
        + "".join(f"<li>{item}</li>" for item in accounting_items)
        + "</ul>\n  </section>"
    )
    title = f"ResilientDisk 报告 #{scan['id']} · {scan['fs_type'] or '未知文件系统'}"
    page = (
        TEMPLATE.replace("{{TITLE}}", html.escape(title))
        .replace("{{STATUS_CLASS}}", status)
        .replace("{{STATUS_TEXT}}", status_text)
        .replace("{{SCAN_ID}}", str(scan["id"]))
        .replace("{{TARGET}}", html.escape(str(scan["target"])))
        .replace("{{SUBTITLE}}", " · ".join(html.escape(part) for part in subtitle_parts if part))
        .replace("{{CARDS}}", _cards(scan, data["summary"], data["stats"], status_text))
        .replace("{{MAX_FILES}}", str(max_files))
        .replace("{{CLUSTER_COUNT}}", str(len(data["clusters"])))
        .replace("{{CLUSTER_ROWS}}", "".join(cluster_rows) or "<tr><td colspan='7'>未发现坏块区域</td></tr>")
        .replace("{{WARNINGS}}", warnings_html)
        .replace("{{ACCOUNTING}}", accounting_html)
        .replace("{{NOTES}}", notes)
        .replace("{{VERSION}}", __version__)
        .replace("{{GENERATED}}", data["generated"])
        .replace("{{COLOR_SCANNED}}", COLOR_SCANNED)
        .replace("{{COLOR_PENDING}}", COLOR_PENDING)
        .replace("{{COLOR_SKIPPED}}", COLOR_SKIPPED)
        .replace("{{COLOR_SLOW}}", COLOR_SLOW)
        .replace("{{COLOR_BAD}}", COLOR_BAD)
        .replace("{{DATA}}", _json_for_script(data))
    )
    return page


def write_html(store: Store, scan_id: int, path: str | Path, gap: int = 0, max_files: int = 80) -> Path:
    page = render_html(store, scan_id, gap=gap, max_files=max_files)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    return path
