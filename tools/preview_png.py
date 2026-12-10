"""把扫描结果渲染成静态 PNG 预览（不依赖浏览器，用于 README 截图/快速检查）。

用法:
    python tools/preview_png.py 1 --out docs/preview.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from resilientdisk.store import Store  # noqa: E402
from resilientdisk.util import human_size  # noqa: E402
from resilientdisk.viz import build_payload  # noqa: E402

BG = "#060b16"
PANEL = "#0f172a"
TEXT = "#e2e8f0"
MUTED = "#94a3b8"
COVER = "#047857"
SKIP = "#7c2d12"
SLOW = "#f59e0b"
BAD = "#ef4444"
FILE = "#0ea5e9"


def _rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def _font(size: int):
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "arial.ttf"):
        path = Path("C:/Windows/Fonts") / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def render(payload: dict, out: Path, width: int = 1280, height: int = 640) -> Path:
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    title = _font(22)
    body = _font(14)
    small = _font(12)
    margin = 40
    inner = width - margin * 2
    total = max(1, payload["total"])

    def x(offset: float) -> float:
        return margin + offset / total * inner

    scan = payload["scan"]
    summary = payload["summary"]
    draw.text((margin, 26), f"ResilientDisk 扫描报告 #{scan['id']}", font=title, fill=TEXT)
    subtitle = (
        f"{scan['fs_type']} · 容量 {human_size(total)} · 已读 {human_size(payload['stats'].get('scanned_bytes'))}"
        f" · 坏块 {human_size(summary['bad_bytes'])} · 慢块 {human_size(summary['slow_bytes'])}"
        f" · 坏块区域 {summary['cluster_count']} · 受影响文件 {summary['files_affected']}"
    )
    draw.text((margin, 58), subtitle, font=small, fill=MUTED)

    # 一维条带
    top, strip_h = 100, 96
    draw.text((margin, 74), "一维条带视图（LBA 线性映射）", font=body, fill=TEXT)
    draw.rectangle([margin, top, margin + inner, top + strip_h], fill=PANEL)

    def band(items, color, alpha=255):
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for item in items:
            start, end = item[0], item[1]
            if end < 0 or start > total:
                continue
            x1, x2 = x(start), x(end)
            od.rectangle([x1, top, max(x1 + 1, x2), top + strip_h], fill=_rgb(color) + (alpha,))
        image.alpha_composite(overlay) if image.mode == "RGBA" else image.paste(
            Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB"), (0, 0)
        )

    band(payload["coverage"], COVER)
    band(payload["skipped"], SKIP)
    band(payload["slow"], SLOW)
    band(payload["bad"], BAD)
    draw.rectangle([margin, top, margin + inner, top + strip_h], outline="#334155")

    # 刻度
    for i in range(6):
        pos = margin + inner * i / 5
        draw.line([pos, top + strip_h, pos, top + strip_h + 5], fill="#475569")
        label = human_size(total * i / 5)
        draw.text((pos, top + strip_h + 8), label, font=small, fill=MUTED)

    # 二维文件-块关系
    map_top = 250
    draw.text((margin, 226), "二维文件-块关系（红色竖带 = 坏块穿透）", font=body, fill=TEXT)
    files = payload["files"]
    rows = max(1, len(files))
    row_h = max(6, min(22, (height - map_top - 110) // rows))
    draw.rectangle([margin, map_top, margin + inner, map_top + row_h * rows], fill=PANEL)
    for index, file in enumerate(files):
        y = map_top + index * row_h
        for run in file[3]:
            x1, x2 = x(run[0]), x(run[1])
            draw.rectangle([x1, y + 1, max(x1 + 1, x2), y + row_h - 1], fill=FILE)

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for block in payload["bad"]:
        x1, x2 = x(block[0]), x(block[1])
        od.rectangle([x1, map_top, max(x1 + 1, x2), map_top + row_h * rows], fill=_rgb(BAD) + (70,))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.text(
        (margin, map_top + row_h * rows + 12),
        "文件行按坏块字节排序，前 %d 个；未显示的文件可在 HTML 报告中交互查看" % len(files),
        font=small,
        fill=MUTED,
    )

    # 图例
    legend_y = min(height - 26, map_top + row_h * rows + 64)
    items = [("已扫描", COVER), ("跳过(黑名单)", SKIP), ("慢块", SLOW), ("坏块", BAD), ("文件区间", FILE)]
    offset = margin
    for label, color in items:
        draw.rectangle([offset, legend_y, offset + 12, legend_y + 12], fill=color)
        draw.text((offset + 18, legend_y - 1), label, font=small, fill=MUTED)
        offset += 18 + draw.textlength(label, font=small) + 26

    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="把扫描结果渲染为 PNG 预览")
    parser.add_argument("scan_id", type=int)
    parser.add_argument("--db", help="SQLite 路径")
    parser.add_argument("--out", default=str(ROOT / "docs" / "preview.png"))
    args = parser.parse_args()
    store = Store(args.db)
    if store.get_scan(args.scan_id) is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        return 2
    payload = build_payload(store, args.scan_id, max_files=18)
    path = render(payload, Path(args.out))
    store.close()
    print(f"已生成: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
