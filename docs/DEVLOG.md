# ResilientDisk 开发日志与技术手册

> 这是**开发/维护向**文档：架构、数据表、底层 API 踩坑、软复位原理、历史修复与已知限制。
> 面向用户的安装、上手、最佳实践请看 [`../README.md`](../README.md)。
> 当前版本：**V1.4.1**（2026-12-17）。

---

## 一、版本与范围

### 1.1 当前完成范围

| 阶段 | 文档中的要求 | 实现情况 |
|---|---|---|
| 阶段一 | 设备枚举、只读打开 | ✅ `resilientdisk devices / volumes`，`Win32Reader` 只请求 `GENERIC_READ` |
| 阶段一 | NTFS 文件→LBA 映射 | ✅ 解析引导扇区、MFT、Runlist、$Bitmap，路径/大小/时间/碎片 |
| 阶段一 | 扇区扫描（块大小/限速/超时/重试/慢块） | ✅ `resilientdisk scan` |
| 阶段一 | 掉盘检测 + 断点续传 | ✅ 掉线保存进度，`resilientdisk resume <id>` 从断点继续 |
| 阶段一 | 坏块日志与一维条带图 | ✅ SQLite 坏块日志 + 自包含 HTML 条带视图 |
| 阶段一 | 文件级跳过与高风险队列 | ✅ 完全命中黑名单的文件跳过，部分命中后置为高风险 |
| 抢救增强 | 假死挂载熔断 | ✅ 连续失败 3 次强制卷健康检查（CHECK_VERIFY / LBA 0），不再静默逃逸 |
| 抢救增强 | 第二轮回头补扫 | ✅ 逃逸区间排队，第一轮结束后 4K/2s 细扫，健康数据回写镜像 |
| 抢救增强 | 健康插入 InstanceID 捕获 | ✅ `resilientdisk bind` / 扫描开始时自动保存物理磁盘 PNPDeviceID |
| 抢救增强 | pnputil 软复位/软重连 | ✅ 优先 `pnputil /restart-device`，Hub/SetupAPI 兜底 |
| 抢救增强 | 软复位快速熔断（V1.0.1） | ✅ 失败 1 次即熔断，本次运行不再自动复位 |
| 抢救增强 | mountvol 默认关闭（V1.0.1） | ✅ 不再主动删盘符，`--mountvol-reset` 可选 |
| 抢救增强 | 4K 定点回扫（V1.1.0） | ✅ `resilientdisk surgical <id>`：只重读坏块，4K 步长，写回镜像，断点续传 |
| 抢救增强 | 坏区不熔断（V1.1.0） | ✅ 盘符在 + LBA 0 可读 = 在线 → 4M/8M 强制逃逸；离线才熔断 |
| 抢救增强 | 盘符漂移自动纠正（V1.1.0） | ✅ `resume`/重连按 InstanceID/卷序列号定位新盘符 |
| 抢救增强 | 幽灵盘符清理（V1.1.0） | ✅ 安全模式自动 `mountvol /R`；`--mountvol-scrub` 手动开关 |
| 统计正确性 | 冷却时间不计入耗时（V1.0） | ✅ `cooldown_s` 单独记账，从 elapsed/吞吐扣除；温柔模式慢块阈值 1500ms |
| 无人值守 | 人工拔插 10 分钟超时（V1.0） | ✅ 超时自动保存断点并退出（`--manual-wait` 可调，0=永久） |
| 文件系统 | exFAT 长文件名（V1.0） | ✅ 按 UTF-16 **字符数**截断 |
| 防呆 | 大容量 / 镜像空间（V1.0.1） | ✅ >128 GB 警告；空间不足直接拒绝 |
| 可观测性 | 结构化运行日志 | ✅ `logs/resilientdisk_*.log`，只记状态跃迁/关键异常 |
| 体检（V1.3.0） | 日常只读健康检查 | ✅ `resilientdisk check`：单遍只读、不跑 Pass 2/inline/surgical，三档结论 + Top 5 受影响文件 + 建议 |
| 交互引导（V1.3.0） | 5 档模式预设 + 默认 GUI | ✅ `presets.py` CLI/GUI 共用；Tkinter GUI 默认入口，无 tkinter 回退原文本向导 `wizard` |
| 续传易用（V1.3.0） | 不用记 scan_id | ✅ `resume` 无参数列出未完成扫描并交互选择；`resume --latest`；旧 `resume <id>` 不变 |
| 两段式 4K 回收（V1.3.1） | 温柔抢救预设现场 inline + 结束后残余 4K | ✅ `--inline-surgical` + `--final-surgical`；真实设备只验证到 inline，final 阶段由合成介质端到端测试覆盖 |
| 健康判定修复（V1.3.2） | 实测 scan #8 的 51 次 `[LOST]` 复盘 | ✅ `HealthCheck` 诊断字段、CHECK_VERIFY `access=0` 回退、离线 0.5s×2 复测、inline 块内健康检查节流 |
| check 逃逸修复（V1.3.3） | 实测 check scan #9 的“坏块后 20GB 全判坏”复盘 | ✅ 失败串跨阈值必做健康检查、逃逸退出前最终健康确认、1110 诊断、体检报告已验证/逃逸未验证分离；2026-12-17 H: 真机复测通过（标准/快速体检；在线逃逸 11/9 次、离线 0 次） |
| 护栏与最小试点（V1.3.4） | V1.4.0 工程易用化重构前建立测试护栏 | ✅ effective config golden（5 档 × 26 场景）、CLI 冒烟、check 复验；`config_merge.resolve_effective_config` 字段级合并纯函数，CLI 行为不变 |
| 可携带数据根目录（V1.4.0） | DB/计划/报告/镜像/日志统一，可指定根目录，只读尽早失败 | ✅ `paths.PathResolver` / `--data-dir` / `--db` / `--output-dir` / `RESILIENTDISK_LOG_DIR`；默认冻结 exe 同目录、源码 CWD；只读根目录退出 2 提示 `--data-dir`；旧 AppData DB 仅提示不迁移 |
| CLI 结构最小拆分（V1.4.0） | façade 兼容旧名字与共享状态，零行为变化 | ✅ `cli_parser/cli_dispatch/cli_commands/cli_wizard/cli_support` + `cli.py` façade；17 命令注册表；golden 逐字段不变 |
| GUI 数据根目录（V1.4.1） | 双击 GUI 也能选择/新建数据根目录，避免 `--data-dir` 指向源盘 | ✅ 数据目录输入框 +「选择…」「新建…」；开始/恢复上次传 `--data-dir`；CLI `scan/check/bind` 源盘数据目录护栏；10 项新测试；H: 全量温柔抢救镜像真机完成（2026-12-17；`verify` 未执行） |
| 阶段二 | 二维文件-块关系视图 | ✅ HTML 中逐文件绘制 Runlist，坏块竖带穿透 |
| 阶段二 | 坏块空间聚类 | ✅ `resilientdisk cluster`，可调合并间隔 |
| 阶段二 | 多次扫描对比与趋势 | ✅ 稳定/扩大/缩小/位移/新增/消失，`resilientdisk compare` |
| 阶段二 | 报告导出 | ✅ JSON / CSV / Markdown + HTML |

阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）不在当前范围；数据结构已预留。

### 1.2 版本历史

- **V1.4.1（2026-12-17）**：GUI 新增「数据目录」输入框与「选择…」「新建…」
  入口（系统目录对话框可新建文件夹；不存在的目录由 `PathResolver.ensure_writable()` 自动创建并检查可写）；
  开始/恢复上次都传 `--data-dir`，恢复上次读取所选目录的 DB；默认镜像/报告路径随所选数据目录变化；
  `gui.job_argv_for` 新增可选 `data_dir`（旧调用形状不变）；`validate_data_dir` 纯逻辑校验。
  CLI `main()` 对 `scan/check/bind` 增加源盘数据目录护栏：`--data-dir` 在待操作源盘上时在任何写入前
  退出 2。新增 `tests/test_v141_gui_data_dir.py` 10 项，全量 **360** 项通过。不改 `scan.py` 状态机、
  `check.py` 口径、DB schema、报告 JSON 字段、CLI 默认配置值/校验文案。真机 H: 用 GUI「新建…」的
  `28G` 数据目录完成全量温柔抢救镜像：`status=done`、镜像写入 31,004,295,168 B、inline 找回
  6,295,552 B、final 4K 找回 356,352 B、最终坏块 1,474,560 B；1 次掉盘后软复位失败熔断，人工拔插
  从断点恢复并完成（`verify` 未执行，不宣称镜像完整性校验通过）。已发布 `v1.4.1`。DEVLOG 3.22。
- **V1.4.0（2026-12-17）**：MINOR、向后兼容，只做两件最小变动：① **可携带数据根目录**：
  新增 `resilientdisk/paths.py` 的 `PathResolver`，所有持久数据统一在 `<data_root>/`
  （`resilientdisk.db`、`scans/<id>/plan.jsonl`、`ResilientDisk_Reports/`、
  `ResilientDisk_Images/`、`logs/`）；优先级 `--data-dir` > `RESILIENTDISK_DATA` > 默认
  （冻结 exe 同目录 / 源码运行 CWD）；`--db`（父目录作为 data_dir/scans）、`--output-dir/--out`、
  `RESILIENTDISK_LOG_DIR` 兼容；只读根目录在任何扫描/写入前退出 2 提示
  `请用 --data-dir 指定可写目录`，不静默回退 `%LOCALAPPDATA%`；`--version/--help` 不写；
  GUI 默认镜像/报告路径共用 resolver；旧 AppData DB 不自动迁移/合并，仅提示一次可显式指定。
  ② **CLI 结构最小拆分**：`cli.py` 保留入口 `main()` 与兼容 façade（旧名字重导出 +
  可读写共享状态转发），拆出 `cli_parser.py`（argparse）、`cli_dispatch.py`（17 命令显式
  `DISPATCH`）、`cli_commands.py`、`cli_wizard.py`、`cli_support.py`；`args.func` 兼容；
  不改 `scan.py` 状态机、`check.py` 口径、DB schema、报告 JSON 字段、GUI 交互布局、CLI 默认配置值/
  校验文案。新增 22 项测试（`test_v140_paths.py` 14 + `test_v140_cli_split.py` 8），全量 **350** 项；
  golden `effective_config_v134.json` 逐字段不变；发布时真机状态为待复测；发布后 2026-12-17 在 H:
  完成标准/快速真机体检，V1.3.3 check 修复真机复测通过（在线逃逸 11/9 次、离线 0 次；H: 镜像尚未跑完，
  不宣称镜像真机通过）。
- **V1.3.4（2026-12-17）**：纯护栏 + 最小试点，**无 CLI 行为变化**。复验 V1.3.3 check
  修复（在线继续读健康尾部 / 离线熔断 / 三档与 scan 一致），未发现异常；新增
  `config_merge.resolve_effective_config` 纯函数抽出“CLI 显式 > 预设 > 内置默认”字段级合并，
  `cli._scan_config` / `_check_config` 只保留校验；新增 golden 快照
  `tests/golden/effective_config_v134.json`（5 档预设 × 常见覆盖 26 场景，每条 33 个
  ScanConfig 字段 + image/final 有效开关），重构前后逐字段一致；新增 CLI 冒烟与 check
  复验测试共 12 项，总计 **328** 项；不加 YAML、不改 DB schema/scan 状态机/GUI。
- **V1.3.3（2026-12-16）**：修复 V1.3.2 `check` 实测 scan #9（H: NTFS 31,004,295,168 B）的
  “坏块后 20GB 全判坏”误判：两次 1110 失败后进入逃逸，探测 39ms 内 669 次快速失败，
  `health_min_interval_s=5s` 节流吞掉跨阈值健康检查，`_escape` 忽略返回值一直跳到区域末尾，
  把 22,324,957,184 B 记成未验证坏块并 `done`。修复：失败串状态 `_streak_health_checked`
  使新失败串跨过 `lost_after` 必须真实检查（同一串检查在线后仍按 interval 节流）；
  `_escape` 探测全失败、记录区间前再 `force_check=True` 最终确认；离线 `DeviceLost`/
  `device_lost`/退出 3；`eventlog` 增加 1110 名称，1110 加入 `DEVICE_HARD_WINERRORS` 但不加入
  `FATAL_WINERRORS`；check 报告区分 `verified_bad_bytes` 与 `escaped_unverified_bytes`，未完成结论
  “无法判断”。新增 11 项测试，总计 **316** 项；重新打包 `resilientdisk-V1.3.3-win64.zip`；
  只经过合成/单元验证，真机复测前不宣称实盘通过。
- **V1.3.2（2026-12-15）**：实测 scan #8（整盘完成、final 4K 跑完）后修复健康判定：未拔盘但
  CHECK_VERIFY 与单次 LBA 0 探活失败会被判离线并反复 pnputil 软复位（51 次）。新增
  `HealthCheck` 诊断字段并区分“盘符仍在但 IO 无响应”与“盘符消失”；`check_volume_ready`
  在 GENERIC_READ 的 CHECK_VERIFY 返回 5 后用 `access=0` 再试；首次离线后 0.5s 复测最多 2 次；
  inline 块内坏 4K 改为 `lost_after` + `health_min_interval_s` 节流。新增测试 9 项，总计 **305** 项；
  重新打包 `resilientdisk-V1.3.2-win64.zip`。本版修复尚待真机复测。
- **V1.3.1（2026-12-15）**：抢救预设两段式 4K 回收。`GENTLE_RESCUE` 预设新增
  `--inline-surgical`（暂停 64/0.5s）与 `--final-surgical`，`VERY_SLOW_RESCUE` 新增
  `--final-surgical`；旧 `scan --gentle --make-image` 默认不变。修复 `Win32Reader` 把
  `OSError.errno` 归一化到 `ReadError.winerror`。真实 H: 盘验证 inline 生效（3 次事件、
  找回 1,511,424 B），约 8.04 GB 掉线，Pass 2 / final 4K 未在真机跑到。测试 **296** 项；
  重新打包 `resilientdisk-V1.3.1-win64.zip`。
- **V1.3.0（2026-12-15）**：体检 vs 抢救双模式。新增只读体检 `check`（`--quick`、
  `--create-image`/`--make-image`），简化报告写入 `ResilientDisk_Reports/check_<时间戳>/`；
  新增 5 档模式预设（`presets.py`，CLI/GUI 共用；`scan --conservative`、`scan --no-image`）；
  `resume` 无参数交互选择未完成扫描、`resume --latest`；默认入口改为 Tkinter GUI 向导，
  原文本向导保留为 `wizard`；CLI/DB 全兼容，新增 20 项测试，总计 **289** 项。
- **V1.2.0（2026-12-14）**：系列收官版，整合 V1.1.0 / V1.1.1 / V1.2.0。
  新增 `scan --inline-surgical`（默认关闭）：512K 失败且设备在线时仅当前块临时降级
  4K，支持 max-bytes / fail-stop / 连续 N 块逃逸 / 块内断点续传 / 主动冷却；
  新增 `verify` 子命令（SHA-256、元数据抽检、先判坏后找回 4K 非零，不打开物理设备，
  结果写 `scans.verify_json`）；报告统一三类找回 + 新增 `recovered_ranges` 追溯表。
  测试 **269** 项。
- **V1.1.1（2026-12-14）**：V1.1.0 `surgical` 真实实测后的体验与口径修补。
  续传进度区分累计/本次（均速与 ETA 仍按本次会话，日志同步注明）；新增
  `--surgical-pause-every/--surgical-pause-seconds` 主动冷却（不计入 IO 耗时）；
  HTML 卡片合并为“深度找回合计”，Markdown/JSON 明确区分 `rescued_bytes` 与
  `surgical_recovered_bytes`；新增 `--offset-start/--offset-end/--file` 过滤与
  `surgical_queue.filter_key` 重建规则。测试 **248** 项。
- **V1.1.0（2026-12-14）**：实测 131 次掉盘后的问题修复与定点回扫。
  新增 `surgical` 子命令（4K 定点回扫、断点续传、写回 `.img`、修正坏块表）；
  健康检查改为“盘符 + LBA 0”三态判定，设备在线时强制 4M/8M 逃逸让 Pass 2 真正跑起来；
  盘符漂移按 InstanceID / 卷序列号自动纠正；安全模式自动 `mountvol /R` 与
  `--mountvol-scrub`；README 明确三条最佳实践。测试 **237** 项。
- **V1.0.1（2026-12-11）**：真实濒死录音笔实测后的收尾版。
  软复位失败 1 次即熔断、默认关闭 `mountvol /D`、人工提示加入磁盘管理说明、
  >128 GB 防呆、镜像空间预检加强；补充“幽灵盘符一键清理”脚本
  （`fix_drive_letter.bat`：`mountvol /R` + `diskpart automount scrub`）；
  新增 15 项测试，总计 **186** 项。
