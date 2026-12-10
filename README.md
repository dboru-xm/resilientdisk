# ResilientDisk

**Read-only gentle imaging and block-to-file analysis for failing Windows drives.**

> **ResilientDisk** is a read-only disk imaging and analysis tool for Windows storage devices
> that disconnect under load — USB sticks, SD cards, voice recorders and external HDDs.
> It images failing drives in small, gentle steps, detects device loss, resumes from the exact
> LBA, and maps bad blocks back to the files that own them. It **never writes to the source
> device**, never runs as a service, and never uploads data.

**面向 Windows 11 的只读磁盘-文件关系可视化与温柔抢救分析工具**（V1.0）

ResilientDisk 用来处理“能识别但拷贝掉盘”的不稳定存储设备：U 盘、SD 卡、录音笔、移动硬盘。
它把 **磁盘块（LBA）— 文件** 放在同一套视图里，回答三个问题：

1. 哪些文件能完整抢出来？
2. 哪个文件 / 哪段 LBA 导致掉盘？
3. 坏块是否聚集、是否在扩大？

> 本项目不是数据恢复软件的替代品，不做写盘修复、不做后台常驻、不做网络上传。
> 所有设备访问都是**只读**的；报告与扫描数据只保存在本地。

![一维条带与二维文件-块关系预览](docs/preview.png)

*上图为 `tools/demo.py` 生成的静态预览：绿色=已扫描，橙色=慢块，红色=坏块，蓝色条带=文件区间。*

---

## 当前完成范围

| 阶段 | 文档中的要求 | 实现情况 |
|---|---|---|
| 阶段一 | 设备枚举、只读打开 | ✅ `resilientdisk devices / volumes`，`Win32Reader` 只请求 `GENERIC_READ` |
| 阶段一 | NTFS 文件→LBA 映射 | ✅ 解析引导扇区、MFT、Runlist、$Bitmap，路径/大小/时间/碎片 |
| 阶段一 | 扇区扫描（块大小/限速/超时/重试/慢块） | ✅ `resilientdisk scan` |
| 阶段一 | 掉盘检测 + 断点续传 | ✅ 掉线保存进度，`resilientdisk resume <id>` 从断点继续 |
| 阶段一 | 坏块日志与一维条带图 | ✅ SQLite 坏块日志 + 自包含 HTML 条带视图 |
| 阶段一 | 文件级跳过与高风险队列 | ✅ 完全命中黑名单的文件跳过，部分命中后置为高风险 |
| 抢救增强 | 假死挂载熔断 | ✅ 连续失败 3 次强制卷健康检查（IOCTL_STORAGE_CHECK_VERIFY / LBA 0），不再静默逃逸 |
| 抢救增强 | 第二轮回头补扫 | ✅ 逃逸区间排队，第一轮结束后 4K/2s 细扫，健康数据回写镜像 |
| 抢救增强 | 健康插入 InstanceID 捕获 | ✅ `resilientdisk bind` / 扫描开始时自动保存物理磁盘 PNPDeviceID |
| 抢救增强 | pnputil 软复位/软重连 | ✅ 优先 `pnputil /restart-device`，Hub/SetupAPI 兜底，失败保留人工拔插提示 |
| 抢救增强 | 复位后轮询探测（V1.0） | ✅ 每 0.5s 重开卷 + `IOCTL_STORAGE_CHECK_VERIFY`，默认最多 15s |
| 抢救增强 | ACCESS_DENIED 快速降级（V1.0） | ✅ 连续 `ERROR_ACCESS_DENIED(5)` 时 `mountvol <盘符>: /D`，5s 内不可访问立即转人工 |
| 统计正确性 | 冷却时间不计入耗时（V1.0） | ✅ `cooldown_s` 单独记账，从 elapsed/吞吐中扣除；温柔模式慢块阈值 1500ms |
| 无人值守 | 人工拔插 10 分钟超时（V1.0） | ✅ 超时自动保存断点并退出（`--manual-wait` 可调，0=永久等待） |
| 文件系统 | exFAT 长文件名（V1.0） | ✅ 按 UTF-16 **字符数**截断，修复 >13 字符文件名被截半的遗留 Bug |
| 可观测性 | 结构化运行日志（V1.0） | ✅ `logs/resilientdisk_*.log`：只记状态跃迁/关键异常，带时间戳、级别、WinError |
| 阶段二 | 二维文件-块关系视图 | ✅ HTML 中逐文件绘制 Runlist，坏块竖带穿透 |
| 阶段二 | 坏块空间聚类 | ✅ `resilientdisk cluster`，可调合并间隔 |
| 阶段二 | 多次扫描对比与趋势 | ✅ 稳定/扩大/缩小/位移/新增/消失，`resilientdisk compare` |
| 阶段二 | 报告导出 | ✅ JSON / CSV / Markdown + HTML |

**阶段三（有限覆盖分析、USN 时间线、可信度评分、三维视图）不在本次范围内**，
但数据结构（$Bitmap、MFT 删除残留统计、坏块历史）已经为阶段三预留。

可视化使用**自包含 HTML**（Canvas，无外部依赖、离线可开），没有引入 Qt。
这符合文档“先 CLI 后 GUI”的约束；后续要做桌面 GUI 可以直接复用 `ScanEngine` / `report.collect`
/ `viz.build_payload` 这些接口。

