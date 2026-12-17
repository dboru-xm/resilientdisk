"""V1.4.0：CLI 全部 argparse 定义（与 V1.3.4 逐参数一致，仅新增 --data-dir）。"""

from __future__ import annotations

import argparse

from . import __version__
from .cli_dispatch import DISPATCH
from .cli_support import DEFAULT_MANUAL_WAIT_S, DEFAULT_RESET_FAIL_LIMIT


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--data-dir",
        default=argparse.SUPPRESS,
        help="数据根目录（可选子命令后；优先级 --data-dir > RESILIENTDISK_DATA > 默认）",
    )
    common.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="SQLite 数据库路径（默认 <data-dir>\\resilientdisk.db；兼容旧参数）",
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
        "--data-dir",
        default=None,
        help="数据根目录（可放在子命令前后；默认冻结版 exe 同目录 / 源码运行 CWD）",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite 数据库路径（可放在子命令前后）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("devices", parents=[common], help="枚举物理磁盘")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=DISPATCH["devices"])

    p = sub.add_parser("volumes", parents=[common], help="枚举逻辑卷")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=DISPATCH["volumes"])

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
    p.set_defaults(func=DISPATCH["bind"])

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
        help="报告输出目录（默认 <data-dir>\\ResilientDisk_Reports\\scan_<时间戳>）",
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
    # P2：默认改为 None 仅用于检测"CLI 是否显式给出"（config_layer 优先级需要）；
    # 实际默认值 4K / 2.0 / 0 由 config_merge 在 None 时恢复，行为不变。
    p.add_argument(
        "--rescan-step", default=None,
        help="第二轮回头补扫步长（默认 4K；遇坏区可用更小值）",
    )
    p.add_argument(
        "--rescan-timeout", type=float, default=None,
        help="第二轮回头补扫单次读取超时秒数（默认 2s）",
    )
    p.add_argument("--rescan-retries", type=int, default=None, help="第二轮补扫重试次数（默认 0）")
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
    p.add_argument(
        "--config", metavar="PATH", default=None,
        help="P2 可选 JSON 配置文件（默认不加载任何文件；仅显式指定才读取；非法配置退出 2 并报字段路径）",
    )
    p.add_argument(
        "--preset", metavar="KEY", default=None,
        help="P2 选择模式预设（官方 5 档或配置文件 custom_presets 中的名称；CLI > 配置 preset；"
             "抢救预设仍需显式 --make-image PATH）",
    )
    p.set_defaults(func=DISPATCH["scan"])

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
    p.add_argument("--output-dir", "--out", dest="output_dir", help="体检报告目录（默认 <data-dir>/ResilientDisk_Reports/check_<时间戳>/）")
    p.add_argument("--no-open", action="store_true", help="体检完成后不自动打开报告目录")
    p.add_argument("--yes", "-y", action="store_true", help="跳过开始确认")
    p.add_argument(
        "--config", metavar="PATH", default=None,
        help="P2 可选 JSON 配置文件（默认不加载任何文件；仅显式指定才读取；非法配置退出 2 并报字段路径）",
    )
    p.add_argument(
        "--preset", metavar="KEY", default=None,
        help="P2 选择模式预设（官方 5 档或配置文件 custom_presets 中的名称；CLI > 配置 preset）",
    )
    p.set_defaults(func=DISPATCH["check"])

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
    p.set_defaults(func=DISPATCH["resume"])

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
    p.set_defaults(func=DISPATCH["surgical"])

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
    p.set_defaults(func=DISPATCH["verify"])

    p = sub.add_parser("scans", parents=[common], help="列出扫描记录")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=DISPATCH["scans"])

    p = sub.add_parser("info", parents=[common], help="查看扫描详情")
    p.add_argument("scan_id", type=int)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=DISPATCH["info"])

    p = sub.add_parser("files", parents=[common], help="查看文件映射")
    p.add_argument("scan_id", type=int)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--grep", help="按路径过滤")
    p.add_argument("--risky", action="store_true", help="只看高风险文件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=DISPATCH["files"])

    p = sub.add_parser("cluster", parents=[common], help="坏块空间聚类")
    p.add_argument("scan_id", type=int)
    p.add_argument("--gap", default="0", help="合并间隔，例如 1M")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=DISPATCH["cluster"])

    p = sub.add_parser("compare", parents=[common], help="对比两次扫描的坏块趋势")
    p.add_argument("a", type=int, help="基线扫描 ID")
    p.add_argument("b", type=int, help="对比扫描 ID")
    p.add_argument("--gap", default="0", help="合并间隔")
    p.add_argument("--tolerance", default="0", help="判定“稳定”的边界容差")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=DISPATCH["compare"])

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
    p.set_defaults(func=DISPATCH["report"])

    p = sub.add_parser("visualize", parents=[common], help="生成 HTML 可视化")
    p.add_argument("scan_id", type=int)
    p.add_argument("--out", help="输出 HTML 路径")
    p.add_argument("--output-dir", dest="output_dir", help="输出目录（生成 report.html）")
    p.add_argument("--no-open", action="store_true", help="生成后不自动打开 HTML")
    p.add_argument("--gap", default="0")
    p.add_argument("--max-files", type=int, default=80, help="二维视图文件行数")
    p.set_defaults(func=DISPATCH["visualize"])

    p = sub.add_parser("doctor", parents=[common], help="环境自检")
    p.set_defaults(func=DISPATCH["doctor"])

    p = sub.add_parser(
        "wizard", parents=[common],
        help="原文本交互向导（V1.3.0 起为显式命令；无 tkinter 时默认入口自动回退）",
    )
    p.set_defaults(func=DISPATCH["wizard"])
    return parser


__all__ = ["build_parser"]