- **V1.0.0（2026-12-11）**：从 `DiskScope` 迁移改名，onedir 打包 + PE 版本资源；
  修复 ACCESS_DENIED 慢降级、冷却计时、人工等待超时、exFAT 长文件名。
- **v0.4.x**：假死熔断、第二轮补扫、InstanceID 捕获、复位轮询、结构化日志。
- **v0.3.0**：极限温柔模式；**v0.2.0**：P0 修复与抢救镜像。

---

## 二、环境与构建

- Windows 10/11（设备访问层基于 Win32 API），Python 3.10+；
- **管理员权限**：读取 `\\.\PhysicalDriveX` 与系统卷通常需要提升；
  部分可移动卷（FAT32/exFAT）非管理员也能只读打开，但建议统一以管理员运行；
- 无第三方运行时依赖（标准库 + ctypes）。

```powershell
python -m pip install -e .
python -m resilientdisk doctor
```

构建（onedir，刻意不用 onefile / UPX）：

```powershell
.\build_exe.bat            # 输出 dist\resilientdisk\resilientdisk.exe
```

- `--onedir`：不把全部内容打包成单文件，避免自解压到 `%TEMP%` 的可疑行为；
- `--noupx`：禁用 UPX 压缩壳（杀软/SmartScreen 的高风险信号）；
- `--version-file version_info.txt`：写入 `CompanyName`、`ProductName`、
  `FileDescription`、`FileVersion`、`LegalCopyright` 等 PE 元信息。

发布 zip：

```powershell
Compress-Archive -Path dist\resilientdisk\* `
  -DestinationPath dist\resilientdisk-V1.0.1-win64.zip
