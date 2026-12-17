"""V1.4.0：CLI 共享 helper（输出/进度/防呆/reset/日志/路径）与可变全局状态。

``cli.py`` 作为兼容 façade 通过模块级转发暴露这里的可读写状态：
``_LAST_SCAN_ID``、``_LAST_REPORT_DIR``、``_GHOST_LETTER_HINT_SHOWN``、
``_MOUNTVOL_SCRUB_DONE``、``_LEGACY_DB_HINT_SHOWN``。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__
from . import check as check_report
from . import config_merge
from . import device_watch
from . import eventlog
from . import presets as mode_presets
from . import remap as drive_remap
from . import reset as usbreset
from . import verify as image_verify
from . import winio
from .paths import DataRootError, PathResolver
from .cluster import cluster_blocks
from .fs import build_file_map, probe
from .fs.partition import read_partitions
from .image import ImageError, ImageWriter, check_image_target
from .readers import BlockReader, FileReader, OffsetReader, Win32Reader
from .report import collect, export_all
from .scan import (
    REGION_LABELS,
    DeviceLost,
    Plan,
    Region,
    ScanConfig,
    ScanEngine,
    ScanStopped,
    build_plan,
    describe_plan,
    reopen_reader,
    reopen_target,
)
from .store import Store, default_db_path, row_dict, row_get
from .surgical import (
    SurgicalConfig,
    SurgicalFilterError,
    SurgicalRunner,
    cumulative_fields as surgical_cumulative_fields,
    load_file_runs as surgical_load_file_runs,
)
from .surgical import format_summary as format_surgical_summary
from .trend import compare_clusters, format_trend
from .util import IntervalSet, human_size, iso_time, now_iso, parse_size, to_json
from .viz import write_html


# --------------------------------------------------------------------------
# 可变全局状态（cli.* 读写入口由 cli.py façade 转发到本模块）
# --------------------------------------------------------------------------
_LAST_SCAN_ID: int | None = None
_LAST_REPORT_DIR: Path | None = None
_LEGACY_DB_HINT_SHOWN = False
_GHOST_LETTER_HINT_SHOWN = False
_MOUNTVOL_SCRUB_DONE = False


# --------------------------------------------------------------------------
# 以下为原 cli.py 共享 helper（纯机械迁移，行为不变）
# --------------------------------------------------------------------------
STATUS_TEXT = {
    "done": "完成",
    "running": "进行中",
    "paused": "已暂停",
    "device_lost": "设备掉线",
    "aborted": "已中止",
}


LARGE_TARGET_BYTES = 128 << 30


DEFAULT_RESET_FAIL_LIMIT = 1


def _paths(args=None) -> PathResolver:
    """本次命令的统一路径解析器（main 解析一次后缓存到 ``args._paths``）。"""
    cached = getattr(args, "_paths", None) if args is not None else None
    if isinstance(cached, PathResolver):
        return cached
    return PathResolver.resolve(args)


def _maybe_hint_legacy_db(args) -> None:
    """默认/当前新位置无 DB 而旧 AppData DB 存在时提示一次；绝不自动迁移。"""
    global _LEGACY_DB_HINT_SHOWN
    if _LEGACY_DB_HINT_SHOWN:
        return
    text = _paths(args).legacy_db_hint_text()
    if text:
        _LEGACY_DB_HINT_SHOWN = True
        print(text, file=sys.stderr)


def _start_event_log(args, source_letter: str | None = None):
    """按统一数据根目录启动日志；若日志目录在源盘上则本次不写日志（不静默回退）。

    根目录可写性已在 main 入口检查；这里只负责“日志不写回源卷”的防呆。
    """
    paths = _paths(args)
    if source_letter:
        source = str(source_letter).rstrip(":").upper()
        drive = paths.logs_dir.drive.rstrip("\\/:").upper()
        if drive and drive == source:
            print(
                f"警告: 日志目录 {paths.logs_dir} 位于正在抢救的源盘 {source}: 上，"
                f"本次不写日志；请用 --data-dir 指定其他磁盘上的可写目录。",
                file=sys.stderr,
            )
            return None
    return eventlog.start(path=paths.logs_dir)


def _table(headers: list[str], rows: list[list], widths: list[int] | None = None) -> str:
    widths = widths or []
    cells = [headers] + [[str(cell) for cell in row] for row in rows]
    if not widths:
        widths = [max(len(str(row[i])) for row in cells) for i in range(len(headers))]
    lines = []
    for index, row in enumerate(cells):
        parts = []
        for i, cell in enumerate(row):
            text = str(cell)
            if i < len(widths):
                pad = widths[i] - _display_width(text)
                parts.append(text + " " * max(0, pad))
            else:
                parts.append(text)
        lines.append("  ".join(parts).rstrip())
        if index == 0:
            lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    return "\n".join(lines)


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


class ProgressPrinter:
    def __init__(self) -> None:
        self.tty = sys.stderr.isatty()
        self.last = 0.0
        self.last_percent = -1

    def __call__(self, info: dict) -> None:
        now = time.monotonic()
        percent = float(info.get("percent") or 0)
        if now - self.last < 0.25 and percent < 100:
            return
        self.last = now
        eta = info.get("eta_s") or 0
        if eta >= 3600:
            eta_text = f"{int(eta // 3600)}时{int(eta % 3600 // 60)}分"
        elif eta:
            eta_text = f"{int(eta // 60)}分{int(eta % 60)}秒"
        else:
            eta_text = "--"
        rate = info.get("rate_bps") or 0
        instant = info.get("instant_bps") or 0
        pass_no = int(info.get("pass") or 1)
        if pass_no == 3:
            cumulative_done = info.get("cumulative_done_bytes")
            if cumulative_done is None:
                cumulative_done = info.get("done_bytes")
            cumulative_total = info.get("cumulative_total_bytes")
            if cumulative_total is None:
                cumulative_total = info.get("planned_bytes")
            session_done = info.get("session_done_bytes")
            if session_done is None:
                session_done = info.get("done_bytes")
            line = (
                f"定点 {percent:5.1f}%  累计 {human_size(cumulative_done)}"
                f" / {human_size(cumulative_total)}"
                f"（本次 {human_size(session_done)}）"
                f"  本次均速 {human_size(rate)}/s"
            )
            if instant:
                line += f"  本次瞬时 {human_size(instant)}/s"
            line += (
                f"  本次剩余 {eta_text}（均速/ETA 按本次会话）"
                f"  找回(累计) {human_size(info.get('recovered_bytes'))}"
            )
            line += f"  仍坏 {human_size(info.get('surgical_bad_bytes'))}"
        elif pass_no == 2:
            line = (
                f"补扫 {percent:5.1f}%  已补扫 {human_size(info.get('done_bytes'))}"
                f" / {human_size(info.get('planned_bytes'))}"
                f"  均速 {human_size(rate)}/s"
            )
            if instant:
                line += f"  瞬时 {human_size(instant)}/s"
            line += f"  剩余 {eta_text}"
            rescued = info.get("rescued_bytes") or 0
            if rescued:
                line += f"  找回 {human_size(rescued)}"
            line += f"  确认坏块 {human_size(info.get('rescan_bad_bytes'))}"
        else:
            line = (
                f"{percent:5.1f}%  已处理 {human_size(info.get('done_bytes'))}"
                f" / {human_size(info.get('planned_bytes'))}"
                f"  均速 {human_size(rate)}/s"
            )
            if instant:
                line += f"  瞬时 {human_size(instant)}/s"
            line += f"  剩余 {eta_text}  坏块 {human_size(info.get('bad_bytes'))}"
            escaped = info.get("escaped_bytes") or 0
            if escaped:
                line += f"  逃逸 {human_size(escaped)}"
        image_written = info.get("image_written_bytes") or 0
        if image_written:
            line += f"  镜像 {human_size(image_written)}"
        label = info.get("label") or ""
        if label:
            line += f"  {label[-60:]}"
        if self.tty:
            sys.stderr.write("\r" + line[:240] + "\x1b[K")
            sys.stderr.flush()
        elif percent - self.last_percent >= 10 or percent >= 100:
            print(line, file=sys.stderr, flush=True)
            self.last_percent = percent

    def done(self) -> None:
        if self.tty:
            sys.stderr.write("\n")
            sys.stderr.flush()


def _map_progress(prefix: str):
    state = {"last": -1}

    def callback(fraction: float) -> None:
        percent = int(fraction * 100)
        if percent >= state["last"] + 5 or percent >= 100:
            state["last"] = percent
            sys.stderr.write(f"\r{prefix} {percent:3d}%")
            sys.stderr.flush()

    return callback


def _open_target(args) -> tuple[BlockReader, str, str, int, int]:
    """返回 (读取器, 目标类型, 原始目标, base, size)。"""
    if args.image:
        raw_path = str(Path(args.image).expanduser().resolve())
        reader: BlockReader = FileReader(raw_path)
        base = int(parse_size(args.fs_offset, 0) or 0)
        if base >= reader.size:
            raise SystemExit(f"偏移 {base} 超出镜像大小 {human_size(reader.size)}")
        size = int(parse_size(args.size, 0) or (reader.size - base))
        size = min(size, reader.size - base)
        if base or size < reader.size:
            reader = OffsetReader(reader, base, size)
        return reader, "image", raw_path, base, size

    if not winio.is_admin():
        raise PermissionError(
            "读取物理磁盘/卷需要管理员权限。请右键“以管理员身份运行”PowerShell 后重试。"
        )
    timeout = float(args.timeout)
    if args.device is not None:
        raw_path = f"\\\\.\\PhysicalDrive{int(args.device)}"
        raw_reader = Win32Reader(raw_path, timeout_s=timeout)
        base, size = 0, raw_reader.size
        if args.partition:
            partitions = read_partitions(raw_reader)
            if not partitions:
                raw_reader.close()
                raise SystemExit("该磁盘没有可识别的 MBR/GPT 分区表")
            index = int(args.partition) - 1
            if not 0 <= index < len(partitions):
                raw_reader.close()
                listing = "\n".join(f"  {i + 1}. {p.describe()}" for i, p in enumerate(partitions))
                raise SystemExit(f"分区序号超出范围，可用分区：\n{listing}")
            partition = partitions[index]
            base, size = partition.start, partition.size
        if base or size < raw_reader.size:
            raw_reader = OffsetReader(raw_reader, base, size)
        return raw_reader, "device", raw_path, base, size

    volume = str(args.volume).strip()
    letter = volume.rstrip("\\").rstrip(":")
    raw_path = volume if volume.startswith("\\\\") else f"\\\\.\\{letter}:"
    reader = Win32Reader(raw_path, timeout_s=timeout)
    if parse_size(args.size, 0):
        size = min(int(parse_size(args.size, 0)), reader.size)
        reader = OffsetReader(reader, 0, size)
        return reader, "volume", raw_path, 0, size
    return reader, "volume", raw_path, 0, reader.size


def _scan_config(args) -> ScanConfig:
    """解析扫描参数。

    `--make-image` 默认启用“极限温柔抢救”参数（零重试 / 3s 超时 / 1.5s 冷却 /
    4M 逃逸上限 / 512K 块）；任何显式命令行参数都会覆盖对应默认值。
    V1.3.4：字段级合并移到 ``config_merge.resolve_effective_config``，本函数只保留校验。
    """
    config = config_merge.resolve_effective_config(args, command="scan").config
    if config.block_size <= 0:
        raise SystemExit("--block-size 必须大于 0")
    if config.block_size > 64 << 20:
        raise SystemExit("--block-size 不能超过 64M")
    if config.timeout_s <= 0:
        raise SystemExit("--timeout 必须大于 0")
    if config.retries < 0:
        raise SystemExit("--retries 必须 >= 0（0 表示不重试）")
    if config.escape_after < 1:
        raise SystemExit("--escape-after 必须 >= 1")
    if config.lost_after < 1:
        raise SystemExit("--lost-after 必须 >= 1")
    if config.escape_step <= 0 or config.escape_max_step < config.escape_step:
        raise SystemExit("--escape-step / --escape-max-step 参数不合法")
    if config.probe_size < 512:
        raise SystemExit("--probe-size 不能小于 512")
    if config.forced_escape_step < 4096:
        raise SystemExit("--forced-escape-step 不能小于 4K")
    if config.escape_step > 256 << 20:
        raise SystemExit("--escape-step 不能超过 256M")
    if config.cooldown_s < 0:
        raise SystemExit("--cooldown 不能为负")
    if config.slow_ms <= 0:
        raise SystemExit("--slow-ms 必须大于 0")
    if config.rescan_step < 512:
        raise SystemExit("--rescan-step 不能小于 512")
    if config.rescan_timeout_s <= 0:
        raise SystemExit("--rescan-timeout 必须大于 0")
    if config.rescan_retries < 0:
        raise SystemExit("--rescan-retries 必须 >= 0")
    if config.inline_surgical_step < 512:
        raise SystemExit("--inline-surgical-step 不能小于 512")
    if config.inline_surgical_max_bytes < 0:
        raise SystemExit("--inline-surgical-max-bytes 不能为负")
    if config.inline_surgical_escape_after < 0:
        raise SystemExit("--inline-surgical-escape-after 必须 >= 0")
    if config.inline_surgical_fail_stop < 0:
        raise SystemExit("--inline-surgical-fail-stop 必须 >= 0")
    if config.inline_surgical_pause_every < 0:
        raise SystemExit("--inline-surgical-pause-every 必须 >= 0")
    if config.inline_surgical_pause_seconds < 0:
        raise SystemExit("--inline-surgical-pause-seconds 不能为负")
    return config


def _check_config(args) -> ScanConfig:
    """V1.3.0：体检参数（标准/快速共用 presets.py，强制单遍只读）。

    显式 `--block-size/--timeout/--slow-ms/--cooldown/--retries` 可覆盖预设；
    Pass 2、inline surgical、surgical 全部固定关闭，且不使用历史坏块黑名单。
    V1.3.4：字段级合并移到 ``config_merge.resolve_effective_config``，本函数只保留校验。
    """
    config = config_merge.resolve_effective_config(args, command="check").config
    if config.block_size <= 0 or config.block_size > 64 << 20:
        raise SystemExit("--block-size 必须在 1B~64M 之间")
    if config.timeout_s <= 0:
        raise SystemExit("--timeout 必须大于 0")
    if config.retries < 0:
        raise SystemExit("--retries 必须 >= 0")
    if config.slow_ms <= 0:
        raise SystemExit("--slow-ms 必须大于 0")
    if config.cooldown_s < 0:
        raise SystemExit("--cooldown 不能为负")
    return config


def _print_gentle_config(config: ScanConfig) -> None:
    if getattr(config, "gentle", False):
        print(
            "极限温柔模式: 不做健康位置回读 / "
            f"连续 {config.lost_after} 次失败强制卷健康检查 / "
            f"重试 {config.retries} 次 / 超时 {config.timeout_s:g}s / "
            f"失败冷却 {config.cooldown_s:g}s / "
            f"慢块阈值 {config.slow_ms}ms（冷却不计入耗时）/ "
            f"连续 {config.escape_after} 块失败转入逃逸 / "
            f"跳跃 {human_size(config.escape_step)}→{human_size(config.escape_max_step)} / "
            f"块 {human_size(config.block_size)}",
            file=sys.stderr,
        )
    if getattr(config, "rescan_enabled", True):
        print(
            f"第二轮回头补扫: 逃逸区间自动排队，"
            f"{human_size(config.rescan_step)} 步长 / {config.rescan_timeout_s:g}s 超时 / "
            f"不重试，健康数据回写镜像（若启用 --make-image）并修正坏块边界",
            file=sys.stderr,
        )
    if getattr(config, "inline_surgical", False):
        print(
            "内联 4K 降级（inline surgical）: 512K 读取失败且健康检查确认设备在线时，"
            f"仅对当前块按 {human_size(config.inline_surgical_step)} 重读；"
            f"单块上限 {human_size(config.inline_surgical_max_bytes) if config.inline_surgical_max_bytes else '不限'} / "
            f"连续 {config.inline_surgical_fail_stop} 个 4K 失败提前终止 / "
            f"连续 {config.inline_surgical_escape_after} 块降级后强制逃逸；"
            f"每成功读 {config.inline_surgical_pause_every} 个 4K 暂停 "
            f"{config.inline_surgical_pause_seconds:g}s（冷却不计入 IO 耗时）",
            file=sys.stderr,
        )


def _load_previous_blacklist(store: Store, target: str, args) -> IntervalSet:
    if getattr(args, "no_blacklist", False):
        return IntervalSet()
    scan_id = getattr(args, "blacklist", None)
    row = None
    if scan_id:
        row = store.get_scan(int(scan_id))
    else:
        row = store.latest_done_scan(target)
    if row is None:
        return IntervalSet()
    blocks = [(b["start"], b["end"]) for b in store.bad_blocks(int(row["id"]), state="bad")]
    if blocks:
        print(
            f"载入历史坏块黑名单: 扫描 #{row['id']}，{len(blocks)} 个坏块（{human_size(sum(e - s for s, e in blocks))}）",
            file=sys.stderr,
        )
    return IntervalSet(blocks)


def _plan_from_store(store: Store, row) -> Plan:
    regions = []
    for start, end, kind, label, index in store.load_plan(int(row["id"])):
        regions.append(Region(start, end, kind, label, index))
    stats = store.stats(int(row["id"]))
    return Plan(
        regions=regions,
        target_start=min((r.start for r in regions), default=0),
        target_end=max((r.end for r in regions), default=0),
        planned_bytes=sum(r.length for r in regions),
        skipped_bytes=int(stats.get("skipped_bytes") or 0),
        files_risky=int(stats.get("files_risky") or 0),
        files_skipped=int(stats.get("files_skipped") or 0),
        truncated=bool(stats.get("truncated")),
    )


def _generate_outputs(store: Store, scan_id: int, out_dir: Path, max_files: int = 80) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {}
    outputs["html"] = write_html(store, scan_id, out_dir / "report.html", max_files=max_files)
    outputs.update(export_all(store, scan_id, out_dir, formats=("json", "csv", "md")))
    return outputs


def _generate_check_outputs(
    store: Store, scan_id: int, out_dir: Path, preset_key: str | None = None
) -> tuple[dict, dict[str, Path]]:
    """V1.3.0：只生成简化体检 Markdown + JSON（不生成完整 scan 报告）。"""
    report, outputs = check_report.export_check_report(
        store, scan_id, out_dir, preset_key=preset_key
    )
    return report, outputs


def _run_final_surgical(
    reader,
    store: Store,
    scan_id: int,
    image_writer,
    *,
    pause_every: int = 64,
    pause_seconds: float = 1.0,
    timeout_s: float = 3.0,
    progress=None,
) -> tuple[dict, str, int]:
    """扫描/Pass 2 完成后的残余 4K 确认（仅 --final-surgical 开启）。

    复用现有 SurgicalRunner / surgical_queue；把残余坏块再过一遍 4K，
    可读的写回镜像并裁剪 bad_blocks。若中途掉盘/中断，已保存的 surgical_queue
    断点可继续由 ``resume`` 或 ``surgical <id>`` 消费，不新增 DB schema。
    """
    stats = store.stats(scan_id)
    if image_writer is None:
        return stats, "done", 0
    bad_rows = store.bad_blocks(scan_id, state="bad")
    if not bad_rows:
        eventlog.info(
            "FINAL_SURGICAL", "没有残余坏块，跳过最终 4K 确认",
            scan_id=scan_id,
        )
        return stats, "done", 0
    remaining = sum(int(row["end"]) - int(row["start"]) for row in bad_rows)
    print(
        f"\n最终 4K 确认回扫: 残余坏块 {human_size(remaining)}，"
        f"每成功读 {int(pause_every)} 个块暂停 {float(pause_seconds):g}s ...",
        file=sys.stderr,
    )
    eventlog.info(
        "FINAL_SURGICAL", "开始扫描完成后的残余 4K 确认回扫",
        scan_id=scan_id,
        remaining_bad_bytes=remaining,
        bad_rows=len(bad_rows),
        pause_every=max(0, int(pause_every)) or None,
        pause_seconds=max(0.0, float(pause_seconds)),
    )
    store.update_scan(scan_id, status="running", error="", finished_at="")
    config = SurgicalConfig(
        step=4096,
        timeout_s=max(0.5, min(3.0, float(timeout_s or 3.0))),
        retries=0,
        cooldown_s=0.0,
        checkpoint_s=1.0,
        pause_every=max(0, int(pause_every)),
        pause_seconds=max(0.0, float(pause_seconds)),
    )
    runner = SurgicalRunner(
        reader, store, scan_id, config, image=image_writer,
        progress=progress, label=f"最终 4K 确认 #{scan_id}",
    )
    try:
        stats = runner.run()
    except DeviceLost as exc:
        fresh = store.stats(scan_id)
        fresh["status"] = "device_lost"
        fresh["finished_at"] = ""
        fresh["final_surgical_complete"] = False
        store.merge_stats(scan_id, fresh)
        store.update_scan(scan_id, status="device_lost", error=str(exc))
        eventlog.warn(
            "FINAL_SURGICAL", "最终 4K 确认时设备掉线，已保存断点",
            scan_id=scan_id, error=str(exc),
        )
        print(f"\n⚠️ 最终 4K 确认时设备掉线: {exc}", file=sys.stderr)
        return fresh, "device_lost", 3
    except ScanStopped:
        fresh = store.stats(scan_id)
        fresh["status"] = "paused"
        fresh["finished_at"] = ""
        fresh["final_surgical_complete"] = False
        store.merge_stats(scan_id, fresh)
        store.update_scan(scan_id, status="paused", error="用户中断（最终 4K 确认）")
        eventlog.warn(
            "FINAL_SURGICAL", "最终 4K 确认被用户中断，已保存断点",
            scan_id=scan_id,
        )
        print("\n已中断，最终 4K 确认断点已保存。", file=sys.stderr)
        return fresh, "paused", 130

    finished = now_iso()
    stats["status"] = "done"
    stats["finished_at"] = finished
    stats["final_surgical_complete"] = True
    bad_summary = store.bad_summary(scan_id)
    stats["verified_bad_bytes"] = int(bad_summary.get("bad_bytes") or 0)
    store.update_scan(scan_id, status="done", finished_at=finished, error="")
    store.merge_stats(scan_id, stats)
    eventlog.info(
        "FINAL_SURGICAL", "残余 4K 确认完成",
        scan_id=scan_id,
        recovered_bytes=stats.get("surgical_recovered_bytes", 0),
        remaining_bad_bytes=bad_summary.get("bad_bytes", 0),
        jobs=stats.get("surgical_jobs", 0),
        done_jobs=stats.get("surgical_done_jobs", 0),
    )
    return stats, "done", 0


def _print_check_summary(report: dict, outputs: dict[str, Path] | None = None) -> None:
    scan = report["scan"]
    rates = report["rates"]
    print("")
    print(f"体检#{scan['id']} 结论: {report['conclusion']}")
    print(
        f"  健康率 {rates['healthy_percent']:.3f}% / "
        f"慢块率 {rates['slow_percent']:.3f}% / "
        f"坏块率（已验证） {rates['bad_percent']:.3f}%"
        f"（已验证已检查 {human_size(rates['checked_bytes'])}）"
    )
    escaped = int(report.get("escaped_unverified_bytes") or 0)
    if escaped > 0:
        print(
            f"  ⚠️ 逃逸未验证跳过 {human_size(escaped)}"
            "（不计入已检查字节与坏块率，也不是已确认坏块；请复查）"
        )
    if not report.get("complete"):
        print("  ⚠️ 体检未完整完成（设备掉线/暂停/中止），结论仅供参考，请重新运行体检")
    print(f"  下一步: {report['next_step']['advice']}")
    if report["top_files"]:
        print("  受影响文件 Top 5:")
        for index, item in enumerate(report["top_files"][:5], 1):
            print(
                f"    {index}. {item['path']}  "
                f"坏块 {human_size(item['bad_bytes'])} / "
                f"慢块 {human_size(item['slow_bytes'])}"
            )
    if outputs:
        for key, path in outputs.items():
            print(f"  {key:8s} {Path(path).resolve()}")


def _print_outputs(outputs: dict[str, Path], out_dir: Path | None = None) -> None:
    resolved = {key: Path(path).resolve() for key, path in outputs.items()}
    if out_dir is not None:
        print(f"  报告目录   {Path(out_dir).resolve()}")
    for key, path in resolved.items():
        print(f"  {key:10s} {path}")
    html_path = resolved.get("html")
    if html_path:
        print(f"\n用浏览器打开可视化报告: {html_path.as_uri()}")


def _timestamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def _new_report_dir(
    scan_id: int | None = None,
    prefix: str = "scan",
    paths: PathResolver | None = None,
) -> Path:
    resolver = paths or PathResolver.resolve()
    return resolver.new_report_dir(scan_id=scan_id, prefix=prefix, timestamp=_timestamp())


def _resolve_report_dir(args, config: dict | None = None, scan_id: int | None = None) -> Path:
    explicit = getattr(args, "output_dir", None) or getattr(args, "out", None)
    if explicit:
        return Path(explicit).expanduser().resolve()
    stored = (config or {}).get("report_dir")
    if stored:
        return Path(stored).expanduser().resolve()
    return _new_report_dir(scan_id, paths=_paths(args))


def _open_path(path: Path, args=None, label: str = "报告文件夹") -> None:
    """Windows 交互终端下自动打开文件夹/HTML；脚本、管道、测试中自动跳过。"""
    if args is not None and getattr(args, "no_open", False):
        return
    if os.environ.get("RESILIENTDISK_NO_OPEN"):
        return
    if os.name != "nt":
        return
    if not sys.stdout.isatty():
        return
    startfile = getattr(os, "startfile", None)
    if startfile is None:
        return
    try:
        startfile(str(path))
        print(f"\n已自动打开{label}: {path}")
    except OSError as exc:
        print(f"\n（自动打开失败：{exc}；请手动打开上面的路径）", file=sys.stderr)


def _can_prompt() -> bool:
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        return False


DEFAULT_MANUAL_WAIT_S = 600.0  # 10 分钟：无人值守/挂机时不要让程序永远卡在 input()


def _read_line_with_timeout(prompt: str, timeout_s: float) -> str | None:
    """读取一行；超时返回 None（后台线程是 daemon，不会阻止进程退出）。"""
    if timeout_s <= 0:
        try:
            return input(prompt)
        except EOFError:
            return None
    box: dict[str, str | None] = {}
    done = threading.Event()

    def read() -> None:
        try:
            box["value"] = input(prompt)
        except EOFError:
            box["value"] = None
        finally:
            done.set()

    thread = threading.Thread(target=read, name="resilientdisk-prompt", daemon=True)
    thread.start()
    if not done.wait(max(0.0, float(timeout_s))):
        return None
    return box.get("value")


def _manual_wait_seconds(args) -> float:
    try:
        value = getattr(args, "manual_wait", DEFAULT_MANUAL_WAIT_S)
        return max(0.0, float(DEFAULT_MANUAL_WAIT_S if value is None else value))
    except (TypeError, ValueError):
        return DEFAULT_MANUAL_WAIT_S


def _device_lost_prompt(
    scan_id: int | None = None,
    offset: int = 0,
    timeout_s: float = DEFAULT_MANUAL_WAIT_S,
    lba: int | None = None,
    pass_no: int = 1,
    letter: str | None = None,
) -> bool:
    """阻塞提示；返回 True 表示重试，False 表示退出。

    v1.0：默认最多等 10 分钟（``--manual-wait`` 可调，0 = 永久等待）。
    v1.0.1：明确提示“插拔后没有盘符要去磁盘管理手动分配”。濒死设备重新枚举后
    Windows 经常不自动分配盘符（或改成别的字母），只提示“按 Enter”会让用户
    反复按回车却始终打不开卷。
    """
    waiting = f"，{timeout_s / 60:g} 分钟内无操作将自动保存断点并退出" if timeout_s > 0 else ""
    print(
        f"\n⚠️ 设备已断开，请重新插拔，按 Enter 重试，输入 q 退出{waiting}",
        file=sys.stderr,
    )
    if scan_id is not None:
        print(f"   扫描 #{scan_id} 的断点已保存（偏移 {human_size(offset)}）", file=sys.stderr)
    letter_hint = f"（建议保持原盘符 {letter}:）" if letter else ""
    print(
        f"⚠️ 若插拔后未自动分配盘符，请打开【磁盘管理】手动为设备分配盘符{letter_hint}，"
        f"然后按 Enter 继续。",
        file=sys.stderr,
    )
    print("   （Win+X → 磁盘管理；右键磁盘 → 更改驱动器号和路径 → 添加）", file=sys.stderr)
    _print_ghost_letter_hint()
    deadline = time.monotonic() + timeout_s if timeout_s > 0 else None
    while True:
        remaining = 0.0 if deadline is None else max(0.0, deadline - time.monotonic())
        if deadline is not None and remaining <= 0:
            eventlog.warn(
                "TIMEOUT", "人工拔插等待超时，自动保存断点并退出",
                scan_id=scan_id, lba=lba, offset=offset, pass_no=pass_no,
                timeout_s=round(timeout_s, 1),
            )
            print(
                f"\n⏹ 已等待 {timeout_s / 60:g} 分钟仍无设备，自动保存断点并退出；"
                f"重新插好设备后运行 resume 继续。",
                file=sys.stderr,
            )
            return False
        try:
            answer = _read_line_with_timeout("> ", remaining if deadline is not None else 0)
        except KeyboardInterrupt:
            return False
        except EOFError:
            return False
        if answer is None:
            # 超时分支会在下一轮循环打印并返回
            continue
        answer = answer.strip().lower()
        if answer in ("q", "quit", "exit"):
            return False
        if answer in ("", "r", "retry", "y", "yes"):
            return True
        print("请输入 Enter 重试，或输入 q 退出。", file=sys.stderr)


def _wait_for_device(
    args,
    raw_target: str,
    target_kind: str,
    base: int,
    size: int,
    scan_id: int | None = None,
    offset: int = 0,
    pass_no: int = 1,
    sector_size: int = 0,
    store: Store | None = None,
    on_target_changed=None,
):
    """掉盘后循环提示，直到重新打开成功或用户退出/等待超时；返回 reader 或 None。

    v1.1.0：Enter 之后如果原盘符打不开，会按设备 InstanceID/卷序列号自动寻找
    新盘符（USB 拔插后 Windows 经常把 E: 改成 F:），并把新路径写回扫描记录。
    """
    wait_timeout = _manual_wait_seconds(args)
    _maybe_scrub_stale_mounts(args)
    lba = (offset // sector_size) if sector_size else None
    letter = usbreset.volume_letter(raw_target)
    while True:
        if not _can_prompt():
            return None
        if not _device_lost_prompt(
            scan_id, offset, timeout_s=wait_timeout, lba=lba, pass_no=pass_no, letter=letter
        ):
            return None
        try:
            timeout_value = getattr(args, "timeout", 30.0)
            reader = reopen_reader(
                raw_target,
                target_kind,
                base,
                size,
                timeout_s=float(timeout_value) if timeout_value is not None else 30.0,
            )
        except (OSError, PermissionError) as exc:
            eventlog.exception("ERROR", exc, "人工拔插后重新打开失败", target=raw_target)
            print(
                f"重新打开失败: {exc}（请确认设备已插好；若没有盘符，"
                f"请在【磁盘管理】中手动分配盘符后再按 Enter）",
                file=sys.stderr,
            )
            timeout_value = getattr(args, "timeout", 30.0)
            reader, new_path, _remap = _reopen_after_remap(
                raw_target, target_kind, base, size,
                float(timeout_value) if timeout_value is not None else 30.0,
                store=store, scan_id=scan_id,
            )
            if reader is None:
                continue
            raw_target = new_path or raw_target
            letter = usbreset.volume_letter(raw_target) or letter
            if on_target_changed is not None and new_path:
                on_target_changed(new_path)
        print("设备已重新连接，从断点继续扫描 ...", file=sys.stderr)
        eventlog.info(
            "RESUME", "人工拔插后从断点恢复",
            scan_id=scan_id,
            lba=lba,
            offset=offset,
            pass_no=pass_no,
            reset_method="manual",
        )
        return reader


def _capture_binding_if_needed(
    store: Store | None,
    raw_target: str,
    quiet: bool = False,
) -> dict | None:
    """设备还健康时，把盘符对应的物理磁盘 PNPDeviceID 存下来。

    统一返回普通 dict（Store 返回的是 sqlite3.Row，只有下标访问、没有 .get()）。
    """
    if store is None:
        return None
    letter = usbreset.volume_letter(raw_target)
    if not letter:
        return None
    existing = None
    try:
        existing = row_dict(store.get_device_binding(letter)) or None
    except Exception:
        existing = None
    try:
        # 设备当前还健康：总是刷新一次，避免盘符被别的设备复用后绑定过期。
        row = row_dict(device_watch.capture_current(letter, store))
        if not quiet:
            if existing is not None and existing["disk_instance"] != row.get("disk_instance"):
                print(
                    f"设备 InstanceID 已更新: {device_watch.format_binding(row)}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"已捕获设备 InstanceID: {device_watch.format_binding(row)}",
                    file=sys.stderr,
                )
        return row or None
    except Exception as exc:
        if existing is not None:
            if not quiet:
                print(
                    f"设备当前不可枚举，沿用已保存的 InstanceID: "
                    f"{device_watch.format_binding(existing)}",
                    file=sys.stderr,
                )
            return existing
        if not quiet:
            print(
                f"未能捕获 {letter}: 的 PNPDeviceID（自动软复位将回退到旧方案）: {exc}",
                file=sys.stderr,
            )
        return None


def _record_reset_stats(
    store: Store | None,
    scan_id: int | None,
    attempts: int,
    success: bool,
    *,
    skipped: bool = False,
    circuit_open: bool = False,
) -> None:
    """累计软复位统计（V1.0.1 增加“熔断/跳过”计数）。"""
    if store is None or scan_id is None:
        return
    try:
        current = store.stats(scan_id)
        store.merge_stats(
            scan_id,
            {
                "auto_reset_attempts": int(current.get("auto_reset_attempts") or 0) + int(attempts),
                "auto_reset_success": 1 if success else int(current.get("auto_reset_success") or 0),
                "auto_reset_skipped": int(current.get("auto_reset_skipped") or 0) + (1 if skipped else 0),
                "auto_reset_circuit_broken": (
                    1 if circuit_open else int(current.get("auto_reset_circuit_broken") or 0)
                ),
            },
        )
    except Exception:
        pass


def _reset_fail_limit(args) -> int:
    """软复位连续失败几次后熔断；0 表示每次掉盘都还尝试。"""
    try:
        return max(0, int(getattr(args, "reset_fail_limit", DEFAULT_RESET_FAIL_LIMIT)))
    except (TypeError, ValueError):
        return DEFAULT_RESET_FAIL_LIMIT


def _reset_wait_seconds(args) -> float:
    """复位后就绪轮询的超时（--reset-wait，默认 15s；兼容旧 --auto-reset-wait）。"""
    value = getattr(args, "reset_wait", None)
    if value is None:
        value = getattr(args, "auto_reset_wait", None)
    try:
        return max(0.0, float(15.0 if value is None else value))
    except (TypeError, ValueError):
        return 15.0


def _reset_poll_interval(args) -> float:
    try:
        return max(0.05, float(getattr(args, "reset_poll_interval", 0.5) or 0.5))
    except (TypeError, ValueError):
        return 0.5


def _reopen_with_grace(
    raw_target: str,
    target_kind: str,
    base: int,
    size: int,
    timeout_s: float,
    grace_s: float = 5.0,
    interval_s: float = 0.5,
):
    """设备探测就绪后重开句柄；卷仍在挂载中时给几秒宽限。"""
    deadline = time.monotonic() + max(0.0, float(grace_s))
    last: Exception | None = None
    while True:
        try:
            return reopen_reader(
                raw_target, target_kind, base, size, timeout_s=float(timeout_s)
            )
        except (OSError, PermissionError) as exc:
            last = exc
        if time.monotonic() >= deadline:
            raise last or OSError(5, f"无法重新打开 {raw_target}")
        time.sleep(interval_s)


def _reopen_after_remap(
    raw_target: str,
    target_kind: str,
    base: int,
    size: int,
    timeout_s: float,
    store: Store | None = None,
    scan_id: int | None = None,
):
    """原盘符打不开时，按 InstanceID/卷序列号重新定位设备并重开句柄。

    返回 ``(reader | None, new_path, RemapResult | None)``。找不到唯一匹配时
    返回 ``(None, raw_target, result)``，绝不猜测其他盘符。
    """
    if store is None or target_kind != "volume":
        return None, raw_target, None
    try:
        result = drive_remap.resolve(store, raw_target)
    except Exception as exc:  # 纠正失败不能打断掉盘处理
        eventlog.exception("REMAP", exc, "盘符自动纠正异常", target=raw_target)
        return None, raw_target, None
    if not result.found:
        if result.reason:
            print(f"盘符自动纠正未命中：{result.reason}", file=sys.stderr)
        eventlog.info(
            "REMAP", "盘符自动纠正未命中",
            old=result.old_letter, reason=result.reason,
        )
        return None, raw_target, result
    path = result.path
    if scan_id is not None:
        try:
            drive_remap.apply_to_scan(store, scan_id, result)
        except Exception:
            pass
    print(
        f"🔀 检测到盘符漂移：{result.old_letter}: → {result.letter}:"
        f"（匹配方式 {result.method}），已自动切换到 {path}",
        file=sys.stderr,
    )
    eventlog.info(
        "REMAP", "盘符漂移已自动纠正",
        scan_id=scan_id, old=result.old_letter, new=result.letter,
        method=result.method, target=path,
    )
    try:
        reader = _reopen_with_grace(path, target_kind, base, size, timeout_s)
    except (OSError, PermissionError) as exc:
        print(f"盘符已纠正为 {path}，但重开句柄失败: {exc}", file=sys.stderr)
        eventlog.exception(
            "REMAP", exc, "盘符纠正后重开句柄失败", target=path,
        )
        return None, raw_target, result
    return reader, path, result


def _try_auto_reset(
    args,
    raw_target: str,
    target_kind: str,
    base: int,
    size: int,
    scan_id: int | None = None,
    offset: int = 0,
    store: Store | None = None,
    pass_no: int = 1,
    sector_size: int = 0,
    on_target_changed=None,
):
    """掉盘后尝试 USB 端口/设备软复位，然后自动重开句柄。

    v0.4.2：软复位内部不再固定 sleep，而是 0.5s 轮询
    「CreateFile + IOCTL_STORAGE_CHECK_VERIFY」，最多等 ``--reset-wait``
    （默认 15s）；探测就绪后立刻重开句柄，超时才回落到人工拔插提示。

    成功返回新的 reader；失败返回 None，调用方继续走人工拔插提示。

    V1.0.1 实测结论：濒死主控上 ``pnputil /restart-device`` 会稳定返回 0，
    但卷永远停在 ``ERROR_ACCESS_DENIED(5)``，``mountvol /D`` 把盘符删掉后探测变成
    ``ERROR_FILE_NOT_FOUND(2)``，只能靠**物理拔插**恢复。因此默认：
    ``--auto-reset-attempts 1``、失败 **1 次即熔断**（本次运行不再自动复位），
    避免一次挂机里重复 100+ 次注定失败的复位、每次白等 5~15 秒。
    """
    if target_kind == "image" or not getattr(args, "auto_reset", True):
        return None
    if getattr(args, "_auto_reset_circuit_open", False):
        print(
            "\n⛔ 自动软复位已熔断（本次运行此前已失败），不再重试，直接进入人工拔插。",
            file=sys.stderr,
        )
        eventlog.warn(
            "RESET_CIRCUIT", "自动软复位已熔断，跳过本次尝试",
            scan_id=scan_id,
            lba=(offset // sector_size) if sector_size else None,
            offset=offset,
            pass_no=pass_no,
        )
        _record_reset_stats(store, scan_id, 0, False, skipped=True)
        return None
    attempts = max(1, int(getattr(args, "auto_reset_attempts", 1) or 1))
    reset_wait = _reset_wait_seconds(args)
    poll_interval = _reset_poll_interval(args)
    timeout_value = getattr(args, "timeout", 30.0)
    timeout_s = float(timeout_value) if timeout_value is not None else 30.0
    letter = usbreset.volume_letter(raw_target)
    binding = None
    if store is not None and letter:
        try:
            binding = store.get_device_binding(letter)
        except Exception:
            binding = None
    # 可能是 sqlite3.Row（没有 .get()），统一转成 dict 再用。
    binding = row_dict(binding) or None
    instance_id = ""
    fallback_instance = ""
    allow_internal = False
    if binding is not None:
        if binding["is_usb"]:
            instance_id = binding["disk_instance"] or ""
            fallback_instance = binding["usb_instance"] or ""
            allow_internal = True
            if instance_id:
                print(
                    f"使用健康插入时捕获的 InstanceID: {instance_id}",
                    file=sys.stderr,
                )
        else:
            print(
                f"捕获到的 {letter}: 不是 USB 设备，跳过自动重启（保留人工拔插）",
                file=sys.stderr,
            )
            return None
    elif letter:
        print(
            f"未找到 {letter}: 的 InstanceID 绑定；将回退到 USB Hub 定位方案。"
            f"建议先运行 `resilientdisk bind` 捕获设备。",
            file=sys.stderr,
        )
    tried = 0
    for attempt in range(1, attempts + 1):
        tried += 1
        print(
            f"\n正在尝试 USB 软复位/重连（第 {attempt}/{attempts} 次，"
            f"复位后每 {poll_interval:g}s 探测一次，最多等 {reset_wait:g}s）...",
            file=sys.stderr,
        )
        try:
            result = usbreset.soft_reset(
                raw_target,
                reset_wait_s=reset_wait,
                poll_interval_s=poll_interval,
                instance_id=instance_id or None,
                fallback_instance=fallback_instance or None,
                allow_internal=allow_internal,
                # 默认不执行 mountvol /D：它会把盘符删掉，而濒死设备通常只能靠
                # 物理拔插重新枚举，等于亲手制造“盘符已消失”。
                dismount_enabled=bool(getattr(args, "mountvol_reset", False)),
            )
        except Exception as exc:  # 软复位失败不能打断扫描流程
            eventlog.exception("RESET_FAIL", exc, "软复位调用异常", target=raw_target)
            result = usbreset.ResetResult(False, "exception", str(exc))
        if not result.ok:
            print(f"软复位失败: {result.message}", file=sys.stderr)
            if result.method in ("not_usb", "permission", "unsupported", "locate_failed"):
                break
            # v1.1.0：软复位“失败”有时只是盘符被 Windows 改了名，设备其实已经
            # 重新枚举。先按 InstanceID/卷序列号纠正盘符，能打开就继续扫描。
            reader, new_path, _remap = _reopen_after_remap(
                raw_target, target_kind, base, size, timeout_s,
                store=store, scan_id=scan_id,
            )
            if reader is not None:
                _record_reset_stats(store, scan_id, tried, True)
                args._auto_reset_failures = 0
                if on_target_changed is not None and new_path:
                    on_target_changed(new_path)
                eventlog.info(
                    "RESUME", "软复位未就绪但盘符纠正后恢复",
                    scan_id=scan_id,
                    lba=(offset // sector_size) if sector_size else None,
                    offset=offset, pass_no=pass_no,
                    reset_method=f"{result.method}+remap",
                )
                print("设备已在新盘符下恢复，从断点继续扫描 ...", file=sys.stderr)
                return reader
            continue
        detail = f"（{result.method}"
        if result.target is not None:
            detail += f"，{result.target.describe()}"
        detail += "）"
        print(
            f"软复位已下发{detail}，{result.describe_poll()}；重开句柄 ...",
            file=sys.stderr,
        )
        try:
            reader = _reopen_with_grace(
                raw_target, target_kind, base, size, timeout_s
            )
        except (OSError, PermissionError) as exc:
            print(f"设备已就绪但重开句柄失败: {exc}", file=sys.stderr)
            eventlog.exception(
                "RESET_STEP", exc, "探测就绪后重开句柄失败",
                target=raw_target, reset_method=result.method,
            )
            reader, new_path, _remap = _reopen_after_remap(
                raw_target, target_kind, base, size, timeout_s,
                store=store, scan_id=scan_id,
            )
            if reader is None:
                continue
            if on_target_changed is not None and new_path:
                on_target_changed(new_path)
        _record_reset_stats(store, scan_id, tried, True)
        args._auto_reset_failures = 0
        lba = offset // sector_size if sector_size else None
        eventlog.info(
            "RESUME", "软复位成功后从断点恢复",
            scan_id=scan_id, lba=lba, offset=offset, pass_no=pass_no,
            reset_method=result.method,
            reset_poll_attempts=result.poll_attempts,
            reset_poll_elapsed_s=round(result.poll_elapsed_s, 2),
        )
        print(
            "设备已通过软复位重新连接，从断点继续扫描 ...",
            file=sys.stderr,
        )
        return reader
    # 失败：累计失败次数，达到阈值后打开“本次运行不再软复位”的熔断开关。
    failures = int(getattr(args, "_auto_reset_failures", 0) or 0) + max(1, tried)
    args._auto_reset_failures = failures
    limit = _reset_fail_limit(args)
    circuit_open = bool(limit and failures >= limit)
    if circuit_open:
        args._auto_reset_circuit_open = True
        print(
            f"\n⛔ 软复位已失败 {failures} 次（阈值 {limit}），本次运行不再自动复位；"
            f"后续掉盘将直接提示人工拔插。",
            file=sys.stderr,
        )
        print(
            "   提示：若插拔后没有盘符，请用【磁盘管理】手动分配；"
            "加 --reset-fail-limit 0 可恢复“每次掉盘都尝试”。",
            file=sys.stderr,
        )
        eventlog.warn(
            "RESET_CIRCUIT", "自动软复位熔断打开",
            scan_id=scan_id, failures=failures, limit=limit,
        )
    _maybe_scrub_stale_mounts(args)
    _print_ghost_letter_hint()
    _record_reset_stats(store, scan_id, tried, False, circuit_open=circuit_open)
    return None


def _run_engine_interruptible(engine: ScanEngine, plan: Plan, **run_kwargs) -> dict:
    """在工作线程中跑扫描，主线程可被 Ctrl+C 立即打断。

    收到中断后请求停止并 CancelIoEx；最多等 10 秒让引擎保存断点/刷镜像。
    第二次 Ctrl+C 或超时则强制退出，保证进程绝不挂起。
    """
    box: dict = {}
    done = threading.Event()

    def work() -> None:
        try:
            box["stats"] = engine.run(plan, **run_kwargs)
        except BaseException as exc:  # 交给主线程重新抛出
            box["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=work, name="resilientdisk-scan", daemon=True)
    thread.start()
    try:
        while not done.is_set():
            done.wait(0.2)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在停止扫描并保存断点 ...", file=sys.stderr)
        engine.control.request_stop()
        try:
            finished = done.wait(10)
        except KeyboardInterrupt:
            finished = False
        if not finished:
            print("⚠️ 扫描线程未能在 10 秒内停止，强制退出（已尽力刷盘）。", file=sys.stderr)
            try:
                if engine.image is not None:
                    engine.image.sync(3)
            except Exception:
                pass
            try:
                eventlog.flush(1.5)
            except Exception:
                pass
            for stream in (sys.stdout, sys.stderr):
                try:
                    stream.flush()
                except Exception:
                    pass
            os._exit(130)
    try:
        thread.join(1.0)
    except Exception:
        pass
    if "error" in box:
        raise box["error"]
    return box.get("stats") or {}


def _supports_color(stream=None) -> bool:
    """终端支持 ANSI 彩色时才用红色警告（重定向/管道保持纯文本）。"""
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _red(text: str) -> str:
    return f"\033[1;31m{text}\033[0m" if _supports_color() else text


def _green(text: str) -> str:
    return f"\033[92m{text}\033[0m" if _supports_color() else text


def _print_ghost_letter_hint() -> None:
    """软复位失败/降级人工时，提示同目录的 fix_drive_letter.bat（每次运行只提示一次）。"""
    global _GHOST_LETTER_HINT_SHOWN
    if _GHOST_LETTER_HINT_SHOWN:
        return
    _GHOST_LETTER_HINT_SHOWN = True
    print(
        _green(
            "💡 如果重新插拔后 Windows 仍不分配盘符，"
            "请双击运行本目录下的 fix_drive_letter.bat 进行一键修复。"
        ),
        file=sys.stderr,
    )
    print(
        "   （安全模式下工具会自动执行 mountvol /R；正常模式可在命令里加 "
        "--mountvol-scrub 手动清理一次）",
        file=sys.stderr,
    )


def _maybe_scrub_stale_mounts(args) -> None:
    """``--mountvol-scrub``：本次运行最多执行一次 ``mountvol /R``。

    安全模式下 :func:`resilientdisk.reset.soft_reset` 会自动执行；正常模式只有
    显式加了这个开关才会清理（仍要求管理员）。``/R`` 只删除已不存在卷的
    挂载点，不会动现存盘符。
    """
    global _MOUNTVOL_SCRUB_DONE
    if _MOUNTVOL_SCRUB_DONE or not getattr(args, "mountvol_scrub", False):
        return
    _MOUNTVOL_SCRUB_DONE = True
    try:
        ok, message = usbreset.mountvol_remove_stale()
    except Exception as exc:  # 清理失败不能打断掉盘处理
        ok, message = False, str(exc)
    print(
        ("✅ " if ok else "⚠️ ") + f"mountvol /R：{message}",
        file=sys.stderr,
    )
    eventlog.info(
        "RESET_MOUNTVOLR", "手动触发 mountvol /R",
        ok=bool(ok), detail=str(message)[:300],
    )


def _warn_large_target(size: int, args=None, ask: bool = True) -> bool:
    """大容量目标防呆：>128 GB 时红色警告并默认拒绝。

    返回 True 表示继续。``--yes`` / ``--allow-large`` 可跳过；非交互环境
    （脚本、管道）默认拒绝，避免误把 1 TB 移动硬盘拖进全量镜像。
    """
    if int(size) <= LARGE_TARGET_BYTES:
        return True
    message = (
        "⚠️ 目标容量较大，全量镜像可能耗时极长且撑满目标盘。"
        "建议仅扫描或用专业分区工具。继续？[Y/N]"
    )
    print(_red(f"\n{message}"), file=sys.stderr)
    print(
        f"   目标 {human_size(size)}，超过 {human_size(LARGE_TARGET_BYTES)} 阈值；"
        f"ResilientDisk 定位是小容量、易假死的移动存储（TF/SD/录音笔/运动相机）。",
        file=sys.stderr,
    )
    if args is not None and (
        getattr(args, "yes", False) or getattr(args, "allow_large", False)
    ):
        print("   已通过 --yes / --allow-large 跳过确认。", file=sys.stderr)
        return True
    if ask and _can_prompt():
        try:
            answer = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if answer in ("y", "yes"):
            return True
        print("已取消（未读取任何数据）。", file=sys.stderr)
        return False
    print(
        "   非交互环境：为避免误扫大容量设备已拒绝；确认要继续请加 --allow-large。",
        file=sys.stderr,
    )
    return False


def _check_image_location(args, image_path: Path, size: int, target_kind: str, raw_target: str) -> None:
    source_drive = None
    if target_kind == "volume" and len(raw_target) >= 6 and raw_target[4].isalpha():
        source_drive = raw_target[4].upper() + ":"
    source_disk = int(args.device) if getattr(args, "device", None) is not None else None
    check_image_target(
        image_path,
        size,
        source_drive=source_drive,
        source_disk=source_disk,
        source_kind=target_kind,
    )


def _image_path_from_config(config: dict) -> Path | None:
    value = (config or {}).get("image_path")
    return Path(str(value)).expanduser() if value else None


def _open_outputs(outputs: dict[str, Path], out_dir: Path, args, kind: str = "folder") -> None:
    html_path = outputs.get("html")
    if kind == "html" and html_path is not None:
        _open_path(Path(html_path), args, label="可视化报告")
    else:
        _open_path(Path(out_dir), args, label="报告文件夹")


def _source_drive_of_target(target: str, kind: str | None = "volume") -> str | None:
    """卷目标的盘符；镜像/物理磁盘目标返回 None（日志不往源盘写，也不误报盘符）。"""
    if kind is not None and kind != "volume":
        return None
    letter = usbreset.volume_letter(target or "")
    return letter or None


def _log_scan_start(
    raw_target: str,
    target_kind: str,
    size: int,
    base: int,
    reader,
    fs_type: str | None,
    cluster_size: int | None,
    binding,
) -> None:
    """[START]：设备信息、盘符、文件系统、绑定的 InstanceID。

    注意：``binding`` 可能来自 SQLite（``sqlite3.Row``，只有下标访问，
    **没有 .get()**），必须经 :func:`store.row_dict` / :func:`store.row_get`
    转换。整个函数再包一层 try/except：日志问题绝不能让扫描崩掉。
    """
    try:
        binding = row_dict(binding)
        eventlog.info(
            "START", "设备信息",
            target=raw_target,
            kind=target_kind,
            letter=_source_drive_of_target(raw_target, target_kind),
            size=size,
            sector_size=getattr(reader, "sector_size", None),
            fs=fs_type,
            cluster_size=cluster_size,
            label=row_get(binding, "label"),
            disk_number=row_get(binding, "disk_number"),
            instance_id=row_get(binding, "disk_instance") or None,
            usb_instance=row_get(binding, "usb_instance") or None,
            is_usb=(bool(row_get(binding, "is_usb")) if binding else None),
            base=base or None,
            admin=winio.is_admin(),
        )
    except Exception:
        pass


def _log_scan_params(
    *,
    scan_id: int,
    raw_target: str,
    target_kind: str,
    image_path: str | None,
    size: int,
    config: ScanConfig,
    reader,
    plan,
    report_dir: Path,
) -> None:
    """[SCAN]：目标 img 路径与全部扫描参数（块大小、超时、重试、逃逸、补扫）。"""
    try:
        eventlog.info(
            "SCAN", "开始扫描",
            scan_id=scan_id,
            target=raw_target,
            kind=target_kind,
            image=image_path,
            image_bytes=size if image_path else None,
            block_size=config.block_size,
            sector_size=getattr(reader, "sector_size", None),
            timeout_s=config.timeout_s,
            retries=config.retries,
            retry_delay_s=config.retry_delay_s,
            slow_ms=config.slow_ms,
            lost_after=config.lost_after,
            probe_timeout_s=config.probe_timeout_s,
            escape_after=config.escape_after,
            escape_step=config.escape_step,
            escape_max_step=config.escape_max_step,
            probe_size=config.probe_size,
            gentle=config.gentle,
            cooldown_s=config.cooldown_s,
            rescan=config.rescan_enabled,
            rescan_step=config.rescan_step,
            rescan_timeout_s=config.rescan_timeout_s,
            inline_surgical=config.inline_surgical,
            inline_surgical_step=config.inline_surgical_step,
            inline_surgical_max_bytes=config.inline_surgical_max_bytes,
            inline_surgical_escape_after=config.inline_surgical_escape_after,
            inline_surgical_fail_stop=config.inline_surgical_fail_stop,
            inline_surgical_pause_every=config.inline_surgical_pause_every,
            inline_surgical_pause_seconds=config.inline_surgical_pause_seconds,
            max_bytes=config.max_bytes or None,
            start_offset=config.start_offset or None,
            end_offset=config.end_offset or None,
            planned_bytes=plan.planned_bytes,
            regions=len(plan.regions),
            files_skipped=plan.files_skipped,
            files_risky=plan.files_risky,
            report_dir=str(report_dir),
        )
    except Exception:
        pass


def _log_scan_end(scan_id: int, status: str, summary, status_code: int) -> None:
    """[END]：一次扫描的最终状态与关键计数（每次扫描只写一行）。"""
    try:
        summary = row_dict(summary)
        eventlog.info(
            "END", "扫描结束",
            scan_id=scan_id,
            status=status,
            exit_code=status_code,
            elapsed_s=row_get(summary, "elapsed_s"),
            scanned_bytes=row_get(summary, "scanned_bytes"),
            healthy_bytes=row_get(summary, "healthy_bytes"),
            slow_bytes=row_get(summary, "slow_bytes"),
            bad_bytes=row_get(summary, "bad_bytes"),
            escaped_bytes=row_get(summary, "escaped_bytes"),
            rescued_bytes=row_get(summary, "rescued_bytes"),
            rescan_bad_bytes=row_get(summary, "rescan_bad_bytes"),
            inline_surgical_recovered_bytes=row_get(summary, "inline_surgical_recovered_bytes") or None,
            inline_surgical_bad_bytes=row_get(summary, "inline_surgical_bad_bytes") or None,
            inline_surgical_events=row_get(summary, "inline_surgical_events") or None,
            inline_surgical_cooldown_s=row_get(summary, "inline_surgical_cooldown_s") or None,
            inline_surgical_forced_escapes=row_get(summary, "inline_surgical_forced_escapes") or None,
            surgical_recovered_bytes=row_get(summary, "surgical_recovered_bytes") or None,
            surgical_bad_bytes=row_get(summary, "surgical_bad_bytes") or None,
            **surgical_cumulative_fields(summary),
            surgical_complete=row_get(summary, "surgical_complete"),
            auto_reset_attempts=row_get(summary, "auto_reset_attempts") or None,
            auto_reset_success=(
                bool(row_get(summary, "auto_reset_success"))
                if row_get(summary, "auto_reset_attempts")
                else None
            ),
            auto_reset_skipped=row_get(summary, "auto_reset_skipped") or None,
            auto_reset_circuit_broken=row_get(summary, "auto_reset_circuit_broken") or None,
            image_written_bytes=row_get(summary, "image_written_bytes") or None,
        )
    except Exception:
        pass


def _log_surgical_end(scan_id: int, status: str, summary, status_code: int) -> None:
    """[END]：一次 surgical 命令结束的累计计数（含中断/掉盘）。"""
    try:
        summary = row_dict(summary)
        eventlog.info(
            "END", "定点回扫结束",
            scan_id=int(scan_id),
            status=status,
            exit_code=int(status_code),
            surgical_scanned_bytes=row_get(summary, "surgical_scanned_bytes") or 0,
            surgical_recovered_bytes=row_get(summary, "surgical_recovered_bytes") or 0,
            surgical_bad_bytes=row_get(summary, "surgical_bad_bytes") or 0,
            **surgical_cumulative_fields(summary),
            surgical_complete=row_get(summary, "surgical_complete"),
            surgical_done_jobs=row_get(summary, "surgical_done_jobs") or 0,
            surgical_jobs=row_get(summary, "surgical_jobs") or 0,
            surgical_elapsed_s=row_get(summary, "surgical_elapsed_s") or 0,
            surgical_io_elapsed_s=row_get(summary, "surgical_io_elapsed_s") or 0,
            surgical_cooldown_s=row_get(summary, "surgical_cooldown_s") or 0,
            surgical_session_rate_bps=row_get(summary, "surgical_session_rate_bps") or 0,
            rate_basis="session",
            eta_basis="session",
        )
    except Exception:
        pass


def _print_log_path() -> None:
    """告诉用户日志在哪，方便把整份日志贴出来分析。"""
    logger = eventlog.get()
    if logger is None:
        return
    try:
        print(f"\n结构化日志: {logger.path}", file=sys.stderr)
    except Exception:
        pass



__all__ = ['STATUS_TEXT', 'LARGE_TARGET_BYTES', 'DEFAULT_RESET_FAIL_LIMIT', '_paths', '_maybe_hint_legacy_db', '_start_event_log', '_table', '_display_width', 'ProgressPrinter', '_map_progress', '_open_target', '_scan_config', '_check_config', '_print_gentle_config', '_load_previous_blacklist', '_plan_from_store', '_generate_outputs', '_generate_check_outputs', '_run_final_surgical', '_print_check_summary', '_print_outputs', '_timestamp', '_new_report_dir', '_resolve_report_dir', '_open_path', '_can_prompt', 'DEFAULT_MANUAL_WAIT_S', '_read_line_with_timeout', '_manual_wait_seconds', '_device_lost_prompt', '_wait_for_device', '_capture_binding_if_needed', '_record_reset_stats', '_reset_fail_limit', '_reset_wait_seconds', '_reset_poll_interval', '_reopen_with_grace', '_reopen_after_remap', '_try_auto_reset', '_run_engine_interruptible', '_supports_color', '_red', '_green', '_print_ghost_letter_hint', '_maybe_scrub_stale_mounts', '_warn_large_target', '_check_image_location', '_image_path_from_config', '_open_outputs', '_source_drive_of_target', '_log_scan_start', '_log_scan_params', '_log_scan_end', '_log_surgical_end', '_print_log_path']