---

## 环境要求

- Windows 10/11（设备访问层基于 Win32 API）
- Python 3.10+
- **管理员权限**：读取 `\\.\PhysicalDriveX` 与系统卷通常需要提升权限；
  部分可移动卷（如 FAT32/exFAT U 盘）在非管理员下也能只读打开，但建议统一以管理员运行。
- 无第三方运行时依赖（标准库 + ctypes）

```powershell
# 在项目根目录
python -m resilientdisk doctor
```

安装为命令（可选）：

```powershell
python -m pip install -e .
resilientdisk --help
```

## 直接使用 exe（无需 Python）

V1.0 起改为 **onedir** 分发（不再自解压到 `%TEMP%`，降低 SmartScreen/杀软误报概率）。
从 Gitee Releases 下载 `resilientdisk-V1.0.0-win64.zip`，解压后进入 `resilientdisk\`：

```powershell
.\resilientdisk.exe doctor
.\resilientdisk.exe bind --volume G --test-restart   # 捕获 InstanceID 并测试 pnputil 重启
.\resilientdisk.exe scan --volume G --plan-only
.\resilientdisk.exe scan --volume G --block-size 512K --timeout 20
.\resilientdisk.exe scan --volume G --make-image D:\rescue\G.img --reset-wait 15
.\resilientdisk.exe visualize 1
```

> `tools/usb_diag.py` 是 Python 诊断脚本；exe 用户主要使用 `bind` 和 `scan`。

exe 是控制台程序；扫描数据库写入 `%LOCALAPPDATA%\ResilientDisk`，
报告默认写到当前目录的 `ResilientDisk_Reports\scan_<时间戳>\`（自动打开）。
`--output-dir <目录>` 可自定义位置，`--no-open` 可关闭自动打开。
运行日志写到 `resilientdisk.exe` 同目录的 `logs\resilientdisk_<时间戳>.log`。

## 构建 exe

```powershell
.\build_exe.bat
```

脚本会创建 `.venv-build`、安装 `requirements.txt` 中锁定的 PyInstaller，
输出 **onedir** 目录 `dist\resilientdisk\resilientdisk.exe`（目录内自带 Python 运行时）。
国内网络可设置 `PIP_INDEX_URL` 使用镜像。

构建参数固定为：

- `--onedir`：不把全部内容打包成单文件，避免自解压到 `%TEMP%` 的可疑行为；
- `--noupx`：禁用 UPX 压缩壳（壳是 AV/SmartScreen 的高风险信号）；
- `--version-file version_info.txt`：写入 `CompanyName`、`ProductName`、
  `FileDescription`、`FileVersion`、`LegalCopyright` 等 PE 元信息。

当前版本 **v1.0.0**（2026-12-11）：V1.0 封板版本，包含
`sqlite3.Row` 向导崩溃修复、软复位 ACCESS_DENIED 快速降级、冷却时间不计入统计、
人工拔插 10 分钟超时、exFAT 长文件名修复，以及 onedir/SmartScreen 优化。

## 无参数运行（交互向导）

直接双击 `resilientdisk.exe`，或运行 `python -m resilientdisk` 不带任何参数，会进入向导：

1. 列出可用卷（编号 / 盘符 / 文件系统 / 容量 / 卷标）；
2. 输入盘符（如 `G`）或编号；
3. 选择模式：
   - `[1]` 快速预演（`--plan-only`，不读取数据）
   - `[2]` 标准扫描（默认参数）
   - `[3]` 极端保守扫描（`--block-size 64K --timeout 10`）
   - `[4]` 极限温柔抢救模式（边扫边存，适用于濒死设备）
5. 选择 `[4]` 后提示输入镜像路径：
   `请输入镜像保存路径（如 D:\rescue\disk.img，直接回车默认存到当前目录）: `
   直接回车默认 `.\ResilientDisk_Images\rescue_<时间戳>.img`；
   自动应用零重试、3 秒超时、1.5 秒失败冷却、连续 2 块失败转逃逸、
   1M→2M→4M 温柔跳跃与 512K 正常块步进。
6. 自动执行 `scan`，结束后自动运行 `visualize` 生成 HTML 报告。

扫描中按 `Ctrl+C` 会立即停止 IO、保存断点、生成部分报告并退出；
掉盘时会提示“设备已断开，请重新插拔，按 Enter 重试，输入 q 退出”，
重插后可直接从断点继续，不需要重新开始。

非管理员会提示“请右键 → 以管理员身份运行”；正常完成时 exe 等待回车，
中断/掉盘退出时不等待，避免“按回车也不退”。

## 快速开始

> 在“以管理员身份运行”的 PowerShell 中执行设备扫描。

```powershell
# 1. 看有哪些磁盘 / 卷
python -m resilientdisk devices
python -m resilientdisk volumes

# 1b. 在设备健康时捕获 InstanceID（扫描开始时也会自动捕获）
#     提示“请拔下设备，按回车后插入”
python -m resilientdisk bind --volume E
# 如需立即验证 pnputil 能否重启该 USB 设备：
python -m resilientdisk bind --volume E --test-restart
# USB 拓扑/Location 诊断（只读，不重启）
python tools/usb_diag.py --watch
python tools/usb_diag.py --volume E