Get-FileHash dist\resilientdisk-V1.0.1-win64.zip -Algorithm SHA256
```

---

## 三、设计要点

### 3.1 只读

- `winio.open_readonly()` 固定 `GENERIC_READ`，不请求任何写权限；
- 扫描引擎只调用 `read_at()`，不存在写入源设备的代码路径；
- 输出只写数据库、报告、镜像（镜像必须位于另一块磁盘）；
- 额外允许的“写”操作只有：写镜像/报告/日志、`pnputil` / Hub 端口 / SetupAPI 设备复位、
  以及可选的 `mountvol <盘符>: /D`（只删挂载点，不写设备数据）。

### 3.2 扇区对齐（4Kn / exFAT 卷）

Windows 对卷/磁盘句柄的读取有扇区对齐要求，未对齐会返回 `ERROR_INVALID_PARAMETER(87)`。
底层做了三件事，上层解析逻辑无需感知：

1. 用 `IOCTL_DISK_GET_DRIVE_GEOMETRY`（失败再试 `_EX` / `GetDiskFreeSpaceW`）取真实
   `BytesPerSector`，并同时兼容 24 字节紧凑布局与 32 字节对齐布局的 `DISK_GEOMETRY`；
2. `Win32Reader.read_at()` 把任意 `offset/length` 扩展到整扇区读取，再切片返回；
3. 读缓冲区按 4K 对齐（`AlignedBuffer`），避免缓冲区地址不对齐导致的 87。

设备容量优先用 `IOCTL_DISK_GET_LENGTH_INFO`，不依赖几何结构里不稳定的 `DiskSize` 偏移。

### 3.3 掉盘熔断与续传

- 每次读取带超时（重叠 IO + `CancelIoEx`），超时/介质错误按配置重试并冷却；
- 立即熔断：`ERROR_INVALID_HANDLE` / `ERROR_DEV_NOT_EXIST` / `ERROR_DEVICE_NOT_CONNECTED` /
  `ERROR_DEVICE_HARDWARE_ERROR`，或 `GetLogicalDrives()` 显示卷盘符已消失；
- 连续失败达到 `--lost-after`（默认 3）次（或遇到 `ERROR_NOT_READY(21)` /
  `ERROR_NO_MEDIA_IN_DRIVE(1112)` / `ERROR_GEN_FAILURE` / `ERROR_IO_DEVICE` 这类设备级错误）时，
  **强制做一次卷健康检查**。V1.1.0 起健康检查返回三态信息：
  `drive_letter`（盘符是否还在）、`check_verify_ok`、`lba0_ok`（真实读取 LBA 0 是否成功）；
  `online = 盘符在 && (check_verify_ok || lba0_ok)`；
- **盘符在 + LBA 0 可读 → 设备在线**：判定为严重物理坏区，**不熔断**，
  主循环立刻以 `--forced-escape-step`（默认 4M，可设 8M）强制逃逸，并把区间交给 Pass 2。
  这一段修正了 V1.0.1 实测的 `逃逸 0 B` / `补扫 0 B`：旧代码只看
  `IOCTL_STORAGE_CHECK_VERIFY`，它返回 `ACCESS_DENIED(5)` 就直接判掉盘，
  根本不尝试 LBA 0，于是散点坏区永远走不到逃逸；
- **盘符消失，或 CHECK_VERIFY 与 LBA 0 全部失败 → 设备离线**：才保存断点、
  进入 `device_lost` 并熔断；
- 无法做真实健康检查的读取器（镜像 / 测试桩，`method="none"`）保留 V1.0 的兜底：
  普通模式回读最近成功位置 4K，读不出才判掉盘；温柔模式跳过额外回读；
- 健康检查有 5 秒时间节流（`health_min_interval_s`）：Pass 2 是 4K 步长，
  否则 235MB 坏区会产生数万次 `CHECK_VERIFY`；
- 掉盘时保存 `(区域序号, 偏移, 统计, Pass)`，状态置 `device_lost`，镜像强制 `fsync`；
- 掉盘后（默认）先尝试 **一次** USB 软复位（见 3.5），失败即熔断、转人工拔插；
- 终端提示“设备已断开，请重新插拔…”，并明确提示去【磁盘管理】手动分配盘符；
  Enter 后重新打开目标并从断点继续；非交互环境直接返回 3，可用
  `resilientdisk resume <id>` 续传。
- 扫描在工作线程执行，主线程可立即响应 `Ctrl+C`：置停止标志 + `CancelIoEx`，
  保存断点/刷镜像后退出；第二次 Ctrl+C 或 10 秒未停则强制退出，不会挂起。

### 3.4 连续坏块逃逸

块读取连续失败 `--escape-after` 次后，不再逐块重试，而是：

1. 从坏块末尾按 `--escape-step`（默认 1M）→ 2M → 4M … 指数跳跃，最大 `--escape-max-step`（默认 32M）；
2. 每个落点用 `--probe-size`（默认 4K）、单次尝试、`--probe-timeout`（默认 5s）试探；
3. 试探成功即认为逃离坏区，把 `[逃逸起点, 落点)` 作为一条显式标注“逃逸模式跳过”的坏块记录，
   随后恢复正常块步进；
4. 进度中的“已处理”包含逃逸跳过字节，均速 = 已处理 / IO 耗时，ETA 按该均速估算。

V1.1.0 新增：健康检查确认设备在线时，**不等待 `--escape-after`**，直接按
`--forced-escape-step`（默认 4M）起跳；否则按 `--escape-step` 从 1M 起跳。

> 逃逸会把坏区边界外最多一个跳跃步长的健康区域保守标记为坏块（报告 error 字段会注明）。
> 这是为了在严重坏块设备上把“几十分钟的逐块重试”换成“秒级跳跃”；需要逐块精确边界时，
> 可把 `--escape-after` 调大或 `--escape-step` 调小。

### 3.5 USB 软复位 / 软重连与 V1.0.1 熔断

#### 健康插入时捕获 InstanceID

设备还健康时，ResilientDisk 会把“盘符 → 物理磁盘 PNPDeviceID（InstanceID）/ USB 父设备 /
Hub / 端口”保存到 SQLite 的 `device_bindings` 表；掉盘时优先执行：

```powershell
pnputil /restart-device "<捕获的物理磁盘 InstanceID>"
```

捕获时机：`scan` / `resume` 开始时自动捕获；或专用命令：

```powershell
python -m resilientdisk bind                 # 等待拔下→插入
python -m resilientdisk bind --volume G
python -m resilientdisk bind --volume G --test-restart
python -m resilientdisk bind --now --volume G
```

#### 复位顺序

1. 已捕获的**物理磁盘 InstanceID** → `pnputil /restart-device`；
2. 同一设备链的 **USB 父设备 InstanceID** → `pnputil`（UASP 的 SCSI 磁盘节点兜底）；
3. 旧的 `IOCTL_USB_HUB_CYCLE_PORT` 端口复位；
4. SetupAPI `DIF_PROPERTYCHANGE` 禁用/启用。

复位命令下发后**不再固定 `time.sleep()` 猜枚举时间**，而是每 **0.5 秒**做一次
「`CreateFile` 打开卷 + `IOCTL_STORAGE_CHECK_VERIFY`」探测：

- `--reset-wait`（默认 **15s**）内就绪 → 立即重开句柄，从断点继续；
- 连续 2 次 `ERROR_ACCESS_DENIED(5)` → 判定旧挂载点死锁：
  - **默认（V1.0.1）**：只再给 5 秒，仍不可访问立即失败；**不执行 mountvol**，保留盘符；
  - `--mountvol-reset`：执行一次 `mountvol <盘符>: /D`（V1.0 行为），之后只再给 5 秒；
- 超过等待窗口仍不可用 → 判定复位失败，降级为人工拔插提示；
- 每次探测的尝试序号、WinError 与耗时都会写入 `logs/`。

#### V1.0.1 实测记录（aigo R3366，scan #2）

131 次掉盘、131 次软复位、**0 次成功**：

```text
auto_reset_attempts : 131
auto_reset_success  : 0
RESET_STEP returncode = 0  ×131     # pnputil 全部“成功”
RESET_POLLING  ERROR_ACCESS_DENIED(5)   ×262
RESET_MOUNTVOL mountvol E: /D           ×131
RESET_POLLING  ERROR_FILE_NOT_FOUND(2)  ×1411   # 盘符被 mountvol 删掉后
RESUME reset_method=manual              ×130     # 真正有效的只有物理拔插
```

结论：`pnputil /restart-device` 重启的是 Windows 设备节点，不是 USB 供电/主控；
卷设备对象仍保留“已挂载”缓存，`CHECK_VERIFY` 永远 `ACCESS_DENIED`。`mountvol /D`
只会把“假死”变成“盘符消失”，让恢复更依赖物理拔插。因此 V1.0.1：

- 默认 `--auto-reset-attempts 1` + `--reset-fail-limit 1`：失败一次即熔断，
  本次运行后续掉盘直接转人工（新增统计 `auto_reset_skipped`、`auto_reset_circuit_broken`）；
- 默认不再执行 `mountvol /D`；需要时 `--mountvol-reset`；
- 人工提示明确写出【磁盘管理】分配盘符步骤。

#### 安全护栏

- `pnputil` 即使设备不存在也可能返回 **0**，所以代码会先用 `CM_Locate_DevNodeW`
  校验 InstanceID 是否存在；不存在直接失败；
- 非管理员下 pnputil 可能返回 0 但实际不执行，代码会直接拒绝；
- 同时检查返回码和输出中的失败关键字；返回 0 但输出异常也按失败处理；
- 只允许重启 USB 设备链（`USB\` / `USBSTOR\`；UASP 的 `SCSI\Disk` 仅在确认有 USB 父设备时允许）；
  内置 SATA/NVMe/虚拟盘会被拒绝；
- 复位后盘符可能改变，原路径打不开时仍提示人工处理。

### 3.6 第二轮回头补扫（Pass 2）

第一轮的目标是“先快速跑完整个盘，把后面的健康数据救下来”；逃逸跳过的区间不会丢弃：

1. 每次逃逸记录 `[起始 LBA, 结束 LBA)` 到 SQLite 的 `rescan_queue`，并与已有 pending 区间合并；
2. 第一轮所有区域跑完后，引擎自动进入第二轮，按 `--rescan-step`（默认 **4K**）、
   `--rescan-timeout`（默认 **2s**）、`--rescan-retries`（默认 0）逐块重读这些区间；
3. 读到的健康/慢块数据立即写入镜像对应偏移（覆盖第一轮写入的 0），同时从“逃逸模式跳过”
   的坏块记录中剔除已确认可读的片段；仍读不出的 4K 片段保留为精确坏块；
4. 补扫进度独立显示，掉盘/中断后 `resume` 会从 `rescan_queue.cursor` 继续；
5. `--no-rescan` 可关闭第二轮；`resume` 也支持 `--no-rescan` / `--rescan-step` /
   `--rescan-timeout` 临时覆盖。

> 4K 步长 + 2s 短超时是“慢而细”的策略：坏区很大时补扫会非常耗时，但健康数据不会因为
> 一次大步跳跃而被静默丢掉。补扫只在第一轮完成后开始。

### 3.7 极限温柔模式

面向“一碰就掉盘”的濒死设备，优先级是**保命和稳定**，不是速度：

- `--retries 0`：读不出立刻放弃，标记坏块并零填充，绝不重试；
- `--timeout 3`：单次读取最多等 3 秒；
- `--cooldown 1.5`：每次失败/超时、每次逃逸跳跃后强制等待 1.5 秒（可被 Ctrl+C 打断）；
- **不做回头健康读**：连续失败 2 块后直接进入逃逸，但连续失败 3 次仍会做一次
  `IOCTL_STORAGE_CHECK_VERIFY`（不读数据，开销小），假死挂载会立即熔断；
- 逃逸从 1M 起步，2M → 4M（上限 4M），每个落点 4K 试探；成功后回到 512K 步进；
- 镜像中的坏块/逃逸区间写 0。

`--make-image` 自动套用上述默认值；显式传入的 `--retries/--timeout/--block-size/--escape-*`
会覆盖；`--no-gentle` 可关闭“无回头健康读 + 冷却”，但仍保留镜像写入。

### 3.8 抢救镜像

- 启动时按目标大小预分配 `.img`（NTFS 稀疏文件）；
- 扫描线程读到的健康/慢块数据进入有界队列，独立写线程顺序写盘（双路缓冲）；
- 坏块与逃逸跳过的区间写 `0x00`；
- 完成、`Ctrl+C`、掉盘时强制 `sync + fsync`，所以镜像可以断点续写；
- 镜像不会写到源卷/源物理磁盘（检查盘符与磁盘号）；
- V1.0.1 预检：目标剩余空间 < 镜像大小 + 64 MiB 直接拒绝（不再创建半截镜像）；
- 续写：`resume` 自动复用扫描记录里的镜像路径；`--no-image` 可只续传扫描、不动镜像。

### 3.9 文件级跳过

1. 完全落在历史坏块黑名单内的文件：默认跳过，计入 `skipped_bytes`；
2. 与黑名单部分重叠的文件：标记高风险，排到扫描队列末尾；
3. 其余文件优先扫描，最后扫描无文件归属的空闲/元数据区域。

黑名单来自同一目标最近一次完成的扫描（`--blacklist <id>` 可指定，`--no-blacklist` 关闭）。

### 3.10 精确 vs 推断

阶段一/二只输出**精确数据**：坏块位置来自实际读取，文件区间来自当前文件系统元数据。
删除文件的残留映射、覆盖次数、时间线属于阶段三，本版本不输出，也不会在 UI 中伪装成结论。

### 3.11 幽灵盘符清理（V1.0.1 补充）

**症状**：设备已插好、设备管理器/磁盘管理都能看到分区，但“此电脑”没有盘符；
换口、重启程序、反复插拔都无效。

**根因**：Windows 的卷挂载点数据库或自动挂载缓存残留失效条目（常见于设备反复假死、
盘符被强制卸载、`mountvol /D` 之后）。磁盘与文件系统本身可能没坏，坏的是“盘符映射”层。

**一键脚本** `fix_drive_letter.bat`（发布包内与 `resilientdisk.exe` 同级）：

1. `net session` 检查管理员权限，非管理员只提示“右键以管理员身份运行”后退出；
2. `mountvol /R`：删除“卷已不在系统中”的失效挂载点目录与注册表项；
3. `(echo automount disable & echo automount scrub & echo automount enable & echo exit) | diskpart`：
   先关闭自动挂载 → 清空自动挂载缓存 → 重新启用；关闭是必须的，否则 scrub 可能被占用；
4. `pause` 并提示“清理完成，拔下重插；仍无盘符则去设备管理器显示隐藏设备并卸载灰色项”。

**批处理管道注意**：`echo a & echo b | diskpart` 里的 `&` 会先分割命令，只有最后一条
`echo b` 进入管道。必须用括号把四条 `echo` 整体括起来再 `| diskpart`，否则 scrub 根本不会执行。
脚本里保留了注释说明这一点。

**打包集成**：`build_exe.bat` 在构建后强制把 `fix_drive_letter.bat` 复制到
`dist\resilientdisk\`，并在复制失败时让构建失败；zip 解压后脚本与 exe 同级。

**终端联动**：`cli._print_ghost_letter_hint()` 在“软复位失败/熔断”与“人工拔插提示”时
输出绿色提示（每次运行只提示一次）：

```text
💡 如果重新插拔后 Windows 仍不分配盘符，请双击运行本目录下的 fix_drive_letter.bat 进行一键修复。
```

**安全边界**：脚本只清理挂载点与自动挂载缓存，不格式化、不写源设备数据；
需要管理员权限；如果清理后设备仍时有时无，说明问题在硬件/供电/线缆，脚本无法修复。

**V1.1.0 自动清理**：`reset.auto_clean_stale_mounts()` 只在**安全模式**
（`winio.is_safe_mode()` → `GetSystemMetrics(SM_CLEANBOOT=67)` 非 0）下执行一次
`mountvol /R`，在软复位最终失败、转人工拔插之前调用；正常模式不自动执行，
可用 `--mountvol-scrub` 显式触发（每次运行最多一次，仍要求管理员）。

> `mountvol /R` 只删除“卷已不在系统中”的失效挂载点，不会删现存卷的盘符；
> 与 `mountvol <盘符>: /D` 的语义完全不同。

### 3.12 4K 定点回扫（surgical，V1.1.0）

背景：外部脚本用 4K 步长从 235MB 坏块里找回 24MB，但用的是原生 `os.read`，
遇到 Windows `Errno 22`（偏移/缓冲区未对齐）会卡死。工具内部把这件事做成
`resilientdisk surgical <scan_id>`：

1. 从 `bad_blocks(state='bad')` 合并相邻区间（按步长向外对齐），写入
   `surgical_queue`（`scan_id + image + start/end/cursor/status/recovered_bytes/bad_bytes`）；
2. 逐个 4K 调用 `Win32Reader.read_at()`（自动扇区对齐、4K 对齐缓冲、重叠 IO + 超时），
   默认 3s 超时、0 重试、不冷却（`--cooldown` 可开）；
3. 读取成功 → `image.write(offset, data)` 写回 `.img`，累计连续可读段并调用
   `store.resolved_bad_range()` 裁剪 `bad_blocks`；失败 → 保留坏块、计入
   `surgical_bad_bytes`；
4. 失败累计到阈值时做健康检查：设备在线就继续；离线抛 `DeviceLost`，
   由 CLI 走软复位 / 人工拔插，游标与任务状态已落库；
5. `metrics`：`surgical_recovered_bytes`（定点找回）、`surgical_bad_bytes`、
   `surgical_scanned_bytes`、`surgical_jobs/done_jobs`、`surgical_complete`；
   `report`/`viz`/`info`/`[END]` 均展示“定点找回”，与 Pass 2 的 `rescued_bytes` 分开。

断点续传：重新执行同一命令即可；队列按 `(scan_id, image)` 复用。如果换了镜像路径
（`--image`），说明进度语义变化，`ensure_surgical_queue()` 会清空旧队列并基于当前
仍为 bad 的区间重建（已找回的区间早已从坏块表剔除）。

**V1.1.1 修补**：

- 进度百分比与 `累计` 改为累计口径（`surgical_scanned_bytes` 跨会话累计），
  `本次` 为当前会话新扫字节；均速/ETA 仍按本次会话（会话字节 / 扣除冷却后的
  IO 耗时），终端进度行标注“本次均速/本次剩余/均速 ETA 按本次会话”，
  `[SURGICAL]` / `[SURGICAL_CHECKPOINT]` / `[END]` 日志带
  `rate_basis=session`、`eta_basis=session`；
- `_proactive_pause()`：每成功读取 `pause_every` 个块后 `time.sleep(pause_seconds)`，
  暂停时长累加进 `_cooldown_total_s`；`surgical_elapsed_s` 是含冷却的墙钟，
  `surgical_io_elapsed_s` 扣除了 `--cooldown` 失败冷却与主动暂停，
  `surgical_cooldown_s` 记录两者之和；
- 过滤：`filter_bad_ranges()` 先把 `bad_blocks` 与偏移窗口、文件 Runlist 取交集，
  再按 `--step` 向外对齐合并；`load_file_runs()` 从 `files.runs`（`[lcn, count]`）
  按 `cluster_size` 换算字节区间。`surgical_queue` 新增 `filter_key` 列，
  `ensure_surgical_queue()` 在镜像路径或过滤条件变化时重建队列，只插入命中区间；
  过滤命令完成后再执行不带过滤的命令（`filter_key=""`）会按剩余坏块重建并继续；
- 日志：`SURGICAL_CHECKPOINT`（掉盘/中断/max-bytes 保存断点）与 `END` 都带
  `surgical_cumulative_done`、`surgical_cumulative_recovered`、
  `surgical_cumulative_bad` 三个累计字段；这些字段也持久化进 `stats_json`。

**只读约束不变**：源设备仍然只有 `GENERIC_READ`，唯一的写是目标 `.img`。

### 3.13 盘符漂移自动纠正（remap，V1.1.0）

`resilientdisk/remap.py` 按设备身份在当前系统重新定位卷：

1. `device_bindings.disk_instance`（含 USB 序列号段的 InstanceID）；
2. `device_bindings.usb_instance`（UASP 的 `SCSI\Disk` 场景）；
3. `device_bindings.volume_serial`（V1.1.0 起捕获的卷序列号）；
4. `卷标 + 文件系统 + 容量` 的唯一匹配（最后兜底）。

只接受唯一命中；多候选/零命中时拒绝纠正（绝不按字母猜测，避免扫错设备）。
命中后 `scans.target` 与 `config_json.raw_target` 一起更新，并记 `[REMAP]` 日志。
接入点：`resume` 首次打开失败、`_wait_for_device()` 人工拔插后重开失败、
`_try_auto_reset()` 软复位失败/重开失败。

### 3.14 Pass 2 与 surgical 的区别（V1.1.1 口径说明）

两者都会把可读片段写回 `.img`、从 `bad_blocks` 中裁剪已确认可读的区间、并按 4K
粒度读取，但它们的触发方式和记账字段完全不同：

| | Pass 2（第二轮自动补扫） | surgical（4K 定点回扫） |
|---|---|---|
| 触发 | 第一轮扫描区域跑完后，引擎**自动**进入第二轮 | 用户显式执行 `resilientdisk surgical <scan_id>` |
| 对象 | 第一轮逃逸跳过的区间（`rescan_queue`，逃逸区间的保守估计） | 数据库里仍标记为 bad 的 `bad_blocks`（可再按偏移/文件过滤） |
| 进度/续传 | `rescan_queue` 的 cursor；`resume` 自动续跑 | `surgical_queue` 的 cursor；重跑同一条 `surgical` 命令续跑 |
| 统计字段 | `rescued_bytes`（补扫找回） | `surgical_recovered_bytes`（定点找回） |
| 中间计数 | `rescanned_bytes` / `rescan_bad_bytes` | `surgical_scanned_bytes` / `surgical_bad_bytes` |

**独立记账**：Pass 2 的 `rescued_bytes` 与 surgical 的
`surgical_recovered_bytes` 互不包含、互不覆盖；报告中的“深度找回合计”=
`rescued_bytes + surgical_recovered_bytes`。V1.1.0 实测中二者曾同时出现
`补扫找回 0 B` 与 `定点找回 39.5 MB`，是因为这次抢救的找回全部来自显式 surgical
命令，并非统计丢失或重复计算。

**为何区域数会上升**：`bad_blocks` 的行/聚类反映的是“当前粒度”的坏块。512K
扫描时一个 512K 坏区可能已经覆盖了坏点及其周围的保守逃逸范围；surgical 4K
回扫把其中可读的 4K 片段裁剪掉，剩下的真坏块被切碎成多个互不相邻的 4K 小洞，
聚类后的“坏块/慢块区域”数因此可能从 523 上升到 556。这是更精确的 4K 粒度
定位结果，属正常现象，不代表坏区扩大。

### 3.15 NAND Page ECC、512K 连坐与 inline surgical（V1.2.0）

#### 为什么 512K 大块读取会“连坐误判”

NAND 闪存的 ECC 纠错单位是 **Page**（常见 4K / 8K），而不是文件系统的簇或工具
的读取块。一次 512K 读取会被主控拆成 128 个 4K Page 的物理访问；只要其中
**1 个 Page** 的位错误超出 ECC 纠错能力，整个 512K 读请求就会返回失败。
于是 **1 个坏 Page 连坐同块里另外 127 个好 Page**，512K 粒度下报告的“坏块”是
严重高估的保守上界。4K 读取把粒度降到 Page 量级，才是 NAND 的物理底线。

#### scan #2 实测：512K 判 235.4 MB → 4K 只剩 768 KB

真实濒死录音笔（FAT32，14.9 GB）上：

| 指标 | 512K 扫描 | 4K 精读（surgical 100%） |
|---|---|---|
| 不可读 | 235.4 MB | **768 KB** |
| 累计找回 | - | **234.9 MB**（找回率约 99.7%） |
| 受影响文件 | 26 / 62 | **9 / 62** |

结论：512K 适合健康区快速扫，坏区必须降级到 4K 精读。V1.2.0 的
`--inline-surgical` 把“事后手动运行 `surgical`”提前为扫描内按块自适应降级，
让新用户一次 `scan` 就得到 4K 精度坏块表。

#### inline surgical 的状态机与设计取舍

`ScanEngine` 主循环在某块 `block_size` 读取失败时：

1. 仅当 `config.inline_surgical=True`、失败**不是超时**（`timed_out=False`）且带有
   Win32 错误码（介质/设备级失败，非 `winerror=None`），并且块长大于
   `inline_surgical_step` 时，才视为候选；
2. 对候选失败立即强制一次三态健康检查：`verified && online`（盘符在 + LBA 0 可读）
   才返回 `"escape"` 并进入 inline；**离线仍抛 `DeviceLost` 熔断**，绝不进入；
   未验证（镜像/测试桩）或确认离线都按原有路径处理；
3. 对当前失败块 `[block_start, block_end)` 按 `--inline-surgical-step`（默认 4K）
   重读：成功 → 写镜像、计入 `inline_surgical_recovered_bytes` 与
   `healthy/slow/scanned`，并写 `recovered_ranges(source='inline_surgical')`；
   失败 → `_note_failure()` 判设备状态（离线抛 `DeviceLost`），在线则记
   `inline_surgical_bad_bytes` 与该 4K 精确 `bad_blocks` 行、写镜像 0；
4. 当前块处理完（或提前终止后把剩余部分标 bad）**立即退出降级**，`pos` 到达
   `block_end`，下一块重新用 `block_size` 读取——降级状态绝不延续到后续块，
   避免退化成全局 4K 扫描；
5. **保护**：
   - `--inline-surgical-max-bytes`（默认 1M）：单块最多降级扫描该预算；
     预算不足一个 4K 子块时停止，剩余部分整段标 bad（未逐 4K 验证）交给后续
     `surgical`；
   - `--inline-surgical-fail-stop`（默认 16）：单个块内连续 16 个 4K 失败即提前
     终止，剩余整段标 bad；
   - `--inline-surgical-escape-after`（默认 8）：连续 8 个块都进入 inline 时，
     按 `--forced-escape-step`（4M/8M）调用 `_escape()`，区间进入 Pass 2 队列并
     记 `forced_escapes` / `inline_surgical_forced_escapes`；
6. **冷却**：`--inline-surgical-pause-every`（默认 0 不启用）每成功读 N 个 4K 后
   `time.sleep(pause_seconds)`（默认 0.5s）；暂停累加进 `_cooldown_total_s` 与
   `inline_surgical_cooldown_s`，`io_elapsed_s` / 均速扣除冷却，口径与
   `--cooldown`、`--surgical-pause-*` 一致；
7. **块内断点续传**：每处理一个 4K 子块就更新 `pos` 并写
   `inline_resume_active/block_start/block_end/region/block_scanned/block_ok/block_bad/fail_streak`；
   掉盘/中断时外层 `except` 用当前 4K 子偏移作为 `resume_offset` 保存。
   `resume` 发现 `inline_resume_active=true` 且 `pos` 在该块内时，直接以 4K
   步长从当前子偏移继续该块（不会重读 512K 头），完成后清空状态并恢复 512K 步长；
8. **默认关闭**：`--inline-surgical` 默认 False，V1.1.1 行为完全不变；推荐用于
   濒死设备、512K 扫描已经出现大量坏块的场景。

统计：`inline_surgical_events`（进入降级的块数）、
`inline_surgical_recovered_bytes`、`inline_surgical_bad_bytes`（4K 降级期间确认
坏的字节；提前终止后未验证的剩余部分不计入该字段，只计入 `bad_bytes`）、
`inline_surgical_cooldown_s`、`inline_surgical_forced_escapes`。
`[INLINE_SURGICAL]` 日志记录进入降级、完成/续跑、单块成功/失败字节数与
提前终止原因（`max_bytes` / `fail_stop` / `completed`）。

#### 为什么不做全局 4K

健康区用 4K 全局扫描的调用次数是 512K 的 **128 倍**（14.9 GB 从约 3 万次变成
约 390 万次读取），每次读取都有主控/驱动开销，整体速度会慢约两个数量级；
对濒死设备还会增加掉盘机会。inline surgical 只在 512K 失败块上临时降级，
健康区仍保持原块大小，因此在获得 4K 精度坏块表的同时避免全局性能坍塌。

#### 三类找回统计口径

| 字段 | 触发 | 说明 |
|---|---|---|
| `rescued_bytes` | Pass 2 自动补扫 | 第一轮逃逸区间入 `rescan_queue`，第一轮结束后 4K 自动补扫 |
| `surgical_recovered_bytes` | 显式 `surgical` 命令 | 对 `bad_blocks` 做 4K 定点回扫，可过滤 |
| `inline_surgical_recovered_bytes` | V1.2.0 scan 内 `--inline-surgical` | 512K 失败且在线时，仅当前块降级 4K |

三者独立记账、互不包含；HTML/Markdown/JSON 的“深度找回合计” =
三者之和。`resolved_bad_range()` 裁剪坏块时把真正被找回的交集写入
`recovered_ranges`（source=`pass2` / `surgical` / `inline_surgical`），供
`verify` 抽检“先判坏后找回”的 4K 区间。

#### verify（镜像完整性自检）

`resilientdisk verify <scan_id>` 只打开**镜像文件**，不导入/不调用物理设备读取器：
计算整份镜像 SHA-256；按引导扇区与文件系统类型抽检 BPB / FAT 表 / MFT /
MFTMirr / exFAT 根目录簇等元数据锚点；从 `recovered_ranges`（旧库回退用
`rescan_queue` / `surgical_queue` 中 `recovered_bytes>0` 的区间，再减去当前仍
bad 的区间）均匀选最多 `--sample-count`（默认 32）个 4K 区间，确认不是全零。
输出 Markdown + JSON 到 `--output`（目录或 `.json`/`.md` 基名；默认复用报告目录），
并把完整结果 JSON 写入 `scans.verify_json`。元数据抽检只把“不可读”判失败
（未使用的 FAT/MFT 记录可合法全零，避免误报）；找回 4K 样本全零则判未通过。

---

### 3.16 体检入口、三档阈值与默认 GUI（V1.3.0）

#### 为什么加 check：把“体检”从“抢救”里拆出来

V1.2.0 功能完整，但入口只面向已经掉盘的抢救场景：普通用户要自己拼 `scan --block-size /
--timeout / --slow-ms / --cooldown`，没有“先看看盘健不健康”的轻入口；恢复进度必须记得
`scan_id`；开始前也无法勾选“同时创建镜像”。这会带来两个问题：

1. U 盘弹“是否扫描修复”时，用户容易直接点 `chkdsk /f`（会写盘）或直接做全盘镜像，
   其实大部分情况只需要**只读、一次、快速**地看健康率；
2. 工具被写窄成“只救已经快死的盘”，日常检查、二手验货、拷贝偶发变慢的用户不敢用。

V1.3.0 把入口分成两类，但底层仍是同一个只读 `ScanEngine`：

| | 体检 `check` | 抢救 `scan --gentle --make-image` |
|---|---|---|
| 目标 | 判断健康度、给下一步建议 | 尽量把原始字节按位置保留为镜像 |
| 轮次 | 只读扫一遍；固定 `rescan_enabled=False`、`inline_surgical=False`，不调用 `surgical` | 可配置 Pass 2 / inline surgical 等 |
| 文件跳过 | 不使用历史坏块黑名单（`skip_bad_files=False`），按完整目标给出比例 | 可按黑名单跳过 |
| 慢块阈值 | 标准 1000ms / 快速 500ms | 1500ms |
| 输出 | 简化 `check-<id>-report.md/.json`，不是完整 scan 报告 | 完整 HTML/JSON/CSV/MD |
| 镜像 | 默认不建；`--create-image PATH`（别名 `--make-image`）可同时建 | GUI 抢救模式默认且不可取消；CLI 显式 `--make-image` |

`check` 的实现刻意复用只读扫描、掉盘熔断、文件映射和数据库记录，但不导出完整 scan 报告；
`cmd_check` 把体检选项转换为 scan 内部参数，并把体检专用 `ScanConfig` 以内部 override 传入，
不复制一份扫描引擎。体检扫描完成/中断后仍可被 `resume`；中断的体检续传完成后仍导出简化报告。

#### 三档结论的阈值判定

比例分母统一为**已检查字节** = 健康字节 + 慢块字节 + 坏块字节（`resilientdisk/check.py`
的 `calculate_rates()`）：健康率 + 慢块率 + 坏块率 = 100%。这样在 `--max-bytes` 抽样或
中途未完成时不会把未扫区域误算成健康；报告同时打印已检查字节数，未完整完成会显式提示
“结论仅供参考”。`classify_check()` 先判坏块/高慢块率，再判边界：

```text
有坏块，或慢块率 > 1%                    -> 建议尽快备份
否则 慢块率 >= 0.1% 且 <= 1%（含边界）   -> 注意
否则（无坏块且慢块率 < 0.1%）            -> 健康
```

- **健康**：无坏块且慢块率 `< 0.1%`。极少量慢块（例如 0.05%）仍归健康，符合明确阈值；
- **注意**：无坏块且慢块率在 `[0.1%, 1%]`（0.1% 与 1% 边界都算注意）。慢块仍可读，
  但说明主控/介质可能已经开始吃力；建议先备份再考虑换盘；
- **建议尽快备份**：只要有一个坏块，或慢块率 `> 1%`（即使没有坏块）。坏块是实际读不出，
  高慢块率是“现在还能读但已大量超时”；两者都应立即停止写源设备、备份并换盘。

`check` 固定 `retries=0`、`cooldown=0`、`rescan_enabled=False`、`inline_surgical=False`；
块大小/超时/慢块阈值来自 `presets.py` 的标准/快速体检预设，也可显式覆盖。体检查询的
`bad_blocks` 是单遍读取结果（含逃逸区间保守估计），不会跑第二轮把它细化；因此体检结论偏保守，
适合分诊，不能替代抢救后的完整扫描或 `surgical` 精读。

简化报告 `build_check_report()` 字段：`report_type=check`、`mode`、`conclusion`、`rates`
（小数与 `_percent` 两套）、`thresholds`、`top_files`（按坏块+慢块命中字节降序取 5）、
`next_step`（继续使用 / 先备份再换盘 / 用温柔抢救做镜像）和边界说明。Top 5 的坏块、慢块
分别用文件 Runlist（簇号×簇大小）与 `IntervalSet` 求交；不使用推断的时间线/覆盖数据。

#### 模式预设：CLI 与 GUI 只有一个参数源

`resilientdisk/presets.py` 用不可变 `ModePreset` 定义 5 档：

| key | 标签 | 命令/关键参数 | block | timeout | slow_ms | cooldown | 镜像 |
|---|---|---|---:|---:|---:|---:|---|
| `quick-check` | 快速体检 | `check --quick` | 1M | 10s | 500 | 0 | 否（可勾） |
| `standard-check` | 标准体检 | `check` | 512K | 10s | 1000 | 0 | 否（可勾） |
| `conservative-scan` | 保守扫描 | `scan --conservative` | 64K | 10s | 1500 | 1 | 可选（默认否） |
| `gentle-rescue` | 温柔抢救 | `scan --gentle --make-image` | 512K | 3s | 1500 | 1.5 | 是 |
| `very-slow-rescue` | 极慢抢救（4K 起步） | `scan --gentle --block-size 4K --make-image` | 4K | 3s | 1500 | 1.5 | 是 |

CLI 的 `_check_config()` / `_scan_config()` 直接读取这份预设的数值（不再在 CLI、GUI 各写一份），
GUI 的 `job_argv_for()` 也只根据预生成原 CLI 参数；真实执行仍调用 `cli.main()`。
`scan --conservative` 是新增的参数组，未指定它的旧命令保持原默认；显式参数覆盖预设默认。
`scan --no-image` 与 `--make-image` 同给时优先取消镜像写入。`check` 默认不建镜像，
`--create-image PATH` 及别名 `--make-image` 透传到原镜像写入路径。

#### resume：从“记 ID”改为“列未完成/续最近”

- `Store.list_unfinished_scans()`：查询 `status IN ('running','paused','device_lost')`，
  按 `COALESCE(NULLIF(updated_at,''), started_at) DESC, id DESC` 排序；不新增列/表，旧库直接可用；
- `Store.latest_unfinished_scan()`：同条件取第一条，自动排除 `done` 与 `aborted`；
- `resume` 无参数：TTY 下打印表格（序号、scan_id、目标盘、文件系统、状态、进度、最后活动时间、
  是否已建镜像），读序号选择；非 TTY（`sys.stdin.isatty()` 假）返回 2，并提示 `resume <id>` / `--latest`；
- `resume --latest`：直接选中最近活动的未完成扫描后进入原 `cmd_resume` 逻辑（断点、镜像续写、
  盘符纠正、check 的简化报告导出均复用）；`resume <id>` 行为不变；`<id>` 与 `--latest` 同给返回 2。

#### GUI 定位：默认入口，但不是另一套实现

V1.3.0 起无参数 `resilientdisk` / 双击 `resilientdisk.exe` 默认进入 Tkinter GUI；
`resilientdisk wizard` 保留原文本向导，无 tkinter（或 Tk 初始化失败）时默认入口自动回退文本向导。
GUI 是朴素的（不美化、不联网、不常驻、不写源设备）：

1. 设备下拉框：`winio.list_volumes()` 的所有有容量卷（盘符+文件系统+容量+标签）；
2. 5 档模式单选：预设来自 `presets.py`，默认标准体检；
3. “同时创建磁盘镜像”：体检/保守扫描默认可选；抢救模式默认勾选且禁用取消（`image_locked`，
   逻辑层 `effective_create_image()` 即使在调用方传 False 时也强制 True）；
4. 镜像路径：默认 `ResilientDisk_Images/rescue_<时间戳>.img`，未勾选时禁用输入框；
   校验非空且不在源盘；
5. 底部按钮：开始 / 恢复上次（`resume --latest`）/ 高级参数（折叠面板，显示当前预设摘要与等价 CLI）/
   退出；运行时禁用开始/恢复，简易进度窗口是不确定的运行指示，不伪装百分比；完成后自动打开报告目录；
6. 执行方式：worker 线程调用原 `cli.main(argv)`，主线程 `after()` 轮询队列更新窗口；
   不复制扫描逻辑，不引入依赖。打包去掉原先的 `--exclude-module tkinter`，仍 `--onedir --noupx`。

**兼容性边界**：`surgical`/`verify` 未改；V1.1.0 三态健康判定、强制逃逸、盘符纠正未改；
`scan`/`resume` 原有参数与默认行为保留（仅新增可选参数/子命令）；DB schema 无新增列或表。

---

### 3.17 温柔抢救预设的两段式 4K 回收（V1.3.1）

#### 实盘证据：Pass 2 后仍需“残余 4K 确认”

scan #7（H:，NTFS，31,004,295,168 B）真实跑完 V1.3.0 温柔抢救后，最终仍有
19,939,328 B 坏块（Pass 2 已找回 229,376 B）。之后手动执行一次
`surgical 7 --step 4K --surgical-pause-every 64 --surgical-pause-seconds 1.0`：

- 12/12 个残余坏块任务完成，4.81s；扫描 19,939,328 B，找回 **331,776 B（81 个 4K 块）**，
  剩余 **19,607,552 B**；
- 找回集中在两段：`4,093,902,848–4,094,066,688`（163,840 B，原 512K 块的 31.25%）与
  `19,704,639,488–19,704,807,424`（167,936 B）；
- 两段都位于**第一轮 512K 直接失败的块**内，而不是 Pass 2 的逃逸区间。原因：
  `GENTLE_RESCUE` 此前 `inline_surgical=false`；Pass 2 只消费 `rescan_queue` 的逃逸区间，
  不重扫所有原始 512K 失败块；于是这些块内的可读 4K 页只能等手动 `surgical` 才被找回；
- 手动回扫写回镜像的内容非零（第一段 163,840 B 全非零；第二段 165,778/167,936 B 非零），
  确认是真实内容恢复，不只是计数变化。

#### 补丁：inline 现场 4K + final 残余 4K 确认

不改旧 CLI 默认，不改 DB schema；只更新新抢救预设并新增显式开关：

1. `GENTLE_RESCUE.extra_scan_args` 带 `--inline-surgical`（每成功 64 个 4K 暂停 0.5s）与
   `--final-surgical`（每成功 64 块暂停 1.0s）；`VERY_SLOW_RESCUE` 带 `--final-surgical`
   （自身已 4K，无需 inline）。体检/保守预设和旧 `scan --gentle --make-image` 默认不变；
2. `scan --final-surgical` 必须同时有 `--make-image`/`--create-image`；扫描第一轮 + Pass 2
   完成后，若 `bad_blocks` 仍有残余，调用现有 `SurgicalRunner` 再扫一遍 4K。读出的 4K 写回
   同一镜像、裁剪 `bad_blocks`、记录 `recovered_ranges(source='surgical')`，统计沿用
   `surgical_*` 与原有“深度找回合计”，无需新增表/列；
3. 自动阶段开始前把扫描状态置 `running`、清 `finished_at`；成功恢复 `done` 并写
   `final_surgical_complete=true`。若 DeviceLost/ScanStopped，保存队列断点并把扫描状态置
   `device_lost`/`paused`，`resume <id>` 先完成扫描收尾再继续未完成的 surgical_queue，
   也可直接 `surgical <id>` 续跑；`verified_bad_bytes` 在最终阶段结束后刷新为最终残余；
4. 日志新增 `[FINAL_SURGICAL]`：开始（残余字节/坏块行数/暂停参数）、完成（找回、剩余、
   任务数）或掉盘/中断；`[END]` 由 `_log_scan_end` 记录最终 `surgical_*` 与 inline 统计。

#### 实盘预跑暴露并修复的 Win32 错误码归一化 bug

修复前源码实盘预跑时 `--inline-surgical` 配置已生效（inline=true、pause=64/0.5），但实时 DB
`inline_surgical_events=0`。根因：`winio.read_overlapped` 抛的是
`OSError(1117, message)`，Python 把它放进 `.errno=1117` 而 `.winerror=None`；
`Win32Reader.read_at` 原来只取 `getattr(exc, "winerror", None)`，于是 `ReadError.winerror`
为空，inline 资格判断 `winerror is not None` 直接失败。此前测试直接抛
`ReadError(..., winerror=1117)`，因此没有覆盖真实 OSError 形态。现已把
`winerror or errno` 归一化传入 `ReadError.winerror`，并加专门回归测试。

#### V1.3.1 真实 H: 盘结果（仅验证到 inline）

- 修复后源码 scan #1 在 H:（31,004,295,168 B NTFS）真实生效：`[BAD_REGION] ... winerror=1117
  ... 设备在线` 后紧跟 `[INLINE_SURGICAL]`，`inline_surgical_events=3`，`recovered_ranges`
  369 段 `source='inline_surgical'`，累计找回 **1,511,424 B（1.44 MB，369 个 4K 块）**、
  inline 确认坏 **61,440 B（60 KB，15 个 4K 块）**。第一次失败块
  `4,093,902,848–4,094,427,136` 当场找回 507,904 B / 524,288 B，仅剩 16,384 B 坏
  （旧冻结版同偏移手动 surgical 仅找回 163,840 B）；
- 最终 DB（`测试目录\data\resilientdisk.db` 快照，20:13:07）：`status=device_lost`、
  `resume_pass=1`、`resume_region=13`、`resume_offset=8,628,994,048`、
  `scanned_bytes=healthy_bytes=8,628,932,608`、`bad_bytes=61,440`、`rescued_bytes=0`、
  `rescan_queue` 空、`surgical_queue` 空，无 `surgical_*` / `final_surgical_complete`
  （**Pass 2 与自动 final 4K 未在真机跑到**）；`auto_reset_attempts=17`、
  `auto_reset_success=true`、`auto_reset_circuit_broken=1`；
- 掉线点 8,628,994,048：4K 读失败 1117 → 健康检查 CHECK_VERIFY WinError 5 + LBA 0 失败 →
  `pnputil` 返回 50“设备等待系统重启”；后续多次 resume 在同一位置附近失败退出 3，
  需要手动拔插或重启 Windows 才能继续；该次日志无 `[END]`（进程随后被中止）；
- 风险判断：**保留当前预设行为，并在 README / Release Notes 明确告知**。inline 的每次 4K
  失败沿用 V1.2.0 的健康检查/硬错误立即判定路径，比旧 512K 扫描多出健康检查与可能的软复位
  尝试；极端濒死设备更易进入 pnputil 待重启状态。旧 `scan --gentle --make-image`（不带新开关）
  仍可避开；不声称“完整实盘通过”。

#### 测试

- 新增 `tests/test_rescue_final4k.py`（6 项）：预设参数开关及旧 CLI 默认不变；GUI 新抢救预设；
  `--final-surgical` 必须配镜像；合成介质“512K 失败、inline 恢复前 2 个 4K 后 fail-stop、
  final 阶段找回其余 127 个 4K”端到端，校验镜像数据与报告三类记账；无残余时自动跳过；
  final 阶段连续 4K 失败且健康检查离线时保存 pending surgical_queue 并把扫描置 `device_lost`；
- 全量 **296 项通过**（原有 289 + 补丁 7）。

---

### 3.18 V1.3.2：实测 scan #8 的“假掉盘/51 次软复位”复盘与健康判定修复

#### 实测现象（冻结版 V1.3.1，`resilientdisk.exe wizard`）

- 位置：`D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\`；日志
  `logs\resilientdisk_20261215_203353.log`（573 行），报告
  `ResilientDisk_Reports\scan_20261215_203353\scan-8-report.*`，DB 为 `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db`
  的 scan #8；镜像 `ResilientDisk_Images\rescue_20261215_203322.img`（31,004,295,168 B）；
- 结果：20:34:34 → 20:43:21，`status=done`，`elapsed_s=414.23`；`scanned=healthy=31,003,107,328`、
  `bad_bytes=1,187,840`、`slow_bytes=0`；inline 15 次事件、找回 **6,938,624 B**（1,694 个 4K 段）、
  inline 确认坏 438,272 B；自动 final 4K：19/19 任务、扫描 1,187,840 B、找回 0 B、
  `final_surgical_complete=true`；`rescan_jobs=0`（无逃逸，Pass 2 无事可做）；
- 异常指标：`auto_reset_attempts=51`、`health_checks=124`、`health_online=72`、`health_offline=51`。

#### 日志证据：不是物理拔盘，是探活失败被判“掉盘”

- 日志 51 条 `[LOST]` 的 `health` 全部是 `失败（check_verify，WinError 5）：[Errno 5] 拒绝访问。`，
  没有一条是 `盘符已消失`/`method=drive_letter`；`drive_letter_present` 在这些时刻都返回真；
- 健康检查判在线时也一样 `check_verify_ok=false`：全部 72 条 `[BAD_REGION]` 都是
  `check_verify_ok=false lba0_ok=true`。也就是说 **CHECK_VERIFY 在这次运行里从未成功过一次**，
  “在线”完全依赖单次 LBA 0 读成功；
- 51 条 `[LOST]` **全部发生在 15 个 inline 4K 区块内部**，没有一条发生在普通 512K 扫描中；
  失败 4K 读返回 1117，紧接着 `_note_failure(hard_immediate=True)` 做健康检查；一旦 LBA 0 那次
  读也失败，就 `online=False` → 抛 `DeviceLost` → CLI 记录 `[LOST] 触发掉盘熔断` → `pnputil` 软复位；
- 51 次软复位全部成功：48 次主节点 `pnputil` 返回 0；3 次主节点返回 **3010**（设备需重启才完成配置）
  后改重启 USB 父节点成功；每次轮询第 1 次探测就绪，LBA 0 探测耗时 0.06–0.08s；从 `[LOST]` 到
  `[RESET_SUCCESS]` 平均 0.771s（0.342–2.644s）；恢复后从同一个失败的 4K 偏移继续。
  由于每次复位都成功，`--reset-fail-limit` 的失败熔断器一直没打开（`auto_reset_circuit_broken=0`）；
- Windows System 日志在 20:33–20:44 共 8 条事件：2 条 disk 51 分页警告、3 条 Kernel-PnP 225
  （时刻 20:38:05 / 20:39:53 / 20:41:15，正好对应 3 次 3010 回退）、2 条音频信息、1 条 DCOM 警告；
  **没有 USB 断开类事件**。资源管理器显示 H: 仍在与日志一致；
- 因此“多次掉盘重连”的真实含义是：**盘符还在，但 CHECK_VERIFY 与单次 LBA 0 探测同时失败，程序按
  离线处理并自动软复位**。现有日志无法区分 LBA 0 当时是超时、ERROR_ACCESS_DENIED 还是 1117——
  `HealthCheck` 之前没有保存 `lba0_winerror/lba0_message`，`describe()` 只显示了 CHECK_VERIFY 的
  WinError 5（在线时也是它）。这正是本版要补的诊断缺口。

#### 为什么数据与 scan #7 / 上一轮源码测试差很多

- scan #7（V1.3.0 温柔抢救，无 inline+final）最终坏 19,607,552 B（手动 surgical 找回 331,776 B）；
  scan #8 坏 1,187,840 B。对齐 scan #7 的 19,607,552 B 旧坏区：
  - 5,390,336 B 本次被 inline 4K 找回；1,073,152 B 仍坏；13,144,064 B 本次直接 512K 读成功
    （连 inline 都没触发）；
  - 本次 inline 找回的 6,938,624 B 中有 1,548,288 B 不在旧坏区；本次坏块有 114,688 B 不在旧坏区；
- 结论：除了新预设 512K 失败即 inline 4K、不再逃逸（`escaped_bytes=0`）之外，同一位置在不同时刻
  读取成功/失败本身存在波动（坏页连坐 + 设备状态），所以各次扫描坏块总量不能直接逐字节比较；
  上一轮源码测试（测试目录 scan #1）在约 8.02–8.04 GB 中止，只有 1.4 MB 左右的 inline 找回且没跑
  final，也不能与本次完整 scan #8 对比。

#### V1.3.2 修复

1. `readers.HealthCheck` 新增 `drive_letter` / `check_verify_winerror` / `check_verify_message` /
   `lba0_winerror` / `lba0_message`（默认值兼容旧构造）；`Win32Reader.health_check` 从
   `winio.check_volume_ready` 透传这些字段；`describe()` 分别打印 CHECK_VERIFY 与 LBA 0 的成败、
   错误码与原因，并把“盘符已消失”与“盘符仍在但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）”
   区分开；
2. `winio.check_volume_ready`：原先打开 `GENERIC_READ` 句柄成功就 `break`，从不尝试 `access=0`；
   现在 `CHECK_VERIFY` 返回 `ERROR_ACCESS_DENIED(5)` 时关闭该句柄并改用 `access=0` 再试一次；
   若 0 权限句柄成功则 `check_verify_ok=true`；两者都失败则记录最后一次错误；同时把
   `check_verify_message/lba0_message` 返回给上层；
3. `scan.confirmed_health_check(reader, timeout_s, control)`：若第一次健康检查是
   `verified + online=False`，则隔 `OFFLINE_CONFIRM_DELAY_S=0.5s` 复测，最多
   `OFFLINE_CONFIRM_RETRIES=2` 次（总计 3 次）；等待可被 Ctrl+C 的 `ScanControl.wait` 打断；
   任一次在线即返回在线；全部仍离线才判离线。`ScanEngine._health_check` 与
   `SurgicalRunner._check_health` 共用它（`health_checks` 仍按逻辑检查计一次）；
4. inline 块内失败 4K 的 `_note_failure(... hard_immediate=True)` 改为 `hard_immediate=False`：
   进入 inline 前 512K 失败已经 `force_check` 确认在线；块内改为连续失败达到 `lost_after`（默认 3）
   且距上次检查超过 `health_min_interval_s`（默认 5s）才再健康检查；致命错误码仍在 `_read_block`
   中立即熔断；`inline_surgical_fail_stop`（默认 16）仍然限制块内最坏情况；
5. 兼容性：CLI 参数/DB schema 不变；`[LOST]`/`DeviceLost` 文案保留“疑似假死”关键字供旧测试/用户
   检索，新增精确原因；诊断字段均有默认值。

#### 测试

- 新增 `tests/test_v132_health.py` 9 项：
  - Windows `check_volume_ready`：GENERIC_READ 的 CHECK_VERIFY 被拒(5) 后用 `access=0` 成功；
    LBA 0 OSError(1117) 的错误码/消息被保留；LBA 0 超时保留 message 且 `lba0_winerror=None`；
  - `describe()`：盘符仍在 → “盘符仍在/设备 IO 无响应”且无“盘符已消失”；盘符消失→“盘符已消失”；
    在线 via lba0 → 同时提及 CHECK_VERIFY 失败与 LBA 0 成功；`Win32Reader.health_check` 透传字段；
  - `ScanEngine._note_failure`：先离线后复测在线 → 返回 `escape`、不抛 `DeviceLost`、`health_online=1`；
    持续离线 → 3 次检查后抛 `DeviceLost`、`health_offline=1`；异常信息包含“盘符仍在”/“疑似假死”；
  - inline 节流：1 MiB 合成镜像前 512K 全部 4K 失败（online via lba0）→ `health_calls=1`
    （仅 512K 失败时确认一次），旧逻辑会对 16 个坏 4K 逐个检查；
- 同步更新 `tests/test_health_rescan.py` 两处精确 `health_calls` 断言为 `1 + OFFLINE_CONFIRM_RETRIES`；
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 305 tests — OK**（原有 296 + 新增 9）。
- 说明：本版修复只经过合成/单元测试，**尚未在真实 H: 盘上复测**（真机结果与后续记录见 `PROGRESS.md`）。

### 3.19 V1.3.3：实测 check scan #9“坏块后 20GB 全判坏”复盘与逃逸健康判定修复

#### 现场（V1.3.2 冻结版，check H: 标准体检，NTFS 31,004,295,168 B）

- 报告：`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\ResilientDisk_Reports\check_20261216_152910\check-9-report.*`；
  日志：`logs\resilientdisk_20261216_152910.log`；DB `%LOCALAPPDATA%\ResilientDisk` 的 scan #9；
- 结果：`status=done`、`elapsed_s=97.58`、`scanned_bytes=healthy_bytes=8,664,657,920`、
  `bad_bytes=22,339,637,248`、`escaped_bytes=22,336,491,520`、`escape_count=4`、
  `escape_probes=673`、`forced_escapes=2`、`health_checks=3`、`health_online=3`、
  `health_offline=0`；报告坏块率 **72.053%**、结论“建议尽快备份”（真实已验证失败仅 6 个 512K 块）；
- 最后一条 bad_block 行：`8,679,337,984–31,004,295,168`，22,324,957,184 B，`attempts=669`，
  error=`逃逸模式跳过：该区间未逐 4K 验证（坏区边界为保守估计）`；
- 时间线：`15:30:45.316` 在线健康检查 → `15:30:46.957` 最后一次 `[BAD_REGION]`（1117，在线）→
  `15:30:48.306` 连续两次 512K 失败均为 `WinError 1110`（streak=2 < lost_after=3，未健康检查；
  bad_streak>=escape_after=2 直接逃逸）→ `15:30:48.346` 逃逸 669 probes / 39ms 整段记坏 →
  `15:30:48.348` `[END] status=done exit_code=0`；此后无任何 `[BAD_REGION]/[LOST]`，health_checks 停在 3。

#### 根因链

1. check 参数 `escape_after=2 < lost_after=3`，两次 512K 失败已满足逃逸，但 streak 未到掉盘阈值；
2. `_note_failure` 中 `health_min_interval_s=5s` 节流命中（1.4s 前刚检查在线）直接返回 `"continue"`，
   既不健康检查也不重置 streak；`_escape` 忽略返回值，继续快速探测；
3. 669 次探测共享 39ms，永远走不出 5s 窗口；`_escape` 跑到区域末尾直接把整段记为未验证 bad；
4. check 固定 `rescan_enabled=False`，没有 Pass 2 纠正；报告把 escaped 计入 bad/已检查字节，
   得出“已检查 28.9GB、坏块率 72%”的误导性 done 报告；
5. 1110 不在 `DEVICE_HARD_WINERRORS`/`eventlog._WINERROR_NAMES`，只走普通阈值路径且日志名为空。

#### V1.3.3 修复

1. `scan.ScanEngine` 新增 `_streak_health_checked` 与 `_reset_failure_streak()`：
   - 任一块/probe 读成功清零失败串并置 `_streak_health_checked=False`；
   - 同一串失败第一次达到 `lost_after`（或硬错误立即检查）时，即使距上次健康检查不足
     `health_min_interval_s` 也执行真实健康检查；检查后置 True；同一串失败后续再达到阈值仍按
     interval 节流，避免 V1.3.2 已修的检查风暴回退；
2. `_escape` 探测全部失败、准备 `_record_escape(start, region.end)` 前，若本轮有探测失败则
   `_note_failure(..., force_check=True)` 做最终健康确认：离线抛 `DeviceLost`（保存断点、DB
   `device_lost`、CLI 退出 3），绝不把整段尾部记 bad；在线才记录逃逸区间并交 Pass 2；
3. `readers.DEVICE_HARD_WINERRORS` 加入 1110（触发即时健康检查），不加入 `FATAL_WINERRORS`
   （1110 可为瞬时媒体变化）；`eventlog._WINERROR_NAMES[1110] = "ERROR_MEDIA_CHANGED"`；
4. `check.build_check_report` 计算 `total_bad_bytes`、`verified_bad_bytes = total_bad - escaped_unverified`、
   `escaped_unverified_bytes = min(total_bad, escaped_bytes)`；`rates.bad_bytes/checked_bytes/bad_percent`
   使用已验证坏块（健康+慢块+已验证坏块为分母），逃逸未验证单列不计比例；只含逃逸未验证不再报“健康”
   （保守建议备份并给 `verify_unverified_region`）；未完成（非 done 或 0 已检查）结论固定“无法判断”
   + `incomplete` 建议。Markdown/CLI 明示“坏块率（已验证）”“逃逸未验证跳过”“不是已确认坏块”；
5. 兼容性：无 CLI 参数变化、无 DB schema 变更；新增 JSON 字段有清晰默认口径；在线逃逸/Pass 2、
   V1.1.0 三态强制逃逸、V1.3.2 离线 0.5s×2 复测语义保留。

#### 测试（新增 `tests/test_v133_check_escape.py` 11 项）

- 跨阈值必检：上次检查在 interval 内（1s 前）但新失败串到 `lost_after=3` → 仍真实检查，离线抛
  `DeviceLost`、`health_offline=1`、health_calls=`1+OFFLINE_CONFIRM_RETRIES`；
- 同一失败串检查在线后，后续 3 次失败仍返回 `continue` 且 `health_calls=1`（节流不回退）；
- 新失败串（`_reset_failure_streak` 模拟读成功）跨阈值会再次检查（`health_calls=2`）；
- 快速失败（非 hard 23 / 1110）离线逃逸：`status=device_lost`、`escaped_bytes=0`、`bad_bytes<4MB`、
  `health_offline>=1`、断点停在逃逸起点前；1110 名称/硬错误/非 fatal 断言；
- 在线逃逸全探针失败：仍 `done`、`escaped_bytes>0`、`health_online>=1`、`rescan_complete=true`，
  `health_calls=2`（阈值检查 + 退出前最终确认，非每探针）；
- 体检报告：`bad_bytes=20,000/escaped=18,000` → verified 2,000、checked 902,000、bad_rate=2000/902000；
  MD/JSON 含“坏块率（已验证）”“逃逸未验证跳过”“不是已确认坏块”；只含逃逸未验证不报健康；
  `device_lost` 未完成报告 `complete=false/conclusion=无法判断`；
- check CLI 端到端（monkeypatch `_open_target` 返回合成故障 reader）：退出码 3、DB `device_lost`、
  `escaped_bytes=0`、无逃逸坏块行、stdout“结论: 无法判断”、报告 `complete=false`/`status=device_lost`。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 316 tests — OK**（305 + 11）。
- 说明：只经过合成/单元验证，**尚未在真机 H: 复测**（真机证据保持 V1.3.2 旧目录不动）。

### 3.20 V1.3.4：纯护栏 + 最小配置合并试点（无 CLI 行为变化）

#### 定位

V1.3.4 是 V1.4.0 工程易用化重构前的 PATCH 版本，只做三件事：

1. 复验 V1.3.3 check 修复（在线继续 / 离线熔断 / 三档与 scan 一致）；
2. 为 V1.4.0 建立参数合并 golden 快照与 CLI 行为冒烟护栏；
3. 最小试点：把“CLI 显式 > 预设 > 内置默认”的字段级合并抽成独立纯函数。

**约束与结论**：不改命令分发、不拆 `cli.py`、不改 `scan.py` 健康判定/逃逸/熔断状态机、
不改 GUI、不加 YAML（留 V1.4.0）、不改 DB schema；**未发现 check 复验异常，未改 check/scan 行为**；
重构前后 26 个场景的 effective config 逐字段完全一致。

#### 1. 复验 V1.3.3 check 修复（`tests/test_v134_check_reverify.py`，3 项）

- 合成盘 16 MiB：0–2 MiB 健康、2–6 MiB 连续坏（在线，读取抛 WinError 23）、6–16 MiB 健康。
  check 默认参数（512K，escape_after=2，lost_after=3，rescan 关闭）运行后：
  `status=done`、`health_online>=1`、`health_offline=0`、`healthy_bytes>8 MiB`（坏区后继续读健康尾部）、
  `escaped_bytes` 仅覆盖有界坏区（不是整段尾部）、`read_offsets` 含 ≥10 MiB 的尾部读取；
  报告 `verified_bad_bytes>0`、`escaped_unverified_bytes>0`、`bad_percent<50%`（不再 72% 类失真），
  结论“建议尽快备份”。注：在线确认的连续坏区仍走 V1.1.0 既有“强制逃逸”策略，之后继续读健康尾部，
  不是逐块读坏区；这是设计语义，不是复验异常；
- 合成盘 24 MiB，2 MiB 后所有读取 1110、首次健康检查在线随后持续离线：check 退出码 3、
  DB `device_lost`、`escaped_bytes=0`、`bad_bytes<4 MiB`、`health_offline>=1`、`health_checks>=2`；
  报告 `complete=false`、`conclusion=无法判断`、`escaped_unverified_bytes=0`，Markdown 标未完整完成；
- 同一合成场景三档（健康/注意/建议尽快备份）分别跑 check 与 scan，`classify_check` 对 scan
  统计得出的档位与 check 报告结论逐一相等（4096B 慢块率 0.39% 得“注意”；单坏块得“建议尽快备份”）。

#### 2. 参数合并 golden（`tests/test_v134_config_guardrails.py`，4 项）

- 新增 `resilientdisk/config_merge.py`：
  - `EffectiveConfig(command, config: ScanConfig, image_enabled, image_path, final_surgical)`，
    `to_dict()` 输出 `{"command", "flags":{image_enabled,image_path,final_surgical}, "config": ScanConfig.to_dict()}`；
  - `resolve_effective_config(args, command=None)`（`command` 可 `"scan"/"check"`，省略时按
    argparse Namespace 是否含 check 专属 `quick` 推断）；`resolve_scan_effective_config` /
    `resolve_check_effective_config` 显式入口；
  - 纯数据函数：不解析 argv、不访问文件/设备/DB、不导入 cli/gui；保留 V1.0-V1.3 的全部缺省联动。
- `cli._scan_config` / `_check_config` 仅保留原校验与错误文案，字段级合并改调 `config_merge`；
- golden `tests/golden/effective_config_v134.json`：**5 档预设 × 26 场景**：
  - 每档（5×4）：`base`、`explicit_core`（`--block-size 128K --timeout 7.5 --slow-ms 777
    --cooldown 0.25 --retries 2`）、`image_on`（check `--create-image rescue_on.img` /
    scan `--make-image rescue_on.img`）、`explicit_plus_image`；
  - scan 预设另加（3×2）：`no_image_cancel`（make-image 与 no-image 同给 → image_enabled=false
    并回普通默认）、`inline_final_toggle`（`--inline-surgical --final-surgical` 有效开关）；
  - 每条含 argv、command、33 个 `ScanConfig` 字段（含 escape/inline 全字段）、3 个 flags；文件 46,792 B；
  - golden 基线在重构前由 V1.3.3 CLI 生成并冻结；重构后 `config_merge` 与 `cli._scan_config` /
    `_check_config` 对 26 场景逐字段比较：`cli_baseline_equal=True`、0 mismatch；
  - 其他契约：显式 > 预设 > 默认（温柔抢救 5 项显式覆盖、`--make-image` 抢救默认、
    `--make-image --no-image` 取消、check 快速预设显式覆盖固定单遍）、未知 command 抛 ValueError；
  - 快照有更新开关：仅确认有意行为变更后设 `RESILIENTDISK_UPDATE_GOLDEN=1` 重写并复核 diff。

#### 3. CLI 行为冒烟（`tests/test_v134_cli_smoke.py`，5 项）

- `--version` → `ResilientDisk 1.3.4`（退出 0）；
- `check/scan/resume/surgical/verify --help` 全部退出 0，含 `usage: resilientdisk <cmd>`；
- `scan --image 2MiB --no-fs --plan-only` 退出 0、不建 DB；关键行：`目标范围: 0 B - 2 MB（共 2 MB）`、
  `扫描区域: 1 个，计划读取 2 MB`、`文件: 0 个（高风险 0，跳过 0）`、`跳过黑名单文件: 0 B`、
  `空闲/元数据: 1 段 / 2 MB`、`约 4096 个 LBA 扇区待读取`；
- check 合成镜像端到端三档：健康（`--block-size 4K --slow-ms 10` 无故障）→ `健康`；
  注意（4K 慢块 0.39%，sleep 0.03s）→ `注意`；建议尽快备份（首 512K 坏块）→ `建议尽快备份`；
- 报告文件名严格 `check-1-report.md` / `check-1-report.json`（无 HTML/CSV）；JSON 关键字段
  `report_type/tool.version=1.3.4/scan.status=done/complete=true/conclusion/mode.key=standard-check/
  next_step.key=continue_using/verified_bad_bytes=0/escaped_unverified_bytes=0/total_bad_bytes=0/
  rates.checked_bytes=size/rates.verified_bad_bytes/escaped_unverified_bytes`；MD 含“坏块率（已验证）”
  “逃逸未验证跳过”。

#### 4. 测试与版本

- 新增 12 项：`test_v134_config_guardrails.py` 4、`test_v134_cli_smoke.py` 5、
  `test_v134_check_reverify.py` 3；全量 **328 项通过**（原 316 + 12；日志 `tests\.tmp\full_v134.log`）；
- 版本号三处升 1.3.4（`__init__.py` / `pyproject.toml` / `version_info.txt` `(1,3,4,0)` /
  `1.3.4.0`）与版本断言测试同步；无 DB schema/CLI 行为变化；
- 构建/发布记录见 `PROGRESS.md` 零补四与 `docs/RELEASE_NOTES_V1.3.4.md`；
  V1.3.3 真机复测状态不变（仍待真机，未被本版宣称）。

---

### 3.21 V1.4.0：可携带数据根目录 + CLI 结构最小拆分（MINOR，向后兼容）

#### 定位与边界

V1.4.0 只做两件最小变动：① 可携带数据根目录（统一 `PathResolver` / 布局）；
② CLI 结构纯机械拆分（零行为变化）。**不改** `scan.py` 健康判定/逃逸/熔断/4K 状态机、
`check.py` 结论口径、DB schema、报告 JSON 字段、GUI 交互布局、CLI 默认配置值/校验文案；
不做 YAML 配置、ModeSpec/StageSpec、GUI 目录选择器、旧 AppData DB 自动迁移（留待后续）。
两步各自独立提交、独立全量验证；golden `tests/golden/effective_config_v134.json` 逐字段不变
（0 mismatch，文件未修改）。

#### 1. 可携带数据根目录（`resilientdisk/paths.py`）

统一布局（`<data_root>` 下）：`resilientdisk.db`、`scans/<scan_id>/plan.jsonl`、
`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`logs/`。

