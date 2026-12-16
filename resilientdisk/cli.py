"""ResilientDisk 命令行入口：设备/卷枚举、扫描、续传、聚类、趋势、导出与可视化。"""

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
from . import device_watch
from . import eventlog
from . import presets as mode_presets
from . import remap as drive_remap
from . import reset as usbreset
from . import verify as image_verify
from . import winio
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

STATUS_TEXT = {
    "done": "完成",
    "running": "进行中",
    "paused": "已暂停",
    "device_lost": "设备掉线",
    "aborted": "已中止",
}

# 供交互向导在 scan 结束后找到刚创建的扫描记录
_LAST_SCAN_ID: int | None = None
# V1.3.0：GUI 在 worker 线程执行完成后据此自动打开最终报告目录。
_LAST_REPORT_DIR: Path | None = None

# --------------------------------------------------------------------------
# V1.0.1 防呆与快速失败
# --------------------------------------------------------------------------
# 超过该容量的目标默认提示“全量镜像不划算”（本项目定位是小容量移动存储）。
LARGE_TARGET_BYTES = 128 << 30
# 软复位连续失败达到该次数后，本次运行不再自动复位（--reset-fail-limit 可调，0=不熔断）。
DEFAULT_RESET_FAIL_LIMIT = 1


# --------------------------------------------------------------------------
# 输出辅助
# --------------------------------------------------------------------------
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
    """
    make_image = bool(getattr(args, "make_image", None)) and not bool(
        getattr(args, "no_image", False)
    )
    conservative = bool(getattr(args, "conservative", False))

    def pick(value, rescue_default, normal_default):
        if value is not None:
            return value
        return rescue_default if make_image else normal_default

    if conservative:
        preset = mode_presets.CONSERVATIVE_SCAN
        base_block = "64K"
        base_timeout = float(preset.timeout_s)
        base_retries = preset.retries if make_image else 3
        base_escape_max = "4M" if make_image else "32M"
    else:
        base_block = "512K" if make_image else "1M"
        base_timeout = 3.0 if make_image else 30.0
        base_retries = 0 if make_image else 3
        base_escape_max = "4M" if make_image else "32M"

    block_size_text = args.block_size if args.block_size is not None else base_block
    timeout_s = float(args.timeout if args.timeout is not None else base_timeout)
    retries = int(args.retries if args.retries is not None else base_retries)
    escape_after = int(pick(args.escape_after, 2, 2))
    escape_max_step = int(parse_size(pick(args.escape_max_step, base_escape_max, base_escape_max), 32 << 20))
    gentle = args.gentle
    if gentle is None:
        gentle = make_image
    cooldown_s = args.cooldown
    if cooldown_s is None:
        if conservative:
            cooldown_s = mode_presets.CONSERVATIVE_SCAN.cooldown_s
        else:
            cooldown_s = 1.5 if gentle else 0.0
    slow_ms = args.slow_ms
    if slow_ms is None:
        # v1.0：温柔模式面向濒死设备，512K 读 0.5s 属于正常状态；
        # 用普通模式的 300ms 阈值会把健康块全标成 slow。冷却时间另由引擎
        # 记账并从 elapsed/吞吐中扣除，绝不参与慢块判定。
        if conservative:
            slow_ms = mode_presets.CONSERVATIVE_SCAN.slow_ms
        else:
            slow_ms = 1500 if gentle else 300

    config = ScanConfig(
        block_size=int(parse_size(block_size_text, 1 << 20)),
        rate_bps=int(parse_size(args.rate, 0) or 0),
        timeout_s=timeout_s,
        retries=retries,
        retry_delay_s=float(args.retry_delay),
        slow_ms=int(slow_ms),
        skip_free=bool(args.skip_free),
        skip_bad_files=not bool(args.no_skip_bad_files),
        max_bytes=int(parse_size(args.max_bytes, 0) or 0),
        start_offset=int(parse_size(args.start, 0) or 0),
        end_offset=int(parse_size(args.end, 0) or 0),
        escape_after=escape_after,
        escape_step=int(parse_size(args.escape_step, 1 << 20)),
        escape_max_step=escape_max_step,
        probe_size=int(parse_size(args.probe_size, 4096)),
        forced_escape_step=int(
            parse_size(getattr(args, "forced_escape_step", "4M"), 4 << 20)
        ),
        lost_after=int(args.lost_after),
        probe_timeout_s=float(args.probe_timeout),
        gentle=bool(gentle),
        cooldown_s=float(cooldown_s),
        rescan_enabled=not bool(getattr(args, "no_rescan", False)),
        rescan_step=int(parse_size(getattr(args, "rescan_step", "4K"), 4096)),
        rescan_timeout_s=float(getattr(args, "rescan_timeout", 2.0)),
        rescan_retries=int(getattr(args, "rescan_retries", 0)),
        inline_surgical=bool(getattr(args, "inline_surgical", False)),
        inline_surgical_step=int(
            parse_size(getattr(args, "inline_surgical_step", "4K"), 4096)
        ),
        inline_surgical_max_bytes=int(
            parse_size(getattr(args, "inline_surgical_max_bytes", "1M"), 1 << 20) or 0
        ),
        inline_surgical_escape_after=int(
            getattr(args, "inline_surgical_escape_after", 8)
        ),
        inline_surgical_fail_stop=int(
            getattr(args, "inline_surgical_fail_stop", 16)
        ),
        inline_surgical_pause_every=int(
            getattr(args, "inline_surgical_pause_every", 0) or 0
        ),
        inline_surgical_pause_seconds=float(
            getattr(args, "inline_surgical_pause_seconds", 0.5)
        ),
    )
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
    """
    quick = bool(getattr(args, "quick", False))
    preset = mode_presets.check_preset(quick)
    block_size = (
        int(parse_size(args.block_size, preset.block_size))
        if getattr(args, "block_size", None) is not None
        else preset.block_size
    )
    timeout_s = float(
        args.timeout
        if getattr(args, "timeout", None) is not None
        else preset.timeout_s
    )
    retries = int(
        args.retries
        if getattr(args, "retries", None) is not None
        else preset.retries
    )
    slow_ms = int(
        args.slow_ms
        if getattr(args, "slow_ms", None) is not None
        else preset.slow_ms
    )
    cooldown_s = float(
        args.cooldown
        if getattr(args, "cooldown", None) is not None
        else preset.cooldown_s
    )
    config = ScanConfig(
        block_size=block_size,
        rate_bps=0,
        timeout_s=timeout_s,
        retries=retries,
        retry_delay_s=0.0,
        slow_ms=slow_ms,
        skip_free=False,
        skip_bad_files=False,
        max_bytes=int(parse_size(getattr(args, "max_bytes", "0"), 0) or 0),
        start_offset=0,
        end_offset=0,
        escape_after=2,
        escape_step=1 << 20,
        escape_max_step=32 << 20,
        probe_size=4096,
        forced_escape_step=4 << 20,
        lost_after=3,
        probe_timeout_s=5.0,
        gentle=False,
        cooldown_s=cooldown_s,
        rescan_enabled=False,
        rescan_step=4096,
        rescan_timeout_s=2.0,
        rescan_retries=0,
        inline_surgical=False,
        inline_surgical_step=4096,
        inline_surgical_max_bytes=1 << 20,
        inline_surgical_escape_after=8,
        inline_surgical_fail_stop=16,
        inline_surgical_pause_every=0,
        inline_surgical_pause_seconds=0.5,
    )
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


# --------------------------------------------------------------------------
# 输出目录 / 自动打开 / 掉盘交互
# --------------------------------------------------------------------------
def _timestamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def _new_report_dir(scan_id: int | None = None, prefix: str = "scan") -> Path:
    root = Path.cwd() / "ResilientDisk_Reports"
    if scan_id is None:
        base = root / f"{prefix}_{_timestamp()}"
    else:
        base = root / f"{prefix}_{scan_id}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = base.with_name(f"{base.name}_{suffix}")
        suffix += 1
    return candidate


def _resolve_report_dir(args, config: dict | None = None, scan_id: int | None = None) -> Path:
    explicit = getattr(args, "output_dir", None) or getattr(args, "out", None)
    if explicit:
        return Path(explicit).expanduser().resolve()
    stored = (config or {}).get("report_dir")
    if stored:
        return Path(stored).expanduser().resolve()
    return _new_report_dir(scan_id)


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


_GHOST_LETTER_HINT_SHOWN = False
# --mountvol-scrub 每次运行最多执行一次（避免每次掉盘都跑一遍系统级清理）。
_MOUNTVOL_SCRUB_DONE = False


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


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def cmd_devices(args) -> int:
    if not winio.IS_WINDOWS:
        print("仅支持 Windows", file=sys.stderr)
        return 2
    disks = winio.list_physical_disks()
    if args.json:
        print(to_json(disks))
        return 0
    if not disks:
        print("未发现物理磁盘（可能需要管理员权限）")
        return 0
    rows = []
    for disk in disks:
        if disk.get("accessible"):
            rows.append(
                [
                    disk["index"],
                    human_size(disk.get("size", 0)),
                    f"{disk.get('sector_size', 0)} B",
                    disk.get("bus_type", ""),
                    disk["path"],
                ]
            )
        else:
            rows.append([disk["index"], "-", "-", disk.get("error", ""), disk["path"]])
    print(_table(["序号", "容量", "扇区", "总线", "路径"], rows))
    if not winio.is_admin():
        print("\n提示: 当前不是管理员，部分字段不可见；扫描需要管理员权限。")
    return 0


def cmd_volumes(args) -> int:
    if not winio.IS_WINDOWS:
        print("仅支持 Windows", file=sys.stderr)
        return 2
    volumes = winio.list_volumes()
    if args.json:
        print(to_json(volumes))
        return 0
    rows = []
    for volume in volumes:
        disk = ""
        if volume["disks"]:
            extent = volume["disks"][0]
            disk = f"磁盘{extent['disk_number']} 偏移 {human_size(extent['start_offset'])}"
        rows.append(
            [
                volume["letter"],
                volume["drive_type"],
                volume["filesystem"] or "-",
                human_size(volume["total_bytes"]),
                human_size(volume["free_bytes"]),
                volume["label"] or "-",
                disk,
            ]
        )
    print(_table(["盘符", "类型", "文件系统", "容量", "可用", "卷标", "物理位置"], rows))
    return 0


def _bind_test_restart(row, args) -> int:
    """捕获后显式测试 pnputil /restart-device（仅限 USB 设备）。"""
    row = row_dict(row)  # 可能是 sqlite3.Row
    if not row or not row["disk_instance"]:
        print("没有可重启的 InstanceID", file=sys.stderr)
        return 2
    if not row["is_usb"]:
        print(
            f"{row['volume']}: 没有 USB 父设备，拒绝自动重启（安全护栏）",
            file=sys.stderr,
        )
        return 2
    instance_id = row["disk_instance"]
    print(f'\n将执行: pnputil /restart-device "{instance_id}"')
    if not getattr(args, "yes", False):
        try:
            answer = input("这会短暂断开该 USB 设备；输入 yes 继续: ").strip().lower()
        except EOFError:
            return 2
        if answer not in ("yes", "y"):
            print("已取消。")
            return 0
    ok, message = usbreset.restart_device(instance_id, allow_internal=True)
    print(("重启成功: " if ok else "重启失败: ") + message)
    if not ok:
        return 3
    path = f"\\\\.\\{row['volume']}:"
    deadline = time.monotonic() + 12.0
    present = winio.drive_letter_present(row["volume"])
    while not present and time.monotonic() < deadline:
        time.sleep(1.0)
        present = winio.drive_letter_present(row["volume"])
    print(f"盘符 {row['volume']}: {'已恢复' if present else '未出现（可能需要更长时间或人工拔插）'}")
    if not present:
        return 3
    check = winio.check_volume_ready(path, timeout_s=3.0)
    print(
        "卷健康检查: "
        + ("通过" if check.get("ok") else "失败")
        + f"（{check.get('method')}"
        + (f"，WinError {check.get('winerror')}" if check.get("winerror") else "")
        + "）"
    )
    return 0 if check.get("ok") else 3