# 2. 只打印计划，确认扫描范围是否符合预期
python -m resilientdisk scan --volume E --plan-only

# 3. 正式扫描（保守参数，降低主控压力）
python -m resilientdisk scan --volume E --block-size 512K --timeout 20 --retries 3 --slow-ms 500

# 3b. 极限温柔抢救镜像：默认零重试 / 3s 超时 / 1.5s 冷却 / 4M 逃逸上限
python -m resilientdisk scan --volume E --make-image D:\rescue\E.img

# 高级用户可显式覆盖温柔默认值（例如恢复重试）
python -m resilientdisk scan --volume E --make-image D:\rescue\E.img --retries 3 --timeout 20

# 3c. 自定义报告目录（默认当前目录\ResilientDisk_Reports\scan_<时间戳>）
python -m resilientdisk scan --volume E --output-dir D:\rescue\reports

# 4. 查看记录与文件映射
python -m resilientdisk scans
python -m resilientdisk info 1
python -m resilientdisk files 1 --grep 2026 --limit 100

# 5. 可视化 / 报告
python -m resilientdisk visualize 1
python -m resilientdisk report 1 --format html,json,csv,md

# 6. 掉盘后用同一条记录续传
python -m resilientdisk resume 1

# 7. 坏块聚类与两次扫描对比
python -m resilientdisk cluster 1 --gap 1M
python -m resilientdisk compare 1 2 --gap 1M
```

按物理磁盘 + 分区扫描（文件系统起点由分区表计算）：

```powershell
python -m resilientdisk scan --device 1 --partition 1
```

### 没有不稳定的盘？用合成镜像体验完整流程

```powershell
python tools/demo.py
# 生成：
#   demo/report-scan1.html   一维条带 + 二维关系 + 坏块区域表
#   demo/report-scan2.html
#   demo/scan1/               JSON/CSV/Markdown 报告
#   demo/trend.txt            两轮坏块趋势
```

`tools/demo.py` 用 `resilientdisk.synth` 生成一个带文件的合成 NTFS 镜像，并注入坏块/慢块，
完整跑两轮扫描，不触碰任何真实设备。

---

## 视图与交互

`visualize` 生成的 `report.html` 完全离线：

- **一维条带视图**：横轴为字节偏移，颜色区分「未扫描 / 已扫描 / 跳过(黑名单) / 慢块 / 坏块」；
  滚轮缩放、拖动平移、悬停显示偏移/LBA/耗时/错误。
- **二维文件-块关系**：每行一个文件，绘制其 Runlist 区间；坏块以红色竖带穿透；
  点击文件行在详情栏查看路径、大小、坏块字节与区间数。
- **文件影响表**：按坏块字节排序，可点击定位。
- **坏块/慢块区域表**：聚类后的区域边界、大小、涉及文件。
- 顶部卡片显示容量、文件系统、已读/健康/慢/坏、区域数与受影响文件数。

数据边界在页面底部明确标注：扫描结果受读取参数影响；报告不包含推断数据。

---

## 数据与目录

默认数据目录：`%LOCALAPPDATA%\ResilientDisk`（可用 `--db` 或 `RESILIENTDISK_DATA` 覆盖）

```
%LOCALAPPDATA%\ResilientDisk\
  resilientdisk.db                 SQLite：扫描记录、坏块/慢块、文件映射缓存、断点
  scans/<id>/plan.jsonl        扫描计划（region 列表，断点续传依赖它）

当前目录\ResilientDisk_Reports\   报告（默认，可用 --output-dir / --out 覆盖）
  scan_<时间戳>\
    report.html               一维 + 二维可视化
    scan-<id>-report.json     完整 JSON
    scan-<id>-*.csv           坏块 / 聚类 / 文件
    scan-<id>-report.md       Markdown

exe 所在目录\logs\            结构化运行日志（源码运行：当前目录\logs\）
  resilientdisk_<YYYYmmdd_HHMMSS>.log