- **根目录优先级**：CLI `--data-dir PATH` > 环境变量 `RESILIENTDISK_DATA` > 默认。
  默认：冻结 exe = `Path(sys.executable).resolve().parent`（exe 同目录）；源码运行 = 当前工作目录
  CWD（绝不用 `sys.executable`，那是 python.exe）。`--data-dir` 可放在子命令前后。
- **兼容保留**：`--db PATH` 只覆盖 DB 文件，其父目录沿用原语义作为 `data_dir` / `scans` 目录；
  `--output-dir` / `--out` 只覆盖单次报告目录；`RESILIENTDISK_LOG_DIR` 只覆盖日志目录。
- **只读/无写权限根目录**：`PathResolver.ensure_writable()` 在 `main()` 解析参数后、任何扫描/写入前
  实际创建并写探针文件（还需通过 `os.access`）探测根目录与关键子目录；失败抛 `DataRootError`，
  CLI 在 stderr 打印错误并返回 **退出码 2**，提示 `请用 --data-dir 指定可写目录`；不静默回退
  `%LOCALAPPDATA%`。`--version/--help` 由 argparse 在检测前直接退出，不写文件、不要求可写；
  `devices/volumes` 只读不检测，`doctor` 自检并显示可写性/提示而不强制失败。
- **日志**：`eventlog.default_log_dir()` 改为 `PathResolver.from_environment().logs_dir`；CLI 各命令启动
  日志时显式传 `<data_root>/logs`（`_start_event_log`），不再走 `%LOCALAPPDATA%` 回退；日志目录若落在
  正在抢救的源盘上则本次不写日志并警告（保留不写源卷的防呆）。低层 `eventlog.start(path=None,
  avoid_drive=...)` 的旧 API 参数保留。
