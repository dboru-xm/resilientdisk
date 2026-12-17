"""V1.4.0：CLI 命令实现（先统一收纳在 cli_commands.py；领域细拆留待后续版本）。"""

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


from . import cli_support
from .cli_support import *  # noqa: F401,F403  （共享 helper；状态通过 cli_support.* 读写）


# --------------------------------------------------------------------------
# 以下为原 cli.py 的 17 个子命令实现（纯机械迁移，业务逻辑不变）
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
    _start_event_log(
        args, _source_drive_of_target(getattr(args, "volume", "") or "", "volume")
    )
    store = Store(_paths(args).db_path)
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


def cmd_scan(args) -> int:
    cli_support._LAST_SCAN_ID = None
    cli_support._LAST_REPORT_DIR = None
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
    _paths_for_scan = _paths(args)
    _start_event_log(
        args, _source_drive_of_target(getattr(args, "volume", "") or "", "volume")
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
            db_path = _paths_for_scan.db_path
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

        store = Store(_paths(args).db_path)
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
        cli_support._LAST_REPORT_DIR = report_dir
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
        cli_support._LAST_SCAN_ID = scan_id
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
    paths = _paths(args)
    from .cli_parser import build_parser
    scan_args = build_parser().parse_args(argv)
    scan_args.db = getattr(args, "db", None)
    # 共用本次 check 的 PathResolver（--data-dir / 环境 / 默认根目录保持一致）。
    scan_args._paths = paths
    scan_args._config_override = config
    scan_args._check_mode = True
    scan_args._check_quick = bool(getattr(args, "quick", False))
    if not getattr(scan_args, "output_dir", None):
        # 需求指定默认目录 ResilientDisk_Reports/check_<时间戳>/。
        scan_args.output_dir = str(_new_report_dir(prefix="check", paths=paths))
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
    store = Store(_paths(args).db_path)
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
    cli_support._LAST_REPORT_DIR = None
    _start_event_log(
        args, _source_drive_of_target(row["target"] or "", row["target_kind"])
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
    cli_support._LAST_REPORT_DIR = report_dir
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
    store = Store(_paths(args).db_path)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    scan_id = int(row["id"])
    _start_event_log(
        args, _source_drive_of_target(row["target"] or "", row["target_kind"])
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
            default_dir = _paths(args).images_dir
            source_drive = _source_drive_of_target(target_path, row["target_kind"])
            if (
                source_drive
                and default_dir.drive.rstrip("\\/:").upper()
                == source_drive.rstrip("\\/:").upper()
            ):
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
    store = Store(_paths(args).db_path)
    row = store.get_scan(int(args.scan_id))
    if row is None:
        print(f"扫描记录不存在: {args.scan_id}", file=sys.stderr)
        store.close()
        return 2
    scan_id = int(row["id"])
    _start_event_log(
        args, _source_drive_of_target(row["target"] or "", row["target_kind"])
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
                else _new_report_dir(scan_id, paths=_paths(args))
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
    store = Store(_paths(args).db_path)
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
        out = _new_report_dir(int(row["id"]), paths=_paths(args)) / "report.html"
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
    paths = _paths(args)
    print(paths.describe())
    legacy_hint = paths.legacy_db_hint_text()
    if legacy_hint:
        print(legacy_hint)
    try:
        paths.ensure_writable()
        print("  可写: 是")
    except (OSError, DataRootError) as exc:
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
            doctor_store = Store(paths.db_path)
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


__all__ = ['cmd_devices', 'cmd_volumes', '_bind_test_restart', 'cmd_bind', 'cmd_scan', '_normalize_drive_arg', 'cmd_check', '_unfinished_progress', '_unfinished_scan_table', '_choose_unfinished_scan', 'cmd_resume', 'cmd_surgical', 'cmd_verify', 'cmd_scans', 'cmd_info', 'cmd_files', 'cmd_cluster', 'cmd_compare', 'cmd_report', 'cmd_visualize', 'cmd_doctor']