```

日志只在 `scan` / `resume` / `bind`（以及向导触发的扫描）时创建，正常扫描只写
4 行左右的“状态跃迁”，不会拖慢扫描；写入走后台线程（Queue），队列满时丢弃并计数。

报告目录在创建扫描时写入数据库；`resume`、`report`、`visualize` 会优先复用，
所以中断/掉盘后续传不会把报告写到别处。`--no-open` 可关闭 Windows 下的自动打开。

坐标约定：**所有偏移都是目标区域内的相对字节偏移**（卷/分区/镜像起点为 0），
`LBA = offset / sector_size`。报告中的 LBA 字段便于和 `ddrescue` 等工具对照。

### 数据库表

| 表 | 用途 |
|---|---|
| `scans` | 目标、文件系统、容量、状态、断点游标、统计、配置 |
| `bad_blocks` | 每个坏块/慢块的偏移、长度、耗时、尝试次数、错误信息 |
| `files` | 文件映射缓存：路径、大小、Runlist、是否高风险、是否系统文件 |
| `meta` | 保留 |

---

## 设计要点

### 只读

- `winio.open_readonly()` 固定 `GENERIC_READ`，不请求任何写权限；
- 扫描引擎只调用 `read_at()`，不存在写入源设备的代码路径；
- 输出只写数据库与报告目录。

### 扇区对齐（4Kn / exFAT 卷）

Windows 对卷/磁盘句柄的读取有扇区对齐要求，未对齐会返回 `ERROR_INVALID_PARAMETER(87)`。
底层做了三件事，上层解析逻辑无需感知：

1. 用 `IOCTL_DISK_GET_DRIVE_GEOMETRY`（失败再试 `_EX` / `GetDiskFreeSpaceW`）取真实 `BytesPerSector`，
   并同时兼容 24 字节紧凑布局与 32 字节对齐布局的 `DISK_GEOMETRY`；
2. `Win32Reader.read_at()` 把任意 `offset/length` 扩展到整扇区读取，再切片返回；
3. 读缓冲区按 4K 对齐（`AlignedBuffer`），避免缓冲区地址不对齐导致的 87。

设备容量优先用 `IOCTL_DISK_GET_LENGTH_INFO`，不依赖几何结构里不稳定的 `DiskSize` 偏移。

### 掉盘熔断与续传

- 每次读取带超时（重叠 IO + `CancelIoEx`），超时/介质错误按配置重试并冷却；
- 立即熔断：`ERROR_INVALID_HANDLE` / `ERROR_DEV_NOT_EXIST` / `ERROR_DEVICE_NOT_CONNECTED` /
  `ERROR_DEVICE_HARDWARE_ERROR`，或 `GetLogicalDrives()` 显示卷盘符已消失；
- 连续失败达到 `--lost-after`（默认 3）次（或遇到 `ERROR_NOT_READY(21)` /
  `ERROR_NO_MEDIA_IN_DRIVE(1112)` / `ERROR_GEN_FAILURE` / `ERROR_IO_DEVICE` 这类设备级错误）时，
  **强制做一次卷健康检查**：
  重新 `CreateFile` 打开卷句柄并发送 `IOCTL_STORAGE_CHECK_VERIFY`；
  驱动不支持该 IOCTL 时退化为读取 LBA 0（短超时、整扇区）。
  这就是“假死挂载”熔断：盘符还在、`GetLogicalDrives()` 也正常，但卷已经不可用时，
  检查会返回 `ERROR_NOT_READY(21)` / `ERROR_NO_MEDIA_IN_DRIVE(1112)` 等错误，
  扫描立即保存断点并进入 `device_lost`，**不会把它当成普通坏块一路零填充逃逸**；
- 健康检查通过后，普通模式仍会回到“最近一次成功读取的位置”做 4K 回读；
  **健康位置也读不出才判定掉盘**，避免把一大片坏区误判为整盘掉线；
  温柔模式跳过这一步额外的 4K 读，只保留开销更小的 IOCTL 健康检查；
- 掉盘时保存 `(区域序号, 偏移, 统计, Pass)`，状态置 `device_lost`，镜像强制 `fsync`；
- 掉盘后（默认）先尝试 **USB 软复位/软重连**（见下文），失败再提示人工拔插；
- 终端提示“设备已断开，请重新插拔，按 Enter 重试，输入 q 退出”，
  Enter 后重新打开目标并从断点继续；非交互环境直接返回 3，可用
  `resilientdisk resume <id>` 续传。
- 扫描在工作线程执行，主线程可立即响应 `Ctrl+C`：置停止标志 + `CancelIoEx`，
  保存断点/刷镜像后退出；第二次 Ctrl+C 或 10 秒未停则强制退出，不会挂起。

### 连续坏块逃逸

块读取连续失败 `--escape-after` 次后，不再逐块重试，而是：

1. 从坏块末尾按 `--escape-step`（默认 1M）→ 2M → 4M … 指数跳跃，最大 `--escape-max-step`（默认 32M）；
2. 每个落点用 `--probe-size`（默认 4K）、单次尝试、`--probe-timeout`（默认 5s）试探；
3. 试探成功即认为逃离坏区，把 `[逃逸起点, 落点)` 作为一条显式标注“逃逸模式跳过”的坏块记录，
   随后恢复正常 1M/4M 块扫描；
4. 进度中的“已处理”包含逃逸跳过字节，均速 = 已处理 / 耗时，ETA 按该均速估算，
   因此会同时反映健康读取速度和坏块跳跃速度。

> 逃逸会把坏区边界外最多一个跳跃步长的健康区域保守标记为坏块（报告 error 字段会注明）。
> 这是为了在严重坏块设备上把“几十分钟的逐块重试”换成“秒级跳跃”；需要逐块精确边界时，
> 可把 `--escape-after` 调大或 `--escape-step` 调小。

### 第二轮回头补扫（Pass 2）

第一轮的目标是“先快速跑完整个盘，把后面的健康数据救下来”；逃逸跳过的区间不会丢弃：

1. 每次逃逸记录 `[起始 LBA, 结束 LBA)` 到 SQLite 的 `rescan_queue`，并与已有 pending 区间合并；
2. 第一轮所有区域跑完后，引擎自动进入第二轮，按 `--rescan-step`（默认 **4K**）、
   `--rescan-timeout`（默认 **2s**）、`--rescan-retries`（默认 0）逐块重读这些区间；
3. 读到的健康/慢块数据立即写入镜像对应偏移（覆盖第一轮写入的 0），同时从“逃逸模式跳过”
   的坏块记录中剔除已确认可读的片段；仍读不出的 4K 片段保留为精确坏块；
4. 补扫进度独立显示（`补扫 xx% ... 找回 ... 确认坏块 ...`），掉盘/中断后 `resume`
   会从 `rescan_queue.cursor` 继续，不会重新扫第一轮；
5. `--no-rescan` 可关闭第二轮；`resume` 也支持 `--no-rescan` / `--rescan-step` /
   `--rescan-timeout` 临时覆盖。

> 4K 步长 + 2s 短超时是“慢而细”的策略：坏区很大时补扫会非常耗时，但健康数据不会因为
> 一次大步跳跃而被静默丢掉。补扫只在第一轮完成后开始，掉盘后可用同一条 `resume` 继续。

### USB 软复位 / 软重连（`--auto-reset`，默认开启）

#### 关键改动：健康插入时捕获 InstanceID，掉盘后直接 pnputil

不再等设备假死后再反查 USB Hub 父设备。设备还健康时，ResilientDisk 会把
“盘符 → 物理磁盘 PNPDeviceID（InstanceID）/ USB 父设备 / Hub / 端口”保存到
SQLite 的 `device_bindings` 表；掉盘时优先执行：

```powershell
pnputil /restart-device "<捕获的物理磁盘 InstanceID>"
```

捕获时机有两处：

1. **扫描/续传开始时自动捕获**：`scan --volume G` / `resume <id>` 打开设备后、
   正式读取前，自动抓取当前健康设备的 InstanceID；
2. **专用捕获命令**（更贴近“插入瞬间”）：

```powershell
# 提示“请拔下设备，按回车后插入”，监听 WM_DEVICECHANGE / 轮询盘符
python -m resilientdisk bind
python -m resilientdisk bind --volume G
# 捕获后立即用 pnputil 实际重启该 USB 设备并检查卷是否恢复
python -m resilientdisk bind --volume G --test-restart
# 设备已经插着、只想刷新当前绑定
python -m resilientdisk bind --now --volume G
```

`bind` 会打印完整的绑定信息和可直接复制的 pnputil 命令，例如：

```text
已绑定 G: 磁盘=USBSTOR\DISK&VEN_VENDOR&PROD_DEVICE\... USB父=USB\VID_...\... USB=是
重启命令: pnputil /restart-device "USBSTOR\DISK&VEN_VENDOR&PROD_DEVICE\..."
```

掉盘后的顺序（`resilientdisk/reset.py`）：

1. 已捕获的**物理磁盘 InstanceID** → `pnputil /restart-device`；
2. 同一设备链的 **USB 父设备 InstanceID** → `pnputil`（UASP 设备的 SCSI 磁盘节点兜底）；
3. 旧的 `IOCTL_USB_HUB_CYCLE_PORT` 端口复位；
4. SetupAPI `DIF_PROPERTYCHANGE` 禁用/启用。

复位命令下发后**不再固定 `time.sleep()` 猜枚举时间**（v0.4.1 实测失败的原因），
而是每 **0.5 秒**做一次「`CreateFile` 打开卷 + `IOCTL_STORAGE_CHECK_VERIFY`」探测：

- `--reset-wait`（默认 **15s**）内探测就绪 → 立即重开句柄，从断点继续；
- 连续 2 次 `ERROR_ACCESS_DENIED(5)` → 执行一次 `mountvol <盘符>: /D` 强制卸载旧挂载点，
  之后只再给 **5 秒**，仍不可访问立即降级人工拔插（不再死等 15 秒）；
- 超过等待窗口仍不可用 → 判定复位失败，降级为人工拔插提示；
- 每次探测的尝试序号、WinError 与耗时都会写入 `logs/`（`[RESET_POLLING]`、
  `[RESET_MOUNTVOL]`）。
- 旧参数 `--auto-reset-wait` 仍被接受（等价于 `--reset-wait`），仅为兼容保留。

安全护栏：

- `pnputil` 即使设备不存在也可能返回 **0**，所以代码会先用
  `CM_Locate_DevNodeW` 校验 InstanceID 是否存在；不存在直接失败，不盲目重启；
- 非管理员下 pnputil 可能返回 0 但实际不执行，代码会直接拒绝；
- 同时检查返回码和输出中的失败关键字；返回 0 但输出异常也按失败处理；
- 只允许重启 USB 设备链（`USB\` / `USBSTOR\`；UASP 的 `SCSI\Disk` 仅在
  确认有 USB 父设备时允许）；内置 SATA/NVMe/虚拟盘会被拒绝；
- 复位后盘符可能改变，原路径打不开时仍提示人工处理；
- `--no-auto-reset` 可关闭，`--auto-reset-attempts` / `--reset-wait` 可调。

### 运行日志（`logs/`，V1.0）

面向“把日志直接贴给 AI 定位 Bug”设计，**极度克制**：

- 路径：**exe 所在目录下的 `logs\`**；源码运行是**当前目录下的 `logs\`**；
  文件名 `resilientdisk_YYYYmmdd_HHMMSS.log`；目录不可写或位于正在抢救的源盘上时，
  自动回退到 `%LOCALAPPDATA%\ResilientDisk\logs`（可用 `RESILIENTDISK_LOG_DIR` 强制指定）。
- 原则：**绝不逐行记录正常扫描**，只记录状态跃迁与关键异常。一次正常扫描通常只有
  `[INIT] [START] [SCAN] [END]` 四行。
- 格式：每行 `[HH:MM:SS.mmm] [LEVEL] [TAG] key=value ...`（LEVEL = INFO/WARN/ERROR），
  异常附带 `type` / `winerror` / `winerror_name` / `frames`。
- 必须记录的节点：

| TAG | 内容 |
|---|---|
| `[START]` | 设备信息、盘符、文件系统、`instance_id`（健康插入时捕获的 PNPDeviceID） |
| `[SCAN]` | 目标 / 镜像路径、块大小、超时、重试、逃逸与补扫参数 |
| `[BAD_BLOCK]` | 连续坏块的 LBA 起止、字节数、块数、耗时、WinError（连续坏块只记一条区间） |
| `[LOST]` | 掉盘熔断：WinError、连续失败次数、当前 LBA、健康检查结果 |
| `[RESET_START]` | 准备执行的完整命令（如 `pnputil /restart-device "USBSTOR\..."`） |
| `[RESET_POLLING]` | 每次探测：`第 2 次探测：设备未就绪 ... winerror=21 ERROR_NOT_READY` |
| `[RESET_SUCCESS]` / `[RESET_FAIL]` | 复位最终结果；失败时附最后一次探测的错误码 |
| `[RESUME]` | 从哪个 LBA / 偏移、第几轮恢复 |

> 排查软复位时，把整个 `logs\resilientdisk_*.log` 贴出来即可；
> `[RESET_POLLING]` 能直接看出设备是哪一步、卡在哪个 WinError。

> 实现注意：SQLite 查询返回的是 `sqlite3.Row`（只有 `row["key"]` 下标，没有
> `.get()`）。任何可能来自数据库的行对象在需要 `.get()` 语义前，必须先经过
> `store.row_dict()` 或 `store.row_get()`；v0.4.2 的向导崩溃就是日志代码直接
> 对 Row 调用 `.get()` 造成的。


> 诊断脚本：`python tools/usb_diag.py --watch`（或 `--volume G` / `--list`）
> 会打印卷 → 磁盘 → USBSTOR → USB 父设备 → Hub 的完整节点树、Location
> （如 `Port_#0003.Hub_#0003`）、端口号和可复制的 pnputil / Hub 复位参数，
> 用于排查主板/Hub 兼容性。该脚本只读，不会自动重启设备。