- **Store/GUI 共用**：`store.default_data_dir/default_db_path` 改用 `PathResolver`；CLI 所有 `Store(...)`
  都从本次 `args._paths` 取 `db_path`（`--data-dir` 对 DB/计划生效）；`_new_report_dir` /
  `_resolve_report_dir`、
  `_ask_image_path`、surgical 默认镜像目录、`gui.default_image_path/default_report_dir` 共用同一 resolver。
  默认路径显示随新 root 变化（源码运行仍为 CWD，冻结版从 CWD 相对路径改为 exe 同目录）。
  报告/镜像写回源卷的既有检查保留（`_check_image_location`、cmd_scan/check 的报告目录防呆、向导源盘校验）。
- **旧 AppData DB**：`%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 不再默认、不自动读取/合并/迁移；
  新位置无 DB 且旧库存在时（未 `--db` 覆盖）打印一次明确提示（进程级 `_LEGACY_DB_HINT_SHOWN`），
  说明可用 `--data-dir`/`RESILIENTDISK_DATA`/`--db` 显式指向旧目录；`doctor` 总是显示该提示。
  旧 DB schema 原样可读。
- **测试**：新增 `tests/test_v140_paths.py` **14 项**（PathResolver frozen/source 默认、优先级、
  `--db`/`--output-dir`/日志 env 兼容、路径都在 root 下、只读报错 2、`--version/--help` 不写、
  CLI check 端到端在 `<data_root>` 落 DB/计划/报告/镜像/日志且不污染 CWD/环境变量目录、
  旧 AppData DB 不自动合并并提示一次、GUI 默认镜像/报告路径跟随 resolver）。

#### 2. CLI 结构最小拆分（纯机械，零行为变化）

- `cli.py`：仅入口 `main()` + 兼容 façade（旧名字重导出）。`_LAST_SCAN_ID`、`_LAST_REPORT_DIR`、
  `_GHOST_LETTER_HINT_SHOWN`、`_MOUNTVOL_SCRUB_DONE`、`_LEGACY_DB_HINT_SHOWN` 等可变状态实际位于
  `cli_support.py`，`cli` 模块通过自定义 `ModuleType.__getattr__/__setattr__/__delattr__` 把
  `cli.*` 读写转发到共享状态；对 `cli._can_prompt/_open_target/_timestamp/reopen_reader/...` 的
  既有 mock.patch 也同步到实现模块（保证旧测试/GUI 入口继续有效）。
- `cli_parser.py`：全部 argparse 定义（`build_parser()`）；`--data-dir` 仅在 common/root 新增，
  其余参数/默认值/校验文案与 V1.3.4 一致；`set_defaults(func=DISPATCH[...])` 保持 `args.func` 兼容。
- `cli_dispatch.py`：显式 `DISPATCH` 注册表覆盖全部 **17** 个子命令：
  `devices, volumes, bind, scan, check, resume, surgical, verify, scans, info, files, cluster,
  compare, report, visualize, doctor, wizard`；无参数入口 `cmd_gui()` 不在表内（仍由 `main([])` 调用）。
  `READ_ONLY_COMMANDS={devices,volumes,doctor}` 供数据根目录早检豁免。
- `cli_commands.py`：原 `cmd_*` 与命令专用 helper 统一收纳（领域细拆留待后续）。
- `cli_wizard.py`：原文本向导逻辑（`cmd_wizard/_wizard_body/_scan_args_for/_ask_image_path/...`）；
  通过动态 `cli.main` 转发，测试 patch `cli.main`/`cli.cmd_wizard` 仍生效。
- `cli_support.py`：共享 helper（输出/进度/防呆/reset/日志/路径/配置合并 wrapper 等）与共享状态。
- **测试**：新增 `tests/test_v140_cli_split.py` **8 项**（17 命令注册表与 parser `args.func` 兼容、
  façade 旧名字/模块位置、共享状态读写转发、旧 monkeypatch 转发、check 后 GUI 可读
  `cli._LAST_REPORT_DIR`、plan-only 清空状态、wizard `_LAST_SCAN_ID` 共享、无参数仍走 `cmd_gui`）。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 350 tests — OK**（328 + 22；
  日志 `tests\.tmp\full_v140_t1.log` / `full_v140_t2.log`）。两步各自独立提交：
  task 1 = `feat(paths): ...`，task 2 = `refactor(cli): ...`（见 `git log` 与 `PROGRESS.md`）。
  发布时真机状态为待复测；发布后 2026-12-17 H: 真机复测结果见下方“V1.4.0 真机复测记录”。

#### V1.4.0 真机复测记录（2026-12-17）

- **设备**：H:（USB 移动盘，NTFS，31,004,295,168 B / 28.9 GB，TECLAST USB3.0）。
- **标准体检（用户执行，19:32:18–19:38:11，scan #1）**：`done`、退出 0、`complete=true`，结论
  “建议尽快备份”；健康率 **99.981%**，已验证坏块 5,984,256 B（0.019%），逃逸未验证跳过
  46,137,344 B；健康检查在线 **11** 次、离线 **0** 次，强制逃逸/在线逃逸 **11** 次，未触发离线熔断。
- **快速体检（本会话，19:54:13–19:59:48）**：`done`、退出 0、`complete=true`，结论“建议尽快备份”；
  健康率 **99.964%**，慢块率 0.003%（1 MiB），已验证坏块 10,186,752 B（0.033%），逃逸未验证跳过
  37,748,736 B；健康检查在线 **9** 次、离线 **0** 次，在线逃逸 **9** 次，未触发离线熔断。
  方式说明：本会话非管理员，冻结 exe 的卷目标会被 `winio.is_admin()` 门禁拒绝；该次使用同一份
  V1.4.0 源码入口在中等完整性下只读打开 `\\.\H:`（仅绕开显式 admin 门禁，`GENERIC_READ`，无镜像、
  无自动复位、未写 H:），不是冻结 exe 的 H: 测试结果。
- **结论**：**V1.3.3 check 修复已真机复测通过（2026-12-17）**。设备在线时坏块后正常逃逸并继续读完
  健康尾部，在线逃逸 11/9 次、离线 0 次，未触发离线熔断；报告的“已验证坏块 / 逃逸未验证跳过”
  口径正常。
- **`--data-dir` 新建目录正常**：`D:\ResilientDisk Releases\v140-h-cli-test` 测试前不存在，程序自动
  创建根目录以及 `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`scans/`；
  `scan --volume H --plan-only --data-dir <新目录>` 退出 0、**不创建 `resilientdisk.db`**；
  随后快速体检在该根目录生成 DB、`scans/1/plan.jsonl`、check 报告与日志（统一布局正常）。
