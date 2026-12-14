"""镜像完整性自检（``resilientdisk verify``，V1.2.0）。

本模块只打开 **镜像文件**（普通文件 IO），不导入/不调用任何物理设备读取器；
用于离线确认镜像本身是否自洽：

* 计算镜像 SHA-256；
* 抽检文件系统元数据锚点（BPB / FAT 表 / MFT 等）；
* 抽检“先判坏后找回”的 4K 区间，确认不是全零。

结果写入 ``scans.verify_json``，同时输出 Markdown / JSON 报告。
"""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

from . import __version__
from .store import Store
from .util import human_size, merge_intervals, now_iso, to_json

SAMPLE_SIZE = 4096


def compute_sha256(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """计算文件 SHA-256（仅读镜像文件，不碰设备）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(max(1, int(chunk_size)))
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# 常见别名，便于调用方/测试使用。
sha256_file = compute_sha256


def _u16(data: bytes, offset: int) -> int:
    if offset + 2 > len(data):
        return 0
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        return 0
    return struct.unpack_from("<I", data, offset)[0]


def _u64(data: bytes, offset: int) -> int:
    if offset + 8 > len(data):
        return 0
    return struct.unpack_from("<Q", data, offset)[0]


def _valid_bps(value: int) -> bool:
    return value in (512, 1024, 2048, 4096)


def metadata_targets(
    boot: bytes,
    fs_type: str,
    sector_size: int,
    cluster_size: int,
    image_size: int,
) -> list[dict]:
    """根据引导扇区与文件系统类型，给出要抽检的元数据偏移。

    解析失败/字段不合理时只返回可安全抽检的引导扇区，绝不抛异常、不误报。
    """
    size = max(0, int(image_size))
    targets: list[dict] = []
    seen: set[int] = set()

    def add(kind: str, label: str, offset: int, length: int) -> None:
        offset = int(offset)
        length = int(length)
        if offset < 0 or length <= 0 or offset >= size:
            return
        length = min(length, size - offset)
        if length <= 0 or offset in seen:
            return
        seen.add(offset)
        targets.append(
            {"kind": kind, "label": label, "offset": offset, "length": length}
        )

    if size > 0:
        add("bpb", "引导扇区 / BPB", 0, min(512, size))

    fs = str(fs_type or "").strip().lower()
    bps_boot = _u16(boot, 0x0B)
    bps = bps_boot if _valid_bps(bps_boot) else int(sector_size or 512)
    if not _valid_bps(bps):
        bps = 512

    if fs == "ntfs" or (not fs and boot[3:11] == b"NTFS    "):
        spc = boot[0x0D] if len(boot) > 0x0D else 0
        cluster = int(cluster_size or 0) or (bps * max(1, spc))
        mft_lcn = _u64(boot, 0x30)
        mftmirr_lcn = _u64(boot, 0x38)
        if cluster > 0:
            for lcn, kind, label in (
                (mft_lcn, "mft", "MFT（$MFT 记录区）"),
                (mftmirr_lcn, "mft_mirror", "MFTMirr（$MFT 镜像）"),
            ):
                if lcn and lcn * cluster < size:
                    add(kind, label, lcn * cluster, max(4096, cluster))
        return targets

    if fs == "exfat" or (not fs and boot[3:11] == b"EXFAT   "):
        bps_shift = boot[108] if len(boot) > 108 else 0
        spc_shift = boot[109] if len(boot) > 109 else 0
        if 9 <= bps_shift <= 12:
            bps = 1 << bps_shift
        spc = 1 << spc_shift if spc_shift <= 25 else 1
        fat_offset_sectors = _u32(boot, 0x50)
        fat_length_sectors = _u32(boot, 0x54)
        heap_offset_sectors = _u32(boot, 0x58)
        root_cluster = _u32(boot, 0x60)
        if fat_offset_sectors and fat_length_sectors:
            add(
                "fat", "FAT 表（exFAT）",
                fat_offset_sectors * bps,
                min(SAMPLE_SIZE, fat_length_sectors * bps),
            )
        if heap_offset_sectors and root_cluster >= 2:
            cluster_bytes = max(1, bps * spc)
            root_offset = (heap_offset_sectors + (root_cluster - 2) * spc) * bps
            add("rootdir", "根目录簇（exFAT）", root_offset, cluster_bytes)
        return targets

    if fs in ("fat32", "fat", "fat16", "fat12") or (
        not fs and boot[0x52:0x5A] == b"FAT32   "
    ):
        spc = boot[0x0D] if len(boot) > 0x0D else 0
        reserved = _u16(boot, 0x0E)
        num_fats = boot[0x10] if len(boot) > 0x10 else 0
        fat_sectors = _u32(boot, 0x24) or _u16(boot, 0x16)
        if reserved and num_fats and fat_sectors:
            fat_bytes = fat_sectors * bps
            for index in range(min(2, int(num_fats))):
                offset = reserved * bps + index * fat_bytes
                if offset < size:
                    add(
                        "fat", f"FAT{index + 1} 表",
                        offset, min(SAMPLE_SIZE, fat_bytes),
                    )
        # FAT32 根目录簇号在 BPB_RootClus（0x2C），从数据区起点换算。
        if fs == "fat32" and reserved and num_fats and fat_sectors:
            root_cluster = _u32(boot, 0x2C)
            cluster_bytes = bps * max(1, int(spc or 0))
            if root_cluster >= 2:
                data_offset = (reserved + num_fats * fat_sectors) * bps
                root_offset = data_offset + (root_cluster - 2) * cluster_bytes
                add("rootdir", "根目录簇（FAT32）", root_offset, cluster_bytes)
        return targets

    return targets


def _subtract_intervals(intervals, blockers) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    blockers = merge_intervals(blockers)
    for start, end in intervals:
        pieces = [(int(start), int(end))]
        for b_start, b_end in blockers:
            next_pieces: list[tuple[int, int]] = []
            for p_start, p_end in pieces:
                if b_end <= p_start or b_start >= p_end:
                    next_pieces.append((p_start, p_end))
                    continue
                if p_start < b_start:
                    next_pieces.append((p_start, b_start))
                if b_end < p_end:
                    next_pieces.append((b_end, p_end))
            pieces = next_pieces
            if not pieces:
                break
        result.extend(pieces)
    return merge_intervals(result)


def collect_recovered_intervals(
    store: Store, scan_id: int, image_size: int
) -> list[tuple[int, int]]:
    """收集“先判坏后找回”的区间。

    优先使用 V1.2.0 新增的 ``recovered_ranges`` 历史表；旧数据库/旧记录
    没有该表的数据时，退回用 ``rescan_queue`` / ``surgical_queue`` 的
    ``recovered_bytes > 0`` 任务区间，再减去当前仍为 bad 的 ``bad_blocks``。
    """
    size = max(0, int(image_size))
    intervals: list[tuple[int, int]] = []
    for row in store.recovered_ranges(scan_id):
        start, end = max(0, int(row["start"])), min(size, int(row["end"]))
        if end > start:
            intervals.append((start, end))
    for job in list(store.rescan_jobs(scan_id)) + list(store.surgical_jobs(scan_id)):
        if int(job["recovered_bytes"] or 0) <= 0:
            continue
        start, end = max(0, int(job["start"])), min(size, int(job["end"]))
        if end > start:
            intervals.append((start, end))
    merged = merge_intervals(intervals)
    bad = [
        (int(row["start"]), int(row["end"]))
        for row in store.bad_blocks(scan_id, state="bad")
    ]
    if bad:
        merged = _subtract_intervals(merged, bad)
    return [(s, e) for s, e in merged if e > s]


def sample_recovered_offsets(
    intervals, sample_count: int = 32, chunk_size: int = SAMPLE_SIZE
) -> list[tuple[int, int]]:
    """从找回区间里均匀选出最多 ``sample_count`` 个 4K 对齐块。"""
    limit = max(0, int(sample_count))
    if limit <= 0:
        return []
    chunk_size = max(1, int(chunk_size))
    merged = merge_intervals(intervals)
    chunks: list[tuple[int, int]] = []  # (first_aligned_offset, chunk_count)
    total = 0
    for start, end in merged:
        aligned = ((max(0, int(start)) + chunk_size - 1) // chunk_size) * chunk_size
        count = max(0, (int(end) - aligned) // chunk_size)
        if count > 0:
            chunks.append((aligned, count))
            total += count
    if total <= 0:
        # 非 4K 对齐的极小找回区间：退化为按区间起点取 min(4K, 长度) 的样本。
        fallback = []
        for start, end in merged:
            if end > start:
                fallback.append((int(start), min(chunk_size, int(end) - int(start))))
            if len(fallback) >= limit:
                break
        return fallback
    count = min(limit, total)
    samples: list[tuple[int, int]] = []
    if count == 1:
        indices = [0]
    else:
        indices = [i * (total - 1) // (count - 1) for i in range(count)]
    for global_index in indices:
        seen = 0
        for aligned, n in chunks:
            if global_index < seen + n:
                offset = aligned + (global_index - seen) * chunk_size
                samples.append((offset, chunk_size))
                break
            seen += n
    return samples


def verify_image(
    store: Store,
    scan_id: int,
    image_path: str | Path,
    sample_count: int = 32,
) -> dict:
    """对镜像做只读自检，返回结果 dict（不修改数据库）。"""
    row = store.get_scan(int(scan_id))
    if row is None:
        raise KeyError(f"扫描记录不存在: {scan_id}")
    path = Path(image_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"镜像不存在: {path}")
    scan_id = int(row["id"])
    total_bytes = int(row["total_bytes"] or 0)
    warnings: list[str] = []
    metadata_samples: list[dict] = []
    recovered_samples: list[dict] = []
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        image_size = os.fstat(handle.fileno()).st_size
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
        handle.seek(0)
        boot = handle.read(min(4096, image_size))
        targets = metadata_targets(
            boot,
            row["fs_type"] or "",
            int(row["sector_size"] or 512),
            int(row["cluster_size"] or 0),
            image_size,
        )
        for index, target in enumerate(targets, 1):
            offset, length = int(target["offset"]), int(target["length"])
            handle.seek(offset)
            data = handle.read(length)
            readable = len(data) == length and length > 0
            nonzero = bool(data) and any(data)
            metadata_samples.append(
                {
                    "index": index,
                    "kind": target["kind"],
                    "label": target["label"],
                    "offset": offset,
                    "length": length,
                    "readable": readable,
                    "nonzero": nonzero,
                    "all_zero": readable and not nonzero,
                    # 元数据区块可能合法地包含全零（未使用的 FAT/MFT 记录），
                    # 因此这里只把“能否读取”作为通过条件，避免误报。
                    "ok": readable,
                    "error": "" if readable else "超出镜像范围或短读",
                }
            )
        if metadata_samples and metadata_samples[0]["all_zero"]:
            warnings.append("引导扇区（偏移 0）抽检为全零，请确认镜像文件是否完整或是否为原始数据镜像。")

        intervals = collect_recovered_intervals(store, scan_id, image_size)
        wanted = sample_recovered_offsets(intervals, sample_count)
        for index, (offset, length) in enumerate(wanted, 1):
            handle.seek(offset)
            data = handle.read(length)
            readable = len(data) == length and length > 0
            nonzero = bool(data) and any(data)
            recovered_samples.append(
                {
                    "index": index,
                    "offset": int(offset),
                    "length": int(length),
                    "readable": readable,
                    "nonzero": nonzero,
                    "all_zero": readable and not nonzero,
                    "ok": readable and nonzero,
                    "error": "" if readable else "超出镜像范围或短读",
                }
            )

    size_matches = total_bytes <= 0 or image_size == total_bytes
    if not size_matches:
        warnings.append(
            f"镜像大小 {human_size(image_size)} 与扫描记录容量 {human_size(total_bytes)} 不一致。"
        )
    if not intervals:
        warnings.append("没有可定位的“先判坏后找回”区间（尚未执行 Pass 2 / surgical / inline 降级，或旧记录无历史）。")
    metadata_unreadable = sum(1 for item in metadata_samples if not item["ok"])
    recovered_unreadable = sum(
        1 for item in recovered_samples if not item["readable"]
    )
    recovered_zero = sum(1 for item in recovered_samples if item["all_zero"])
    recovered_ok = sum(1 for item in recovered_samples if item["ok"])
    metadata_ok = sum(1 for item in metadata_samples if item["ok"])
    ok = bool(
        size_matches
        and metadata_unreadable == 0
        and recovered_unreadable == 0
        and recovered_zero == 0
    )
    return {
        "tool": {"name": "ResilientDisk", "version": __version__, "generated_at": now_iso()},
        "scan_id": scan_id,
        "image": str(path),
        "image_size": int(image_size),
        "expected_bytes": total_bytes,
        "size_matches": bool(size_matches),
        "sha256": digest.hexdigest(),
        "sample_count": int(sample_count),
        "metadata_samples": metadata_samples,
        "recovered_samples": recovered_samples,
        "summary": {
            "ok": ok,
            "metadata_samples": len(metadata_samples),
            "metadata_ok": metadata_ok,
            "metadata_failed": len(metadata_samples) - metadata_ok,
            "recovered_intervals": len(intervals),
            "recovered_samples": len(recovered_samples),
            "recovered_ok": recovered_ok,
            "recovered_zero": recovered_zero,
            "recovered_failed": len(recovered_samples) - recovered_ok,
        },
        "ok": ok,
        "warnings": warnings,
    }


def report_paths(output: str | Path, scan_id: int) -> tuple[Path, Path]:
    """把 ``--output`` 解释为文件基名或目录，返回 (json_path, md_path)。"""
    path = Path(output).expanduser()
    suffix = path.suffix.lower()
    if suffix == ".json":
        return path, path.with_suffix(".md")
    if suffix == ".md":
        return path.with_suffix(".json"), path
    return (
        path / f"scan-{int(scan_id)}-verify.json",
        path / f"scan-{int(scan_id)}-verify.md",
    )


def render_markdown(result: dict) -> str:
    scan_id = result.get("scan_id")
    summary = result.get("summary") or {}
    lines = [
        f"# ResilientDisk 镜像完整性自检 #{scan_id}",
        "",
        f"- 镜像：`{result.get('image', '')}`",
        f"- 镜像大小：{human_size(result.get('image_size', 0))}（{result.get('image_size', 0)} 字节）",
        f"- 结论：{'✅ 通过' if result.get('ok') else '❌ 未通过'}",
        f"- 生成时间：{(result.get('tool') or {}).get('generated_at', '')}",
        "",
        "## SHA-256",
        "",
        f"`{result.get('sha256', '')}`",
        "",
        "## 元数据抽检",
        "",
    ]
    if result.get("metadata_samples"):
        lines += [
            "| # | 类型 | 位置 | 偏移 | 长度 | 可读 | 非全零 | 结果 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for item in result["metadata_samples"]:
            lines.append(
                f"| {item.get('index')} | {item.get('kind')} | {item.get('label')} | "
                f"{item.get('offset')} | {item.get('length')} | "
                f"{'是' if item.get('readable') else '否'} | "
                f"{'是' if item.get('nonzero') else '否'} | "
                f"{'通过' if item.get('ok') else '失败'} |"
            )
    else:
        lines.append("没有可抽检的元数据锚点。")
    lines += ["", "## “先判坏后找回”的 4K 区间抽检", ""]
    if result.get("recovered_samples"):
        lines += [
            "| # | 偏移 | 长度 | 可读 | 非全零 | 结果 |",
            "|---|---|---|---|---|---|",
        ]
        for item in result["recovered_samples"]:
            lines.append(
                f"| {item.get('index')} | {item.get('offset')} | {item.get('length')} | "
                f"{'是' if item.get('readable') else '否'} | "
                f"{'否（全零）' if item.get('all_zero') else ('是' if item.get('nonzero') else '否')} | "
                f"{'通过' if item.get('ok') else '失败'} |"
            )
    else:
        lines.append("没有可抽检的找回区间。")
    lines += [
        "",
        "## 汇总",
        "",
        f"- 元数据样本：{summary.get('metadata_ok', 0)} / {summary.get('metadata_samples', 0)} 通过",
        f"- 找回区间样本：{summary.get('recovered_ok', 0)} / {summary.get('recovered_samples', 0)} 通过"
        f"（全零 {summary.get('recovered_zero', 0)}）",
        f"- 整体结论：{'通过' if result.get('ok') else '未通过'}",
    ]
    if result.get("warnings"):
        lines += ["", "## 提示", ""]
        lines += [f"- {item}" for item in result["warnings"]]
    lines += [
        "",
        "## 说明",
        "",
        "- `verify` 只读取镜像文件（普通文件 IO），**不打开任何物理设备**，不会写入源设备。",
        "- 元数据抽检确认关键偏移可读并记录是否非全零；未使用的 FAT/MFT 记录可能合法地为全零，"
        "因此只有不可读才判失败。",
        "- “先判坏后找回”的 4K 样本若为全零，说明找回数据可疑，结论为未通过。",
        "",
    ]
    return "\n".join(lines)


def write_reports(result: dict, output: str | Path, scan_id: int | None = None) -> dict[str, Path]:
    scan_id = int(result.get("scan_id") if scan_id is None else scan_id)
    json_path, md_path = report_paths(output, scan_id)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(to_json(result), encoding="utf-8")
    md_path.write_text(render_markdown(result), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}