### 极限温柔模式（`--gentle`，`--make-image` 默认启用）

面向“一碰就掉盘”的濒死设备，优先级是**保命和稳定**，不是速度：

- `--retries 0`：读不出立刻放弃，标记坏块并零填充，绝不重试；
- `--timeout 3`：单次读取最多等 3 秒；
- `--cooldown 1.5`：每次读取失败/超时、以及每次逃逸跳跃后，扫描线程强制等待 1.5 秒，
  给主控芯片喘息和放电时间（等待可被 Ctrl+C 打断）；
- **不做回头健康读**：连续失败 2 块后直接判为坏区并进入逃逸，
  不再回到“最近成功位置”读 4K 探针；但连续失败 3 次仍会做一次
  `IOCTL_STORAGE_CHECK_VERIFY` 卷健康检查（不读数据，开销很小），
  假死挂载/介质不可用会立即熔断；
- 逃逸从 1M 起步，失败后 2M → 4M（上限 4M），每个落点用 4K 试探；
  成功后回到 512K 正常块步进继续慢慢扫；
- 镜像中的坏块/逃逸区间写 0。

`--make-image` 会自动套用上述默认值（512K 块、零重试、3s 超时、1.5s 冷却、4M 逃逸上限）；
命令行显式传入的 `--retries/--timeout/--block-size/--escape-*` 会覆盖对应默认值；
`--no-gentle` 可关闭“无回头健康读 + 冷却”，但仍保留镜像写入。