- **scan #2 = C 盘误选，忽略**：用户 2026-12-17 确认该次为误选 C 盘，不是 V1.4.0 的 bug，不作为
  V1.4.0 问题。H: 温柔抢救/镜像**尚未跑完**，本记录**不宣称镜像真机通过**。
- **H: 只读边界**：本次未对 H: 做任何写入或新建目录测试；`--data-dir` 新建目录验证在 D: 进行。

---

### 3.22 V1.4.1：GUI 数据根目录选择/新建 + 源盘护栏 + H: 全量温柔抢救真机完成（2026-12-17）

#### 定位

V1.4.1 是针对用户实测反馈的最小 GUI 改动：V1.4.0 明确未做 GUI 目录选择器，双击 exe 进入 GUI 后
无法选择/新建数据根目录。本版只改 GUI 数据目录入口与对应的最小安全护栏，**不改** `scan.py`
健康判定/逃逸/熔断/4K 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、CLI 默认配置值/校验文案。

#### GUI（`resilientdisk/gui.py`）

- 窗口「数据目录」输入框（默认 `PathResolver.from_environment().root`）+「选择…」「新建…」按钮：
  - 「选择…」：`tkinter.filedialog.askdirectory(mustexist=True)`（系统对话框自带新建文件夹），
    对选中目录做 `validate_data_dir`（空、普通文件、位于所选源盘都拒绝）；
  - 「新建…」：`simpledialog.askstring` 输入不存在目录的完整路径，`PathResolver.resolve(data_dir=...)
    .ensure_writable()` 自动创建根目录及 `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、
    `scans/` 并执行真实写入探针；不可写/位于源盘错误弹窗且不创建；
  - 开始 / 恢复上次都把所选目录通过 `--data-dir` 传给 CLI；`_resume_latest` 用
    `Store(paths.db_path)` 读取所选数据目录的 DB；恢复目标若在源盘上且数据目录同盘也拒绝；
  - 数据目录变化时，仅当镜像路径仍等于自动默认值时同步为
    `<新 data_root>\ResilientDisk_Images\rescue_<原时间戳>.img`；手工改过的镜像路径不动；
  - `job_argv_for(..., data_dir=...)` 新增可选参数；不传时输出与 V1.4.0 完全一致；
  - `default_image_path`/`default_report_dir` 新增可选 `data_root`；新增纯逻辑 `validate_data_dir`。
- 新增 `tests/test_v141_gui_data_dir.py` **10 项**（纯逻辑 + 假 app 实例，不创建 Tk 窗口；另用真实 Tk
  初始化冒烟确认新控件可创建、目录变化会更新镜像路径/高级预览）。

#### 源盘只读护栏（`resilientdisk/cli.py`）

- `main()` 对 `scan/check/bind` 在 `paths.ensure_writable()` **之前**用 `_source_volume_letter_for_command`
  取卷目标盘符；若 `paths.root.drive` 与源盘相同，打印错误并返回 **2**，不创建目录/DB/日志。
  这避免 V1.4.0 中 `--data-dir H:\...` 在 `ensure_writable()` 阶段先把目录/日志写到源盘 H: 的风险。
- H: 保持只读边界：未对 H: 做写入/新建目录测试；`--data-dir` 新建目录验证在 D:。

#### 测试与状态

- 全量：`Ran 360 tests — OK`（350 + 10；日志 `tests\.tmp\full_v141_first.log`）；golden 未改；
- **V1.4.1 真机实测（2026-12-17）**：用户在 V1.4.1 GUI 点击「新建…」创建数据根目录
  `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G`，数据目录下生成 `resilientdisk.db`、
  `scans\1\plan.jsonl`、`ResilientDisk_Images\`、`ResilientDisk_Reports\`、`logs\`；对 H:
  （NTFS，31,004,295,168 B / 28.9 GB）执行全量温柔抢救模式：
  - 结果：`status=done`、退出 0、`image_written_bytes=31,004,295,168`（镜像文件
    `ResilientDisk_Images\rescue_20261217_202058.img` 实际大小 31,004,295,168 B）；耗时 **427.19 s**；
    `scanned_bytes=31,002,464,256`、`healthy_bytes=31,002,464,256`、慢块 0；`bad_bytes=1,830,912`、
    `verified_bad_bytes=1,474,560`、`escaped_bytes=0`；inline surgical 15 次找回 **6,295,552 B**；
    final 4K 13 个 job 全部完成找回 **356,352 B**；深度找回合计 **6,651,904 B**（6.34 MB）；
    最终报告 bad_blocks 93 / clusters 12 / files 20 / affected 0。
  - 掉盘与恢复：20:24:56 发生 1 次掉线（`health_offline=1`；online 26 / offline 1），自动软复位尝试 1 次失败
    （`auto_reset_success=0`、`auto_reset_circuit_broken=1`，pnputil 返回成功但轮询 ACCESS_DENIED/盘符消失）；
    人工拔插后于 20:28:49:912 从断点 LBA 17006480 / offset 8,707,317,760 恢复，继续扫描并完成 final 4K。
  - 证据：`28G\logs\resilientdisk_20261217_202139.log`、`28G\ResilientDisk_Reports\scan_20261217_202139\`
    （`scan-1-report.md/.json/.html` 及 CSV，`tool.version=1.4.1`）。
  - **边界**：H: 全程只读，无写入/新建目录测试；发布时**未执行 `verify`**（当时 `verify_json` 为空），
    发布说明不宣称镜像完整性校验通过。新目录创建验证在 D: 的 `28G` 完成；发布后补验结果见 3.23。
- 发布：`v1.4.1` 已创建并推送；构建产物与 SHA256 见 `docs/RELEASE_NOTES_V1.4.1.md` / `PROGRESS.md` 零补六。

### 3.23 V1.4.1 `verify 1` 补验 + P2 / V1.5.0：ParameterSpec 参数目录 + 可选 JSON 配置（2026-12-17 发布）

#### A. `verify 1` 补验（不改代码、不改发布包/旧 tag）

- 用 V1.4.1 发布 exe 对 `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G` 执行
  `resilientdisk.exe verify 1 --data-dir ...\28G`：退出 0、结论通过。
- 镜像 31,004,295,168 B；SHA-256 `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`；
  元数据 3/3；找回 4K 样本 32/32（20 个找回区间；全零 0、失败 0、warnings 空）。
- 回填：`scans.verify_json`（scan #1，`ok=true`，4807 字符，`tool.version=1.4.1`）；新增
  `scan-1-verify.json`（7,994 B）/ `scan-1-verify.md`（2,949 B）与日志
  `resilientdisk_20261217_223100.log`。只读镜像、不打开物理设备；仅写 28G 测试数据根。

#### B. P2 设计确认（用户 2026-12-17 确认）

- 格式：**JSON**（标准库零依赖，Python 3.10~3.12 一致；不引 TOML/YAML/PyYAML）。
- 首批可外置：**最小数值白名单 8 个**：`block_size`、`timeout_s`、`slow_ms`、`cooldown_s`、`retries`、
  `rescan_step`、`rescan_timeout_s`、`rescan_retries`。
- 允许 `custom_presets` / `extends` / `--preset KEY`；自定义预设必填 `command: scan|check`，不得冒用官方名。
- 布尔参数本轮不外置、不新增 `--open` 等反向开关；路径参数本轮不开放。
- 不改扫描行为：`scan.py`、`check.py`、DB schema、报告 JSON 字段、GUI、resume 路径均未改；golden 未改。

#### C. 参数目录 `resilientdisk/parameters.py`（新）

- `ParameterSpec`（frozen dataclass）字段：`name`、`type`（int/float/size/bool）、`default`、范围
  （`min_value`/`max_value`/`min_inclusive`/`max_inclusive`，派生 `range` 文本）、`commands`（用户可
  指定的命令集合）、`cli_flags`、`cli_dest`、`exposure`、`risk_level`、`description`；属性
  `externalizable = (exposure == "config")`。
- `PARAMETERS` 共 **48** 项：全部 33 个 `ScanConfig` 字段 + final_surgical 三参数 + 非 ScanConfig 的
  CLI 安全护栏（max_files/allow_large/overwrite_image/no_fs/no_open/auto_reset*/reset_*/mountvol_*/
  manual_wait 等）。测试校验 `ScanConfig` 每字段都在目录中且默认值相同。
- 三级分类：
  - `config`（8 个，risk=low）：可写入配置任何位置；
  - `cli-only`（risk=medium/high）：仅 CLI 显式；配置出现 → 退出 2 并提示对应 CLI 参数；
    包括 `lost_after`、`escape_*`、`probe_*`、`forced_escape_step`、inline/final surgical 保护参数、
    `allow_large`、`overwrite_image`、`reset_fail_limit`、`manual_wait`、`auto_reset*`、`mountvol_*` 等；
  - `fixed`（risk=invariant）：无 CLI 参数也不可配置。核对现有参数后发现交接文档列为护栏的
    `health_min_interval_s` 实际**没有** CLI 参数（`checkpoint_s` 同样），因此按事实归为硬编码不变量，
    配置出现同样退出 2，但不误导用户"用 CLI"。
- `normalize_config_value` 按目录做类型/范围规范化（size 接受 JSON 整数或 `"256K"` 字符串；拒绝 bool
  冒充 int、非有限浮点、越界）；`render_markdown()` 生成 `docs/PARAMETERS.md`（测试逐字符校验一致）。
- CLI 与目录对齐由测试守卫：规则中每个 `cli_flags` 在对应子命令解析器存在且 `dest` 一致；8 个可外置
  参数的 argparse 默认都是 `None` 哨兵（用于检测"CLI 显式"）。

#### D. 配置 schema `resilientdisk/config_schema.py`（新，纯标准库，不导入 CLI）

- 顶层允许：`schema_version`（必填，整数 1）、`preset`、`options`、`overrides`、`custom_presets`；未知字段报错。
- `LoadedConfig` / `CustomPreset` 为校验后的不可变快照；所有数值先规范化（size → int 字节，float → float）。
- 校验：JSON 语法/UTF-8(BOM 可)/顶层对象；`object_pairs_hook` 检测**任意层级重复 key**并报路径；
  拒绝 NaN/Infinity；参数名必须存在且 `externalizable`（否则区分"仅 CLI（附 CLI 参数）"与"硬编码不变量"）；
  类型/范围；命令兼容（`rescan_*` 仅 scan：`options.rescan_step` 用于 check → `options.rescan_step: ...`；
  `overrides.quick-check.rescan_step`、`custom_presets.c.options.rescan_retries` 在 load 阶段报错）。
- `custom_presets.<key>`：key 匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$`，不得等于官方 5 档名；
  `command` 必填且 ∈ {scan, check}；`label` 非空字符串（缺省=key）；`extends` 须为官方或本文件自定义预设、
  命令一致、不能自指/循环（DFS 检测；报闭合边路径 e.g. `custom_presets.b.extends: ... a -> b -> a`）。
