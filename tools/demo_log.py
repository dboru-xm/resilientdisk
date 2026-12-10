"""演示脚本：不碰真实设备，生成一份 v0.4.2 结构化运行日志样例。

用故障注入模拟“连续坏块 → 掉盘 → pnputil 软复位 → 轮询就绪”，
用于检查日志格式，或在没有 U 盘时验证日志系统本身。

用法（在项目根目录）:
    python tools/demo_log.py
输出:
    demo/logs/resilientdisk_<时间戳>.log
    demo/logs/ 下同时会有 demo.db / demo_disk.img 等工作文件
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from resilientdisk import eventlog, reset  # noqa: E402
from resilientdisk.readers import FileReader  # noqa: E402
from resilientdisk.scan import ScanConfig, ScanEngine, build_plan  # noqa: E402
from resilientdisk.store import Store  # noqa: E402
from resilientdisk.synth import FaultyReader  # noqa: E402
from resilientdisk.util import IntervalSet  # noqa: E402


def main() -> int:
    out = ROOT / "demo" / "logs"
    out.mkdir(parents=True, exist_ok=True)
    for name in ("demo.db", "demo2.db", "demo_disk.img"):
        target = out / name
        if target.exists():
            target.unlink()
    log = eventlog.start(path=out)
    if log is None:  # pragma: no cover
        print("无法创建日志目录", file=sys.stderr)
        return 1
    print(f"日志: {log.path}")

    image = out / "demo_disk.img"
    image.write_bytes(b"\x00" * (512 * 1024))

    # 1) 连续坏块：0x10000..0x20000 共 4 个 16K 块，之后恢复正常
    store = Store(out / "demo.db")
    config = ScanConfig(
        block_size=16 * 1024, retries=0, retry_delay_s=0, checkpoint_s=0,
        timeout_s=3, escape_after=100, lost_after=3, gentle=True,
        cooldown_s=0, rescan_enabled=False,
    )
    reader = FaultyReader(FileReader(str(image)), bad_ranges=[(0x10000, 0x20000)])
    scan_id = store.create_scan("\\\\.\\DEMO:", "volume", total_bytes=reader.size)
    plan = build_plan(None, IntervalSet(), reader.size, config)
    store.save_plan(scan_id, plan.to_rows())
    eventlog.info(
        "START", "设备信息", target="\\\\.\\DEMO:", kind="volume", letter="DEMO",
        size=reader.size, sector_size=reader.sector_size, fs="exFAT",
        cluster_size=32768,
        instance_id="USBSTOR\\DISK&VEN_DEMO&PROD_UFD\\0001",
        is_usb=True, admin=True,
    )
    eventlog.info(
        "SCAN", "开始扫描", scan_id=scan_id, target="\\\\.\\DEMO:",
        image=str(image), block_size=config.block_size, timeout_s=config.timeout_s,
        retries=config.retries, lost_after=config.lost_after,
        escape_after=config.escape_after, planned_bytes=plan.planned_bytes,
        regions=len(plan.regions), gentle=config.gentle,
    )
    ScanEngine(reader, store, scan_id, config).run(plan)
    eventlog.info("END", "扫描结束", scan_id=scan_id, status="done", exit_code=0)
    store.close()

    # 2) 掉盘：第 2 次读取后设备消失
    store2 = Store(out / "demo2.db")
    reader2 = FaultyReader(FileReader(str(image)), fatal_after=2)
    scan2 = store2.create_scan("\\\\.\\DEMO:", "volume", total_bytes=reader2.size)
    plan2 = build_plan(None, IntervalSet(), reader2.size, config)
    store2.save_plan(scan2, plan2.to_rows())
    try:
        ScanEngine(reader2, store2, scan2, config).run(plan2)
    except Exception as exc:
        print(f"模拟掉盘: {exc}")
    store2.close()

    # 3) 软复位 + 轮询（前两次未就绪，第三次就绪）
    attempts = {"n": 0}

    def fake_probe(path):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return {
                "ok": False, "method": "check_verify", "winerror": 21,
                "message": "设备未就绪",
            }
        return {"ok": True, "method": "check_verify", "winerror": None, "message": ""}

    with mock.patch.object(reset.winio, "is_admin", return_value=True), \
         mock.patch.object(
             reset, "restart_device",
             return_value=(True, "pnputil 重启成功"),
         ), \
         mock.patch.object(reset.time, "sleep"):
        result = reset.soft_reset(
            "\\\\.\\DEMO:",
            reset_wait_s=15,
            instance_id="USBSTOR\\DISK&VEN_DEMO&PROD_UFD\\0001",
            allow_internal=True,
            probe=fake_probe,
        )
    print(f"软复位: ok={result.ok} method={result.method} {result.describe_poll()}")

    # 4) 复位超时 → 降级人工拔插
    with mock.patch.object(reset.winio, "is_admin", return_value=True), \
         mock.patch.object(
             reset, "restart_device",
             return_value=(True, "pnputil 重启成功"),
         ), \
         mock.patch.object(
             reset, "wait_until_ready",
             return_value=reset.ReadyProbe(
                 False, 30, 15.0,
                 {"ok": False, "method": "open", "winerror": 2, "message": "盘符已消失"},
             ),
         ), \
         mock.patch.object(reset.time, "sleep"):
        failed = reset.soft_reset(
            "\\\\.\\DEMO:", reset_wait_s=15,
            instance_id="USBSTOR\\DISK&VEN_DEMO&PROD_UFD\\0001",
            allow_internal=True,
        )
    print(f"软复位超时: ok={failed.ok} {failed.message}")

    eventlog.shutdown()
    print("\n---- 日志内容 ----")
    print(log.path.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