> 代价：温柔模式不做额外的“健康位置 4K 回读”，但保留卷健康检查；
> 若设备仍被枚举、卷也仍可用（只是大面积坏块），逃逸会继续向前跳。
> 另外每次逃逸最多保守标记 4M 为坏块，这是“宁可慢、不漏大块健康数据”的取舍；
> 这些保守区间会在第一轮结束后自动进入第二轮回头补扫。

### 抢救镜像（`--make-image`）

- 启动时按目标大小预分配 `.img`（NTFS 稀疏文件）；
- 扫描线程读到的健康/慢块数据进入有界队列，独立写线程顺序写盘（双路缓冲）；
- 坏块与逃逸跳过的区间写 `0x00`；
- 完成、`Ctrl+C`、掉盘时强制 `sync + fsync`，所以镜像可以断点续写；
- 镜像不会写到源卷/源物理磁盘（会检查盘符与磁盘号）；
- 续写：`resilientdisk resume <id>` 会自动复用扫描记录里的镜像路径；
  `--no-image` 可只续传扫描、不动镜像。

### 文件级跳过

1. 完全落在历史坏块黑名单内的文件：默认跳过，计入 `skipped_bytes`；
2. 与黑名单部分重叠的文件：标记高风险，排到扫描队列末尾；
3. 其余文件优先扫描，最后扫描无文件归属的空闲/元数据区域。