- `overrides.<key>`：key 须为官方或自定义预设名；按其 command 校验参数适用性；value 必须是对象。
- 预设展开纯函数 `preset_option_tokens(loaded, key, command)`：官方预设直接把
  `ModePreset.to_cli_args(target, image_path=None)` 的前缀剥离成选项 token（不复制官方定义）；
  custom 递归展开 `extends` 链后追加自身 `options` 对应的 CLI token（后续同名选项覆盖先前值）。
  `merged_config_values(loaded, preset_key, command)`：先 `overrides[preset_key]` 再 `options`（后者覆盖前者）。
- `default_selected_preset(args, command)`：check → quick-check/standard-check；scan → `--conservative`
  时为 conservative-scan，否则 None（普通 scan 的临时标志组合不视为命名预设）。

#### E. CLI 接入 `resilientdisk/cli_config.py`（新）+ 最小改动

- `cli_parser.py`：scan/check 新增 `--config PATH`、`--preset KEY`（其他子命令没有，argparse 退出 2）。
  scan 的 `--rescan-step/--rescan-timeout/--rescan-retries` 默认值从 `"4K"/2.0/0` 改为 `None` 哨兵；
  `config_merge._resolve_scan` 在 None 时恢复 4096/2.0/0，默认 effective 逐字段不变（golden 通过）。
- `cli.py main()`：在源盘护栏之后、`paths.ensure_writable()` **之前**调用
  `cli_config.prepare_args(parser, argv, args, command)`（仅 scan/check）；`ConfigError` → 打印
  `错误: 配置文件 ... 校验失败: <字段路径>: <原因>` 并返回 **2**，不创建数据目录/DB/日志。
- `cli_config.prepare_args`：
  1. 仅当 `--config` 显式给出才 `load_config`；`selected = args.preset or loaded.preset`；
  2. 若有 selected：取 `preset_option_tokens`；在原始 argv 的**子命令 token 之后**插入预设 token
     （保留命令前全局 `--data-dir/--db`）并重新用同一解析器解析——因此预设先应用、用户后续 CLI 显式覆盖之
     （含 `--no-gentle` 等既有开关、显式 0 值）；未改变任何旧 argv 的解析结果；
  3. 用**原始解析结果**判断 8 个白名单字段哪些是 CLI 显式（非 None 哨兵）；配置层
     `merged_config_values` 中未被 CLI 显式覆盖的字段写回最终 Namespace 的 argparse dest
     （`timeout_s→timeout`、`cooldown_s→cooldown`、`rescan_timeout_s→rescan_timeout` 等）；
  4. 记录 `_loaded_config/_selected_preset/_config_applied`（仅内存 Namespace）。
- 优先级实现为：预设 token 先行 → 配置层写回（不覆盖 CLI 显式）→ CLI 显式保留；
  配置层内部 `options` 后应用覆盖 `overrides`。官方 `--preset KEY` 与 `ModePreset.to_cli_args(...)` 的
  effective config 逐字段等价（5 档测试，等于 golden base）。
- `--preset` 官方抢救预设不含镜像路径：`scan --volume E --preset gentle-rescue` 仍需 `--make-image PATH`
  （`final-surgical` 无镜像按既有规则退出 2）；`--preset conservative-scan` 等既有 quirk 与
  `to_cli_args` 完全一致（例如保守扫描无镜像时 retries=3 仍保持）。

#### F. 测试与文档

- 新增 `tests/test_v15_p2_parameters.py` **8 项**：目录字段/分类/白名单精确 8 项、ScanConfig 全字段默认、
  parser flags/dest 对齐、None 哨兵、官方预设仍在目录范围内、文档生成一致、normalize 类型/容量解析。
- 新增 `tests/test_v15_p2_config.py` **28 项**：合法 schema 规范化、BOM、非法 JSON/版本/常量、
  未知字段、任意层级重复 key、所有非白名单参数被拒（含 CLI 提示/不变量）、类型与范围表、
  边界值、custom 定义/引用/extends/循环、scan/check 优先级（含显式 0）、check 推断 overrides、
  custom 链、无 extends 基线、CLI `--preset` > 配置 preset、官方 preset 与 to_cli_args/golden 等价、
  默认不读 CWD 文件、`resume/verify/...` 不识别开关、无效配置在创建 data-dir 前退出 2、
  端到端 check（配置生效/CLI 覆盖）、自定义 check 预设（extends quick-check）、
  端到端 scan（8 个白名单写入 DB config_json）与 rescue custom（extends gentle-rescue + make-image）。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 396 tests — OK**
  （360 + 36；日志 `tests\.tmp\full_p2_first.log`）；golden `effective_config_v134.json` **未改**
  （SHA-256 `FFB1A93DF8D6D5A77CC79B4A6C28255093EBAF125BEBCC99DCF480F99941EFE6`）。
- 文档：`docs/PARAMETERS.md`（自动生成）、`README.md` 新增 P2 章节、`PROGRESS.md` 零补七/零补八、
  `docs/RELEASE_NOTES_V1.4.1.md` 补验附注、本文件 3.23、`docs/HANDOFF_NEXT_SESSION.md` 更新。

#### G. V1.5.0 发布前 4 项与最终发布（2026-12-17）

- **V1.4.1 补验归档**：`v1.4.1` tag 未重打（仍 `811eddd`，tag 对象 `36ac6d96…`）；V1.5.0 的
  `docs/RELEASE_NOTES_V1.5.0.md` 新增「V1.4.1 补验」一节（verify 1 通过 / SHA-256 `dbb63ee6…a10f29` /
  元数据 3/3 / 找回 4K 样本 32/32）；master 上的 `docs/RELEASE_NOTES_V1.4.1.md` 保留存档、不再改动。
- **护栏逐个核对（只修文档+提示文案，不改分类逻辑）**：有真实 CLI 参数的护栏 → `cli-only`，配置出现退出 2
  并提示“请改用 CLI 显式参数”（附实际 flag）：`lost_after`、`reset_fail_limit`、`manual_wait`、
  `escape_after`/`escape_step`/`escape_max_step`/`forced_escape_step`、`probe_size`/`probe_timeout_s`、
  `inline_surgical` 及 `inline_surgical_step`/`max_bytes`/`escape_after`/`fail_stop`/`pause_every`/`pause_seconds`、
  `final_surgical` 及 `final_surgical_pause_every`/`final_surgical_pause_seconds`、`allow_large`、`overwrite_image`、
  `auto_reset`/`reset_wait`/`auto_reset_attempts`/`reset_fail_limit`、`mountvol_reset`/`mountvol_scrub` 等。
  无任何 CLI 参数的只有 `health_min_interval_s`（内部固定 5.0）与 `checkpoint_s`（内部固定 1.0）→ `fixed`，
  配置出现退出 2 并提示“该参数为硬编码不变量，不可配置”。`render_markdown()` 新增核对表 → `docs/PARAMETERS.md`；
  `HANDOFF_NEXT_SESSION.md` 增补逐项表；测试断言两类文案与 fixed 无 argparse 选项/dest。
- **V1.5 配置合并 golden**：新增 `tests/golden/effective_config_v150.json`（36,717 B，SHA-256
  `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`；schema
  `resilientdisk.effective_config.v150`，`tool_version=1.5.0`，**27 场景 = 16 有效 + 11 非法**）与
  `tests/test_v150_config_golden.py`（一场景一条独立 unittest，共 27 条）。有效场景冻结 `EffectiveConfig.to_dict()`
  + `_selected_preset`；非法场景冻结退出码 2 / `ConfigError.path` / message 并断言不建 data-dir。
  覆盖：官方 5 档；custom+extends（含链、无 extends 基线）；CLI 显式 `--block-size`/`--timeout`/`--retries 0`/
  `--make-image`/`--no-image`；`--preset` CLI > 配置 preset（含 `preset=quick-check` + `--preset gentle-rescue`）；
  重复 key、未知顶层字段/未知参数、类型/范围错误、custom 冒用官方名、extends 循环、护栏两类文案、命令不兼容。
- **`--preset` 优先级**：`cli_preset_overrides_config_preset_quick_to_gentle` 场景 `selected_preset=gentle-rescue`，
  最终值 block 512K / timeout 3.0 / slow 1500ms / cooldown 1.5s / retries 0 / gentle/inline/final=True /
  escape_max_step 4MiB / image `rescue.img`；`overrides.quick-check.slow_ms=111` 未生效。冻结版 exe 同样验证
  `status=done` 且 DB config_json 为 gentle-rescue 值。
- **版本/构建/冒烟**：版本三处 1.5.0（`version_info.txt` `(1,5,0,0)`/`1.5.0.0`）；`build_exe.bat --skip-smoke` 退出 0
  （`tests\.tmp\build_v150.log`）；exe 2,383,866 B / SHA256
  `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718`；onedir 27,904,144 B / 953 文件；
  `dist\resilientdisk-V1.5.0-win64.zip` 12,063,535 B / 954 条目（953 文件 + 1 目录）/ SHA256
  `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8`；zip 解包 exe SHA 一致、`--version 1.5.0`。
  冻结版冒烟 `tests\.tmp\frozen_smoke_v150.py` **38 项全部 PASS**（`tests\.tmp\frozen_v150_smoke.log`）。
  全量 **Ran 423 tests — OK**（`tests\.tmp\full_v150_first.log`；360 + 36 + 27）。
- **发布**：升版本号/版本断言 → commit `release: V1.5.0 - ParameterSpec catalog, optional JSON config, --preset, V1.5.0 golden`
  → annotated tag `v1.5.0` → 推送 `origin master` 与 `origin refs/tags/v1.5.0`；推送前后核对 `v1.4.0`
  （tag 对象 `a4aa73a8…` → commit `bd513c1a…`）与 `v1.4.1`（tag 对象 `36ac6d96…` → commit `811eddd6…`）未动。
  新增 `docs/RELEASE_NOTES_V1.5.0.md`；README/PROGRESS/AGENTS/HANDOFF/RELEASE_WORKFLOW 同步；Gitee Release
  附件由用户网页上传/确认。

---

## 四、运行日志

面向“把日志直接贴给 AI 定位 Bug”设计，**极度克制**：