def cmd_bind(args) -> int:
    """设备健康插入时捕获盘符 → 物理磁盘 PNPDeviceID，供掉盘自动重启。"""
    if not winio.IS_WINDOWS:
        print("仅支持 Windows", file=sys.stderr)
        return 2
    eventlog.start(
        avoid_drive=_source_drive_of_target(getattr(args, "volume", "") or "", "volume")
    )
    store = Store(args.db)
    try:
        wanted = (
            str(args.volume or "").strip().upper().rstrip("\\").rstrip(":")
            if getattr(args, "volume", None)
            else ""
        )
        current = {
            str(v.get("letter") or "").upper(): v
            for v in winio.list_volumes()
            if int(v.get("total_bytes") or 0) > 0
        }
        if getattr(args, "now", False):
            if not wanted:
                print("--now 需要同时指定 --volume G", file=sys.stderr)
                return 2
            try:
                row = device_watch.capture_current(wanted, store)
            except Exception as exc:
                print(f"捕获失败: {exc}", file=sys.stderr)
                return 3
            print(f"已绑定 {device_watch.format_binding(row)}")
            if row["is_usb"]:
                print(f'重启命令: pnputil /restart-device "{row["disk_instance"]}"')
            else:
                print("注意: 非 USB 设备，不会自动软复位。")
            return _bind_test_restart(row, args) if getattr(args, "test_restart", False) else 0

        print("=" * 62)
        print(" ResilientDisk 设备 InstanceID 捕获（自动软复位准备）")
        print("=" * 62)
        if wanted and wanted in current:
            print(f"检测到 {wanted}: 当前已插入；将先等待拔下，再等待重新插入。")
        print("请拔下目标设备，按回车后插入设备 ...")
        if not getattr(args, "yes", False):
            try:
                input()
            except EOFError:
                print("\n输入已结束，取消。")
                return 2
        else:
            print("（--yes：跳过回车，直接开始监听）")
        print("监听中 ...")
        found = device_watch.wait_for_insertion(
            timeout_s=float(args.timeout),
            baseline=set(current),
            require_letter=wanted or None,
            on_status=lambda message: print(f"  {message}", file=sys.stderr),
        )
        if not found:
            print(
                f"\n等待超时（{args.timeout:g}s），未捕获到新设备。"
                "请确认是 USB 设备、已插入，并以管理员运行。",
                file=sys.stderr,
            )
            return 3

        rows = []
        for volume in found:
            try:
                row = device_watch.capture_binding(volume, store)
                rows.append(row)
                print(f"\n已绑定 {device_watch.format_binding(row)}")
                if row["is_usb"]:
                    print(
                        f'  重启命令: pnputil /restart-device "{row["disk_instance"]}"'
                    )
                else:
                    print("  注意: 非 USB 设备，不会自动软复位。")
            except Exception as exc:
                print(
                    f"\n捕获 {volume.get('letter')}: 失败: {exc}",
                    file=sys.stderr,
                )
        if not rows:
            return 3
        print("\n当前保存的绑定:")
        for row in store.list_device_bindings():
            print(f"  {device_watch.format_binding(row)}")
        if getattr(args, "test_restart", False):
            return _bind_test_restart(rows[0], args)
        print(
            "\n提示: 扫描开始时也会自动捕获当前卷；掉盘后将优先用该 InstanceID "
            "执行 pnputil /restart-device。"
        )
        return 0
    finally:
        store.close()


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