黑名单来自同一目标最近一次完成的扫描（`--blacklist <id>` 可指定，`--no-blacklist` 关闭）。

### 精确 vs 推断

阶段一/二只输出**精确数据**：坏块位置来自实际读取，文件区间来自当前文件系统元数据。
删除文件的残留映射、覆盖次数、时间线属于阶段三，本版本不输出，也不会在 UI 中伪装成结论。

---

## 文件系统支持

| 文件系统 | 能力 | 限制 |
|---|---|---|
| NTFS | MFT 线性扫描、Runlist、$Bitmap、长文件名、删除记录计数 | 不解析 `$ATTRIBUTE_LIST` 扩展记录（会提示）；不解压压缩文件、不解密 EFS；BitLocker 卷会显示为未知文件系统 |
| FAT32 | 引导扇区、FAT 链、目录项、长文件名 | 不校验 LFN 校验和；超大 FAT 采用分页缓存 |
| exFAT | 引导扇区、目录项组、NoFatChain/簇链 | 基础映射，不做校验和验证 |
| 其他 | 降级为纯扇区扫描 | 无文件归属，仍可定位坏块 |

- 4Kn 磁盘：NTFS 的 USA 修复已按记录长度自适应；分区表仍按 512 字节逻辑扇区解析（多数 4Kn 盘为 512e）。
- 内存：文件映射常驻内存，可用 `--max-files` 限制；超大卷建议先 `--plan-only` 评估。

---

## 安全与合规

- 仅用于你拥有或获得授权的设备；
- 不提供绕过权限、破解加密、未授权取证功能；
- 不联网、不上传、不常驻、不开机自启；
- 报告默认保存在当前目录的 `ResilientDisk_Reports`（可用 `--output-dir` 指定），不联网；
- 建议以 MIT 协议使用与修改（见 `LICENSE`）。

---

## 开发与测试

```powershell
# 运行全部测试（171 项，使用工作区内临时目录）
python -m unittest discover -s tests -t tests -v

# HTML 内联 JS 冒烟检查（需要 Node.js）
node tools/js_smoke.js demo/report-scan1.html

# 生成 README 预览图（需要 Pillow）
python tools/preview_png.py 1 --db demo/demo.db --out docs/preview.png
```

测试覆盖：Runlist 解码、合成 NTFS/FAT32 镜像解析、MBR/GPT 分区、扫描坏块检测、
慢块判定、掉盘续传、计划跳过/高风险排序、聚类、趋势对比、SQLite 报告与 HTML 生成、
假死卷健康检查熔断、第二轮 4K 补扫（含健康岛找回/坏块表裁剪/续传）、
USB 软复位/InstanceID 绑定决策链、复位后轮询探测、结构化日志格式与坏块区间聚合、
sqlite3.Row 安全取值（含向导崩溃回归）、CLI 端到端。

### 目录结构

```
resilientdisk/
  winio.py         Win32 只读句柄、设备/卷枚举、重叠 IO
  readers.py       BlockReader / FileReader / Win32Reader / OffsetReader
  fs/
    ntfs.py        NTFS 解析
    fat.py         FAT32 / exFAT 基础映射
    partition.py   MBR / GPT
  scan.py          扫描计划与扫描引擎（掉盘熔断、逃逸、Pass 2 补扫、续传、限速、重试）
  reset.py         设备拓扑/InstanceID 捕获 + pnputil / Hub / SetupAPI 软复位 + 就绪轮询
  device_watch.py  WM_DEVICECHANGE + 轮询监听插入，绑定盘符→PNPDeviceID
  eventlog.py      结构化运行日志（异步队列、logs/、状态跃迁与坏块区间）
  image.py         抢救镜像：预分配、双路缓冲、坏块零填充、断点续写
  cluster.py       坏块聚类与文件关联
  trend.py         多次扫描趋势
  store.py         SQLite
  report.py        JSON / CSV / Markdown
  viz.py           自包含 HTML 可视化
  cli.py           命令行
  synth.py         合成镜像 + 故障注入（自检/演示）
tools/
  usb_diag.py      独立 USB 拓扑/InstanceID 诊断（只读）
  demo_log.py      故障注入生成日志样例（不碰真实设备）
```

---

## Known Issues (English)

### Soft reset has hard physical limits on Windows

- `ResilientDisk` can ask Windows to restart a USB device (`pnputil /restart-device`),
  cycle a hub port (`IOCTL_USB_HUB_CYCLE_PORT`), or disable/enable the devnode via
  SetupAPI. None of these is a real physical replug: **Windows exposes no public API for
  that**, and some host controllers / hub drivers refuse the request outright.
- A restart requires **administrator rights**. Without elevation `pnputil` is rejected up
  front (it may otherwise return exit code 0 while doing nothing, so the tool validates
  the device node, the admin token and the tool output).
