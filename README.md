# ResilientDisk

**Read-only gentle imaging for small, dying removable drives on Windows.**  
当前版本：**V1.2.0**（inline surgical / verify 镜像自检 / 三类找回统计口径）

ResilientDisk 是一个**只读**的“温柔抢救 + 全量镜像”工具，专为**小容量、易假死的移动存储设备**
设计：TF / microSD 卡、U 盘、录音笔、行车记录设备、运动相机 / 随身记录设备、老式 MP3 / 相机卡。

它不修盘、不写源设备、不做数据恢复魔法。它做的事只有一件：
**在设备一次次掉盘的过程中，尽可能把能读到的字节按原位置存进一个全量镜像里，并告诉你哪里读不出来、哪些文件受影响。**

> 全量镜像不是“复制粘贴”。复制粘贴只保留“能读出来的文件内容”，会丢掉时间戳、目录项、
> 文件碎片、未分配空间和坏块位置；镜像保留的是**原始结构属性**（底层文件系统结构 + 时间戳 +
> 原始字节布局），可以离线反复分析，不再消耗濒死设备。

---

## 目录

- [它适合谁 / 不适合谁](#它适合谁--不适合谁)
- [为什么是“全量镜像”](#为什么是全量镜像)
- [核心能力](#核心能力)
- [5 分钟上手](#5-分钟上手)
- [最佳实践（强烈建议先读）](#最佳实践强烈建议先读)
- [掉盘时会发生什么](#掉盘时会发生什么)
- [输出与目录](#输出与目录)
- [常用参数](#常用参数)
- [4K 定点回扫（surgical，V1.1.0）](#4k-定点回扫surgicalv110)
- [512K vs 4K：为什么大块读取会连坐误判](#512k-vs-4k为什么大块读取会连坐误判)
- [verify 镜像完整性自检（V1.2.0）](#verify-镜像完整性自检v120)
- [报告怎么看](#报告怎么看)
- [常见问题](#常见问题)
- [Troubleshooting（故障排查）](#troubleshooting故障排查)
- [支持的文件系统](#支持的文件系统)
- [V1.2.0 变更](#v120-变更)
- [V1.0.1 变更](#v101-变更)
- [开发、测试与构建](#开发测试与构建)
- [安全与合规](#安全与合规)

---

## 它适合谁 / 不适合谁

| 适合 | 不适合 |
|---|---|
| 插上能识别、一拷贝就掉盘的 TF / SD / U 盘 | 内置 SATA / NVMe 系统盘（请用专业工具） |
| 录音笔、行车记录设备、运动相机 / 随身记录设备 | 硬件 RAID、服务器存储 |
| 文件系统还在、但主控随时会挂的小容量设备 | 需要“修复坏道 / 重映射 / 恢复删除文件”的场景 |
| 想先做只读镜像、再慢慢做复核 / 分析 | **大容量移动硬盘的全量镜像：本工具不支持，>128 GB 会被红色警告并默认拒绝** |

**定位一句话：小容量、易假死、值得抢救的移动存储。** 它追求的是“在设备彻底死掉之前，把能拿的数据按原样拿下来”，不是速度，也不是“修复”。

---

## 为什么是“全量镜像”

很多人的第一反应是“能读出来的文件复制出来不就行了”。对健康盘可以；对濒死盘不行：

1. **复制粘贴会改变原始数据形态**：复制出来的文件没有原始目录项、没有文件在磁盘上的碎片分布、没有时间戳的原始语义，也丢失了“哪些块读不出来”的位置信息。
2. **复制粘贴不可重复**：每多读一次源盘，就多一次把主控读挂的风险；镜像做一次，之后所有分析都在副本上做。
3. **复制粘贴会“静默丢数据”**：读不出的块被跳过，用户往往不知道哪个文件缺了哪一段；镜像把坏块位置和大小明确记下来（补 0），后续可以逐文件判断受损程度。
4. **原始结构决定数据能否被正确解释**：FAT 表 / MFT、目录项、簇链、未分配空间，都是“文件内容”之外的信息；它们决定了文件能否被完整解释、时间线是否可信。

所以 ResilientDisk 的输出是一个**与目标设备等长的 `.img`**：能读的区域写真实字节，读不出的区域写 0，并在数据库和报告里精确记录“哪里是 0、为什么是 0”。

> **全量镜像旨在保留底层结构属性**：原始字节布局、引导扇区/文件系统元数据、目录项、时间戳、
> 文件碎片分布、未分配空间和坏块位置。它不是“把文件复制出来”，也不以“恢复出可打开的文件”为目标。

> 边界要说清楚：**坏块处的 0 不是原始数据**，也不能被当成“恢复出来的内容”。镜像的完整性取决于实际读取成功的比例，报告里会给出这个比例。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| **绝不写源设备** | 设备句柄只请求 `GENERIC_READ`；没有写盘修复、坏道重映射、格式化逻辑 |
| **极限温柔模式** | `--make-image` 默认零重试、3 s 超时、512 K 块、1.5 s 冷却，尽量不让主控“一口气喘不上来” |
| **假死熔断** | 盘符还在但卷不可用时，强制 `IOCTL_STORAGE_CHECK_VERIFY`，失败立即停扫并存断点，不会把假死当坏块“零填充跳过” |
| **断点续传** | 掉盘/中断后 `resume` 从断点继续，已完成的区间不重读；131 次掉盘也只往前推进，不倒退 |
| **软复位（快速失败）** | 掉盘后最多尝试 1 次 `pnputil`，失败即熔断转人工；默认**不再** `mountvol /D`（见 V1.0.1） |
| **坏块 → 文件** | 坏块位置来自实际读取，文件区间来自当前文件系统元数据；报告可直接回答“哪个文件受损、坏多少” |
| **多格式报告** | HTML（离线 Canvas）、JSON、CSV、Markdown；坏块、聚类、文件影响齐全 |
| **结构化日志** | 只记状态跃迁与关键异常，掉盘/复位过程可逐行复盘 |

---

## 5 分钟上手

### 方式一：exe（无需 Python）

1. 从 Releases 下载 `resilientdisk-V1.2.0-win64.zip`，解压到**非源盘**目录
   （zip 内 `fix_drive_letter.bat` 与 `resilientdisk.exe` 同级，用于幽灵盘符一键修复）。
2. 右键 `resilientdisk.exe` → **以管理员身份运行**（读取卷/物理磁盘需要提升权限）。
3. 无参数双击进入向导：选卷 → 选 `[4] 极限温柔抢救模式` → 输入镜像保存路径 → 确认。
4. 扫描中掉盘时按提示操作；结束后自动生成 HTML 报告。

```powershell
# 也可以直接用命令
.\resilientdisk.exe doctor
.\resilientdisk.exe volumes
.\resilientdisk.exe scan --volume G --plan-only
.\resilientdisk.exe scan --volume G --make-image D:\rescue\G.img
.\resilientdisk.exe report 1 --format html,json,csv,md
```

### 方式二：源码

```powershell
python -m pip install -e .
python -m resilientdisk doctor
```

### 典型流程（管理员 PowerShell）

```powershell
# 1. 只打印计划，确认要扫的范围
python -m resilientdisk scan --volume G --plan-only

# 2. 全量温柔镜像（推荐）
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img

# 3. 掉盘后：按提示物理拔插（必要时去磁盘管理分配盘符），然后续传
python -m resilientdisk resume 1

# 4. 生成报告 / 可视化
python -m resilientdisk report 1 --format html,json,csv,md
python -m resilientdisk visualize 1

# 4.5 镜像完整性自检（只读镜像文件，不打开物理设备）
python -m resilientdisk verify 1

# 5. 看文件级影响与坏块聚类
python -m resilientdisk files 1 --limit 100
python -m resilientdisk cluster 1 --gap 1M
```

> `--plan-only` 不读数据、不创建镜像，适合先确认“要扫 14.9 GB 还是只扫有文件的 3.2 GB”。

---

## 4K 定点回扫（surgical，V1.1.0）

第一轮扫描为了尽快跑完整盘，遇到连续坏块会“逃逸跳跃”（4M/8M）。逃逸区间里
**可能夹着健康的 4K 片段**，所以工具会自动进入第二轮 4K 补扫（Pass 2）。

如果 Pass 2 因为掉盘/中断没跑完，或者你只想对某次扫描的坏块再做一次极限回扫，
用 `surgical` 子命令——它只重读数据库里仍标记为坏块的区间，4K 一步，读出来的
数据原位写回 `.img`，并把 `bad_blocks` 里已确认可读的片段裁剪掉：

```powershell
# 默认写回该扫描已有的 .img；没有镜像时自动新建 surgical_scan<id>.img
python -m resilientdisk surgical 2

# 指定镜像 / 步长 / 超时 / 抽样上限
python -m resilientdisk surgical 2 --image D:\rescue\G.img --step 4K --timeout 3 --max-bytes 64M

# 濒死设备：每成功读取 64 个 4K 块主动暂停 1 秒，降低掉盘频率
python -m resilientdisk surgical 2 --surgical-pause-every 64 --surgical-pause-seconds 1.0

# 只回扫最想救的文件所在区间，或与指定文件 Runlist 相交的坏块
python -m resilientdisk surgical 2 --offset-start 64M --offset-end 128M
python -m resilientdisk surgical 2 --file "\DCIM\100.MOV"
```

- **续传进度不再误导（V1.1.1）**：百分比与 `累计` 是跨会话累计口径，`本次` 是
  当前会话新扫的字节；均速与 ETA（`剩余`）只按本次会话计算，终端与日志都会注明。
  例如续传时显示：
  `定点 19.8%  累计 38.7 MB / 195.9 MB（本次 512 KB）  本次均速 704 KB/s
  本次剩余 …（均速/ETA 按本次会话）  找回(累计) 38.7 MB  仍坏 12 KB`；
  掉盘保存断点与 `[END]` 日志都会记录 `surgical_cumulative_done`、
  `surgical_cumulative_recovered`、`surgical_cumulative_bad`；
- **主动冷却（V1.1.1）**：`--surgical-pause-every <N>` 每成功读取 N 个块后主动暂停
  `--surgical-pause-seconds <S>` 秒（默认 `0` 不启用 / `2.0` 秒）。实测每 1~3 MB
  掉盘一次时，建议濒死设备使用
  `--surgical-pause-every 64 --surgical-pause-seconds 1.0` 降低掉盘频率；
  暂停时间计入冷却、**不计入 IO 耗时**（`surgical_cooldown_s` /
  `surgical_io_elapsed_s`），与 V1.0 的 `cooldown_s` 口径一致；
- **按范围/文件筛选（V1.1.1）**：`--offset-start <字节>` / `--offset-end <字节>`
  只重扫半开区间 `[start, end)` 内的坏块（支持 `64M` 等写法，按 `--step` 向外对齐）；
  `--file <路径>` 只重扫与 `files` 表中该文件 Runlist 相交的坏块（全路径或路径后缀、
  大小写不敏感）。过滤后 `surgical_queue` 会按命中的坏块重建；带过滤的命令完成后，
  直接再跑一次不带过滤的 `surgical <id>` 即可继续扫剩下的坏块，进度续传不受影响；
- **不会再 `Errno 22` 卡死**：内部复用 `Win32Reader`（扇区对齐 + 4K 对齐缓冲 + 重叠 IO），
  不是外部脚本的原生 `os.read`；
- **掉盘会熔断**：每读失败若干次做一次健康检查，确认设备离线就保存游标、提示拔插；
  设备在线（盘符在、LBA 0 可读）则继续啃；
- **断点续传**：Ctrl+C / 掉盘后重新执行同一条命令，从 `surgical_queue.cursor` 继续；
- **统计独立**：`surgical_recovered_bytes`（`surgical` 4K 定点找回）与
  `rescued_bytes`（Pass 2 自动补扫找回）独立记账、互不包含；HTML 顶部卡片合并显示
  “深度找回合计 = 补扫 + 定点”，子项仍分别列出两者。

> 安全边界不变：只读源设备，唯一写入目标是 `.img`。

---

## 512K vs 4K：为什么大块读取会连坐误判

NAND 闪存的 ECC 纠错单位是 **Page**（常见 4K / 8K）。一次 512K 读取会同时经过
128 个 4K Page；只要其中 **1 个 Page 无法纠错**，主控就会让整个 512K 读失败。
也就是说，**1 个坏 Page 会“连坐”同块里 127 个好 Page**，512K 坏块表会严重高估不可读范围。

真实濒死录音笔实测（scan #2，FAT32，14.9 GB）：

- 512K 扫描判定不可读 **235.4 MB**；
- 用 4K 精读后最终仍坏只有 **768 KB**，累计找回约 **234.9 MB**（找回率约 **99.7%**）；
- 受影响文件从 **26 / 62** 降到 **9 / 62**。

所以 512K 适合健康区快速扫描，坏区必须降级到 4K 精读。V1.2.0 新增
`--inline-surgical`：512K 读取失败且三态健康检查确认设备在线时，只对当前失败块
临时降级到 4K，处理完立刻回到 512K 步长。**该开关默认关闭（opt-in）**；
**濒死设备、512K 已经出现大量坏块时推荐启用**：

```powershell
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img --inline-surgical

# 降级期间每成功读取 64 个 4K 主动暂停 0.5 秒，降低掉盘频率
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img `
  --inline-surgical --inline-surgical-pause-every 64 --inline-surgical-pause-seconds 0.5
```

保护参数：`--inline-surgical-max-bytes`（默认 1M，单块最多降级扫描量）、
`--inline-surgical-escape-after`（默认 8，连续 N 块降级后强制按
`--forced-escape-step` 逃逸并转入 Pass 2）、`--inline-surgical-fail-stop`
（默认 16，单块内连续 N 个 4K 失败则提前终止，剩余部分标 bad 交给 `surgical`）。
原理、设计取舍与为什么不做全局 4K，见
[`docs/DEVLOG.md`](docs/DEVLOG.md) 3.15 节。

---

## verify 镜像完整性自检（V1.2.0）

`verify` 只读取**镜像文件**（普通文件 IO），**不会打开任何物理设备**：

```powershell
# 默认复用扫描记录里的镜像路径，输出 scan-<id>-verify.json / .md
python -m resilientdisk verify 2

# 指定镜像 / 输出目录（或 .json/.md 文件基名）/ 抽检数量
python -m resilientdisk verify 2 --image D:\rescue\G.img --output D:\rescue\verify --sample-count 32
```

- **镜像 SHA-256**：对整份镜像文件计算 SHA-256 并输出；
- **元数据偏移抽检**：根据引导扇区与文件系统类型抽检 BPB、FAT 表、MFT /
  MFTMirr、exFAT 根目录簇等位置，确认可读；
- **“先判坏后找回”的 4K 区间抽检**：从 `recovered_ranges`（旧库无该表时回退到
  Pass 2 / surgical 队列里 `recovered_bytes > 0` 的任务区间，并减去当前仍为
  bad 的区间）均匀抽样最多 `--sample-count` 个 4K 区间，确认**不是全零**；
- 输出 Markdown / JSON 报告，结果同时写入 `scans.verify_json`；
- 退出码：0 通过 / 1 校验未通过 / 2 参数或文件错误。

---

## 最佳实践（强烈建议先读）

1. **绝对禁止使用扩展坞 / USB Hub，必须直连主板后置 USB 口。**
   本次实测中，设备在直连下仍然必然进入挂载死锁；经过 Hub/扩展坞只会更早、更频繁地掉盘。
   Hub 还会引入额外的电源与枚举层，让“设备到底还在不在”变得不可判断。
2. **用后置 USB 口，不用前置面板口**（前置口线缆长、供电弱，掉盘概率更高）。
3. **一次只插目标设备。** 盘符漂移时，多设备会让“E: 到底是谁”变得不可靠。
4. **镜像保存到另一块健康磁盘**，剩余空间 ≥ 目标容量（工具会预检，空间不足直接拒绝）。
5. **设备每掉一次盘，彻底断电 10~30 秒再插回。** 不要反复点“重试”、不要连续软复位——
   实测 131 次软复位 0 次成功，物理拔插才是唯一有效的恢复手段。
6. **拔插后如果盘符没回来，去【磁盘管理】手动分配**（Win+X → 磁盘管理 →
   右键磁盘 → 更改驱动器号和路径）。工具会在掉盘提示里直接告诉你这一步。
7. **不要格式化、不要 chkdsk /f、不要“修复”源盘。** 任何写操作都可能让剩余数据彻底不可读。
8. **目标容量 >128 GB 时工具会红色警告**，因为全量镜像可能耗时极长且撑满目标盘；
   确实需要时加 `--allow-large`。
9. **报告和日志不要放在源盘上**；工具会自动回退到 `%LOCALAPPDATA%\ResilientDisk`。
10. **保留原始日志与数据库**：`logs/` + `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db`
    是复盘“为什么掉盘/为什么复位失败”的唯一依据。

---

## 掉盘时会发生什么

```text
读取失败 → 连续失败达到阈值 → 强制卷健康检查（CHECK_VERIFY + 读 LBA 0）
   ├─ 盘符在 + LBA 0 可读（设备在线）→ 判定物理坏区：
   │    4MB/8MB 强制逃逸，区间记入 Pass 2 补扫队列（不熔断、不丢数据）
   └─ 盘符消失 / LBA 0 读不出（设备离线）→ [LOST] 假死熔断：
         保存断点、fsync 镜像、状态 device_lost
          ↓
     尝试 1 次软复位（pnputil），失败即熔断（V1.0.1）
          ↓
     终端提示人工拔插（含【磁盘管理】分配盘符说明，默认最多等 10 分钟）
          ↓
     拔插后按 Enter → 重新打开卷 → 从断点继续（resume 亦可）
```

关键点：

- 软复位**不是物理拔插**。实测濒死主控上 `pnputil` 返回 0、卷却永远 `ACCESS_DENIED(5)`，
  只有物理断电才能恢复；所以 V1.0.1 默认“失败一次就熔断”，不再浪费挂机时间。
- 默认**不执行** `mountvol /D`。它只是删除挂载点，会把“假死”变成“盘符消失”，
  对只能靠拔插恢复的设备没有任何收益；需要时用 `--mountvol-reset` 显式开启。
- 掉盘不会丢进度：断点、镜像写入位置、第二轮补扫队列都在 SQLite 里。

---

## 输出与目录

```text
%LOCALAPPDATA%\ResilientDisk\
  resilientdisk.db                 扫描记录、坏块/慢块、文件映射、断点、设备绑定
  scans\<id>\plan.jsonl            扫描计划（续传依赖）

<当前目录>\ResilientDisk_Reports\scan_<时间戳>\
  report.html                      自包含可视化（离线可开）
  scan-<id>-report.json            完整数据
  scan-<id>-report.md              Markdown 报告
  scan-<id>-bad_blocks.csv         坏块逐条
  scan-<id>-clusters.csv           坏块聚类
  scan-<id>-files.csv              文件级影响

<exe 所在目录>\logs\
  resilientdisk_<YYYYmmdd_HHMMSS>.log   结构化运行日志（源码运行：当前目录\logs\）
```

- 报告目录在创建扫描时写入数据库，`resume` / `report` / `visualize` 会复用，不会“续传到别处”。
- `--output-dir` / `--out` 可指定目录，`--no-open` 关闭自动打开。
- 所有偏移都是**目标区域内的相对字节偏移**，`LBA = offset / sector_size`，便于和 `ddrescue` 等工具对照。

---

## 常用参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--make-image <PATH>` | 关 | 边扫边存 `.img`；自动套用极限温柔参数 |
| `--gentle` / `--no-gentle` | `--make-image` 时开 | 不做回头健康读、失败后强制冷却 |
| `--block-size` | 512 K（镜像）/ 1 M | 读取块大小 |
| `--timeout` | 3 s（镜像）/ 30 s | 单次读取超时 |
| `--retries` | 0（镜像）/ 3 | 失败重试次数；濒死设备建议 0 |
| `--cooldown` | 1.5 s | 失败/逃逸跳跃后的冷却 |
| `--lost-after` | 3 | 连续失败几次后强制卷健康检查 |
| `--escape-after` / `--escape-max-step` | 2 / 4 M | 连续坏块后跳跃，避免逐块重试拖死主控 |
| `--forced-escape-step` | 4 M | 健康检查确认设备在线后强制逃逸的起始步长（可设 8M） |
| `--inline-surgical` | **关** | V1.2.0：512K 失败且设备在线时，仅当前块临时降级 4K（濒死设备/大量坏块时推荐） |
| `--inline-surgical-step` / `--inline-surgical-max-bytes` | 4 K / 1 M | 降级步长 / 单个 512K 块最多降级扫描的字节数 |
| `--inline-surgical-escape-after` / `--inline-surgical-fail-stop` | 8 / 16 | 连续 N 块降级后强制逃逸 / 单块内连续 N 个 4K 失败提前终止 |
| `--inline-surgical-pause-every` / `--inline-surgical-pause-seconds` | 0 / 0.5 s | 每成功读 N 个 4K 暂停 S 秒（默认不启用）；冷却不计入 `io_elapsed_s` |
| `--rescan-step` / `--rescan-timeout` | 4 K / 2 s | 第二轮回头补扫（可 `--no-rescan` 关闭） |
| `surgical <id> --image` | - | 4K 定点回扫并写回镜像（`--step` / `--timeout` / `--max-bytes`） |
| `surgical --surgical-pause-every` / `--surgical-pause-seconds` | 0 / 2.0 s | 每成功读取 N 个块后主动暂停 S 秒（默认不启用；濒死设备建议 `64` / `1.0`） |
| `surgical --offset-start` / `--offset-end` / `--file` | 不筛选 | 只重扫指定字节区间内、或与指定文件 Runlist 相交的坏块 |
| `verify <id> --image / --output / --sample-count` | 复用扫描镜像 / 报告目录 / 32 | 镜像完整性自检（SHA-256、元数据、找回 4K 非零；不打开物理设备） |
| `--auto-reset` / `--no-auto-reset` | 开 | 掉盘后是否尝试软复位 |
| `--auto-reset-attempts` | 1 | 每次掉盘的软复位次数 |
| `--reset-fail-limit` | **1** | 连续失败几次后**熔断**，本次运行不再自动复位（0=不熔断） |
| `--mountvol-reset` | **关** | 是否允许 `mountvol <盘符>: /D` 强制卸载（会移除盘符） |
| `--mountvol-scrub` | 关 | 掉盘降级人工前执行一次 `mountvol /R`（安全模式自动） |
| `--reset-wait` | 15 s | 复位后等待设备重新就绪的超时（0.5 s 探测一次） |
| `--manual-wait` | 600 s | 人工拔插提示最长等待，0 = 永久 |
| `--allow-large` | 关 | >128 GB 目标不再询问 |
| `--no-open` / `--no-export` | 关 | 不自动打开 / 不生成报告 |

> 完整参数见 `python -m resilientdisk scan --help`，或 exe 的 `scan --help`。

---

## 报告怎么看

- **健康 / 慢块 / 坏块**：慢块是“读出来了但很慢”，仍是可读数据；坏块才是读不出来的区间。
- **坏块/慢块区域**：把空间上相邻的坏块合并成“区域”，便于判断是“点状坏块”还是“成片塌陷”。
  4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象。
- **深度找回合计**：顶部卡片显示三类找回的合计——Pass 2 `补扫`、
  `surgical` `定点`、V1.2.0 扫描内 `内联`；子项为
  `补扫 X B / 定点 Y MB / 内联 Z KB`。`内联找回` 卡片在数值为 0 时隐藏。
  `rescued_bytes`、`surgical_recovered_bytes`、`inline_surgical_recovered_bytes`
  独立记账、互不包含；HTML / Markdown 底部“统计口径”一节与 JSON 的
  `recovery_accounting` 都给出三者差异说明。
- **受影响文件 Top**：按坏块字节排序，给出每个文件的坏块字节与占比。
- **镜像完整度**：`(健康 + 慢块 + 第二轮找回) / 目标容量`。注意：不是“数据恢复率”，
  未扫描区域也会拉低这个数；未扫描的原因会单列（跳过 / 中断 / 待补扫）。
- **边界声明**：报告底部会说明“逃逸区间是保守估计”“坏块 0 填充”“文件映射来自当前元数据”等口径，
  写文章/出报告时请一并保留。

HTML 报告完全离线，支持缩放、拖动、按路径过滤；二维视图每一行是一个文件，红色竖带是坏块穿透。

---

## 常见问题

**Q：扫描中提示“设备已断开”，按 Enter 没反应？**
A：先物理拔插，等 10~30 秒再插回；如果 Windows 没自动分配盘符，打开【磁盘管理】手动分配
（建议保持原盘符），再按 Enter。工具默认最多等 10 分钟，超时会保存断点退出，之后可用 `resume`。

**Q：为什么软复位只试一次？以前不是可以重试很多次吗？**
A：V1.0.1 起默认失败 1 次即熔断。实测 131 次软复位 0 次成功，每次白等 6 秒；继续重试只会
浪费挂机时间。想恢复旧行为用 `--reset-fail-limit 0`。

**Q：为什么默认不再执行 `mountvol /D`？**
A：它会把盘符删掉，探测从 `ACCESS_DENIED(5)` 变成 `FILE_NOT_FOUND(2)`，对濒死设备没有任何帮助。
需要时用 `--mountvol-reset` 显式开启。

**Q：镜像里坏块位置是 0，是不是数据没了？**
A：是“读不出来”，不是“原始数据就是 0”。报告里会精确记录这些区间的偏移、大小、错误码；
镜像中这些字节被填 0 只是占位，避免文件偏移错位。

**Q：任务管理器显示速度很慢，正常吗？**
A：濒死设备上 512 KB 读 0.5~1.5 秒是常态；温柔模式用 3 s 超时、0 重试、1.5 s 冷却换稳定。
速度不是目标，能持续读下去才是。

**Q：目标容量 200 GB，提示“容量较大”怎么办？**
A：本项目定位是小容量移动存储。全量镜像 200 GB 需要目标盘有 200 GB 空闲，且可能跑很久；
建议只扫描（不加 `--make-image`）或分段扫描。确实要全量时加 `--allow-large`。

**Q：提示“剩余空间不足”怎么办？**
A：镜像大小等于目标设备容量，必须放在另一块盘上，且剩余空间 ≥ 容量 + 64 MiB。
换盘，或只扫描不建镜像。

**Q：Windows SmartScreen 提示“未知发布者”？**
A：当前版本未签名。点“更多信息 → 仍要运行”。构建使用 onedir、无 UPX、带完整 PE 版本信息，
以降低误报；签名申请（SignPath OSS）仍在等待审核。

**Q：能扫 C 盘 / 系统盘吗？**
A：技术上只读打开，但本项目不面向系统盘；请优先用于可牺牲的移动存储设备。

---

## Troubleshooting（故障排查）

### 设备管理器/磁盘管理能看到，但“此电脑”没有盘符（幽灵盘符）

**症状**：设备插好后，设备管理器里能看到、磁盘管理里也能看到分区，但资源管理器没有盘符；
换 USB 口、重启程序、甚至重新插拔都没用；`mountvol` 或磁盘管理里显示旧的盘符仍被占用。

**原因**：Windows 的卷挂载点数据库/自动挂载缓存里残留了失效条目（常见于设备反复假死、
盘符被强制卸载、或 `mountvol /D` 之后）。这不是磁盘坏了，也不是文件系统坏了，而是
“盘符映射”这层状态坏了。

**一键修复（推荐）**：

1. 打开 `resilientdisk-V1.2.0-win64.zip` 的解压目录，确认
   **`fix_drive_letter.bat` 与 `resilientdisk.exe` 在同一级目录**；
2. 右键 `fix_drive_letter.bat` → **“以管理员身份运行”**（脚本会先检查权限，
   非管理员会直接提示并退出，不会执行任何清理）；
3. 脚本依次执行：
   - `mountvol /R`：清理“卷已不在系统中”的失效挂载点/注册表项；
   - `diskpart` 的 `automount disable` → `automount scrub` → `automount enable`：
     清空自动挂载缓存后重新启用自动挂载（先 disable 是为了让 scrub 能清干净）；
4. 看到“清理完成”后，**拔下设备、等 10~30 秒再插入**；
5. 如果仍然没有盘符：
   `Win+X → 设备管理器 → 查看 → 显示隐藏的设备`，
   右键灰色（半透明）的“磁盘驱动器 / 便携设备”项 → **卸载设备**，再重新插拔。

**安全模式自动清理（V1.1.0）**：如果在安全模式下运行扫描，软复位失败、降级人工
拔插之前，工具会**自动执行一次 `mountvol /R`**（只清理已不存在卷的挂载点，
不会删现存盘符）。正常模式不会自动执行；需要时加 `--mountvol-scrub`
（同样要求管理员，每次运行最多一次），或直接双击 `fix_drive_letter.bat`。

**手动命令（高级用户）**（管理员 PowerShell / CMD）：

```bat
mountvol /R
(echo automount disable & echo automount scrub & echo automount enable & echo exit) | diskpart
```

> 注意：`fix_drive_letter.bat` 只清理 Windows 的**挂载点与自动挂载缓存**，
> 不会格式化磁盘、不会写入或修复源设备数据，源设备访问仍然是只读的。
> 如果清理后设备依旧时有时无，说明问题在硬件/主控（供电、线缆、接口），
> 请换后置 USB 口或更换设备；本脚本不能修复物理损坏。

---

## 支持的文件系统

| 文件系统 | 能力 | 限制 |
|---|---|---|
| NTFS | MFT、Runlist、`$Bitmap`、长文件名、删除记录计数 | 不解析 `$ATTRIBUTE_LIST` 扩展记录；不处理压缩文件与受保护的 EFS 卷；BitLocker 显示为未知 |
| FAT32 | 引导扇区、FAT 链、目录项、长文件名 | 不校验 LFN 校验和；超大 FAT 分页缓存 |
| exFAT | 引导扇区、目录项组、NoFatChain/簇链 | 基础映射，不做校验和验证 |
| 其他 | 降级为纯扇区扫描 | 无文件归属，仍可定位坏块 |

- 建议先用 `--plan-only` 评估文件映射规模（`--max-files` 可限制）。
- 4Kn 设备代码已覆盖对齐与两种几何布局，但未在真实 4Kn 硬件上实测。

---

## V1.2.0 变更

- **inline surgical（默认关闭）**：`scan --inline-surgical` 在 512K 读取失败且
  三态健康检查确认设备在线时，仅对当前失败块临时降级 4K 重读；读出的 4K 写入镜像、
  计入 `inline_surgical_recovered_bytes`，读不出的 4K 记精确坏块；处理完当前块
  **立刻回到 512K 步长**。保护：`--inline-surgical-max-bytes`（默认 1M）、
  `--inline-surgical-escape-after`（默认 8 块后强制逃逸入 Pass 2）、
  `--inline-surgical-fail-stop`（默认单块 16 个连续 4K 失败提前终止）。支持
  `--inline-surgical-pause-every/seconds`（默认 0/0.5s，计入
  `inline_surgical_cooldown_s`、不计入 `io_elapsed_s`）。4K 降级中途掉盘保存
  “当前块 + 当前 4K 子偏移”，续传从当前 4K 继续；
- **新增 `verify` 子命令**：只读镜像文件，计算 SHA-256、抽检 BPB/FAT/MFT 等
  元数据偏移、抽检“先判坏后找回”的 4K 区间非全零，输出 Markdown/JSON 并写入
  `scans.verify_json`；`--image` / `--output` / `--sample-count`；
- **三类找回统计口径统一**：`rescued_bytes`（Pass 2 补扫）、
  `surgical_recovered_bytes`（显式 surgical）、
  `inline_surgical_recovered_bytes`（V1.2.0 内联降级）独立记账；
  `深度找回合计 = 三者之和`；HTML 增加内联找回卡片（为 0 隐藏），
  HTML/Markdown 增加“统计口径”一节，JSON `recovery_accounting` 同步更新；
- **实测依据**：scan #2 的 512K 判 235.4 MB 不可读，4K 精读后只剩 768 KB 真坏块
  （找回率约 99.7%，受影响文件 26/62 → 9/62）。新增 `--inline-surgical` 让新用户
  “一次 scan 就得到 4K 精度坏块表”；
- 新增 `tests/test_inline_surgical.py`、`tests/test_verify.py`，全量测试
  **269 项通过**。

## V1.1.1 变更

- **surgical 续传进度口径修复**：续传时百分比/累计按累计口径显示，`本次` 单独列出；
  均速与 ETA 仍按本次会话计算并在终端/日志注明；每次掉盘保存断点与 `[END]`
  日志记录 `surgical_cumulative_done` / `surgical_cumulative_recovered` /
  `surgical_cumulative_bad`；
- **surgical 主动冷却**：新增 `--surgical-pause-every <N>`（默认 0 不启用）与
  `--surgical-pause-seconds <S>`（默认 2.0）；每成功读取 N 个块后主动暂停 S 秒，
  暂停时间计入冷却、不计入 IO 耗时（`surgical_io_elapsed_s`）。濒死设备建议
  `--surgical-pause-every 64 --surgical-pause-seconds 1.0`；
- **报告口径清晰化**：HTML 顶部卡片合并为 `深度找回合计`（子项 `补扫 X / 定点 Y`）；
  “坏块/慢块区域”表上方说明 4K 回扫后区域数上升属正常现象；Markdown / JSON
  明确区分 `rescued_bytes`（Pass 2 自动补扫）与 `surgical_recovered_bytes`
  （显式 surgical 4K 定点回扫），两者独立记账；
- **surgical 按范围/文件过滤**：新增 `--offset-start` / `--offset-end` / `--file`；
  过滤后只把命中的坏块纳入重建的 `surgical_queue`，带过滤扫完后再执行不带过滤的
  `surgical <id>` 即可继续扫剩下的坏块；
- 新增测试覆盖以上行为，全量测试 **248 项通过**。

## V1.1.0 变更

- **新增 `surgical` 子命令（4K 极限定点回扫）**：只重读已知坏块区间，4K 一步，
  读出的数据写回 `.img`，并把 `bad_blocks` 里确认可读的片段裁剪掉；支持断点续传，
  报告新增“定点找回（4K 手术）”统计。内部复用 `Win32Reader`，不会出现
  `Errno 22` 卡死；
- **修复“逃逸逻辑失效 / Pass 2 没跑起来”**：连续失败达到阈值后强制健康检查，
  **盘符在且 LBA 0 可读 = 设备在线** → 判定物理坏区，立刻 4MB/8MB 逃逸并把区间
  交给 Pass 2，不再误熔断；只有设备真的离线（盘符消失 / LBA 0 不可读）才熔断。
  新增 `--forced-escape-step`（默认 4M，可设 8M）；
- **修复盘符漂移导致续传失败**：拔插后 Windows 把 E: 改成 F: 时，`resume` 与自动
  重连会按健康插入时捕获的 **InstanceID / USB 序列号 / 卷序列号** 重新定位设备，
  自动切换到新盘符并写回数据库；多个候选时拒绝猜测，交回人工确认；
- **幽灵盘符清理增强**：安全模式下软复位失败会自动执行 `mountvol /R`；正常模式
  新增 `--mountvol-scrub` 手动开关（每次运行最多一次）；
- **README 最佳实践写死三条**：不支持大容量硬盘全量镜像（>128 GB 会警告）；
  全量镜像旨在保留底层结构属性；绝对禁止使用扩展坞 / USB Hub。

## V1.0.1 变更

- **软复位快速熔断**：默认 `--auto-reset-attempts 1` + `--reset-fail-limit 1`，
  第一次软复位失败后本次运行不再自动复位，直接转人工拔插；
- **默认关闭 `mountvol /D`**：不再主动删除盘符；需要时 `--mountvol-reset`；
- **人工拔插提示加入【磁盘管理】说明**：拔插后没有盘符时，明确告诉用户如何手动分配；
- **大容量防呆**：目标 >128 GB 时红色警告并询问，非交互环境默认拒绝（`--allow-large` 放行）；
- **镜像空间预检更严格**：剩余空间 < 容量 + 64 MiB 直接拒绝，不创建半截镜像；
- **幽灵盘符一键修复**：发布包内新增 `fix_drive_letter.bat`（与 exe 同级），
  一键执行 `mountvol /R` + `diskpart automount scrub`；软复位失败转人工时会绿色提示；
- 新增 15 项回归测试，总计 **186 项**。

实测数据与复盘见 [`docs/FIELD-TEST-2026-12-11.md`](docs/FIELD-TEST-2026-12-11.md)。

---

## 开发、测试与构建

```powershell
# 全量测试（269 项）
python -m unittest discover -s tests -t tests -v

# 构建 Windows onedir 包（输出 dist\resilientdisk\）
.\build_exe.bat

# 打包发布 zip
Compress-Archive -Path dist\resilientdisk\* `
  -DestinationPath dist\resilientdisk-V1.2.0-win64.zip
Get-FileHash dist\resilientdisk-V1.2.0-win64.zip -Algorithm SHA256
```

- 架构、数据表、底层 API 踩坑记录、软复位原理与历史修复，统一放在
  [`docs/DEVLOG.md`](docs/DEVLOG.md)；
- 构建参数固定为 `--onedir --noupx --version-file version_info.txt`，
  避免单文件自解压与压缩壳带来的杀软误报。

---

## 安全与合规

- 仅用于你拥有或获得授权的设备；
- 只读访问，不修改系统设置，也不访问你无权访问的数据；
- 不联网、不上传、不常驻、不开机自启；
- 设备访问全程只读；唯一允许的“写”是镜像文件、报告/日志、设备复位命令、
  以及可选的 `mountvol /D`（只删挂载点，不写设备数据）；
- MIT License，见 [LICENSE](LICENSE)。

---

*ResilientDisk 是“抢救工具”，不是“数据恢复软件”。它不能保证把坏块变好，但能保证：
在设备彻底死掉之前，把还能读到的字节按原位置、可复现地保存下来，并诚实地标注哪里没读到。*