def cmd_scan(args) -> int:
    global _LAST_SCAN_ID, _LAST_REPORT_DIR
    _LAST_SCAN_ID = None
    _LAST_REPORT_DIR = None
    if getattr(args, "no_image", False):
        # V1.3.0：显式 --no-image 优先于 --make-image（抢救模式可用它关闭镜像）。
        args.make_image = None
    if not (args.image or args.device is not None or args.volume):
        print("必须指定 --image / --device / --volume 之一", file=sys.stderr)
        return 2
    check_mode = bool(getattr(args, "_check_mode", False))
    config = getattr(args, "_config_override", None) or _scan_config(args)
    final_surgical = bool(getattr(args, "final_surgical", False)) and not check_mode
    final_pause_every = int(getattr(args, "final_surgical_pause_every", 64) or 0)
    final_pause_seconds = float(getattr(args, "final_surgical_pause_seconds", 1.0) or 0.0)
    if final_surgical and not getattr(args, "make_image", None):
        print("--final-surgical 必须与 --make-image 一起使用（4K 确认需要写回镜像）", file=sys.stderr)
        return 2
    if final_pause_every < 0 or final_pause_seconds < 0:
        print("--final-surgical-pause-every / --final-surgical-pause-seconds 不能为负", file=sys.stderr)
        return 2
    eventlog.start(
        avoid_drive=_source_drive_of_target(getattr(args, "volume", "") or "", "volume")
    )
    if check_mode:
        print(
            f"只读体检（单遍，不运行 Pass 2 / inline surgical / surgical）："
            f"块 {human_size(config.block_size)} / 超时 {config.timeout_s:g}s / "
            f"慢块阈值 {config.slow_ms}ms / 冷却 {config.cooldown_s:g}s",
            file=sys.stderr,
        )
    else:
        _print_gentle_config(config)
    # _open_target / 掉盘重开使用有效超时（--make-image 默认 3s）。
    args.timeout = config.timeout_s
    try:
        reader, target_kind, raw_target, base, size = _open_target(args)
    except PermissionError as exc:
        eventlog.exception("ERROR", exc, "打开目标失败（权限不足）")
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except (OSError, SystemExit) as exc:
        eventlog.exception("ERROR", exc, "打开目标失败")
        print(f"打开目标失败: {exc}", file=sys.stderr)
        return 2
    if size <= 0:
        eventlog.error("ERROR", "目标大小为 0，无法扫描", target=raw_target)
        print("目标大小为 0，无法扫描", file=sys.stderr)
        return 2

    # V1.0.1 防呆：>128 GB 的目标默认红色警告并拒绝（--plan-only 不读数据，不提示）。
    if not args.plan_only and not _warn_large_target(size, args):
        return 0

    store = None
    image_writer = None
    try:
        meta = None
        filemap = None
        if not args.no_fs:
            print(f"探测文件系统 @ {human_size(size)} ...", file=sys.stderr)
            meta = probe(reader, 0, size)
            print(f"文件系统: {meta.fs_type}，簇大小 {human_size(meta.cluster_size)}", file=sys.stderr)
            if meta.mappable:
                filemap = build_file_map(
                    reader,
                    0,
                    size,
                    max_files=int(args.max_files),
                    progress=_map_progress("解析文件系统"),
                )
                sys.stderr.write("\n")
                stats = filemap.stats
                print(
                    f"已映射 {len(filemap.entries)} 个文件"
                    f"（目录 {stats.get('dirs', 0)}，删除残留 {stats.get('deleted_records', 0)}）",
                    file=sys.stderr,
                )
                for warning in filemap.warnings:
                    print(f"  注意: {warning}", file=sys.stderr)

        if args.plan_only:
            # 只打印计划：不创建数据库（已有数据库时仍可复用历史黑名单）
            db_path = Path(args.db).expanduser() if args.db else default_db_path()
            blacklist = IntervalSet()
            if db_path.exists():
                temp_store = Store(db_path)
                try:
                    blacklist = _load_previous_blacklist(temp_store, raw_target, args)
                finally:
                    temp_store.close()
            plan = build_plan(filemap, blacklist, size, config)
            print(describe_plan(plan, filemap, reader.sector_size), file=sys.stderr)
            _log_scan_start(
                raw_target, target_kind, size, base, reader,
                meta.fs_type if meta is not None else None,
                meta.cluster_size if meta is not None else None,
                None,
            )
            eventlog.info(
                "SCAN", "只生成扫描计划（未读取数据）",
                target=raw_target, kind=target_kind,
                image=str(Path(args.image).expanduser().resolve()) if args.image else None,
                block_size=config.block_size, timeout_s=config.timeout_s,
                planned_bytes=plan.planned_bytes, regions=len(plan.regions),
            )
            eventlog.info("END", "扫描结束", status="plan_only", exit_code=0)
            _print_log_path()
            return 0

        store = Store(args.db)
        binding = None
        if target_kind == "volume":
            binding = _capture_binding_if_needed(store, raw_target)
        _log_scan_start(
            raw_target, target_kind, size, base, reader,
            meta.fs_type if meta is not None else None,
            meta.cluster_size if meta is not None else None,
            binding,
        )
        blacklist = _load_previous_blacklist(store, raw_target, args)
        plan = build_plan(filemap, blacklist, size, config)
        print(describe_plan(plan, filemap, reader.sector_size), file=sys.stderr)
        if plan.planned_bytes <= 0:
            eventlog.warn("SCAN", "扫描计划为空（全部被黑名单跳过）", target=raw_target)
            print("扫描计划为空（可能全部被黑名单跳过），可用 --no-skip-bad-files 重试", file=sys.stderr)
            return 0
        if not args.yes and sys.stdin.isatty():
            answer = input("开始只读扫描？[y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                print("已取消", file=sys.stderr)
                return 0

        report_prefix = "check" if check_mode else "scan"
        report_dir = _resolve_report_dir(args)
        # 不要把报告写回正在抢救的源卷（例如从 U 盘目录直接双击 exe）。
        if target_kind == "volume" and len(raw_target) >= 6 and raw_target[4].isalpha():
            source_drive = raw_target[4].upper() + ":"
            if report_dir.drive.upper() == source_drive:
                fallback = store.data_dir / "reports" / f"{report_prefix}_{_timestamp()}"
                print(
                    f"警告: 报告目录位于源卷 {source_drive} 上，改为 {fallback}",
                    file=sys.stderr,
                )
                report_dir = fallback
        try:
            report_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            fallback = store.data_dir / "reports" / f"{report_prefix}_{_timestamp()}"
            print(
                f"警告: 无法创建报告目录 {report_dir}（{exc}），改用 {fallback}",
                file=sys.stderr,
            )
            report_dir = fallback
            report_dir.mkdir(parents=True, exist_ok=True)
        _LAST_REPORT_DIR = report_dir
        config_data = config.to_dict()
        config_data.update(
            {
                "base": base,
                "size": size,
                "raw_target": raw_target,
                "report_dir": str(report_dir),
                "final_surgical": final_surgical,
                "final_surgical_pause_every": final_pause_every,
                "final_surgical_pause_seconds": final_pause_seconds,
            }
        )
        if check_mode:
            config_data["mode"] = "check"
            config_data["check_quick"] = bool(getattr(args, "_check_quick", False))
            config_data["check_preset"] = (
                mode_presets.QUICK_CHECK.key
                if getattr(args, "_check_quick", False)
                else mode_presets.STANDARD_CHECK.key
            )
        image_path: Path | None = None
        if args.make_image:
            image_path = Path(args.make_image).expanduser().resolve()
            try:
                _check_image_location(args, image_path, size, target_kind, raw_target)
                image_writer = ImageWriter(
                    image_path, size, overwrite=bool(args.overwrite_image)
                )
            except (ImageError, OSError) as exc:
                eventlog.exception("ERROR", exc, "无法创建抢救镜像", image=str(image_path))
                print(f"无法创建抢救镜像: {exc}", file=sys.stderr)
                return 2
            config_data["image_path"] = str(image_path)
            print(f"抢救镜像: {image_path}（预分配 {human_size(size)}）", file=sys.stderr)

        scan_id = store.create_scan(
            target=raw_target,
            target_kind=target_kind,
            label=args.label or "",
            fs_type=meta.fs_type if meta else "未解析",
            sector_size=reader.sector_size,
            cluster_size=meta.cluster_size if meta else 0,
            total_bytes=size,
            config=config_data,
        )
        _LAST_SCAN_ID = scan_id
        print(f"\n扫描记录 #{scan_id} 已创建，写入计划 {len(plan.regions)} 段 ...", file=sys.stderr)
        store.save_plan(scan_id, plan.to_rows())
        if filemap is not None and filemap.entries:
            print(f"缓存文件映射 {len(filemap.entries)} 条 ...", file=sys.stderr)
            store.save_files(scan_id, filemap.entries, risky=plan.risky_paths)
        if filemap is not None:
            store.merge_stats(
                scan_id,
                {"warnings": filemap.warnings, "fs_stats": filemap.stats},
            )
        _log_scan_params(
            scan_id=scan_id,
            raw_target=raw_target,
            target_kind=target_kind,
            image_path=str(image_path) if image_path is not None else (
                str(Path(args.image).expanduser().resolve()) if args.image else None
            ),
            size=size,
            config=config,
            reader=reader,
            plan=plan,
            report_dir=report_dir,
        )

        printer = ProgressPrinter()
        stats: dict = {}
        status_code = 0

        def _on_target_changed(path: str) -> None:
            nonlocal raw_target
            raw_target = path

        while True:
            # 每次尝试都从数据库读取最新断点：首次是 (0,0)，掉盘重连后是已保存的进度。
            progress_row = store.get_scan(scan_id)
            resume_region = int(progress_row["resume_region"] or 0) if progress_row else 0
            resume_offset = int(progress_row["resume_offset"] or 0) if progress_row else 0
            resume_pass = int(progress_row["resume_pass"] or 1) if progress_row else 1
            try:
                engine = ScanEngine(
                    reader, store, scan_id, config, progress=printer, image=image_writer
                )
                stats = _run_engine_interruptible(
                    engine,
                    plan,
                    resume_region=resume_region,
                    resume_offset=resume_offset,
                    resume_pass=resume_pass,
                )
                break
            except DeviceLost as exc:
                printer.done()
                print(f"\n⚠️ 设备掉线: {exc}", file=sys.stderr)
                if image_writer is not None:
                    try:
                        image_writer.sync()
                    except ImageError as image_exc:
                        print(f"镜像刷盘失败: {image_exc}", file=sys.stderr)
                row = store.get_scan(scan_id)
                offset_now = int(row["resume_offset"] or 0) if row else 0
                old_sector = int(getattr(reader, "sector_size", 0) or 0)
                try:
                    reader.close()
                except Exception:
                    pass
                new_reader = _try_auto_reset(
                    args,
                    raw_target,
                    target_kind,
                    base,
                    size,
                    scan_id=scan_id,
                    offset=offset_now,
                    store=store,
                    pass_no=resume_pass,
                    sector_size=old_sector,
                    on_target_changed=_on_target_changed,
                )
                if new_reader is None:
                    new_reader = _wait_for_device(
                        args,
                        raw_target,
                        target_kind,
                        base,
                        size,
                        scan_id=scan_id,
                        offset=offset_now,
                        pass_no=resume_pass,
                        sector_size=old_sector,
                        store=store,
                        on_target_changed=_on_target_changed,
                    )
                if new_reader is None:
                    status_code = 3
                    break
                reader = new_reader
                store.update_scan(scan_id, status="running", error="")
                printer = ProgressPrinter()
                continue
        printer.done()

        status = (stats or {}).get("status") or (
            "device_lost" if status_code == 3 else "aborted"
        )
        if status == "paused":
            status_code = 130
        elif status == "done":
            status_code = 0
        elif status == "device_lost":
            status_code = 3
        elif status == "aborted":
            status_code = 1

        if status == "done" and final_surgical and image_writer is not None:
            stats, status, status_code = _run_final_surgical(
                reader,
                store,
                scan_id,
                image_writer,
                pause_every=final_pause_every,
                pause_seconds=final_pause_seconds,
                timeout_s=config.timeout_s,
                progress=printer,
            )
            printer.done()

        summary = stats or store.stats(scan_id)
        _log_scan_end(scan_id, status, summary, status_code)
        done_total = int(summary.get("scanned_bytes") or 0) + int(summary.get("bad_bytes") or 0)
        print(
            f"\n扫描#{scan_id} {STATUS_TEXT.get(status, status)}: "
            f"已处理 {human_size(done_total)}"
            f"（健康 {human_size(summary.get('healthy_bytes'))} / 慢 {human_size(summary.get('slow_bytes'))}"
            f" / 坏 {human_size(summary.get('bad_bytes'))}"
            f" / 逃逸 {human_size(summary.get('escaped_bytes'))}"
            f" / 补扫找回 {human_size(summary.get('rescued_bytes'))}）"
            f"  用时 {summary.get('elapsed_s', 0)} s",
            file=sys.stderr,
        )
        if summary.get("rescan_bad_bytes"):
            print(
                f"第二轮 4K 补扫确认坏块: {human_size(summary.get('rescan_bad_bytes'))}"
                f"（补扫 {summary.get('rescan_done_jobs', 0)}/{summary.get('rescan_jobs', 0)} 个区间）",
                file=sys.stderr,
            )
        if summary.get("auto_reset_attempts") or summary.get("auto_reset_skipped"):
            reset_text = (
                f"USB 软复位: 尝试 {summary.get('auto_reset_attempts', 0)} 次，"
                f"{'成功' if summary.get('auto_reset_success') else '未成功'}"
            )
            if summary.get("auto_reset_circuit_broken"):
                reset_text += (
                    f"；已熔断，后续跳过 {summary.get('auto_reset_skipped', 0)} 次"
                    f"（直接人工拔插）"
                )
            print(reset_text, file=sys.stderr)
        if summary.get("surgical_recovered_bytes"):
            print(f"4K 定点找回: {format_surgical_summary(summary)}", file=sys.stderr)
        if summary.get("inline_surgical_recovered_bytes") or summary.get("inline_surgical_events"):
            print(
                f"内联 4K 降级找回: {human_size(summary.get('inline_surgical_recovered_bytes'))}"
                f"（事件 {summary.get('inline_surgical_events', 0)} 次，"
                f"确认坏 {human_size(summary.get('inline_surgical_bad_bytes'))}，"
                f"冷却 {summary.get('inline_surgical_cooldown_s', 0)} s）",
                file=sys.stderr,
            )
        if summary.get("image_error"):
            print(f"⚠️ 镜像写入异常: {summary['image_error']}", file=sys.stderr)
        if image_writer is not None:
            print(f"镜像已写入: {human_size(image_writer.written)} / {human_size(size)}", file=sys.stderr)
        if check_mode:
            report, outputs = _generate_check_outputs(
                store,
                scan_id,
                report_dir,
                preset_key=config_data.get("check_preset"),
            )
            _print_check_summary(report, outputs)
            _open_outputs(outputs, report_dir, args, kind="folder")
        elif not args.no_export:
            print("\n生成报告:", file=sys.stderr)
            outputs = _generate_outputs(store, scan_id, report_dir, max_files=int(args.web_files))
            _print_outputs(outputs, report_dir)
            _open_outputs(outputs, report_dir, args, kind="folder")
        if status_code == 130:
            print(f"\n已中断，断点已保存。续传: resilientdisk resume {scan_id}", file=sys.stderr)
        elif status_code == 3:
            print(f"\n断点已保存。重新插拔设备后运行: resilientdisk resume {scan_id}", file=sys.stderr)
        _print_log_path()
        return status_code
    finally:
        if image_writer is not None:
            try:
                image_writer.close()
            except Exception:
                pass
        try:
            reader.close()
        except Exception:
            pass
        if store is not None:
            store.close()


def _normalize_drive_arg(raw: str | None) -> str | None:
    """把 E / E: / E:\\ 规范化为 E:；不是单盘符则返回 None。"""
    text = str(raw or "").strip().rstrip("\\/")
    if text.endswith(":"):
        text = text[:-1]
    if len(text) == 1 and text.isascii() and text.isalpha():
        return text.upper() + ":"
    return None


def cmd_check(args) -> int:
    """V1.3.0 只读体检：复用 scan 的只读单遍引擎，但固定禁用后续恢复阶段。"""
    volume_raw = getattr(args, "volume", None)
    image = getattr(args, "image", None)
    if image and volume_raw:
        print("体检目标只能指定盘符或 --image 之一", file=sys.stderr)
        return 2
    if not image and not volume_raw:
        print("必须指定盘符，例如: resilientdisk check E:", file=sys.stderr)
        return 2
    config = _check_config(args)
    argv = ["scan"]
    if image:
        argv += ["--image", str(image)]
    else:
        volume = _normalize_drive_arg(volume_raw)
        if not volume:
            print(f"无效盘符: {volume_raw}（示例: E 或 E:）", file=sys.stderr)
            return 2
        argv += ["--volume", volume]
    if getattr(args, "no_fs", False):
        argv.append("--no-fs")
    if getattr(args, "max_bytes", "0") not in (None, "", "0", 0):
        argv += ["--max-bytes", str(args.max_bytes)]
    if getattr(args, "yes", False):
        argv.append("--yes")
    if getattr(args, "no_open", False):
        argv.append("--no-open")
    if getattr(args, "allow_large", False):
        argv.append("--allow-large")
    if getattr(args, "overwrite_image", False):
        argv.append("--overwrite-image")
    if getattr(args, "create_image", None):
        argv += ["--make-image", str(args.create_image)]
    if getattr(args, "output_dir", None):
        argv += ["--output-dir", str(args.output_dir)]
    argv += ["--no-rescan", "--no-blacklist", "--label", "体检"]
    scan_args = build_parser().parse_args(argv)
    scan_args.db = getattr(args, "db", None)
    scan_args._config_override = config
    scan_args._check_mode = True
    scan_args._check_quick = bool(getattr(args, "quick", False))
    if not getattr(scan_args, "output_dir", None):
        # 需求指定默认目录 ResilientDisk_Reports/check_<时间戳>/。
        scan_args.output_dir = str(_new_report_dir(prefix="check"))
    return cmd_scan(scan_args)


def _unfinished_progress(row) -> str:
    stats = json.loads(row["stats_json"] or "{}")
    planned = int(stats.get("planned_bytes") or row["total_bytes"] or 0)
    done = int(stats.get("scanned_bytes") or 0) + int(stats.get("bad_bytes") or 0)
    if planned > 0:
        percent = min(100.0, done * 100.0 / planned)
        return f"{percent:.1f}% ({done}/{planned} B)"
    return "-"


def _unfinished_scan_table(rows) -> str:
    body = []
    for index, row in enumerate(rows, 1):
        config = json.loads(row["config_json"] or "{}")
        image = "是" if config.get("image_path") else "否"
        body.append(
            [
                index,
                row["id"],
                row["target"],
                row["fs_type"] or "-",
                STATUS_TEXT.get(row["status"], row["status"]),
                _unfinished_progress(row),
                row["updated_at"] or row["started_at"] or "-",
                image,
            ]
        )
    return _table(
        ["序号", "scan_id", "目标盘", "文件系统", "状态", "进度", "最后活动时间", "已建镜像"],
        body,
    )


def _choose_unfinished_scan(rows):
    """TTY 下选择未完成扫描；返回 sqlite3.Row 或 None（退出）。"""
    while True:
        raw = input("请输入要续传的序号（q 退出）: ").strip()
        if raw.lower() in ("q", "quit", "exit"):
            return None
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(rows):
                return rows[index - 1]
        print("  ✗ 输入无效，请输入列表中的序号。")


def cmd_resume(args) -> int:
    store = Store(args.db)
    selected_id = getattr(args, "scan_id", None)
    latest = bool(getattr(args, "latest", False))
    if selected_id is not None and latest:
        print("resume <id> 与 --latest 不能同时使用", file=sys.stderr)
        store.close()
        return 2
    if selected_id is None:
        if latest:
            row = store.latest_unfinished_scan()
            if row is None:
                print("没有未完成的扫描，无需续传。")
                store.close()
                return 0
            selected_id = int(row["id"])
        else:
            rows = store.list_unfinished_scans()
            if not rows:
                print("没有未完成的扫描，无需续传。")
                store.close()
                return 0
            print("未完成的扫描（按最后活动时间倒序）：")
            print(_unfinished_scan_table(rows))
            if not _can_prompt():
                print(
                    "错误: 非交互环境无法交互选择续传扫描；"
                    "请使用 `resilientdisk resume <id>` 或 `resilientdisk resume --latest`。",
                    file=sys.stderr,
                )
                store.close()
                return 2
            chosen = _choose_unfinished_scan(rows)
            if chosen is None:
                print("已取消。")
                store.close()
                return 0
            selected_id = int(chosen["id"])
            print(f"已选择扫描 #{selected_id}。")
    args.scan_id = int(selected_id)
    row = store.get_scan(int(selected_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    global _LAST_REPORT_DIR
    _LAST_REPORT_DIR = None
    eventlog.start(
        avoid_drive=_source_drive_of_target(row["target"] or "", row["target_kind"])
    )
    if row["status"] == "done":
        print(f"扫描 #{row['id']} 已完成，无需续传", file=sys.stderr)
        store.close()
        return 0
    plan = _plan_from_store(store, row)
    if not plan.regions:
        print("找不到该扫描的计划文件，无法续传（请重新扫描）", file=sys.stderr)
        store.close()
        return 2
    config_data = json.loads(row["config_json"] or "{}")
    config = ScanConfig.from_dict(config_data)
    if getattr(args, "no_rescan", False):
        config.rescan_enabled = False
    if getattr(args, "rescan_step", None) is not None:
        config.rescan_step = int(parse_size(args.rescan_step, config.rescan_step))
    if getattr(args, "rescan_timeout", None) is not None:
        config.rescan_timeout_s = float(args.rescan_timeout)
    if getattr(args, "forced_escape_step", None) is not None:
        config.forced_escape_step = int(
            parse_size(args.forced_escape_step, config.forced_escape_step)
        )
    args.timeout = config.timeout_s
    _print_gentle_config(config)
    is_check_scan = config_data.get("mode") == "check"
    report_prefix = "check" if is_check_scan else "scan"
    report_dir = _resolve_report_dir(args, config_data, int(row["id"]))
    if row["target_kind"] == "volume" and len(row["target"] or "") >= 6 and row["target"][4].isalpha():
        source_drive = row["target"][4].upper() + ":"
        if report_dir.drive.upper() == source_drive:
            fallback = store.data_dir / "reports" / f"{report_prefix}_{_timestamp()}"
            print(f"警告: 报告目录位于源卷 {source_drive} 上，改为 {fallback}", file=sys.stderr)
            report_dir = fallback
    if getattr(args, "output_dir", None):
        store.update_config(int(row["id"]), report_dir=str(report_dir))
    _LAST_REPORT_DIR = report_dir
    image_file = _image_path_from_config(config_data)
    image_path = (
        image_file if image_file is not None and not getattr(args, "no_image", False) else None
    )
    try:
        reader = reopen_target(row)
    except PermissionError as exc:
        eventlog.exception("ERROR", exc, "续传打开目标失败（权限不足）", scan_id=int(row["id"]))
        print(f"错误: {exc}", file=sys.stderr)
        store.close()
        return 2
    except OSError as exc:
        eventlog.exception("ERROR", exc, "续传重新打开目标失败", scan_id=int(row["id"]))
        print(f"重新打开目标失败: {exc}", file=sys.stderr)
        # V1.1.0：拔插后盘符漂移（E: → F:）。按健康插入时捕获的 InstanceID /
        # 卷序列号重新扫描当前系统，命中后自动改用新路径并写回数据库。
        reader = None
        if row["target_kind"] == "volume":
            reader, _new_path, remap_result = _reopen_after_remap(
                row["target"],
                row["target_kind"],
                int(config_data.get("base") or 0),
                int(config_data.get("size") or 0),
                float(config_data.get("timeout_s") or 30.0),
                store=store,
                scan_id=int(row["id"]),
            )
            if reader is None and remap_result is not None and remap_result.reason:
                print(
                    f"提示: {remap_result.reason}；请确认设备已插好，"
                    f"没有盘符时到【磁盘管理】手动分配后再 resume。",
                    file=sys.stderr,
                )
            refreshed = store.get_scan(int(row["id"]))
            if refreshed is not None:
                row = refreshed
        if reader is None:
            print(
                "（可双击同目录 fix_drive_letter.bat 清理幽灵盘符，"
                "或在【磁盘管理】确认新盘符后重试 resume）",
                file=sys.stderr,
            )
            store.close()
            return 2
    binding = None
    if row["target_kind"] == "volume":
        binding = _capture_binding_if_needed(store, row["target"])
    _log_scan_start(
        row["target"], row["target_kind"], int(row["total_bytes"] or 0),
        int(config_data.get("base") or 0), reader,
        row["fs_type"] or None, int(row["cluster_size"] or 0) or None, binding,
    )
    resume_lba = (
        int(row["resume_offset"] or 0) // max(1, int(reader.sector_size))
        if int(row["resume_pass"] or 1) < 2
        else None
    )
    eventlog.info(
        "RESUME", "续传从断点恢复",
        scan_id=int(row["id"]),
        lba=resume_lba,
        offset=int(row["resume_offset"] or 0),
        region=int(row["resume_region"] or 0),
        pass_no=int(row["resume_pass"] or 1),
        reset_method="resume",
    )
    _log_scan_params(
        scan_id=int(row["id"]),
        raw_target=row["target"],
        target_kind=row["target_kind"],
        image_path=str(image_path) if image_path is not None else None,
        size=int(row["total_bytes"] or 0),
        config=config,
        reader=reader,
        plan=plan,
        report_dir=report_dir,
    )

    image_writer = None
    if image_path is not None and not getattr(args, "no_image", False):
        try:
            image_writer = ImageWriter(image_path, int(row["total_bytes"] or 0), resume=True)
        except (ImageError, OSError) as exc:
            print(f"无法续写抢救镜像: {exc}", file=sys.stderr)
            reader.close()
            store.close()
            return 2

    resume_pass_text = (
        "第二轮回头补扫"
        if int(row["resume_pass"] or 1) >= 2
        else f"第 {row['resume_region']} 段偏移 {human_size(row['resume_offset'])}"
    )
    print(
        f"续传 #{row['id']}：从{resume_pass_text}继续",
        file=sys.stderr,
    )
    store.update_scan(int(row["id"]), status="running", error="")
    printer = ProgressPrinter()
    stats: dict = {}
    status_code = 0
    target_path = row["target"]

    def _on_target_changed(path: str) -> None:
        nonlocal target_path
        target_path = path

    try:
        while True:
            # 每次重试都读取最新断点，避免掉盘重连后从头开始。
            progress_row = store.get_scan(int(row["id"]))
            resume_region = int(progress_row["resume_region"] or 0) if progress_row else 0
            resume_offset = int(progress_row["resume_offset"] or 0) if progress_row else 0
            resume_pass = int(progress_row["resume_pass"] or 1) if progress_row else 1
            try:
                engine = ScanEngine(
                    reader, store, int(row["id"]), config, progress=printer, image=image_writer
                )
                stats = _run_engine_interruptible(
                    engine,
                    plan,
                    resume_region=resume_region,
                    resume_offset=resume_offset,
                    resume_pass=resume_pass,
                )
                break
            except DeviceLost as exc:
                printer.done()
                print(f"\n⚠️ 设备再次掉线: {exc}", file=sys.stderr)
                if image_writer is not None:
                    try:
                        image_writer.sync()
                    except ImageError as image_exc:
                        print(f"镜像刷盘失败: {image_exc}", file=sys.stderr)
                fresh = store.get_scan(int(row["id"]))
                offset_now = int(fresh["resume_offset"] or 0) if fresh else 0
                old_sector = int(getattr(reader, "sector_size", 0) or 0)
                try:
                    reader.close()
                except Exception:
                    pass
                new_reader = _try_auto_reset(
                    args,
                    target_path,
                    row["target_kind"],
                    int(config_data.get("base") or 0),
                    int(config_data.get("size") or 0),
                    scan_id=int(row["id"]),
                    offset=offset_now,
                    store=store,
                    pass_no=resume_pass,
                    sector_size=old_sector,
                    on_target_changed=_on_target_changed,
                )
                if new_reader is None:
                    new_reader = _wait_for_device(
                        args,
                        target_path,
                        row["target_kind"],
                        int(config_data.get("base") or 0),
                        int(config_data.get("size") or 0),
                        scan_id=int(row["id"]),
                        offset=offset_now,
                        pass_no=resume_pass,
                        sector_size=old_sector,
                        store=store,
                        on_target_changed=_on_target_changed,
                    )
                if new_reader is None:
                    status_code = 3
                    break
                reader = new_reader
                store.update_scan(int(row["id"]), status="running", error="")
                printer = ProgressPrinter()
                continue
        printer.done()
        status = (stats or {}).get("status") or (
            "device_lost" if status_code == 3 else "aborted"
        )
        if status == "paused":
            status_code = 130
        elif status == "done":
            status_code = 0
        elif status == "device_lost":
            status_code = 3
        elif status == "aborted":
            status_code = 1
        if (
            status == "done"
            and not is_check_scan
            and bool(config_data.get("final_surgical"))
            and image_writer is not None
        ):
            stats, status, status_code = _run_final_surgical(
                reader,
                store,
                int(row["id"]),
                image_writer,
                pause_every=int(config_data.get("final_surgical_pause_every", 64) or 0),
                pause_seconds=float(
                    config_data.get("final_surgical_pause_seconds", 1.0) or 0.0
                ),
                timeout_s=config.timeout_s,
                progress=printer,
            )
            printer.done()
        summary = stats or store.stats(int(row["id"]))
        _log_scan_end(int(row["id"]), status, summary, status_code)
        done_total = int(summary.get("scanned_bytes") or 0) + int(summary.get("bad_bytes") or 0)
        print(
            f"\n续传#{row['id']} {STATUS_TEXT.get(status, status)}: "
            f"已处理 {human_size(done_total)}"
            f"  坏块 {human_size(summary.get('bad_bytes'))}"
            f"  逃逸 {human_size(summary.get('escaped_bytes'))}"
            f"  补扫找回 {human_size(summary.get('rescued_bytes'))}",
            file=sys.stderr,
        )
        if summary.get("rescan_bad_bytes"):
            print(
                f"第二轮 4K 补扫确认坏块: {human_size(summary.get('rescan_bad_bytes'))}"
                f"（补扫 {summary.get('rescan_done_jobs', 0)}/{summary.get('rescan_jobs', 0)} 个区间）",
                file=sys.stderr,
            )
        if summary.get("auto_reset_attempts") or summary.get("auto_reset_skipped"):
            reset_text = (
                f"USB 软复位: 尝试 {summary.get('auto_reset_attempts', 0)} 次，"
                f"{'成功' if summary.get('auto_reset_success') else '未成功'}"
            )
            if summary.get("auto_reset_circuit_broken"):
                reset_text += (
                    f"；已熔断，后续跳过 {summary.get('auto_reset_skipped', 0)} 次"
                )
            print(reset_text, file=sys.stderr)
        if summary.get("surgical_recovered_bytes"):
            print(f"4K 定点找回: {format_surgical_summary(summary)}", file=sys.stderr)
        if summary.get("inline_surgical_recovered_bytes") or summary.get("inline_surgical_events"):
            print(
                f"内联 4K 降级找回: {human_size(summary.get('inline_surgical_recovered_bytes'))}"
                f"（事件 {summary.get('inline_surgical_events', 0)} 次，"
                f"确认坏 {human_size(summary.get('inline_surgical_bad_bytes'))}，"
                f"冷却 {summary.get('inline_surgical_cooldown_s', 0)} s）",
                file=sys.stderr,
            )
        if is_check_scan:
            report, outputs = _generate_check_outputs(
                store,
                int(row["id"]),
                report_dir,
                preset_key=config_data.get("check_preset"),
            )
            _print_check_summary(report, outputs)
            _open_outputs(outputs, report_dir, args, kind="folder")
        elif not args.no_export:
            print("\n更新报告:", file=sys.stderr)
            outputs = _generate_outputs(store, int(row["id"]), report_dir, max_files=int(args.web_files))
            _print_outputs(outputs, report_dir)
            _open_outputs(outputs, report_dir, args, kind="folder")
        if status_code == 130:
            print(f"\n已中断，可继续 resume {row['id']}", file=sys.stderr)
        _print_log_path()
        return status_code
    finally:
        if image_writer is not None:
            try:
                image_writer.close()
            except Exception:
                pass
        try:
            reader.close()
        except Exception:
            pass
        store.close()


def cmd_surgical(args) -> int:
    """4K 极限定点回扫：只针对已知坏块区间，把还能读出的 4K 片段救回 .img。"""
    store = Store(args.db)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    scan_id = int(row["id"])
    eventlog.start(
        avoid_drive=_source_drive_of_target(row["target"] or "", row["target_kind"])
    )
    total_bytes = int(row["total_bytes"] or 0)
    config_data = json.loads(row["config_json"] or "{}")
    base = int(config_data.get("base") or 0)
    size = int(config_data.get("size") or 0) or total_bytes
    timeout_s = float(config_data.get("timeout_s") or 30.0)

    if not _warn_large_target(total_bytes, args):
        store.close()
        return 0

    print(
        f"4K 定点回扫 扫描#{scan_id}：{row['target']}（{human_size(total_bytes)}）",
        file=sys.stderr,
    )
    target_path = row["target"]
    try:
        reader = reopen_target(row)
    except PermissionError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        store.close()
        return 2
    except OSError as exc:
        print(f"重新打开目标失败: {exc}", file=sys.stderr)
        reader, target_path, remap_result = _reopen_after_remap(
            target_path, row["target_kind"], base, size, timeout_s,
            store=store, scan_id=scan_id,
        )
        if reader is None:
            if remap_result is not None and remap_result.reason:
                print(f"提示: {remap_result.reason}", file=sys.stderr)
            store.close()
            return 2
        refreshed = store.get_scan(scan_id)
        if refreshed is not None:
            row = refreshed

    if not store.bad_blocks(scan_id, state="bad") and not store.surgical_jobs(scan_id):
        print("没有需要 4K 定点回扫的坏块。", file=sys.stderr)
        _log_surgical_end(scan_id, "done", store.stats(scan_id), 0)
        reader.close()
        store.close()
        return 0

    # V1.1.1：过滤/冷却参数在打开镜像前先解析并校验，避免参数写错还创建空镜像。
    try:
        offset_start = getattr(args, "offset_start", None)
        offset_end = getattr(args, "offset_end", None)
        offset_start = (
            int(parse_size(offset_start, 0)) if offset_start not in (None, "") else None
        )
        offset_end = (
            int(parse_size(offset_end, 0)) if offset_end not in (None, "") else None
        )
        if offset_start is not None and offset_start < 0:
            raise SurgicalFilterError("--offset-start 不能为负数")
        if offset_end is not None and offset_end < 0:
            raise SurgicalFilterError("--offset-end 不能为负数")
        if offset_start is not None and offset_end is not None and offset_end <= offset_start:
            raise SurgicalFilterError("--offset-end 必须大于 --offset-start")
        if offset_start is not None and total_bytes and offset_start >= total_bytes:
            raise SurgicalFilterError(
                f"--offset-start {offset_start} 超出目标容量 {total_bytes}"
            )
        config = SurgicalConfig(
            step=int(parse_size(getattr(args, "step", "4K"), 4096)),
            timeout_s=float(getattr(args, "timeout", 3.0) or 3.0),
            retries=max(0, int(getattr(args, "retries", 0) or 0)),
            cooldown_s=max(0.0, float(getattr(args, "cooldown", 0.0) or 0.0)),
            max_bytes=int(parse_size(getattr(args, "max_bytes", "0"), 0) or 0),
            pause_every=max(0, int(getattr(args, "surgical_pause_every", 0) or 0)),
            pause_seconds=max(
                0.0, float(getattr(args, "surgical_pause_seconds", 2.0) or 0.0)
            ),
            offset_start=offset_start,
            offset_end=offset_end,
            file=str(getattr(args, "file", None) or ""),
        )
        if config.step < 512:
            raise SurgicalFilterError("--step 不能小于 512")
    except (SurgicalFilterError, ValueError, TypeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        _log_surgical_end(scan_id, "error", store.stats(scan_id), 2)
        reader.close()
        store.close()
        return 2
    if config.file:
        try:
            file_runs, matched_paths = surgical_load_file_runs(
                store, scan_id, int(row["cluster_size"] or 0), config.file
            )
        except SurgicalFilterError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            _log_surgical_end(scan_id, "error", store.stats(scan_id), 2)
            reader.close()
            store.close()
            return 2
        shown = ", ".join(matched_paths[:5])
        more = f" … 另 {len(matched_paths) - 5} 个" if len(matched_paths) > 5 else ""
        print(
            f"--file 命中 {len(matched_paths)} 个文件（{len(file_runs)} 段 Runlist）: {shown}{more}",
            file=sys.stderr,
        )

    image_path: Path | None = None
    image_writer = None
    try:
        explicit = getattr(args, "image", None)
        if explicit:
            image_path = Path(explicit).expanduser().resolve()
        else:
            image_path = _image_path_from_config(config_data)
        if image_path is None:
            default_dir = Path.cwd() / "ResilientDisk_Images"
            source_drive = _source_drive_of_target(target_path, row["target_kind"])
            if source_drive and default_dir.drive.upper() == f"{source_drive.upper()}:":
                default_dir = store.data_dir / "images"
            default_dir.mkdir(parents=True, exist_ok=True)
            image_path = default_dir / f"surgical_scan{scan_id}.img"
        _check_image_location(args, image_path, total_bytes, row["target_kind"], target_path)
        resume_image = image_path.exists() and image_path.stat().st_size > 0
        image_writer = ImageWriter(image_path, total_bytes, resume=resume_image)
        print(
            f"定点回扫镜像: {image_path}"
            f"（{'续写已有文件' if resume_image else '新建'}，容量 {human_size(total_bytes)}）",
            file=sys.stderr,
        )
    except (ImageError, OSError) as exc:
        print(f"无法创建/续写定点回扫镜像: {exc}", file=sys.stderr)
        reader.close()
        store.close()
        return 2

    report_dir = _resolve_report_dir(args, config_data, scan_id)
    args.timeout = config.timeout_s
    printer = ProgressPrinter()
    stats: dict = {}
    status_code = 0
    print(
        "口径说明: 百分比与“累计”为累计口径；“本次”、均速与 ETA 只按本次会话计算。",
        file=sys.stderr,
    )
    if config.pause_every > 0 and config.pause_seconds > 0:
        print(
            f"主动冷却: 每成功读取 {config.pause_every} 个块后暂停 "
            f"{config.pause_seconds:g} s（暂停不计入 IO 耗时）",
            file=sys.stderr,
        )
    if config.offset_start is not None or config.offset_end is not None:
        print(
            f"偏移过滤: [{human_size(config.offset_start or 0)}, "
            f"{human_size(config.offset_end) if config.offset_end is not None else '目标末尾'})"
            "（按 --step 向外对齐）",
            file=sys.stderr,
        )

    def _on_target_changed(path: str) -> None:
        nonlocal target_path
        target_path = path

    try:
        while True:
            runner = SurgicalRunner(
                reader, store, scan_id, config,
                image=image_writer, progress=printer,
                label=f"定点回扫 #{scan_id}",
            )
            try:
                stats = runner.run()
                break
            except SurgicalFilterError as exc:
                printer.done()
                print(f"错误: {exc}", file=sys.stderr)
                status_code = 2
                stats = store.stats(scan_id)
                break
            except DeviceLost as exc:
                printer.done()
                print(f"\n⚠️ 定点回扫时设备掉线: {exc}", file=sys.stderr)
                try:
                    image_writer.sync()
                except ImageError as image_exc:
                    print(f"镜像刷盘失败: {image_exc}", file=sys.stderr)
                old_sector = int(getattr(reader, "sector_size", 0) or 0)
                try:
                    reader.close()
                except Exception:
                    pass
                new_reader = _try_auto_reset(
                    args, target_path, row["target_kind"], base, size,
                    scan_id=scan_id, offset=0, store=store, pass_no=3,
                    sector_size=old_sector, on_target_changed=_on_target_changed,
                )
                if new_reader is None:
                    new_reader = _wait_for_device(
                        args, target_path, row["target_kind"], base, size,
                        scan_id=scan_id, offset=0, pass_no=3,
                        sector_size=old_sector, store=store,
                        on_target_changed=_on_target_changed,
                    )
                if new_reader is None:
                    status_code = 3
                    break
                reader = new_reader
                printer = ProgressPrinter()
                continue
            except ScanStopped:
                printer.done()
                print("\n已中断，定点回扫断点已保存。", file=sys.stderr)
                status_code = 130
                stats = store.stats(scan_id)
                break
    finally:
        printer.done()
        try:
            image_writer.sync()
        except Exception:
            pass
        image_writer.close()
        try:
            reader.close()
        except Exception:
            pass

    summary = stats or store.stats(scan_id)
    end_status = (
        "done" if status_code == 0 else
        "device_lost" if status_code == 3 else
        "interrupted" if status_code == 130 else
        "error"
    )
    _log_surgical_end(scan_id, end_status, summary, status_code)
    if status_code == 2:
        print("\n定点回扫未完成：参数或过滤条件有误，队列未改动。", file=sys.stderr)
    else:
        print(f"\n定点回扫完成: {format_surgical_summary(summary)}", file=sys.stderr)
    if status_code == 3:
        print(
            "断点已保存。重新插拔设备后重新执行同一条 surgical 命令即可续跑。",
            file=sys.stderr,
        )
    elif status_code == 130:
        print(
            f"已中断。重新执行 `resilientdisk surgical {scan_id}` 可从断点继续。",
            file=sys.stderr,
        )
    if not getattr(args, "no_export", False):
        print("\n更新报告:", file=sys.stderr)
        outputs = _generate_outputs(store, scan_id, report_dir, max_files=int(getattr(args, "web_files", 80)))
        _print_outputs(outputs, report_dir)
        _open_outputs(outputs, report_dir, args, kind="folder")
    _print_log_path()
    store.close()
    return status_code


def cmd_verify(args) -> int:
    """镜像完整性自检：只读镜像文件，绝不打开任何物理设备。"""
    store = Store(args.db)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    scan_id = int(row["id"])
    eventlog.start(
        avoid_drive=_source_drive_of_target(row["target"] or "", row["target_kind"])
    )
    config_data = json.loads(row["config_json"] or "{}")
    explicit_image = getattr(args, "image", None)
    if explicit_image:
        image_path = Path(explicit_image).expanduser().resolve()
    else:
        configured = _image_path_from_config(config_data)
        if configured is None and row["target_kind"] == "image" and row["target"]:
            # 直接扫描 .img 时没有独立输出镜像，被扫描的这个镜像文件就是镜像。
            configured = Path(str(row["target"]))
        if configured is None:
            print(
                "该扫描没有记录镜像路径，请用 --image 指定要校验的镜像文件。",
                file=sys.stderr,
            )
            store.close()
            return 2
        image_path = configured.expanduser().resolve()
    if not image_path.is_file():
        print(f"镜像文件不存在: {image_path}", file=sys.stderr)
        store.close()
        return 2
    try:
        sample_count = max(0, int(getattr(args, "sample_count", 32) or 0))
    except (TypeError, ValueError):
        print("--sample-count 必须是非负整数", file=sys.stderr)
        store.close()
        return 2
    try:
        result = image_verify.verify_image(
            store, scan_id, image_path, sample_count=sample_count
        )
        store.update_scan(scan_id, verify_json=to_json(result, compact=True))
        explicit_output = getattr(args, "output", None)
        if explicit_output:
            output = Path(explicit_output).expanduser()
        else:
            stored_dir = config_data.get("report_dir")
            output = (
                Path(stored_dir).expanduser()
                if stored_dir
                else _new_report_dir(scan_id)
            )
        outputs = image_verify.write_reports(result, output, scan_id=scan_id)
    except (OSError, KeyError, ValueError) as exc:
        print(f"verify 失败: {exc}", file=sys.stderr)
        store.close()
        return 2
    eventlog.info(
        "VERIFY", "镜像完整性自检完成（只读镜像文件，不打开物理设备）",
        scan_id=scan_id, image=str(image_path), ok=bool(result.get("ok")),
        sha256=result.get("sha256"), image_size=result.get("image_size"),
        sample_count=sample_count,
        metadata_samples=(result.get("summary") or {}).get("metadata_samples", 0),
        metadata_ok=(result.get("summary") or {}).get("metadata_ok", 0),
        recovered_samples=(result.get("summary") or {}).get("recovered_samples", 0),
        recovered_ok=(result.get("summary") or {}).get("recovered_ok", 0),
        recovered_zero=(result.get("summary") or {}).get("recovered_zero", 0),
    )
    summary = result.get("summary") or {}
    print(f"镜像完整性自检 #{scan_id}: {image_path}")
    print(f"SHA-256: {result.get('sha256')}")
    print(
        f"结论: {'✅ 通过' if result.get('ok') else '❌ 未通过'}  "
        f"元数据 {summary.get('metadata_ok', 0)}/{summary.get('metadata_samples', 0)}  "
        f"找回 4K 样本 {summary.get('recovered_ok', 0)}/{summary.get('recovered_samples', 0)}"
        f"（全零 {summary.get('recovered_zero', 0)}）"
    )
    for warning in result.get("warnings") or []:
        print(f"  提示: {warning}")
    for key, path in outputs.items():
        print(f"  {key:8s} {Path(path).resolve()}")
    _print_log_path()
    store.close()
    return 0 if result.get("ok") else 1


def cmd_scans(args) -> int:
    store = Store(args.db)
    rows = store.list_scans(limit=int(args.limit))
    if args.json:
        print(to_json([dict(row) for row in rows]))
        store.close()
        return 0
    table = []
    for row in rows:
        stats = json.loads(row["stats_json"] or "{}")
        planned = stats.get("planned_bytes") or 0
        done = (stats.get("scanned_bytes") or 0) + (stats.get("bad_bytes") or 0)
        percent = f"{done * 100 / planned:.0f}%" if planned else "-"
        table.append(
            [
                row["id"],
                STATUS_TEXT.get(row["status"], row["status"]),
                row["fs_type"] or "-",
                row["target"],
                percent,
                human_size(stats.get("bad_bytes")),
                row["started_at"],
            ]
        )
    print(_table(["ID", "状态", "文件系统", "目标", "进度", "坏块", "开始时间"], table))
    store.close()
    return 0


def cmd_info(args) -> int:
    store = Store(args.db)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        return 2
    stats = store.stats(int(row["id"]))
    summary = store.bad_summary(int(row["id"]))
    if args.json:
        print(to_json({"scan": dict(row), "stats": stats, "bad": summary}))
        store.close()
        return 0
    binding = (
        store.get_device_binding(row["target"])
        if row["target_kind"] == "volume"
        else None
    )
    instance_text = (
        f"{row_get(binding, 'disk_instance')}（USB={'是' if row_get(binding, 'is_usb') else '否'}）"
        if binding is not None
        else "-（可运行 resilientdisk bind 捕获）"
    )
    print(f"# 扫描 #{row['id']}")
    for key, value in [
        ("目标", f"{row['target']}（{row['target_kind']}）"),
        ("文件系统", row["fs_type"]),
        ("容量", human_size(row["total_bytes"])),
        ("扇区/簇", f"{row['sector_size']} B / {human_size(row['cluster_size'])}"),
        ("状态", STATUS_TEXT.get(row["status"], row["status"])),
        ("开始", row["started_at"]),
        ("结束", row["finished_at"] or "-"),
        (
            "进度",
            "已完成"
            if row["status"] == "done"
            else (
                "第二轮回头补扫（按队列游标续跑）"
                if int(row["resume_pass"] or 1) >= 2
                else f"第 {row['resume_region']} 段 / 偏移 {human_size(row['resume_offset'])}"
            ),
        ),
        ("计划", f"{row['plan_regions']} 段 / 计划文件 {human_size(row['plan_bytes'])}"),
        ("已读", human_size(stats.get("scanned_bytes"))),
        ("健康/慢/坏", f"{human_size(stats.get('healthy_bytes'))} / {human_size(stats.get('slow_bytes'))} / {human_size(stats.get('bad_bytes'))}"),
        ("逃逸跳过", human_size(stats.get("escaped_bytes"))),
        ("补扫找回", human_size(stats.get("rescued_bytes"))),
        (
            "定点找回",
            f"{human_size(stats.get('surgical_recovered_bytes'))}"
            f"（4K 手术，任务 {stats.get('surgical_done_jobs', 0)}/{stats.get('surgical_jobs', 0)}）",
        ),
        (
            "内联找回",
            f"{human_size(stats.get('inline_surgical_recovered_bytes'))}"
            f"（降级事件 {stats.get('inline_surgical_events', 0)} 次，"
            f"确认坏 {human_size(stats.get('inline_surgical_bad_bytes'))}）",
        ),
        (
            "深度找回合计",
            human_size(
                int(stats.get("rescued_bytes") or 0)
                + int(stats.get("surgical_recovered_bytes") or 0)
                + int(stats.get("inline_surgical_recovered_bytes") or 0)
            ),
        ),
        (
            "第二轮补扫",
            f"{stats.get('rescan_done_jobs', 0)}/{stats.get('rescan_jobs', 0)} 个区间，"
            f"确认坏块 {human_size(stats.get('rescan_bad_bytes'))}",
        ),
        ("卷健康检查", f"{stats.get('health_checks', 0)} 次"),
        (
            "USB 软复位",
            f"{stats.get('auto_reset_attempts', 0)} 次 / "
            f"{'成功' if stats.get('auto_reset_success') else '未成功'}",
        ),
        ("设备 InstanceID", instance_text),
        ("镜像", (json.loads(row["config_json"] or "{}").get("image_path") or "-")),
        ("坏块/慢块", f"{summary['bad_blocks']} / {summary['slow_blocks']}"),
        ("跳过文件", f"{stats.get('files_skipped', 0)} 个 / {human_size(stats.get('skipped_bytes'))}"),
        ("高风险文件", str(stats.get("files_risky", 0))),
        ("用时", f"{stats.get('elapsed_s', 0)} s"),
        ("错误", row["error"] or "-"),
    ]:
        print(f"  {key:12s} {value}")
    if stats.get("warnings"):
        print("\n  解析提示:")
        for warning in stats["warnings"]:
            print(f"    - {warning}")
    store.close()
    return 0


def cmd_files(args) -> int:
    store = Store(args.db)
    if store.get_scan(int(args.scan_id)) is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        return 2
    rows = store.files(
        int(args.scan_id),
        limit=int(args.limit),
        risky_only=bool(args.risky),
        grep=args.grep,
    )
    if args.json:
        print(to_json([dict(row) for row in rows]))
        store.close()
        return 0
    table = []
    for row in rows:
        runs = json.loads(row["runs"] or "[]")
        table.append(
            [
                row["path"],
                human_size(row["size"]),
                f"{len(runs)} 段",
                "是" if row["risky"] else "",
                iso_time(row["mtime"]) if row["mtime"] else "-",
            ]
        )
    print(_table(["路径", "大小", "区间", "高风险", "修改时间"], table))
    print(f"\n共 {store.file_count(int(args.scan_id))} 个文件；显示 {len(rows)} 个")
    store.close()
    return 0


def cmd_cluster(args) -> int:
    store = Store(args.db)
    if store.get_scan(int(args.scan_id)) is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        return 2
    gap = int(parse_size(args.gap, 0) or 0)
    data = collect(store, int(args.scan_id), gap=gap, max_files=20_000)
    clusters = data["clusters"]
    if args.json:
        print(to_json(clusters))
        store.close()
        return 0
    if not clusters:
        print("未发现坏块区域。")
        store.close()
        return 0
    table = []
    for index, cluster in enumerate(clusters, 1):
        table.append(
            [
                index,
                human_size(cluster["start"]),
                human_size(cluster["end"]),
                human_size(cluster["size"]),
                cluster["blocks"],
                cluster["slow_blocks"],
                " / ".join(cluster["files"][:3]) or "-",
            ]
        )
    print(_table(["#", "起始", "结束", "大小", "坏块", "慢块", "涉及文件"], table))
    print(f"\n合并间隔: {human_size(gap)}；区域数: {len(clusters)}")
    store.close()
    return 0


def cmd_compare(args) -> int:
    store = Store(args.db)
    gap = int(parse_size(args.gap, 0) or 0)
    clusters = {}
    for scan_id in (int(args.a), int(args.b)):
        row = store.get_scan(scan_id)
        if row is None:
            print(f"扫描记录不存在: {scan_id}", file=sys.stderr)
            return 2
        blocks = [
            (b["start"], b["end"], b["state"])
            for b in store.bad_blocks(scan_id)
            if b["state"] == "bad"
        ]
        clusters[scan_id] = cluster_blocks(blocks, gap=gap)
    tolerance = int(parse_size(args.tolerance, 0) or 0)
    result = compare_clusters(clusters[int(args.a)], clusters[int(args.b)], tolerance=tolerance)
    if args.json:
        print(to_json(result))
        store.close()
        return 0
    print(
        f"扫描 #{args.a}（{store.get_scan(int(args.a))['started_at']}）"
        f" → #{args.b}（{store.get_scan(int(args.b))['started_at']}）"
    )
    print(format_trend(result))
    store.close()
    return 0


def cmd_report(args) -> int:
    store = Store(args.db)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    formats = [item.strip() for item in str(args.format).split(",") if item.strip()]
    config = json.loads(row["config_json"] or "{}")
    out_dir = _resolve_report_dir(args, config, int(row["id"]))
    outputs: dict[str, Path] = {}
    if "html" in formats:
        outputs["html"] = write_html(
            store, int(row["id"]), out_dir / "report.html", gap=int(parse_size(args.gap, 0) or 0),
            max_files=int(args.web_files),
        )
        formats = [item for item in formats if item != "html"]
    if formats:
        outputs.update(
            export_all(store, int(row["id"]), out_dir, gap=int(parse_size(args.gap, 0) or 0), formats=formats)
        )
    _print_outputs(outputs, out_dir)
    _open_outputs(outputs, out_dir, args, kind="folder")
    store.close()
    return 0


def cmd_visualize(args) -> int:
    store = Store(args.db)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    config = json.loads(row["config_json"] or "{}")
    if getattr(args, "output_dir", None):
        out = Path(args.output_dir).expanduser().resolve() / "report.html"
    elif args.out:
        out = Path(args.out).expanduser()
    elif config.get("report_dir"):
        out = Path(config["report_dir"]).expanduser() / "report.html"
    else:
        out = _new_report_dir(int(row["id"])) / "report.html"
    path = write_html(
        store, int(row["id"]), out, gap=int(parse_size(args.gap, 0) or 0), max_files=int(args.max_files)
    )
    print(f"已生成: {path}")
    print(f"用浏览器打开: {path.resolve().as_uri()}")
    _open_path(Path(path), args, label="可视化报告")
    store.close()
    return 0


def cmd_doctor(args) -> int:
    print(f"ResilientDisk {__version__}")
    print(f"Python {sys.version.split()[0]} / {sys.platform}")
    print(f"管理员权限: {'是' if winio.is_admin() else '否（扫描物理磁盘需要）'}")
    data_dir = Path(args.db).expanduser().parent if args.db else default_db_path().parent
    print(f"数据目录: {data_dir}")
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe_file = data_dir / ".write-test"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        print("  可写: 是")
    except OSError as exc:
        print(f"  可写: 否（{exc}）")
    if winio.IS_WINDOWS:
        try:
            volumes = winio.list_volumes()
            print(f"逻辑卷: {len(volumes)} 个")
            for volume in volumes:
                if volume["filesystem"]:
                    print(f"  {volume['letter']}: {volume['filesystem']} {human_size(volume['total_bytes'])}")
        except OSError as exc:
            print(f"卷枚举失败: {exc}")
        try:
            doctor_store = Store(args.db)
            bindings = doctor_store.list_device_bindings()
            doctor_store.close()
            print(f"已捕获设备 InstanceID: {len(bindings)} 个")
            for binding in bindings:
                print(f"  {device_watch.format_binding(binding)}")
            if not bindings:
                print("  提示: 运行 `resilientdisk bind` 在设备健康插入时捕获，掉盘后可自动重启。")
        except Exception as exc:
            print(f"设备绑定读取失败: {exc}")
    print("\n安全约束: 所有设备句柄只请求 GENERIC_READ，不包含任何写入路径。")
    return 0


# --------------------------------------------------------------------------
# 交互向导（无参数运行）
# --------------------------------------------------------------------------
def _volume_line(index: int, volume: dict) -> str:
    filesystem = volume.get("filesystem") or "未知"
    label = (volume.get("label") or "").strip()
    drive_type = volume.get("drive_type") or ""
    size = human_size(volume.get("total_bytes") or 0)
    line = f"  [{index}] {volume.get('root', ''):<4} {filesystem:<6} {size:>9}"
    extras = " · ".join(part for part in (label, drive_type) if part)
    if extras:
        line += f"  {extras}"
    return line


def _ask_volume(volumes: list[dict]) -> dict | None:
    while True:
        raw = input("请输入盘符或编号（例如 G 或 1，输入 q 退出）: ").strip()
        if raw.lower() in ("q", "quit", "exit"):
            return None
        if raw.isdigit():
            index = int(raw)
            if 0 <= index < len(volumes):
                return volumes[index]
            print("  ✗ 编号超出范围，请重新输入。")
            continue
        letter = raw.rstrip("\\").rstrip(":").upper()
        if len(letter) == 1:
            for volume in volumes:
                if str(volume.get("letter", "")).upper() == letter:
                    return volume
        print("  ✗ 输入无效，请输入列表中的盘符或编号。")


def _ask_mode() -> int:
    print("\n请选择操作模式：")
    print("  [1] 快速预演（只生成扫描计划，不读取数据，最安全）")
    print("  [2] 标准扫描（默认参数）")
    print("  [3] 极端保守扫描（--block-size 64K --timeout 10，适合不稳定设备）")
    print("  [4] 极限温柔抢救模式（边扫边存 + 假死熔断 + 第二轮回头补扫，适用于濒死设备）")
    while True:
        raw = input("请选择 [1/2/3/4]（默认 1）: ").strip() or "1"
        if raw in ("1", "2", "3", "4"):
            return int(raw)
        print("  ✗ 请输入 1、2、3 或 4。")


def _ask_image_path(source_letter: str | None = None) -> str:
    """询问镜像路径；直接回车默认写到当前目录下的 ResilientDisk_Images。

    若当前目录就在源盘上，默认改到用户目录，避免把镜像写回正在抢救的设备；
    用户手工输入源盘路径也会被拒绝并重新询问。
    """
    default_name = f"rescue_{_timestamp()}.img"
    default = Path("ResilientDisk_Images") / default_name
    source_drive = f"{source_letter.upper()}:" if source_letter else None
    if source_drive and default.resolve().drive.upper() == source_drive:
        fallback = Path.home() / "ResilientDisk_Images" / default_name
        if fallback.resolve().drive.upper() == source_drive:
            default = None
            print(
                f"⚠ 当前目录和用户目录都位于源盘 {source_drive}，"
                f"请手工输入其他磁盘上的镜像路径"
            )
        else:
            print(f"⚠ 当前目录位于源盘 {source_drive}，默认镜像改为 {fallback}")
            default = fallback
    prompt = "请输入镜像保存路径（如 D:\\rescue\\disk.img，直接回车默认存到当前目录）: "
    while True:
        raw = input(prompt).strip()
        if not raw:
            if default is None:
                print("  ✗ 当前没有安全的默认路径，请输入其他磁盘上的路径。")
                continue
            path = default
        else:
            path = Path(raw).expanduser()
            if raw.endswith(("\\", "/")) or path.is_dir():
                path = path / default_name
            elif not path.suffix:
                path = Path(str(path) + ".img")
        if source_drive and path.resolve().drive.upper() == source_drive:
            print(f"  ✗ 镜像不能保存在正在抢救的源盘 {source_drive}，请换一个路径。")
            continue
        print(f"镜像将保存到: {path}")
        return str(path)


def _scan_args_for(volume: dict, mode: int, image_path: str | None = None) -> list[str]:
    args = ["scan", "--volume", str(volume.get("letter", "")), "--yes"]
    if mode == 1:
        args.append("--plan-only")
    elif mode == 3:
        args.extend(["--block-size", "64K", "--timeout", "10"])
    elif mode == 4:
        if not image_path:
            raise ValueError("极限温柔抢救模式需要镜像路径")
        args.extend(
            [
                "--make-image", image_path,
                "--block-size", "512K",
                "--timeout", "3",
                "--retries", "0",
                "--escape-after", "2",
                "--escape-step", "1M",
                "--escape-max-step", "4M",
                "--probe-size", "4K",
                "--gentle",
                "--cooldown", "1.5",
                "--rescan-step", "4K",
                "--rescan-timeout", "2",
                "--auto-reset",
            ]
        )
    return args


def _pause_on_exit(code: int = 0) -> None:
    """双击 exe 时窗口不要一闪而过；中断/掉盘退出时不暂停，避免“按回车也不退”。"""
    if not getattr(sys, "frozen", False):
        return
    if code in (130, 3):
        return
    try:
        input("\n按回车键退出...")
    except (EOFError, KeyboardInterrupt):
        pass


def cmd_wizard() -> int:
    code = 2
    try:
        code = _wizard_body()
        return code
    except EOFError:
        print("\n输入已结束，退出。")
        code = 2
        return code
    except KeyboardInterrupt:
        print("\n已取消。")
        code = 130
        return code
    finally:
        _pause_on_exit(code)


def _cmd_wizard_command(_args) -> int:
    """`resilientdisk wizard` 子命令入口（传给 main 的 func 需要接收 args）。"""
    return cmd_wizard()


def cmd_gui() -> int:
    """V1.3.0 默认入口：Tkinter GUI 向导；无 tkinter/Tk 时回退到原文本向导。"""
    try:
        import tkinter  # noqa: F401  仅探测标准库是否可用
        from . import gui
    except Exception:
        return cmd_wizard()
    try:
        return gui.run_gui()
    except gui.TkUnavailableError:
        return cmd_wizard()


def _wizard_body() -> int:
    global _LAST_SCAN_ID
    print("=" * 62)
    print(" ResilientDisk 交互向导")
    print("=" * 62)
    print("提示: 如需掉盘后自动软复位，可先运行 `resilientdisk bind` 捕获设备 InstanceID；")
    print("      直接扫描时也会在设备健康时自动捕获。")

    if not winio.IS_WINDOWS:
        print("本向导只支持 Windows。")
        return 2
    try:
        volumes = [v for v in winio.list_volumes() if int(v.get("total_bytes") or 0) > 0]
    except OSError as exc:
        print(f"枚举卷失败：{exc}")
        return 2
    if not volumes:
        print("未发现可用卷。请确认设备已插好，并以管理员身份运行。")
        return 2

    print("\n检测到以下卷：")
    for index, volume in enumerate(volumes):
        print(_volume_line(index, volume))

    volume = _ask_volume(volumes)
    if volume is None:
        print("已取消。")
        return 0

    # V1.0.1 防呆：大容量设备在向导里就先拦一次，避免一路走到镜像创建才发现。
    if not _warn_large_target(int(volume.get("total_bytes") or 0)):
        return 0

    mode = _ask_mode()
    mode_text = {
        1: "快速预演",
        2: "标准扫描",
        3: "极端保守扫描",
        4: "极限温柔抢救模式（.img）",
    }[mode]
    print(
        f"\n目标：{volume.get('root')}"
        f"（{volume.get('filesystem') or '未知'}，{human_size(volume.get('total_bytes') or 0)}）"
    )
    print(f"模式：{mode_text}")

    image_path = None
    if mode == 4:
        image_path = _ask_image_path(volume.get("letter"))
        print(f"镜像：{image_path}")

    if not winio.is_admin():
        print("\n⚠ 当前不是管理员权限，无法读取物理磁盘/卷。")
        print("  请右键 resilientdisk.exe → “以管理员身份运行”，")
        print("  或在“管理员 PowerShell”中启动本程序后重试。")
        return 2

    answer = input("继续？[Y/n]: ").strip().lower()
    if answer not in ("", "y", "yes"):
        print("已取消。")
        return 0

    args = _scan_args_for(volume, mode, image_path)
    _LAST_SCAN_ID = None
    print("\n开始执行：" + " ".join(args))
    try:
        code = main(args)
    except PermissionError as exc:
        print(f"\n权限不足：{exc}")
        print("请右键 resilientdisk.exe → “以管理员身份运行”后重试。")
        return 2

    if code == 2:
        print("\n无法读取该卷：权限不足或设备被占用。")
        print("请右键 resilientdisk.exe → “以管理员身份运行”后重试。")
        return 2
    if code in (130, 3):
        # 用户中断 / 掉盘退出：断点和部分报告已保存，直接退出，不再 visualize/暂停。
        return code

    scan_id = _LAST_SCAN_ID
    if mode != 1 and scan_id and code == 0:
        print("\n扫描结束，生成可视化报告 ...")
        main(["visualize", str(scan_id), "--no-open"])
    elif mode == 1:
        print("\n预演完成（未写入扫描记录，也未读取数据）。")
    else:
        print("\n未获得扫描记录，跳过可视化。")
    return code


# --------------------------------------------------------------------------
# 参数解析
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="SQLite 数据库路径（默认 %%LOCALAPPDATA%%\\ResilientDisk\\resilientdisk.db）",
    )

    parser = argparse.ArgumentParser(
        prog="resilientdisk",
        description="ResilientDisk：Windows 只读磁盘-文件关系可视化分析工具（阶段一/二）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  resilientdisk devices\n"
            "  resilientdisk volumes\n"
            "  resilientdisk scan --device 1 --partition 1 --plan-only\n"
            "  resilientdisk scan --image E:\\dump.img --max-bytes 64M\n"
            "  resilientdisk scans\n"
            "  resilientdisk visualize 1\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"ResilientDisk {__version__}")
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite 数据库路径（可放在子命令前后）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("devices", parents=[common], help="枚举物理磁盘")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("volumes", parents=[common], help="枚举逻辑卷")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_volumes)

    p = sub.add_parser(
        "bind", parents=[common],
        help="设备健康插入时捕获 PNPDeviceID（自动软复位准备）",
    )
    p.add_argument("--volume", help="只捕获指定盘符；当前已插入时会先等待拔下再插入")
    p.add_argument("--timeout", type=float, default=180.0, help="等待插入的超时秒数（默认 180）")
    p.add_argument(
        "--now", action="store_true",
        help="不等待插入，直接捕获当前已插入的卷（需 --volume）",
    )
    p.add_argument(
        "--test-restart", action="store_true",
        help="捕获后实际执行 pnputil /restart-device 并检查卷是否恢复",
    )
    p.add_argument("--yes", action="store_true", help="跳过回车/重启确认")
    p.set_defaults(func=cmd_bind)

    p = sub.add_parser("scan", parents=[common], help="扫描设备/卷/镜像")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--device", type=int, help="物理磁盘序号（\\\\.\\PhysicalDriveX）")
    target.add_argument("--volume", help="盘符，例如 C 或 D:")
    target.add_argument("--image", help="镜像文件路径（测试/离线分析）")
    p.add_argument("--partition", type=int, help="分区序号（1 起，仅 --device）")
    p.add_argument("--fs-offset", default="0", help="文件系统起始偏移（仅 --image）")
    p.add_argument("--size", default="0", help="限制目标大小（例如 8G）")
    p.add_argument("--start", default="0", help="扫描起始偏移")
    p.add_argument("--end", default="0", help="扫描结束偏移")
    p.add_argument("--block-size", default=None, help="读取块大小（默认 1M；--make-image 默认 512K）")
    p.add_argument("--rate", default="0", help="限速，例如 8M（0 为不限）")
    p.add_argument("--timeout", type=float, default=None, help="单次读取超时秒数（默认 30；--make-image 默认 3）")
    p.add_argument("--retries", type=int, default=None, help="失败重试次数（默认 3；--make-image 默认 0 = 不重试）")
    p.add_argument("--retry-delay", type=float, default=1.0, help="重试冷却秒数（默认 1.0）")
    p.add_argument(
        "--slow-ms", type=int, default=None,
        help="超过该耗时记为慢块（普通默认 300ms；--gentle/--make-image 默认 1500ms）",
    )
    p.add_argument("--max-files", type=int, default=300_000, help="文件映射上限（默认 30 万）")
    p.add_argument("--max-bytes", default="0", help="本次最多读取字节数（用于抽样）")
    p.add_argument("--skip-free", action="store_true", help="不扫描无文件归属的区域")
    p.add_argument("--no-skip-bad-files", action="store_true", help="不跳过黑名单内的文件")
    p.add_argument("--no-blacklist", action="store_true", help="不使用历史坏块黑名单")
    p.add_argument("--blacklist", type=int, help="指定作为黑名单的扫描 ID")
    p.add_argument("--no-fs", action="store_true", help="跳过文件系统解析，纯扇区扫描")
    p.add_argument("--plan-only", action="store_true", help="只打印扫描计划，不读取")
    p.add_argument("--label", help="扫描名称备注")
    p.add_argument(
        "--output-dir", "--out", dest="output_dir",
        help="报告输出目录（默认当前目录\\ResilientDisk_Reports\\scan_<时间戳>）",
    )
    p.add_argument("--no-open", action="store_true", help="生成报告后不自动打开文件夹")
    p.add_argument("--no-export", action="store_true", help="扫描结束不生成报告")
    p.add_argument("--web-files", type=int, default=80, help="HTML 中展示的文件行数")
    p.add_argument(
        "--make-image", "--create-image", dest="make_image", metavar="PATH",
        help="抢救式镜像：边扫边存 .img，坏块填 0x00；默认启用极限温柔参数"
             "（--retries 0 --timeout 3 --block-size 512K --escape-max-step 4M --gentle）；"
             "--create-image 为等价别名",
    )
    p.add_argument(
        "--no-image", action="store_true", default=False,
        help="V1.3.0：不创建/写入镜像；与 --make-image 同时给出时以 --no-image 为准",
    )
    p.add_argument(
        "--conservative", action="store_true", default=False,
        help="V1.3.0 保守扫描预设：64K 块 / 10s 超时 / 1500ms 慢块阈值 / 1s 冷却；"
             "未显式给出镜像参数时默认不建镜像，可再配 --make-image <PATH>",
    )
    p.add_argument("--overwrite-image", action="store_true", help="允许覆盖已存在且非空的镜像")
    p.add_argument("--escape-after", type=int, default=None, help="连续 N 块失败后进入逃逸（默认 2）")
    p.add_argument("--escape-step", default="1M", help="逃逸初始跳跃步长（默认 1M，指数增长）")
    p.add_argument("--escape-max-step", default=None, help="逃逸最大跳跃步长（默认 32M；--make-image 默认 4M）")
    p.add_argument("--probe-size", default="4K", help="逃逸/健康试探块大小（默认 4K）")
    p.add_argument(
        "--forced-escape-step", default="4M",
        help="健康检查确认设备在线后强制逃逸的起始跳跃步长（默认 4M，可设 8M）",
    )
    p.add_argument(
        "--inline-surgical", action="store_true", default=False,
        help=(
            "V1.2.0：512K 读取失败且三态健康检查确认设备在线时，仅对当前块临时降级到 "
            "4K 重读（默认关闭；濒死设备、512K 已出现大量坏块时推荐）"
        ),
    )
    p.add_argument(
        "--inline-surgical-step", default="4K",
        help="内联 4K 降级步长（默认 4K）",
    )
    p.add_argument(
        "--inline-surgical-max-bytes", default="1M",
        help="单个 512K 块最多降级扫描的字节数（默认 1M；超过部分直接标 bad 交给 surgical）",
    )
    p.add_argument(
        "--inline-surgical-escape-after", type=int, default=8,
        help="连续 N 个块进入内联降级后强制按 --forced-escape-step 逃逸并转入 Pass 2（默认 8）",
    )
    p.add_argument(
        "--inline-surgical-fail-stop", type=int, default=16,
        help="单个块内连续 N 个 4K 失败后提前终止降级，剩余部分直接标 bad（默认 16）",
    )
    p.add_argument(
        "--inline-surgical-pause-every", type=int, default=0,
        help="内联降级期间每成功读取 N 个 4K 后主动暂停（默认 0 = 不启用）",
    )
    p.add_argument(
        "--inline-surgical-pause-seconds", type=float, default=0.5,
        help="内联降级主动暂停秒数（默认 0.5）；计入 inline_surgical_cooldown_s，不计入 io_elapsed_s",
    )
    p.add_argument(
        "--final-surgical", action="store_true", default=False,
        help=(
            "扫描与 Pass 2 完成后，若仍有残余坏块，自动执行一次 4K 定点确认回扫；"
            "需要同时用 --make-image/--create-image 指定镜像（新抢救预设默认启用）"
        ),
    )
    p.add_argument(
        "--final-surgical-pause-every", type=int, default=64,
        help="最终 4K 确认每成功读取 N 个块后主动暂停（默认 64）",
    )
    p.add_argument(
        "--final-surgical-pause-seconds", type=float, default=1.0,
        help="最终 4K 确认主动暂停秒数（默认 1.0）；暂停计入冷却，不计入 IO 耗时",
    )
    p.add_argument(
        "--lost-after", type=int, default=3,
        help="连续 N 次失败后强制卷健康检查（IOCTL_STORAGE_CHECK_VERIFY / LBA 0，默认 3）",
    )
    p.add_argument("--probe-timeout", type=float, default=5.0, help="健康/逃逸试探超时上限（默认 5s）")
    p.add_argument(
        "--gentle", action="store_true", default=None,
        help="极限温柔模式：不做健康位置回读，失败/逃逸跳跃后强制冷却（--make-image 默认开启）",
    )
    p.add_argument(
        "--no-gentle", action="store_false", dest="gentle",
        help="关闭温柔模式（仍保留 --make-image 的镜像写入）",
    )
    p.add_argument("--cooldown", type=float, default=None, help="失败/逃逸跳跃后的强制冷却秒数（--gentle 默认 1.5）")
    p.add_argument(
        "--rescan-step", default="4K",
        help="第二轮回头补扫步长（默认 4K；遇坏区可用更小值）",
    )
    p.add_argument(
        "--rescan-timeout", type=float, default=2.0,
        help="第二轮回头补扫单次读取超时秒数（默认 2s）",
    )
    p.add_argument("--rescan-retries", type=int, default=0, help="第二轮补扫重试次数（默认 0）")
    p.add_argument("--no-rescan", action="store_true", help="关闭第二轮回头补扫")
    p.add_argument(
        "--auto-reset", dest="auto_reset", action="store_true", default=True,
        help="掉盘后自动尝试 USB 软复位（Hub 端口复位 / pnputil / SetupAPI，默认开启）",
    )
    p.add_argument(
        "--no-auto-reset", dest="auto_reset", action="store_false",
        help="掉盘后不尝试软复位，直接提示人工拔插",
    )
    p.add_argument(
        "--reset-wait", type=float, default=None,
        help="软复位后轮询等待设备重新枚举就绪的超时秒数（默认 15；每 0.5s 探测一次）",
    )
    p.add_argument(
        "--auto-reset-wait", type=float, default=None,
        help="[兼容保留] 等价于 --reset-wait（旧参数名）",
    )
    p.add_argument("--auto-reset-attempts", type=int, default=1, help="软复位尝试次数（默认 1）")
    p.add_argument(
        "--reset-fail-limit", type=int, default=DEFAULT_RESET_FAIL_LIMIT,
        help="软复位连续失败 N 次后熔断，本次运行不再自动复位（默认 1；0 = 不熔断）",
    )
    p.add_argument(
        "--mountvol-reset", action="store_true", default=False,
        help="探测连续 ACCESS_DENIED 时执行 mountvol <盘符>: /D（默认关闭：会移除盘符，"
             "濒死设备通常只能靠人工拔插恢复）",
    )
    p.add_argument(
        "--mountvol-scrub", action="store_true", default=False,
        help="掉盘降级人工前执行一次 mountvol /R 清理幽灵盘符（安全模式会自动执行）",
    )
    p.add_argument(
        "--manual-wait", type=float, default=DEFAULT_MANUAL_WAIT_S,
        help="人工拔插提示的最长等待秒数（默认 600 = 10 分钟，0 = 永久等待）",
    )
    p.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    p.add_argument(
        "--allow-large", action="store_true",
        help="目标容量 >128GB 时不再询问（用于确实要全量镜像的大容量设备）",
    )
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser(
        "check", parents=[common],
        help="V1.3.0 只读体检：单遍扫描，输出健康率/慢块率/坏块率、三档结论与 Top 5 受影响文件",
        description=(
            "只读体检（不是完整 scan）：固定只扫一遍，不运行 Pass 2、inline surgical 或 surgical。\n"
            "默认标准体检：512K 块 / 10s 超时 / 1000ms 慢块阈值 / 冷却 0s；\n"
            "--quick：1M 块 / 10s 超时 / 500ms 慢块阈值 / 冷却 0s。\n"
            "默认不创建镜像，--create-image PATH（别名 --make-image）可同时创建磁盘镜像。"
        ),
        epilog=(
            "示例:\n"
            "  resilientdisk check E:\n"
            "  resilientdisk check E: --quick\n"
            "  resilientdisk check E: --create-image D:\\rescue\\E.img\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("volume", nargs="?", help="盘符，例如 E 或 E:（与 --image 二选一）")
    p.add_argument("--image", default=None, help="离线体检已有/合成镜像（测试/演示；与盘符二选一）")
    p.add_argument(
        "--quick", action="store_true", default=False,
        help="快速体检：1M 块 / 10s 超时 / 500ms 慢块阈值 / 冷却 0s",
    )
    p.add_argument(
        "--create-image", "--make-image", dest="create_image", metavar="PATH",
        help="体检时同时创建磁盘镜像（默认不创建；别名 --make-image）",
    )
    p.add_argument("--block-size", default=None, help="覆盖体检块大小（标准 512K / 快速 1M）")
    p.add_argument("--timeout", type=float, default=None, help="覆盖单次读取超时秒数（默认 10s）")
    p.add_argument("--retries", type=int, default=None, help="覆盖失败重试次数（体检默认 0）")
    p.add_argument("--slow-ms", type=int, default=None, help="覆盖慢块阈值毫秒（标准 1000 / 快速 500）")
    p.add_argument("--cooldown", type=float, default=None, help="覆盖失败冷却秒数（体检默认 0s）")
    p.add_argument("--max-bytes", default="0", help="最多检查字节数（抽样/冒烟测试）")
    p.add_argument("--no-fs", action="store_true", help="跳过文件系统解析，纯扇区只读体检")
    p.add_argument("--overwrite-image", action="store_true", help="允许覆盖已存在且非空的镜像")
    p.add_argument("--allow-large", action="store_true", help="目标 >128GB 时不再询问")
    p.add_argument("--output-dir", "--out", dest="output_dir", help="体检报告目录（默认 ResilientDisk_Reports/check_<时间戳>/）")
    p.add_argument("--no-open", action="store_true", help="体检完成后不自动打开报告目录")
    p.add_argument("--yes", "-y", action="store_true", help="跳过开始确认")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("resume", parents=[common], help="从断点续传")
    p.add_argument("scan_id", type=int, nargs="?", default=None, help="扫描记录 ID；省略时交互选择未完成扫描")
    p.add_argument(
        "--latest", action="store_true", default=False,
        help="直接续传最近一次未完成扫描（最后活动时间最新，忽略已完成）",
    )
    p.add_argument("--no-export", action="store_true")
    p.add_argument("--web-files", type=int, default=80)
    p.add_argument(
        "--output-dir", "--out", dest="output_dir",
        help="报告输出目录（默认复用扫描创建时的目录）",
    )
    p.add_argument("--no-open", action="store_true", help="生成报告后不自动打开文件夹")
    p.add_argument("--no-image", action="store_true", help="原扫描有镜像时不再续写")
    p.add_argument("--no-rescan", action="store_true", help="本次续传关闭第二轮回头补扫")
    p.add_argument("--rescan-step", default=None, help="覆盖第二轮补扫步长（默认沿用扫描配置）")
    p.add_argument("--rescan-timeout", type=float, default=None, help="覆盖第二轮补扫超时")
    p.add_argument(
        "--auto-reset", dest="auto_reset", action="store_true", default=True,
        help="掉盘后自动尝试 USB 软复位（默认开启）",
    )
    p.add_argument(
        "--no-auto-reset", dest="auto_reset", action="store_false",
        help="掉盘后不尝试软复位，直接提示人工拔插",
    )
    p.add_argument(
        "--reset-wait", type=float, default=None,
        help="软复位后轮询等待设备重新枚举就绪的超时秒数（默认 15；每 0.5s 探测一次）",
    )
    p.add_argument(
        "--auto-reset-wait", type=float, default=None,
        help="[兼容保留] 等价于 --reset-wait（旧参数名）",
    )
    p.add_argument("--auto-reset-attempts", type=int, default=1, help="软复位尝试次数（默认 1）")
    p.add_argument(
        "--reset-fail-limit", type=int, default=DEFAULT_RESET_FAIL_LIMIT,
        help="软复位连续失败 N 次后熔断，本次运行不再自动复位（默认 1；0 = 不熔断）",
    )
    p.add_argument(
        "--mountvol-reset", action="store_true", default=False,
        help="探测连续 ACCESS_DENIED 时执行 mountvol <盘符>: /D（默认关闭）",
    )
    p.add_argument(
        "--mountvol-scrub", action="store_true", default=False,
        help="掉盘降级人工前执行一次 mountvol /R 清理幽灵盘符（安全模式会自动执行）",
    )
    p.add_argument(
        "--forced-escape-step", default=None,
        help="覆盖强制逃逸步长（默认沿用扫描配置 4M，可设 8M）",
    )
    p.add_argument(
        "--manual-wait", type=float, default=DEFAULT_MANUAL_WAIT_S,
        help="人工拔插提示的最长等待秒数（默认 600 = 10 分钟，0 = 永久等待）",
    )
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser(
        "surgical", parents=[common],
        help="4K 极限定点回扫：只重读已知坏块，把能读的 4K 片段救回 .img",
        description=(
            "4K 极限定点回扫：只重读已知坏块，把能读的 4K 片段写回 .img。\n"
            "进度百分比与“累计”为累计口径；“本次”、均速与 ETA 按本次会话计算。\n"
            "濒死设备建议使用 --surgical-pause-every 64 --surgical-pause-seconds 1.0 "
            "降低掉盘频率。"
        ),
        epilog=(
            "示例:\n"
            "  resilientdisk surgical 2\n"
            "  resilientdisk surgical 2 --surgical-pause-every 64 --surgical-pause-seconds 1.0\n"
            "  resilientdisk surgical 2 --offset-start 64M --offset-end 128M\n"
            "  resilientdisk surgical 2 --file \"\\DCIM\\100.MOV\"\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("scan_id", type=int, help="扫描记录 ID")
    p.add_argument(
        "--image", default=None,
        help="写回/续写的 .img（默认沿用扫描已有镜像；没有则新建 surgical_scan<id>.img）",
    )
    p.add_argument("--step", default="4K", help="定点读取步长（默认 4K）")
    p.add_argument("--timeout", type=float, default=3.0, help="单次读取超时秒数（默认 3）")
    p.add_argument("--retries", type=int, default=0, help="单个 4K 重试次数（默认 0）")
    p.add_argument("--cooldown", type=float, default=0.0, help="失败后冷却秒数（默认 0，不冷却）")
    p.add_argument("--max-bytes", default="0", help="本次最多回扫字节数（抽样/限时）")
    p.add_argument(
        "--surgical-pause-every", type=int, default=0,
        help=(
            "每成功读取 N 个块后主动暂停 pause-seconds 秒（默认 0 = 不启用）；"
            "濒死设备建议 --surgical-pause-every 64 --surgical-pause-seconds 1.0 降低掉盘频率"
        ),
    )
    p.add_argument(
        "--surgical-pause-seconds", type=float, default=2.0,
        help="主动暂停的秒数（默认 2.0）；暂停时间计入冷却、不计入 IO 耗时/均速",
    )
    p.add_argument(
        "--offset-start", default=None,
        help="只重扫该字节偏移起的坏块（支持 4K/64M 等写法，默认从 0 开始）",
    )
    p.add_argument(
        "--offset-end", default=None,
        help="只重扫到该字节偏移为止的坏块（半开区间 [offset-start, offset-end)）",
    )
    p.add_argument(
        "--file", default=None,
        help="只重扫与指定文件 Runlist 相交的坏块（路径来自 files 表；可按全路径或路径后缀匹配）",
    )
    p.add_argument(
        "--output-dir", "--out", dest="output_dir",
        help="报告输出目录（默认复用扫描创建时的目录）",
    )
    p.add_argument("--no-open", action="store_true", help="生成报告后不自动打开文件夹")
    p.add_argument("--no-export", action="store_true", help="结束后不重新生成报告")
    p.add_argument("--web-files", type=int, default=80)
    p.add_argument(
        "--auto-reset", dest="auto_reset", action="store_true", default=True,
        help="定点回扫掉盘后自动尝试 USB 软复位（默认开启）",
    )
    p.add_argument(
        "--no-auto-reset", dest="auto_reset", action="store_false",
        help="掉盘后不尝试软复位，直接提示人工拔插",
    )
    p.add_argument("--reset-wait", type=float, default=None, help="复位后等待就绪的超时秒数（默认 15）")
    p.add_argument("--auto-reset-wait", type=float, default=None, help="[兼容保留] 等价于 --reset-wait")
    p.add_argument("--auto-reset-attempts", type=int, default=1, help="软复位尝试次数（默认 1）")
    p.add_argument(
        "--reset-fail-limit", type=int, default=DEFAULT_RESET_FAIL_LIMIT,
        help="软复位连续失败 N 次后熔断（默认 1；0 = 不熔断）",
    )
    p.add_argument(
        "--mountvol-reset", action="store_true", default=False,
        help="探测连续 ACCESS_DENIED 时执行 mountvol <盘符>: /D（默认关闭）",
    )
    p.add_argument(
        "--mountvol-scrub", action="store_true", default=False,
        help="掉盘降级人工前执行一次 mountvol /R（安全模式会自动执行）",
    )
    p.add_argument(
        "--manual-wait", type=float, default=DEFAULT_MANUAL_WAIT_S,
        help="人工拔插提示的最长等待秒数（默认 600 = 10 分钟，0 = 永久）",
    )
    p.add_argument("--allow-large", action="store_true", help="目标 >128GB 时不再询问")
    p.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    p.set_defaults(func=cmd_surgical)

    p = sub.add_parser(
        "verify", parents=[common],
        help="镜像完整性自检：SHA-256 / 元数据偏移 / 先判坏后找回的 4K 非零（不打开物理设备）",
    )
    p.add_argument("scan_id", type=int, help="扫描记录 ID")
    p.add_argument(
        "--image", default=None,
        help="要校验的镜像文件（默认复用扫描记录中的镜像路径）",
    )
    p.add_argument(
        "--output", "--out", dest="output", default=None,
        help="输出目录，或 .json/.md 文件基名（默认复用扫描报告目录）",
    )
    p.add_argument(
        "--sample-count", type=int, default=32,
        help="抽检的“先判坏后找回”4K 区间数量（默认 32）",
    )
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("scans", parents=[common], help="列出扫描记录")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_scans)

    p = sub.add_parser("info", parents=[common], help="查看扫描详情")
    p.add_argument("scan_id", type=int)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("files", parents=[common], help="查看文件映射")
    p.add_argument("scan_id", type=int)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--grep", help="按路径过滤")
    p.add_argument("--risky", action="store_true", help="只看高风险文件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_files)

    p = sub.add_parser("cluster", parents=[common], help="坏块空间聚类")
    p.add_argument("scan_id", type=int)
    p.add_argument("--gap", default="0", help="合并间隔，例如 1M")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_cluster)

    p = sub.add_parser("compare", parents=[common], help="对比两次扫描的坏块趋势")
    p.add_argument("a", type=int, help="基线扫描 ID")
    p.add_argument("b", type=int, help="对比扫描 ID")
    p.add_argument("--gap", default="0", help="合并间隔")
    p.add_argument("--tolerance", default="0", help="判定“稳定”的边界容差")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("report", parents=[common], help="导出报告")
    p.add_argument("scan_id", type=int)
    p.add_argument("--format", default="html,json,csv,md", help="逗号分隔: html,json,csv,md")
    p.add_argument(
        "--output-dir", "--out", dest="output_dir",
        help="输出目录（默认复用扫描创建时的目录）",
    )
    p.add_argument("--no-open", action="store_true", help="生成后不自动打开文件夹")
    p.add_argument("--gap", default="0", help="聚类合并间隔")
    p.add_argument("--web-files", type=int, default=80)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("visualize", parents=[common], help="生成 HTML 可视化")
    p.add_argument("scan_id", type=int)
    p.add_argument("--out", help="输出 HTML 路径")
    p.add_argument("--output-dir", dest="output_dir", help="输出目录（生成 report.html）")
    p.add_argument("--no-open", action="store_true", help="生成后不自动打开 HTML")
    p.add_argument("--gap", default="0")
    p.add_argument("--max-files", type=int, default=80, help="二维视图文件行数")
    p.set_defaults(func=cmd_visualize)

    p = sub.add_parser("doctor", parents=[common], help="环境自检")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser(
        "wizard", parents=[common],
        help="原文本交互向导（V1.3.0 起为显式命令；无 tkinter 时默认入口自动回退）",
    )
    p.set_defaults(func=_cmd_wizard_command)
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        # V1.3.0：无参数默认进入 Tkinter GUI 向导；无 tkinter 时回退到文本向导。
        return cmd_gui()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        try:
            return int(args.func(args) or 0)
        except KeyboardInterrupt:
            eventlog.warn("INTERRUPT", "用户中断（Ctrl+C）")
            print("\n已取消", file=sys.stderr)
            return 130
        except SystemExit:
            raise
        except Exception as exc:  # 顶层兜底，避免难看的 traceback
            eventlog.exception("ERROR", exc, "未处理异常")
            print(f"错误: {exc}", file=sys.stderr)
            if __debug__ and "--traceback" in (argv or []):
                raise
            return 1
    finally:
        # 刷新并关闭本次运行的日志文件（未启动日志时是空操作）。
        eventlog.shutdown()