- Even when the restart succeeds, the volume may stay inaccessible
  (`ERROR_ACCESS_DENIED(5)`). v1.0 detects this, runs `mountvol <drive>: /D` once to drop
  the stale mount point, and gives the device only 5 more seconds before falling back to
  a manual replug prompt. This is best effort, **not a guarantee**.
- Windows may reassign the drive letter after a reset. ResilientDisk deliberately does
  **not** guess another drive (to avoid touching the wrong device); resume manually with
  the new letter.
- Some devices (especially failing flash controllers) only come back after a **physical**
  unplug/replug. In that case the tool saves the checkpoint, waits up to 10 minutes
  (`--manual-wait`), then exits cleanly with instructions to run `resume`.
- `mountvol /D` removes a mount point only. It does not write to, repair, or reformat the
  source device; all data access remains `GENERIC_READ`.

### Other known issues

- **Real dying hardware is still the final test.** Device-loss handling, soft reset and
  resume are covered by fault injection and unit tests, but every real controller behaves
  differently. Please validate with a sacrificial USB stick.
- **Escape mode is conservative**: up to one escape step of healthy data at a bad-region
  boundary may be marked bad. The second 4K pass recovers confirmed-readable fragments.
- **4Kn devices** are supported in code (alignment and both geometry layouts) but have
  not been tested on real 4Kn hardware.
- **Phase 3 (overwrite analysis, USN timeline, confidence score, 3D view) is not
  implemented.** Everything reported so far is exact data from real reads and current
  filesystem metadata.
- **GUI**: the visualization is a self-contained HTML report; no desktop GUI yet.
- **Non-Windows filesystems** (ext4/APFS/...) are only sector-scanned, without file mapping.

---

## About SmartScreen Warning

> "ResilientDisk is currently unsigned. Windows SmartScreen may show a 'Windows protected
> your PC' warning on first run. Click 'More info' → 'Run anyway'. We are in the process of
> applying for a free open-source code signing certificate (SignPath / Certum). SmartScreen
> reputation also accumulates organically as more users run the binary cleanly."

What v1.0 already does to reduce false positives:

- **onedir build** instead of onefile: no self-extraction into `%TEMP%`;
- **no UPX** (`--noupx`): no packer stub;
- complete **PE version resource** (`version_info.txt`): CompanyName, ProductName,
  FileDescription, FileVersion, LegalCopyright (MIT);
- public source, reproducible build script (`build_exe.bat`).

Signing is the remaining step. The placeholder workflow
`.github/workflows/release-signing.yml` documents the intended SignPath OSS flow and is
disabled until the application is approved.

---

## 已知限制

1. **真实不稳定设备上的“掉盘/假死挂载”行为尚未复测**：已在真实 exFAT U 盘
   （KINGSTON 115 GB）上完成只读引导区读取、0/1 GB/5 GB/100 GB 跨 4 GB 偏移读取与
   16 MB 抽样扫描（0 错误）；本版本的掉盘熔断、卷健康检查、重插重试与镜像续写
   已用故障注入覆盖，仍建议在测试机上用可牺牲的 U 盘/录音笔做一次真实掉盘与假死挂载验证
   （尤其是盘符还在但卷不可用、Windows 弹窗、重新分配盘符的场景）。
2. 逃逸模式会把坏区边界外最多一个跳跃步长的健康区域保守标记为坏块，报告中会注明
   “逃逸模式跳过”；第一轮结束后第二轮 4K 补扫会剔除确认可读的片段，
   但仍可能有 4K 粒度的保守边界。需要更精确的边界时请调大 `--escape-after` 或调小
   `--escape-step`。
3. **USB 软复位无法保证 100% 成功**：需要管理员权限；`pnputil` 在设备不存在或
   非管理员时可能返回 0 但实际不执行（代码已用 `CM_Locate_DevNodeW` / 管理员检查 /
   输出关键字三道护栏拦截）；部分主板/Hub 驱动仍可能拒绝重启；复位后 Windows 可能
   重新分配盘符。失败时会保留人工拔插提示；该路径尚未在真实濒死录音笔上验证，
   建议先用健康 U 盘执行 `resilientdisk bind --volume G --test-restart` 做破坏性测试。
4. 第二轮补扫是 4K 步长 + 2s 超时，坏区越大耗时越长；可用 `--no-rescan` 或
   `--rescan-step/--rescan-timeout` 调整。
5. 镜像大小等于目标区域，未扫描到的区域保持 0；目标磁盘需要有足够空间（FAT32 目标
   不能超过 4GB 单文件）。镜像路径不能与源卷/源磁盘相同。
6. 不做 USN 日志、$LogFile、删除记录簇链解析（阶段三）。
7. 不做写盘修复、坏块重映射、固件操作。
8. 非 Windows 原生文件系统（ext4/APFS 等）只做扇区扫描。
9. GUI 尚未实现，当前可视化是浏览器中的只读报告。

---

## 下一步（阶段三预留）

- `$Bitmap` 覆盖叠加与当前占用者解析；
- MFT 删除残留 LCN 链与 USN 窗口事件时间线；
- 多信号可信度评分（0–100，附分项依据）；
- 三维时间视图；
- 如需桌面端：在 `ScanEngine` 之上接 PySide6，视图复用 `build_payload`。