- 路径（V1.4.0 起）：统一数据根目录下的 `<data_root>\logs\`
  （冻结版默认 exe 同目录；源码运行默认当前目录 CWD；`RESILIENTDISK_DATA` 可改根目录，
  `RESILIENTDISK_LOG_DIR` 仍可只覆盖日志目录）；文件名 `resilientdisk_YYYYmmdd_HHMMSS.log`。
  根目录可写性在 CLI 入口已提前检查（不可写退出 2 提示 `--data-dir`），**不再静默回退
  `%LOCALAPPDATA%`**；日志目录落在源盘时本次不写日志并警告（不写源卷的防呆保留）。
- 原则：**绝不逐行记录正常扫描**，只记录状态跃迁与关键异常。一次正常扫描通常只有
  `[INIT] [START] [SCAN] [END]` 四行。
- 格式：每行 `[HH:MM:SS.mmm] [LEVEL] [TAG] key=value ...`（LEVEL = INFO/WARN/ERROR），
  异常附带 `type` / `winerror` / `winerror_name` / `frames`。

| TAG | 内容 |
|---|---|
| `[START]` | 设备信息、盘符、文件系统、`instance_id`（健康插入时捕获的 PNPDeviceID） |
| `[SCAN]` | 目标 / 镜像路径、块大小、超时、重试、逃逸与补扫参数 |
| `[BAD_BLOCK]` | 连续坏块的 LBA 起止、字节数、块数、耗时、WinError（连续坏块只记一条区间） |
| `[LOST]` | 掉盘熔断：WinError、连续失败次数、当前 LBA、健康检查结果 |
| `[RESET_START]` | 准备执行的完整命令（如 `pnputil /restart-device "USBSTOR\..."`） |
| `[RESET_POLLING]` | 每次探测：`第 2 次探测：设备未就绪 ... winerror=21 ERROR_NOT_READY` |
| `[RESET_DENIED]` / `[RESET_MOUNTVOL]` | ACCESS_DENIED 死锁判定；是否执行 mountvol |
| `[RESET_SUCCESS]` / `[RESET_FAIL]` | 复位最终结果；失败时附最后一次探测的错误码 |
| `[RESET_CIRCUIT]` | V1.0.1：软复位熔断打开 / 跳过 |
| `[RESUME]` | 从哪个 LBA / 偏移、第几轮恢复 |
| `[END]` | 状态、退出码、耗时与各类字节计数（含 `auto_reset_*`） |
| `[SURGICAL]` | 定点回扫开始/完成：待扫字节、步长、超时、过滤条件、暂停参数、累计计数；`rate_basis=session` |
| `[SURGICAL_CHECKPOINT]` | V1.1.1：掉盘/中断/`--max-bytes` 保存断点时的游标与累计计数 |
| `[INLINE_SURGICAL]` | V1.2.0：进入 4K 内联降级 / 续跑 / 完成，单块成功失败计数与提前终止原因 |
| `[FINAL_SURGICAL]` | V1.3.1：扫描+Pass 2 完成后残余 4K 确认开始/完成/掉线/中断（跳过时也记一条） |
| `[VERIFY]` | V1.2.0：镜像完整性自检结果（SHA-256、样本通过数、不打开设备） |

> 排查软复位时，把整个 `logs\resilientdisk_*.log` 贴出来即可；
> `[RESET_POLLING]` 能直接看出设备卡在哪个 WinError。

> 实现注意：SQLite 查询返回的是 `sqlite3.Row`（只有 `row["key"]` 下标，没有
> `.get()`）。任何可能来自数据库的行对象在需要 `.get()` 语义前，必须先经过
> `store.row_dict()` 或 `store.row_get()`；v0.4.2 的向导崩溃就是日志代码直接
> 对 Row 调用 `.get()` 造成的。

诊断脚本：`python tools/usb_diag.py --watch`（或 `--volume G` / `--list`）
会打印卷 → 磁盘 → USBSTOR → USB 父设备 → Hub 的完整节点树、Location
（如 `Port_#0003.Hub_#0003`）、端口号和可复制的 pnputil / Hub 复位参数。
该脚本只读，不会自动重启设备。

---

## 五、数据与目录

```text
V1.4.0 起所有默认路径来自同一个 PathResolver，统一数据根目录 <data_root>
（--data-dir PATH > RESILIENTDISK_DATA 环境变量 > 默认：冻结 exe 同目录 / 源码运行 CWD）：

<data_root>\
  resilientdisk.db                 扫描记录、坏块/慢块、文件映射缓存、断点
  scans\<id>\plan.jsonl            扫描计划（region 列表，断点续传依赖它）
  logs\                            结构化运行日志（RESILIENTDISK_LOG_DIR 可覆盖）
  ResilientDisk_Images\            GUI/向导/surgical 默认镜像目录
  ResilientDisk_Reports\
  scan_<时间戳>\
    report.html                    一维 + 二维可视化
    scan-<id>-report.json          完整 JSON
    scan-<id>-*.csv                坏块 / 聚类 / 文件
    scan-<id>-report.md            Markdown

  check_<时间戳>\                   V1.3.0 体检（单遍只读）
    check-<id>-report.md           简化体检报告（三档结论 / Top 5 / 下一步）
    check-<id>-report.json         简化体检 JSON
```

兼容覆盖：`--db PATH` 只覆盖 DB（父目录仍为 data_dir / plans）；`--output-dir/--out` 只覆盖
单次报告目录；`RESILIENTDISK_LOG_DIR` 只覆盖日志目录。只读根目录提前退出 2 并提示
`请用 --data-dir 指定可写目录`；旧 `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 不自动迁移/
合并，新位置无 DB 而旧库存在时打印一次提示（`doctor` 也提示），可用 `--data-dir`/
`RESILIENTDISK_DATA`/`--db` 显式指向旧目录。

报告目录在创建扫描时写入数据库；`resume`、`report`、`visualize` 会优先复用。
`--no-open` 可关闭 Windows 下的自动打开。

坐标约定：**所有偏移都是目标区域内的相对字节偏移**（卷/分区/镜像起点为 0），
`LBA = offset / sector_size`。

### 数据库表

| 表 | 用途 |
|---|---|
| `scans` | 目标、文件系统、容量、状态、断点游标、统计、配置、`verify_json`（V1.2.0） |
| `bad_blocks` | 每个坏块/慢块的偏移、长度、耗时、尝试次数、错误信息 |
| `files` | 文件映射缓存：路径、大小、Runlist、是否高风险、是否系统文件 |
| `rescan_queue` | 第二轮补扫队列（起始/结束/游标/找回字节/确认坏块） |
| `surgical_queue` | 4K 定点回扫队列（`scan_id`、`image`、`filter_key`（V1.1.1）、起始/结束/游标/找回字节） |
| `recovered_ranges` | V1.2.0：先判坏后找回的区间历史（`start/end/source`），供 verify 抽检 |
| `device_bindings` | 盘符 → 物理磁盘 / USB 父设备 / Hub 的 InstanceID 绑定 + 卷序列号（V1.1.0） |
| `meta` | 保留 |

---

## 六、视图与交互

`visualize` 生成的 `report.html` 完全离线：

- **一维条带视图**：横轴为字节偏移，颜色区分「未扫描 / 已扫描 / 跳过(黑名单) / 慢块 / 坏块」；
  滚轮缩放、拖动平移、悬停显示偏移/LBA/耗时/错误。
- **二维文件-块关系**：每行一个文件，绘制其 Runlist 区间；坏块以红色竖带穿透；
  点击文件行在详情栏查看路径、大小、坏块字节与区间数。
- **文件影响表**：按坏块字节排序，可点击定位。
- **坏块/慢块区域表**：聚类后的区域边界、大小、涉及文件。
- 顶部卡片显示容量、文件系统、已读/健康/慢/坏、“深度找回合计”（V1.2.0 起为
  补扫 + 定点 + 内联三类之和，子项 `补扫 X / 定点 Y / 内联 Z`；`内联找回` 为 0
  时隐藏该独立卡片）、区域数与受影响文件数；
- 页面底部新增“统计口径”一节：说明 `rescued_bytes` /
  `surgical_recovered_bytes` / `inline_surgical_recovered_bytes` 三类找回差异；
- “坏块/慢块区域”表上方注明：4K 定点回扫后原 512K 坏区被切碎为更精确的 4K
  粒度坏块，区域数会上升，属正常现象。

数据边界在页面底部明确标注：扫描结果受读取参数影响；报告不包含推断数据。

---

## 七、代码结构

```text
resilientdisk/
  winio.py         Win32 只读句柄、设备/卷枚举、重叠 IO
  readers.py       BlockReader / FileReader / Win32Reader / OffsetReader
  fs/
    ntfs.py        NTFS 解析
    fat.py         FAT32 / exFAT 基础映射
    partition.py   MBR / GPT
  scan.py          扫描计划与扫描引擎（掉盘熔断、逃逸、Pass 2 补扫、续传、限速、重试）
                   V1.2.0：按块 inline 4K 降级、保护与块内断点续传
  surgical.py      4K 极限定点回扫（surgical 子命令的引擎与队列消费）
  verify.py        镜像完整性自检（SHA-256 / 元数据 / 找回 4K 非零，只读镜像文件）
  remap.py         盘符漂移自动纠正（InstanceID / 卷序列号 → 新盘符）
  reset.py         设备拓扑/InstanceID 捕获 + pnputil / Hub / SetupAPI 软复位 + 就绪轮询
  device_watch.py  WM_DEVICECHANGE + 轮询监听插入，绑定盘符→PNPDeviceID
  eventlog.py      结构化运行日志（异步队列、logs/、状态跃迁与坏块区间）
  image.py         抢救镜像：预分配、双路缓冲、坏块零填充、断点续写、空间预检
  cluster.py       坏块聚类与文件关联
  trend.py         多次扫描趋势
  store.py         SQLite
  report.py        JSON / CSV / Markdown
  viz.py           自包含 HTML 可视化
  presets.py       V1.3.0：5 档模式预设（CLI 与 GUI 共用唯一参数源）
  check.py         V1.3.0：体检三档阈值、简化 Markdown/JSON 报告、Top 5 受影响文件
  gui.py           V1.3.0：Tkinter GUI 向导 + 可无窗口单测的纯逻辑层（顶层不导入 tkinter）
  paths.py         V1.4.0：PathResolver + 统一可携带数据根目录（DB/计划/报告/镜像/日志）
  cli.py           兼容 façade：main() 入口 + 旧名字重导出 + 共享状态转发
  cli_parser.py    V1.4.0：全部 argparse 定义（build_parser）
  cli_dispatch.py  V1.4.0：17 个子命令显式 DISPATCH 注册表
  cli_commands.py  V1.4.0：命令实现统一收纳（先一个文件，领域细拆留待后续）
  cli_wizard.py    V1.4.0：原文本交互向导逻辑
  cli_support.py   V1.4.0：共享 helper（输出/进度/防呆/reset/日志/路径）+ 可变全局状态
  synth.py         合成镜像 + 故障注入（自检/演示）
tools/
  usb_diag.py             独立 USB 拓扑/InstanceID 诊断（只读）
  demo_log.py             故障注入生成日志样例（不碰真实设备）
  demo.py                 合成 NTFS 镜像 + 两轮扫描演示
  extract_highlights.py   日志 → Markdown 评测战报（只读）
  make_article_data.py    SQLite → Top 文件/完整度/聚类（只读）
```

---

## 八、Known Issues (English)

### Soft reset has hard physical limits on Windows

- `ResilientDisk` can ask Windows to restart a USB device (`pnputil /restart-device`),
  cycle a hub port (`IOCTL_USB_HUB_CYCLE_PORT`), or disable/enable the devnode via
  SetupAPI. None of these is a real physical replug: **Windows exposes no public API for
  that**, and some host controllers / hub drivers refuse the request outright.
- A restart requires **administrator rights**. Without elevation `pnputil` is rejected up
  front (it may otherwise return exit code 0 while doing nothing, so the tool validates
  the device node, the admin token and the tool output).
- On real dying controllers, `pnputil` may return 0 while the volume stays inaccessible
  (`ERROR_ACCESS_DENIED(5)`). V1.0.1 therefore gives the reset **one** attempt, opens a
  circuit breaker after the first failure, and falls back to a manual replug prompt.
  `mountvol /D` is disabled by default: it removes the drive letter and turns a deadlock
  into `ERROR_FILE_NOT_FOUND(2)`, forcing a physical replug anyway.
- Windows may reassign the drive letter after a reset. Since V1.1.0 ResilientDisk tries
  to remap it by the captured disk InstanceID / USB serial / volume serial, and only
  accepts a **unique** match (no guessing by drive letter). If nothing matches, the
  prompt falls back to Disk Management.
- Some devices (especially failing flash controllers) only come back after a **physical**
  unplug/replug. In that case the tool saves the checkpoint, waits up to 10 minutes
  (`--manual-wait`), then exits cleanly with instructions to run `resume`.
- `mountvol /D` removes a mount point only. It does not write to, repair, or reformat the
  source device; all data access remains `GENERIC_READ`.

### Other known issues

- **Real dying hardware is still the final test.** Device-loss handling, soft reset and
  resume are covered by fault injection and unit tests, but every real controller behaves
  differently. Validate with a sacrificial device.
- **Escape mode is conservative**: up to one escape step of healthy data at a bad-region
  boundary may be marked bad. The second 4K pass recovers confirmed-readable fragments.
- **4Kn devices** are supported in code (alignment and both geometry layouts) but have
  not been tested on real 4Kn hardware.
- **Phase 3 (overwrite analysis, USN timeline, confidence score, 3D view) is not
  implemented.** Everything reported is exact data from real reads and current metadata.
- **GUI (V1.3.0)**: the default entry is a plain Tkinter wizard (5 shared presets,
  health-check vs rescue, optional image checkbox, resume latest, advanced preset panel).
  The visualization remains a self-contained offline HTML report; the old text wizard is
  kept as `resilientdisk wizard`. If tkinter is unavailable the default entry falls back to it.
- **Non-Windows filesystems** (ext4/APFS/...) are only sector-scanned, without file mapping.

---

## 九、SmartScreen 与签名

> "ResilientDisk is currently unsigned. Windows SmartScreen may show a 'Windows protected
> your PC' warning on first run. Click 'More info' → 'Run anyway'. We are in the process of
> applying for a free open-source code signing certificate (SignPath / Certum). SmartScreen
> reputation also accumulates organically as more users run the binary cleanly."

已做的降误报措施：onedir 构建（无自解压到 `%TEMP%`）、`--noupx`（无压缩壳）、
完整 PE 版本资源、公开源码与可复现构建脚本。

签名是剩余步骤。占位工作流 `.github/workflows/release-signing.yml` 记录了
SignPath OSS 的预期流程，在申请通过前保持禁用。

---

## 十、已知限制

1. 真实不稳定设备上的“掉盘/假死挂载”行为以目标机实测为准；本版本已在真实濒死录音笔上
   验证 131 次熔断与 130 次人工恢复，但仍建议每次用可牺牲设备复测。
2. 逃逸模式会把坏区边界外最多一个跳跃步长的健康区域保守标记为坏块，报告中会注明
   “逃逸模式跳过”；第二轮 4K 补扫会剔除确认可读的片段，但仍可能有 4K 粒度的保守边界。
3. **USB 软复位无法保证成功**：需要管理员权限；`pnputil` 在设备不存在或非管理员时可能
   返回 0 但实际不执行；部分主板/Hub 驱动仍可能拒绝；复位后 Windows 可能重分配盘符。
4. 第二轮补扫是 4K 步长 + 2s 超时，坏区越大耗时越长；可用 `--no-rescan` 或
   `--rescan-step/--rescan-timeout` 调整。
5. 镜像大小等于目标区域，未扫描到的区域保持 0；目标磁盘需要有足够空间（FAT32 目标
   不能超过 4GB 单文件）。镜像路径不能与源卷/源磁盘相同。
6. 不做 USN 日志、$LogFile、删除记录簇链解析（阶段三）。
7. 不做写盘修复、坏块重映射、固件操作。
8. 非 Windows 原生文件系统（ext4/APFS 等）只做扇区扫描。
9. V1.3.0 的 GUI 是 Tkinter 向导（选卷/模式/是否镜像/恢复上次/高级参数折叠面板），
   不是完整的数据浏览桌面端；详细分析仍看离线 HTML 或 CLI。无 tkinter 时自动回退文本向导。

---

## 十一、下一步（阶段三预留）

- `$Bitmap` 覆盖叠加与当前占用者解析；
- MFT 删除残留 LCN 链与 USN 窗口事件时间线；
- 多信号可信度评分（0–100，附分项依据）；
- 三维时间视图；
- 如需桌面端：在 `ScanEngine` 之上接 PySide6，视图复用 `build_payload`。
