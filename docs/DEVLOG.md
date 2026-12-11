# ResilientDisk 开发日志与技术手册

> 这是**开发/维护向**文档：架构、数据表、底层 API 踩坑、软复位原理、历史修复与已知限制。
> 面向用户的安装、上手、最佳实践请看 [`../README.md`](../README.md)。
> 当前版本：**V1.0.1**（2026-12-11）。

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
| 统计正确性 | 冷却时间不计入耗时（V1.0） | ✅ `cooldown_s` 单独记账，从 elapsed/吞吐扣除；温柔模式慢块阈值 1500ms |
| 无人值守 | 人工拔插 10 分钟超时（V1.0） | ✅ 超时自动保存断点并退出（`--manual-wait` 可调，0=永久） |
| 文件系统 | exFAT 长文件名（V1.0） | ✅ 按 UTF-16 **字符数**截断 |
| 防呆 | 大容量 / 镜像空间（V1.0.1） | ✅ >128 GB 警告；空间不足直接拒绝 |
| 可观测性 | 结构化运行日志 | ✅ `logs/resilientdisk_*.log`，只记状态跃迁/关键异常 |
| 阶段二 | 二维文件-块关系视图 | ✅ HTML 中逐文件绘制 Runlist，坏块竖带穿透 |
| 阶段二 | 坏块空间聚类 | ✅ `resilientdisk cluster`，可调合并间隔 |
| 阶段二 | 多次扫描对比与趋势 | ✅ 稳定/扩大/缩小/位移/新增/消失，`resilientdisk compare` |
| 阶段二 | 报告导出 | ✅ JSON / CSV / Markdown + HTML |

阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）不在当前范围；数据结构已预留。

### 1.2 版本历史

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
  **强制做一次卷健康检查**：重新 `CreateFile` 打开卷句柄并发送
  `IOCTL_STORAGE_CHECK_VERIFY`；驱动不支持该 IOCTL 时退化为读取 LBA 0（短超时、整扇区）。
  这就是“假死挂载”熔断：盘符还在、`GetLogicalDrives()` 也正常，但卷已经不可用时，
  检查会返回错误，扫描立即保存断点并进入 `device_lost`，**不会把它当成普通坏块零填充逃逸**；
- 健康检查通过后，普通模式仍会回到“最近一次成功读取的位置”做 4K 回读；
  **健康位置也读不出才判定掉盘**，避免把一大片坏区误判为整盘掉线；
  温柔模式跳过这一步额外的 4K 读，只保留开销更小的 IOCTL 健康检查；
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

---

## 四、运行日志

面向“把日志直接贴给 AI 定位 Bug”设计，**极度克制**：

- 路径：**exe 所在目录下的 `logs\`**；源码运行是**当前目录下的 `logs\`**；
  文件名 `resilientdisk_YYYYmmdd_HHMMSS.log`；目录不可写或位于正在抢救的源盘上时，
  自动回退到 `%LOCALAPPDATA%\ResilientDisk\logs`（`RESILIENTDISK_LOG_DIR` 可强制指定）。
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
%LOCALAPPDATA%\ResilientDisk\
  resilientdisk.db                 扫描记录、坏块/慢块、文件映射缓存、断点
  scans\<id>\plan.jsonl            扫描计划（region 列表，断点续传依赖它）

<当前目录>\ResilientDisk_Reports\
  scan_<时间戳>\
    report.html                    一维 + 二维可视化
    scan-<id>-report.json          完整 JSON
    scan-<id>-*.csv                坏块 / 聚类 / 文件
    scan-<id>-report.md            Markdown

<exe 所在目录>\logs\               结构化运行日志（源码运行：当前目录\logs\）
  resilientdisk_<YYYYmmdd_HHMMSS>.log
```

报告目录在创建扫描时写入数据库；`resume`、`report`、`visualize` 会优先复用。
`--no-open` 可关闭 Windows 下的自动打开。

坐标约定：**所有偏移都是目标区域内的相对字节偏移**（卷/分区/镜像起点为 0），
`LBA = offset / sector_size`。

### 数据库表

| 表 | 用途 |
|---|---|
| `scans` | 目标、文件系统、容量、状态、断点游标、统计、配置 |
| `bad_blocks` | 每个坏块/慢块的偏移、长度、耗时、尝试次数、错误信息 |
| `files` | 文件映射缓存：路径、大小、Runlist、是否高风险、是否系统文件 |
| `rescan_queue` | 第二轮补扫队列（起始/结束/游标/找回字节/确认坏块） |
| `device_bindings` | 盘符 → 物理磁盘 / USB 父设备 / Hub 的 InstanceID 绑定 |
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
- 顶部卡片显示容量、文件系统、已读/健康/慢/坏、区域数与受影响文件数。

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
  reset.py         设备拓扑/InstanceID 捕获 + pnputil / Hub / SetupAPI 软复位 + 就绪轮询
  device_watch.py  WM_DEVICECHANGE + 轮询监听插入，绑定盘符→PNPDeviceID
  eventlog.py      结构化运行日志（异步队列、logs/、状态跃迁与坏块区间）
  image.py         抢救镜像：预分配、双路缓冲、坏块零填充、断点续写、空间预检
  cluster.py       坏块聚类与文件关联
  trend.py         多次扫描趋势
  store.py         SQLite
  report.py        JSON / CSV / Markdown
  viz.py           自包含 HTML 可视化
  cli.py           命令行 + 交互向导 + 防呆/熔断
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
- Windows may reassign the drive letter after a reset. ResilientDisk deliberately does
  **not** guess another drive (to avoid touching the wrong device); if no letter appears,
  assign one in Disk Management and continue.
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
- **GUI**: the visualization is a self-contained HTML report; no desktop GUI yet.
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
9. GUI 尚未实现，当前可视化是浏览器中的只读报告。

---

## 十一、下一步（阶段三预留）

- `$Bitmap` 覆盖叠加与当前占用者解析；
- MFT 删除残留 LCN 链与 USN 窗口事件时间线；
- 多信号可信度评分（0–100，附分项依据）；
- 三维时间视图；
- 如需桌面端：在 `ScanEngine` 之上接 PySide6，视图复用 `build_payload`。
