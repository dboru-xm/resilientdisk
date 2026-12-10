"""演示脚本：合成 NTFS 镜像 + 故障注入，跑两轮扫描并生成可视化/报告/趋势。

用法（在项目根目录）:
    python tools/demo.py
输出:
    demo/report-scan1.html   第一轮可视化（含坏块/慢块）
    demo/report-scan2.html   第二轮可视化
    demo/scan1/              第一轮 JSON/CSV/Markdown 报告
    demo/trend.txt           两轮坏块趋势对比
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from resilientdisk.cluster import cluster_blocks  # noqa: E402
from resilientdisk.fs import build_file_map  # noqa: E402
from resilientdisk.readers import FileReader  # noqa: E402
from resilientdisk.report import export_all  # noqa: E402
from resilientdisk.scan import ScanConfig, ScanEngine, build_plan  # noqa: E402
from resilientdisk.store import Store  # noqa: E402
from resilientdisk.synth import FaultyReader, build_ntfs_image  # noqa: E402
from resilientdisk.trend import compare_clusters, format_trend  # noqa: E402
from resilientdisk.util import IntervalSet, human_size, now_iso  # noqa: E402
from resilientdisk.viz import write_html  # noqa: E402

CLUSTER = 4096
EXTRA_FILES = [
    ("录音-2026-11-30 采访.wav", 100, 48),
    ("录音-2026-12-01 会议.wav", 150, 32),
    ("视频-生日.mp4", 200, 64),
    ("照片-IMG_0001.JPG", 270, 8),
    ("照片-IMG_0002.JPG", 280, 8),
    ("文档-合同.pdf", 300, 4),
    ("文档-笔记.txt", 320, 1),
    ("备份-archive.zip", 340, 40),
    ("备份-old-backup.zip", 400, 20),
]


def run_scan(store: Store, image: str, label: str, bad, slow) -> int:
    with FileReader(image) as reader:
        size = reader.size
        filemap = build_file_map(reader, 0, size)
        sector = reader.sector_size
    config = ScanConfig(
        block_size=CLUSTER,
        retries=2,
        retry_delay_s=0.01,
        slow_ms=5,
        checkpoint_s=0,
    )
    plan = build_plan(filemap, IntervalSet(), size, config)
    scan_id = store.create_scan(
        target=image,
        target_kind="image",
        label=label,
        fs_type=filemap.fs_type,
        sector_size=sector,
        cluster_size=filemap.cluster_size,
        total_bytes=size,
        config=config.to_dict(),
    )
    store.save_plan(scan_id, plan.to_rows())
    store.save_files(scan_id, filemap.entries, risky=plan.risky_paths)
    store.merge_stats(
        scan_id,
        {"warnings": filemap.warnings, "fs_stats": filemap.stats, "started_at": now_iso()},
    )
    reader = FaultyReader(FileReader(image), bad_ranges=bad, slow_ranges=slow)
    stats = ScanEngine(reader, store, scan_id, config).run(plan)
    reader.close()
    print(
        f"扫描 #{scan_id} {label}: 已读 {human_size(stats['scanned_bytes'])}，"
        f"坏块 {human_size(stats['bad_bytes'])}，慢块 {human_size(stats['slow_bytes'])}"
    )
    return scan_id


def main() -> int:
    out = ROOT / "demo"
    out.mkdir(exist_ok=True)
    image = str(out / "demo-ntfs.img")
    build_ntfs_image(
        image,
        cluster_size=CLUSTER,
        total_clusters=512,
        extra_files=[(name, lcn, count, count * CLUSTER) for name, lcn, count in EXTRA_FILES],
    )
    db = out / "demo.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db) + suffix)
        if candidate.exists():
            candidate.unlink()
    store = Store(db)
    scan1 = run_scan(
        store,
        image,
        "首轮",
        bad=[(150 * CLUSTER, 151 * CLUSTER)],
        slow=[(320 * CLUSTER, 321 * CLUSTER)],
    )
    scan2 = run_scan(
        store,
        image,
        "复扫",
        bad=[(150 * CLUSTER, 152 * CLUSTER), (280 * CLUSTER, 281 * CLUSTER)],
        slow=[],
    )

    write_html(store, scan1, out / "report-scan1.html", max_files=60)
    write_html(store, scan2, out / "report-scan2.html", max_files=60)
    outputs = export_all(store, scan1, out / "scan1")
    clusters1 = cluster_blocks(
        [(b["start"], b["end"], "bad") for b in store.bad_blocks(scan1, state="bad")]
    )
    clusters2 = cluster_blocks(
        [(b["start"], b["end"], "bad") for b in store.bad_blocks(scan2, state="bad")]
    )
    trend = compare_clusters(clusters1, clusters2)
    (out / "trend.txt").write_text(format_trend(trend) + "\n", encoding="utf-8")
    store.close()

    print("\n生成文件:")
    print(f"  {out / 'report-scan1.html'}")
    print(f"  {out / 'report-scan2.html'}")
    print(f"  {out / 'trend.txt'}")
    for path in outputs.values():
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
