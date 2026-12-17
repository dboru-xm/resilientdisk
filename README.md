# ResilientDisk

**Read-only gentle imaging for small, dying removable drives on Windows.**  
当前版本：**V1.5.0**（P2：ParameterSpec 参数目录 + 可选 JSON 配置文件 + `custom_presets`/`extends` + `--preset`；
另含 V1.4.1 `verify 1` 补验记录；不传 `--config`/`--preset` 时行为与 V1.4.1 完全一致，
scan/check 状态机、DB schema、报告 JSON 字段不变。V1.4.1 真机全量温柔抢救镜像完成）

ResilientDisk 是一个**只读**的“体检 + 温柔抢救 + 全量镜像”工具，专为**小容量移动存储设备**
设计：TF / microSD 卡、U 盘、录音笔、行车记录设备、运动相机 / 随身记录设备、老式 MP3 / 相机卡。

它不修盘、不写源设备、不做数据恢复魔法。**设备还能正常读时，用体检模式只读扫一遍看健康度；
已经掉盘/濒死时，用温柔抢救模式在一次次掉盘的过程中尽可能把能读到的字节按原位置存进全量镜像。**
两种模式都会告诉你哪里读不出来、哪些文件受影响。

> 全量镜像不是“复制粘贴”。复制粘贴只保留“能读出来的文件内容”，会丢掉时间戳、目录项、
> 文件碎片、未分配空间和坏块位置；镜像保留的是**原始结构属性**（底层文件系统结构 + 时间戳 +
> 原始字节布局），可以离线反复分析，不再消耗濒死设备。

---

## 目录

- [两类用法：体检 vs 抢救](#两类用法体检-vs-抢救)
- [它适合谁 / 不适合谁](#它适合谁--不适合谁)
- [为什么是“全量镜像”](#为什么是全量镜像)
- [核心能力](#核心能力)
- [5 分钟上手](#5-分钟上手)
- [GUI 向导（V1.3.0 默认入口）](#gui-向导v130-默认入口)
- [模式预设（CLI 与 GUI 共用）](#模式预设cli-与-gui-共用)
- [只读体检 check（V1.3.0）](#只读体检-checkv130)
- [U 盘弹“是否扫描修复”时怎么办](#u-盘弹是否扫描修复时怎么办)
- [resume 无需记住 scan_id（V1.3.0）](#resume-无需记住-scan_idv130)
- [最佳实践（强烈建议先读）](#最佳实践强烈建议先读)
- [掉盘时会发生什么](#掉盘时会发生什么)
- [输出与目录](#输出与目录)
- [常用参数](#常用参数)
- [参数目录与可选 JSON 配置（V1.5.0）](#参数目录与可选-json-配置v150)
- [4K 定点回扫（surgical，V1.1.0）](#4k-定点回扫surgicalv110)
- [512K vs 4K：为什么大块读取会连坐误判](#512k-vs-4k为什么大块读取会连坐误判)
- [verify 镜像完整性自检（V1.2.0）](#verify-镜像完整性自检v120)
- [报告怎么看](#报告怎么看)
- [常见问题](#常见问题)
- [Troubleshooting（故障排查）](#troubleshooting故障排查)
- [支持的文件系统](#支持的文件系统)
- [边界与忠告](#边界与忠告)
- [V1.4.1 变更](#v141-变更)
- [V1.4.0 变更](#v140-变更)
- [V1.3.4 变更](#v134-变更)
- [V1.3.3 变更](#v133-变更)
- [V1.3.2 变更](#v132-变更)
- [V1.3.1 变更](#v131-变更)
- [V1.3.0 变更](#v130-变更)
- [V1.2.0 变更](#v120-变更)
- [V1.0.1 变更](#v101-变更)
- [开发、测试与构建](#开发测试与构建)
- [安全与合规](#安全与合规)

---

## 两类用法：体检 vs 抢救

| | **体检模式（日常健康检查）** | **抢救模式（已经掉盘/濒死）** |
|---|---|---|
| 什么时候用 | 日常检查、二手验货、U 盘弹出“是否扫描修复”后想先确认健康度、拷贝文件偶发变慢时 | 设备已经识别不稳定、一拷贝就掉盘、盘符反复消失，想趁彻底坏掉前保住数据 |
| 入口 | `resilientdisk` GUI 选“快速体检/标准体检”，或 `resilientdisk check E:`（`--quick` 快速） | GUI 选“温柔抢救/极慢抢救”，或 `resilientdisk scan --gentle --make-image PATH` |
| 做什么 | **只读扫一遍**：给出健康率/慢块率/坏块率、三档结论、Top 5 受影响文件和下一步建议 | 分块温柔读取、超时/冷却/掉盘续传，把能读到的原始字节写进 `.img`，再做报告 |
| 镜像默认 | **不建镜像**（可勾选“同时创建磁盘镜像”或 `--create-image PATH`） | **默认建镜像且不可取消**（GUI）；CLI 显式 `--make-image PATH`，`--no-image` 可关闭 |
| 会不会跑后续恢复阶段 | **不会**：不跑 Pass 2、不跑 inline surgical、不跑 surgical | 可配置 Pass 2 / inline surgical 等抢救阶段 |
| 对源设备 | 只读，不写入、不修复 | 只读，不写入、不修复 |

> 一句话：**先体检，后抢救。** 设备还能正常读时先做 `check`，别急着格式化或 `chkdsk /f`；
> 体检提示“建议尽快备份”且设备不稳定时，再按抢救流程做镜像。

---

## 它适合谁 / 不适合谁

| 适合 | 不适合 |
|---|---|
| 插上能识别、可能一拷贝就掉盘的 TF / SD / U 盘（先 `check` 判断健康度） | 内置 SATA / NVMe 系统盘（请用专业工具） |
| 录音笔、行车记录设备、运动相机 / 随身记录设备 | 硬件 RAID、服务器存储 |
| 文件系统还在、但主控随时会挂的小容量设备 | 需要“修复坏道 / 重映射 / 恢复删除文件”的场景 |
| 想先做只读镜像、再慢慢做复核 / 分析 | **大容量移动硬盘的全量镜像：本工具不支持，>128 GB 会被红色警告并默认拒绝** |

**定位一句话：小容量移动存储的只读体检与温柔抢救。** 健康时先体检确认；
濒死时争取“在设备彻底死掉之前，把能拿的数据按原样拿下来”；不是速度，也不是“修复”。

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
| **只读体检（V1.3.0）** | `check` / GUI 快速/标准体检，单遍扫描给出健康率、慢块率、坏块率与三档结论 |
| **模式预设与 GUI 向导（V1.3.0）** | 5 档预设 CLI/GUI 共用；默认 Tkinter GUI，无 tkinter 回退文本向导，CLI 全保留 |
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

1. 从 Releases 下载 `resilientdisk-V1.4.1-win64.zip`，解压到**非源盘可写**目录
   （zip 内 `fix_drive_letter.bat` 与 `resilientdisk.exe` 同级，用于幽灵盘符一键修复）。
2. 右键 `resilientdisk.exe` → **以管理员身份运行**（读取卷/物理磁盘需要提升权限）。
3. 无参数运行默认进入 **Tkinter GUI 向导**：先在设备下拉框选卷，再选 5 档模式之一；
   体检模式默认不建镜像，可勾选“同时创建磁盘镜像”；抢救模式默认勾选且不可取消。
4. 点“开始”后显示简易进度窗口；完成后自动打开报告目录。
   体检报告在 `ResilientDisk_Reports/check_<时间戳>/`；抢救报告在 `scan_<时间戳>/`。

```powershell
# 也可以直接用命令
.\resilientdisk.exe doctor
.\resilientdisk.exe volumes
.\resilientdisk.exe check E:                         # 只读标准体检（不建镜像）
.\resilientdisk.exe check E: --quick                 # 快速体检
.\resilientdisk.exe check E: --create-image D:\rescue\E.img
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
# 1. 先只读体检（日常/U盘提示扫描修复时；不写盘、不建镜像）
python -m resilientdisk check E:

# 2. 只打印计划，确认要扫的范围
python -m resilientdisk scan --volume G --plan-only

# 3. 确实需要抢救时：全量温柔镜像（推荐）
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img

# 4. 掉盘后：按提示物理拔插（必要时去磁盘管理分配盘符），然后续传
#    不用记 scan_id：直接恢复最近一次未完成扫描
python -m resilientdisk resume --latest
#    或交互选择；也可继续用旧的 `resume <id>`
python -m resilientdisk resume

# 5. 生成报告 / 可视化
python -m resilientdisk report 1 --format html,json,csv,md
python -m resilientdisk visualize 1

# 5.5 镜像完整性自检（只读镜像文件，不打开物理设备）
python -m resilientdisk verify 1

# 6. 看文件级影响与坏块聚类
python -m resilientdisk files 1 --limit 100
python -m resilientdisk cluster 1 --gap 1M
```

> `--plan-only` 不读数据、不创建镜像，适合先确认“要扫 14.9 GB 还是只扫有文件的 3.2 GB”。

---

## GUI 向导（V1.3.0 默认入口）

运行 `resilientdisk`（无参数）或双击 `resilientdisk.exe` 默认打开**朴素的 Tkinter GUI 向导**：

1. **数据目录（V1.4.1）**：显示当前 `<data_root>`（默认冻结版 exe 同目录 / 源码运行 CWD /
   `RESILIENTDISK_DATA`），也可直接编辑；「选择…」打开系统目录对话框（可在对话框里新建文件夹），
   「新建…」输入完整路径后自动创建并检查可写。数据目录不能位于所选源盘上；DB/计划/报告/镜像/日志
   统一写到该目录，并通过 `--data-dir` 传给开始/恢复任务；
2. **设备下拉框**：列出系统当前所有有容量的卷，显示盘符、文件系统、容量与标签；
3. **模式单选**：快速体检 / 标准体检 / 保守扫描 / 温柔抢救 / 极慢抢救（4K 起步）；
4. **“同时创建磁盘镜像”复选框**：
   - 两个体检模式：默认不勾，可手动勾选；
   - 保守扫描：默认不勾，可选；
   - 两个抢救模式：默认勾选且**不可取消**（否则就失去抢救保留原始字节的意义）；
5. **镜像路径输入框**：勾选后可用；默认随所选数据目录变化为
   `<data_root>\ResilientDisk_Images\rescue_<时间戳>.img`（与 CLI 共用 `PathResolver`；拒绝保存到源盘）；
6. **底部按钮**：开始 / 恢复上次 / 高级参数（折叠面板）/ 退出；
   “高级参数”显示当前模式对应参数与等价 CLI 命令，完整调参仍走 CLI；
7. 点“开始”显示简易进度窗口（运行指示，不联机更新、不常驻）；完成后**自动打开报告目录**。
   “恢复上次”等价于 `resume --latest`。

- GUI 与 CLI 共用同一份模式预设（`resilientdisk/presets.py`），GUI 最终只是拼出并调用原 CLI 参数，
  不另写一套扫描逻辑；**CLI 全部命令/参数保留**。
- 无 tkinter 环境（极少数精简 Python）或 Tk 无法初始化时，默认入口自动回退到原文本向导；
  也可显式运行 `resilientdisk wizard`。
- GUI 不联网、不写源设备、扫描结束后即退出；打包仍是 onedir，tkinter 为标准库，无新增第三方依赖。

---

## 模式预设（CLI 与 GUI 共用）

| 模式 | 等价参数 | 块大小 | 超时 | 慢块阈值 | 冷却 | 镜像默认 |
|---|---|---:|---:|---:|---:|---|
| 快速体检 | `check --quick` | 1M | 10s | 500ms | 0 | 否 |
| 标准体检 | `check` | 512K | 10s | 1000ms | 0 | 否 |
| 保守扫描 | `scan --conservative` | 64K | 10s | 1500ms | 1s | 可选（默认否） |
| 温柔抢救 | `scan --gentle --inline-surgical --final-surgical --make-image` | 512K | 3s | 1500ms | 1.5s | 是 |
| 极慢抢救（4K 起步） | `scan --gentle --block-size 4K --final-surgical --make-image` | 4K | 3s | 1500ms | 1.5s | 是 |

```powershell
python -m resilientdisk check E:                         # 标准体检
python -m resilientdisk check E: --quick                 # 快速体检
python -m resilientdisk scan --volume E --conservative   # 64K 保守扫描，不建镜像
python -m resilientdisk scan --volume E --gentle --make-image D:\rescue\E.img
python -m resilientdisk scan --volume E --gentle --block-size 4K --make-image D:\rescue\E.img
```

- `check` 默认**不建镜像**，`--create-image <PATH>`（别名 `--make-image`）可边体检边建镜像；
  体检的块大小/超时/慢块阈值/冷却也可显式覆盖（例如 `--slow-ms 800`）。
- 抢救思路（`--gentle` / `--make-image`）会走温柔参数；GUI 的抢救模式强制带镜像路径。
  `scan --no-image` 与 `--make-image` 同时给出时以 `--no-image` 为准（不创建镜像）。
- 显式给出的 `--block-size / --timeout / --slow-ms / --cooldown / --retries` 覆盖预设默认值。
  模式预设只定义 V1.3.0 体检/日常扫描入口，不改变未指定预设时的旧 `scan` 默认行为。

**V1.3.1：抢救预设的两段式 4K 回收**：实际 4K 回扫证明“温柔抢救”跑完 Pass 2 后，
第一轮 512K 失败块内仍可能藏着可读的 4K 页。因此 GUI 的两个抢救预设现在会自动：

1. 用 `--inline-surgical` 在 512K 失败且设备在线时当场降级 4K（每成功 64 块暂停 0.5s）；
2. 扫描/Pass 2 结束后用 `--final-surgical` 对残余 `bad_blocks` 自动再跑一次 4K 确认
   （每成功 64 块暂停 1.0s），找回字节记入 `surgical_*`，与 Pass 2、inline 独立记账。

这两个行为只绑定到**新抢救预设/显式开关**；旧的
`scan --gentle --make-image PATH` 默认仍是内联不到 4K、结束后不自动追加 surgical。
`--final-surgical` 必须与 `--make-image` 同用；中途掉盘/中断后可直接重跑 `resume <id>`
（完成扫描后继续残余 4K 队列）或 `surgical <id>`（直接续跑 4K 队列），无 DB schema 变更。

> **极端濒死设备注意**：inline 4K 在 4K 读取失败时会复用健康检查链路（确认设备在线才记为坏块）。
> **V1.3.2 已调整**：inline 块内坏 4K 不再每个都强制健康检查，改为 `lost_after` 连续失败阈值 +
> `health_min_interval_s` 节流；首次判离线后隔 0.5s 复测最多 2 次，全部失败才判离线；日志会分别打印
> CHECK_VERIFY 与 LBA 0 的错误码/原因，并明确区分“盘符消失”与“盘符仍在但 IO 探活失败”。
> 极端设备仍可能触发软复位：`pnputil` 返回 50/3010 时需要手动拔插或重启 Windows。
> 若不想承担额外复位尝试，请用旧命令 `scan --gentle --make-image PATH`
> （不带 `--inline-surgical --final-surgical`），或等设备恢复后手动 `surgical <id>`。
> `--final-surgical` 只在首轮扫描与 Pass 2 都完成后才会启动，中途掉盘时不会执行到；
> 此时先 `resume <id>`（或设备恢复后 `surgical <id>` 续跑 4K 队列）。

---

## 只读体检 check（V1.3.0）

```powershell
resilientdisk check E:                                  # 标准体检（512K / 10s / 1000ms 慢块阈值）
resilientdisk check E: --quick                          # 快速体检（1M / 10s / 500ms 慢块阈值）
resilientdisk check E: --create-image D:\rescue\E.img   # 体检时同时建镜像
resilientdisk check E: --help
```

- 复用只读扫描引擎**只扫一遍**，**固定不运行 Pass 2、inline surgical、surgical**，也不使用历史坏块黑名单跳过文件；
  不执行任何修复或写盘，镜像（若勾选）是唯一额外写入的普通文件。
- 输出**简化体检报告**，默认写入 `ResilientDisk_Reports/check_<时间戳>/`：
  - `check-<scan_id>-report.md`（人读）
  - `check-<scan_id>-report.json`（机器读）
  - 不生成 `report.html`、完整 scan CSV/JSON/MD。
- 报告内容：**健康率 / 慢块率 / 坏块率（已验证）**、三档结论、
  **Top 5 受影响文件**（坏块 + 慢块命中字节排序）、建议下一步。
  V1.3.3 起，比例分母是**已验证已检查字节**（健康 + 慢块 + 已验证坏块）；
  逃逸跳过、未逐 4K 验证的字节单列为 `escaped_unverified_bytes`，**不计入坏块率，
  也不是已确认坏块**。未完成（设备掉线/暂停/中止）时结论为“无法判断”，不会以健康收尾。

| 结论 | 判定（体检完成后） | 建议下一步 |
|---|---|---|
| **健康** | 无坏块且慢块率 **< 0.1%** | 继续使用，保留备份并定期体检 |
| **注意** | 无坏块且慢块率 **0.1% ~ 1%**（含边界） | 先备份重要数据、考虑换盘；如需保留原始结构可用温柔抢救做镜像 |
| **建议尽快备份** | **有坏块**，或慢块率 **> 1%** | 立即停止写入源设备，尽快备份并换盘；用温柔抢救做镜像 |

> 慢块是“读出来了但慢”，不是坏块；比例阈值针对已检查字节。体检只做一遍粗粒度判断，
> 不能替代抢救镜像，也不是“数据恢复率”的承诺。若体检中途掉盘/被中断，报告会标注未完整完成，
> 可用 `resume --latest` 继续。

> **V1.3.3 已修复（已在 H: 真机复测通过，2026-12-17）**：V1.3.2 的 `check` 模式遇到坏块后触发逃逸时，
> 若逃逸探测快速失败且健康检查被 `health_min_interval_s` 节流吞掉，会把后续大段未逐块验证的区间计入
> “坏块”并以 `done` 结束。2026-12-16 真机 `check #9` 现场：约 8.07 GB 后设备连续返回
> `ERROR_MEDIA_CHANGED(1110)`，报告把后 20.8 GB 全标成坏块（实际只验证到 8.68 GB 附近，后 22.3 GB
> 是未验证的逃逸区间）。V1.3.3 起：新的连续失败串跨过 `lost_after` 阈值必须真实健康检查（不受节流
> 吞掉）；逃逸探测全失败、记录区间前再做一次最终健康确认；离线则 `device_lost`、退出 3，不再把尾部
> 记成坏块；在线逃逸仍正常进入 Pass 2。体检报告同时单列逃逸未验证字节，未完成结论为“无法判断”。
> 该问题复盘见 `docs/HANDOFF_NEXT_SESSION.md`。2026-12-17 在 H:（NTFS 28.9 GB）真机复测通过：
> 标准体检健康率 99.981%、快速体检健康率 99.964%；在线逃逸 11/9 次、离线 0 次，未触发离线熔断，
> 未再现“坏块后大段误判”。H: 镜像尚未跑完，不宣称镜像真机通过。

---

## U 盘弹“是否扫描修复”时怎么办

Windows 插入 U 盘/SD 卡后弹“**是否扫描并修复此驱动器**”时，**不要急着点“扫描并修复”，
尤其不要运行 `chkdsk /f` / `chkdsk /r`**：这类修复会写盘、改文件系统元数据，可能让本可读的数据更难找回。

正确顺序：

1. 先取消/关闭修复提示，**不要格式化、不要写盘**；把重要数据先复制到另一块健康磁盘（若复制中掉盘，直接停止并转抢救流程）。
2. 以管理员身份运行：`resilientdisk check E:`（把 `E:` 换成你的盘符；时间紧可用 `check E: --quick`）。
   也可直接无参数打开 GUI，在下拉框选 U 盘后选“快速体检/标准体检”。
3. 看体检结论：
   - **健康**：无坏块、慢块率 < 0.1%，可继续使用并定期复查，重要数据照常备份；
   - **注意**：无坏块但出现慢块（0.1%~1%），先备份再考虑换盘，不要再反复写盘“测试”；
   - **建议尽快备份**：有坏块或慢块率 > 1%，立即备份能读出的数据并换盘；设备不稳定时用
     `scan --gentle --make-image D:\rescue\E.img` 或 GUI“温柔抢救”保留原始镜像。
4. 体检报告只读、单遍、不改盘；`check` 默认不建镜像，需要同时留镜像就勾选 GUI 的
   “同时创建磁盘镜像”或加 `--create-image D:\rescue\E.img`。

> 为什么不用 `chkdsk /f`：它面向“文件系统逻辑错误”，而本项目针对的是读取慢/掉盘/介质坏块；
> 写盘修复可能雪上加霜。只读体检先判断健康度，再决定是否进入温柔抢救。

---

## resume 无需记住 scan_id（V1.3.0）

```powershell
resilientdisk resume                 # 列出所有未完成扫描，交互选定序号续传
resilientdisk resume --latest        # 直接续传最近一次未完成扫描（最后活动时间最新）
resilientdisk resume 12              # 原行为完全不变
```

- `resume` 无参数会列出 `paused / device_lost / running` 的未完成扫描：
  **scan_id、目标盘、文件系统、进度、最后活动时间、是否已建镜像**，再输入序号选择。
- 非 TTY 环境（管道/脚本）不能交互选择：会报错并提示改用 `resume <id>` 或 `resume --latest`（退出码 2）。
- `--latest` 只考虑未完成扫描，已完成扫描不参与；按最后活动时间（`updated_at`）倒序、同时间按 ID 倒序。
- 没有未完成扫描时返回 0 并提示“无需续传”；`--latest` 与 `<id>` 同时给出返回 2。
- 旧数据库、旧扫描记录、旧 `resume <id>` 行为全部兼容，无 DB schema 变更。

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
9. **数据根目录不要放在源盘上**（默认冻结版在 exe 同目录、源码运行在 CWD；请把 exe/工作目录放在
   非源盘，或用 `--data-dir PATH` / `RESILIENTDISK_DATA` 指定）。目录不可写时工具会**退出码 2**并提示
   `请用 --data-dir 指定可写目录`，**不会**静默回退 `%LOCALAPPDATA%`；镜像/报告写回源卷的防呆仍保留。
10. **保留整个数据根目录**：`<data_root>/` 下的 `resilientdisk.db`、`scans/`、`ResilientDisk_Reports/`、
    `ResilientDisk_Images/` 与 `logs/` 一起拷贝 = 完整证据（计划、报告、镜像、数据库、日志）。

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

V1.4.0 起所有默认路径来自同一个 `PathResolver`，统一到可指定的数据根目录
`<data_root>`（冻结版默认 = exe 同目录；源码运行默认 = CWD）：

```text
<data_root>\
  resilientdisk.db                 扫描记录、坏块/慢块、文件映射、断点、设备绑定
  scans\<id>\plan.jsonl            扫描计划（续传依赖）
  ResilientDisk_Images\            GUI/向导/surgical 的默认镜像目录
  logs\                            结构化运行日志
  ResilientDisk_Reports\scan_<时间戳>\
    report.html                    自包含可视化（离线可开）
    scan-<id>-report.json          完整数据
    scan-<id>-report.md            Markdown 报告
    scan-<id>-bad_blocks.csv       坏块逐条
    scan-<id>-clusters.csv         坏块聚类
    scan-<id>-files.csv            文件级影响
  ResilientDisk_Reports\check_<时间戳>\   （V1.3.0 check 体检，默认）
    check-<scan_id>-report.md      简化体检报告（三档结论 / Top 5 / 下一步）
    check-<scan_id>-report.json    简化体检结构化数据
  logs\resilientdisk_<YYYYmmdd_HHMMSS>.log   结构化运行日志
```

- **根目录优先级**：CLI `--data-dir PATH` > 环境变量 `RESILIENTDISK_DATA` > 默认。
  默认：**冻结 exe** 为 `Path(sys.executable).resolve().parent`（exe 同目录）；**源码运行**为
  当前工作目录 CWD（旧版源码运行的 DB 在 `%LOCALAPPDATA%\ResilientDisk`，报告/镜像/日志在
  CWD，属混合布局；V1.4.0 起统一到 CWD）。
- **兼容覆盖**：`--db PATH` 只覆盖数据库文件（其父目录沿用原语义作为 `data_dir` / `scans`
  目录）；`--output-dir` / `--out` 只覆盖单次报告目录；`RESILIENTDISK_LOG_DIR` 只覆盖日志目录。
- **只读/无写权限根目录**：在做任何扫描/写入前尽早检测并**退出码 2**，提示
  `请用 --data-dir 指定可写目录`；不静默回退 `%LOCALAPPDATA%`。`--version/--help` 不写文件、
  不要求可写目录。
- **旧 AppData DB 不自动迁移**：旧 `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 不会成为
  默认，也不会被自动读取/合并；新位置无 DB 而旧库存在时会打印一次明确提示。可用
  `--data-dir`、`RESILIENTDISK_DATA` 或 `--db` 显式指向旧目录（旧 DB schema 原样可读）。
- 报告目录在创建扫描时写入数据库，`resume` / `report` / `visualize` 会复用，不会“续传到别处”。
- `check` 默认输出到 `check_<时间戳>/`，可用 `--output-dir` 指定；体检报告不是完整 scan 报告。
- `--output-dir` / `--out` 可指定目录，`--no-open` 关闭自动打开。
- 所有偏移都是**目标区域内的相对字节偏移**，`LBA = offset / sector_size`，便于和 `ddrescue` 等工具对照。

---

## 常用参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--data-dir <PATH>` | 冻结版 exe 同目录 / 源码运行 CWD | V1.4.0 数据根目录（DB/计划/报告/镜像/日志统一其下）；优先级 `--data-dir` > `RESILIENTDISK_DATA` > 默认 |
| `check <盘符>` | - | V1.3.0 只读体检，单遍；默认标准体检（512K/10s/1000ms） |
| `check --quick` | 关 | 快速体检（1M/10s/500ms） |
| `check --create-image <PATH>` / `--make-image` | 关 | 体检时同时建镜像（默认不建） |
| `scan --conservative` | 关 | V1.3.0 保守扫描预设：64K/10s/1500ms/1s；默认不建镜像，可配 `--make-image` |
| `scan --no-image` | 关 | 与 `--make-image` 同给时取消镜像（不写 `.img`） |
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
| `resume --latest` | - | V1.3.0 直接续传最近一次未完成扫描（忽略已完成） |

> 完整参数见 `python -m resilientdisk scan --help` / `check --help` / `resume --help`，或 exe 对应 `--help`。

---

## 参数目录与可选 JSON 配置（V1.5.0）

> 状态：自 **V1.5.0** 起包含（已打包 `dist/resilientdisk-V1.5.0-win64.zip` 并发布 tag `v1.5.0`；
> 对应 `--version` 输出 `ResilientDisk 1.5.0`）。完整自动生成的参数目录见
> [`docs/PARAMETERS.md`](docs/PARAMETERS.md)（由 `resilientdisk/parameters.py` 的 `render_markdown()` 生成，
> 测试校验文档与目录一致）。

- **默认零变化**：不加 `--config` 时不读取任何配置文件（不读 CWD、不读环境变量）；`scan`/`check`
  的默认值、校验文案、effective config、报告字段、DB schema、`scan.py`/`check.py` 状态机全部不变；
  golden `tests/golden/effective_config_v134.json` 逐字段不变、文件未改。`resume` 不读配置，沿用 DB 中保存的 config。
- **显式启用**：只在 `scan` / `check` 子命令上新增 `--config PATH`（JSON，`schema_version: 1`）与
  `--preset KEY`；其他命令不识别这两个参数（argparse 退出 2）。非法配置在任何目录/DB/日志写入前
  **退出 2**并报字段路径（如 `options.timeout_s: ...`、`custom_presets.my.extends: ...`）。
- **可外置白名单（首批仅 8 个数值参数）**：`block_size`、`timeout_s`、`slow_ms`、`cooldown_s`、
  `retries`、`rescan_step`、`rescan_timeout_s`、`rescan_retries`（键名是 ScanConfig 规范名；容量类可写
  JSON 整数或 `"256K"`）。`options` / `overrides` / `custom_presets[*].options` 任何位置都只能写这 8 个。
- **安全护栏仅 CLI**：有实际 CLI 参数的 `lost_after`、`escape_*`、`probe_*`、`forced_escape_step`、inline/final
  surgical 保护参数、`reset_fail_limit`、`manual_wait`、`auto_reset*`、`mountvol_*`、`allow_large`、
  `overwrite_image` 等写进配置一律退出 2，提示**“请改用 CLI 显式参数”**并附对应 CLI 参数；
  `checkpoint_s`、`health_min_interval_s` 逐个核对 argparse 后确认**没有任何 CLI 参数**，归为硬编码不变量，
  写进配置退出 2 并提示**“该参数为硬编码不变量，不可配置”**；布尔外置/反向开关（如 `--open`）本轮未做。
- **优先级**：**CLI 显式 > 配置 `options`（全局） > 配置 `overrides[选中预设]` > 选中预设 > 内置默认**。
  CLI 显式 0（如 `--retries 0`/`--cooldown 0`）也算显式，不会被配置覆盖。
- **预设权威**：`presets.py` 的 5 档官方预设仍是唯一权威，官方定义不在配置里写第二份。`--preset KEY`
  对官方预设等价于把 `ModePreset.to_cli_args()`（不含镜像路径）放在用户参数之前；`--preset` CLI 优先于配置
  `preset`。抢救预设（`gentle-rescue`/`very-slow-rescue`）仍需显式 `--make-image PATH`（`final-surgical`
  无镜像时按既有规则退出 2）；`check` 用 `--create-image/--make-image PATH`。
- **自定义预设**：`custom_presets.<key>` 必填 `command: "scan" | "check"`，可选 `extends`（官方预设或另一
  自定义预设，须同命令且不能循环）、`label`、`options`（仍只能是那 8 个白名单参数）；不得冒用官方 5 档名。
  省略 `extends` 时 `check` 以标准体检为基线、`scan` 以普通 scan 内置默认（非抢救）为基线。
- **JSON 校验**：`schema_version` 必须为整数 `1`；任意层级重复 key 拒绝（`object_pairs_hook`）；未知字段/参数、
  类型/范围、命令兼容（如 `options.rescan_step` 用于 `check`、`rescan_*` 写进 check 预设的 `overrides`）
  都按字段路径报错。相对路径本轮不涉及（无路径参数）；不引 YAML/TOML/PyYAML。

```json
{
  "schema_version": 1,
  "preset": "gentle-rescue",
  "options": { "cooldown_s": 2.0 },
  "overrides": { "gentle-rescue": { "timeout_s": 4.0 } },
  "custom_presets": {
    "my-slow-scan": {
      "label": "我的慢速扫描",
      "command": "scan",
      "extends": "gentle-rescue",
      "options": { "block_size": "256K", "retries": 1 }
    }
  }
}
```

```powershell
# 默认不加载任何配置；显式 --config 才读（相对路径按当前工作目录解析）
python -m resilientdisk scan --volume E: --make-image D:\rescue\E.img `
  --config D:\resilientdisk.json --preset my-slow-scan

# check：配置 preset/daily（extends quick-check）或 CLI --preset 覆盖
python -m resilientdisk check E: --config D:\resilientdisk.json --preset quick-check
```

> `overrides[选中预设]` 的"选中"来源：CLI `--preset` > 配置 `preset` > 传统开关推断
> （`check --quick` → quick-check，否则 standard-check；`scan --conservative` → conservative-scan）。
> 传统 `scan --gentle --inline-surgical --final-surgical --make-image` 组合**不**视为选中命名预设；
> 要使用 `overrides["gentle-rescue"]` 请加 `--preset gentle-rescue`（或在配置里写 `preset`）。
> 完整分类/范围/风险级别/文档见 [`docs/PARAMETERS.md`](docs/PARAMETERS.md)。

---

## 报告怎么看

- **体检报告（`check-*.md/.json`）**：只关注四项——健康率/慢块率/坏块率、三档结论
  （健康 / 注意 / 建议尽快备份）、Top 5 受影响文件、下一步建议；不包含完整 scan 的坏块/聚类明细。
  需要完整明细时，对同一目标跑 `scan` 抢救或检查。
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

1. 打开 `resilientdisk-V1.3.0-win64.zip` 的解压目录，确认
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

## V1.5.0 变更

- **定位：MINOR，向后兼容**——P2：`ParameterSpec` 参数目录 + 可选 JSON 配置文件（默认不加载）+ `custom_presets`/`extends`
  + `--preset KEY`。不改 `scan.py`/`check.py` 状态机、DB schema、报告 JSON 字段、GUI、resume、`presets.py`；
  golden `tests/golden/effective_config_v134.json` 逐字段不变、文件未改。
- **参数目录（`resilientdisk/parameters.py`）**：48 项 `ParameterSpec`（33 个 ScanConfig 字段 + final_surgical 三参数 +
  非 ScanConfig CLI 护栏/调优项），`exposure = config（8 项数值白名单）/ cli-only（仅 CLI）/ fixed（硬编码不变量）`；
  CLI flags 与 argparse 对齐由测试守卫；`docs/PARAMETERS.md` 自动生成（白名单、完整目录、护栏 CLI 可用性核对表、JSON 示例）。
- **可外置白名单仅 8 个**：`block_size`、`timeout_s`、`slow_ms`、`cooldown_s`、`retries`、`rescan_step`、
  `rescan_timeout_s`、`rescan_retries`；配置任何位置写入其他参数都退出 2 并报字段路径。有 CLI 参数的护栏提示
  “请改用 CLI 显式参数”；`health_min_interval_s`、`checkpoint_s` 无 CLI 参数归硬编码不变量，提示
  “该参数为硬编码不变量，不可配置”。
- **JSON 配置（`config_schema.py` + `cli_config.py`）**：`--config PATH` 仅显式传入才读取（不读 CWD/环境变量），
  只对 scan/check 生效；`schema_version=1`；任意层级重复 key、未知字段/参数、类型/范围、命令兼容、
  custom 冒用官方名、extends 引用/命令/循环均按字段路径退出 2（早于 data-dir/DB/日志创建）。
  `custom_presets.<key>` 必填 `command: scan|check`，可选 `extends`/`label`/`options`，不得冒用官方 5 档名。
- **优先级**：CLI 显式（含显式 0） > 配置 `options` > 配置 `overrides[选中预设]` > 选中预设 > 内置默认。
  CLI `--preset KEY` 优先于配置 `preset`（例如配置 `preset: quick-check` + CLI `--preset gentle-rescue` →
  最终生效 gentle-rescue）；官方 `--preset` 等价于把 `ModePreset.to_cli_args()` 的选项放在用户参数之前，
  抢救预设仍需要显式 `--make-image PATH`。
- **测试**：新增 `tests/test_v15_p2_parameters.py` 8 项、`tests/test_v15_p2_config.py` 28 项、
  `tests/test_v150_config_golden.py` 27 项 + `tests/golden/effective_config_v150.json`（16 个有效 effective config +
  11 个非法配置场景，逐字段冻结）；全量 **Ran 423 tests — OK**；冻结版冒烟 38 项全部 PASS。
- **构建产物**：`dist/resilientdisk-V1.5.0-win64.zip`，12,063,535 B，954 条目（953 文件 + 1 目录），
  SHA-256 `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8`；exe SHA-256
  `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718`，`FileVersion=1.5.0.0`。
  详见 `docs/RELEASE_NOTES_V1.5.0.md` 与 `PROGRESS.md` 零补八。
- **V1.4.1 补验（包含在本版发布说明）**：V1.4.1 发布后已用其发布 exe 对 28G 镜像执行 `verify 1` 通过——
  SHA-256 `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`、元数据 3/3、找回 4K 样本 32/32
  （全零 0），`verify_json` 已回填；v1.4.1 tag 未重打（仍 `811eddd`）。

---

## V1.4.1 变更

- **定位：GUI 最小改动**：只新增「数据根目录」选择/新建入口及源盘只读护栏；
  不改 `scan.py` 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、CLI 默认配置值/校验文案。
- **GUI 数据目录**：窗口新增数据目录输入框及「选择…」「新建…」按钮；「选择…」使用系统目录对话框
  （可在其中新建文件夹），「新建…」输入不存在的目录路径后由 `PathResolver.ensure_writable()` 自动创建
  根目录及 `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`scans/` 并检查可写；
  不可写/位于所选源盘时拒绝并提示。开始/恢复上次都通过 `--data-dir` 使用所选目录，恢复上次读取该目录的 DB。
  GUI 默认镜像/报告路径随所选数据目录变化（与 CLI 共用 `PathResolver`）。
- **安全护栏**：CLI `main()` 对 `scan/check/bind` 的卷目标在 `ensure_writable()` 之前检查：
  若 `--data-dir` 根目录位于待操作源盘上，直接退出 2 并提示改用其他磁盘的 `--data-dir`，
  不会把 DB/日志/报告/镜像写回源卷（避免 `--data-dir H:\...` 误写 H:）。
- **H: 真机实测（2026-12-17）**：用户通过 GUI「新建…」创建数据根目录 `28G`，选择 H: 温柔抢救（全量镜像）完成：
  `status=done`、耗时 427.19 s、写入镜像 **31,004,295,168 B**（= 28.9 GB）、inline 4K 找回 **6,295,552 B**、
  final 4K 找回 **356,352 B**、最终已验证坏块 **1,474,560 B**、零慢块、深度找回合计 **6,651,904 B**；
  期间 1 次掉盘（`health_offline=1`），自动软复位失败熔断 1 次后人工拔插，20:28:49 从断点恢复并完成扫描与 final 4K。
  发布时未执行 `verify`；**发布后 2026-12-17 22:31 已用 V1.4.1 发布 exe 对 28G 镜像补验 `verify 1` 并通过**
  （SHA-256 `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`、元数据 3/3、找回 4K 样本
  32/32、全零 0，`verify_json` 已回填；只读镜像文件，不打开物理设备）。详见 `docs/RELEASE_NOTES_V1.4.1.md`
  补验附注与 `PROGRESS.md` 零补七。
- **测试与产物**：新增 `tests/test_v141_gui_data_dir.py` **10 项**，全量 **360 项通过**；golden 未改；
  `dist/resilientdisk-V1.4.1-win64.zip`（12,031,701 B，SHA256
  `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8`），冻结版冒烟 21 项通过。

## V1.4.0 变更

- **定位：MINOR，向后兼容，只做两件最小变动**：
  1. **可携带数据根目录**（新增 `resilientdisk/paths.py` 的 `PathResolver` / 统一布局）；
  2. **CLI 结构最小拆分**（`cli.py` 保留兼容 façade，拆出 `cli_parser.py` / `cli_dispatch.py` /
     `cli_commands.py` / `cli_wizard.py` / `cli_support.py`；纯机械、零行为变化）。
  **不改** `scan.py` 健康判定/逃逸/熔断/4K 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、
  GUI 交互布局、CLI 默认配置值/校验文案。
- **统一数据根目录 `<data_root>`**：`resilientdisk.db`、`scans/<id>/plan.jsonl`、
  `ResilientDisk_Reports/`、`ResilientDisk_Images/`、`logs/` 均在根目录下，拷贝整个根目录 = 完整证据。
  优先级：CLI `--data-dir PATH` > `RESILIENTDISK_DATA` 环境变量 > 默认。
- **源码运行默认**：DB/报告/镜像/日志统一在**当前工作目录 CWD**（旧行为是 DB 在
  `%LOCALAPPDATA%\ResilientDisk`、报告/镜像/日志在 CWD 的混合布局）。可用 `--data-dir` /
  `RESILIENTDISK_DATA` / `--db` / `--output-dir` 覆盖；`RESILIENTDISK_LOG_DIR` 仍可只覆盖日志目录；
  `--db` 的父目录仍作为 `data_dir` / `scans` 目录。
- **冻结 exe 默认根目录 = exe 同目录**（`Path(sys.executable).resolve().parent`），不再依赖 CWD 或
  `%LOCALAPPDATA%` 可写。根目录只读/无写权限时在做任何扫描/写入前**退出码 2**，提示
  “请用 `--data-dir` 指定可写目录”，不静默回退；`--version/--help` 不写文件、不要求可写。
- **GUI 默认路径**：GUI 不改交互布局；默认镜像 `<data_root>/ResilientDisk_Images/rescue_<时间戳>.img`
  与默认报告目录 `<data_root>/ResilientDisk_Reports/...` 和 CLI 共用同一个 `PathResolver`
  （冻结版 exe 同目录；源码运行 CWD；`RESILIENTDISK_DATA` 可覆盖）。保留“不把镜像/报告写回源卷”的检查。
- **旧 `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 不会自动迁移、不会自动成为默认、不会静默合并**；
  需用 `--data-dir`、`RESILIENTDISK_DATA` 或 `--db` 显式指向旧目录（旧 DB schema 原样可读）。
  默认新位置找不到 DB 而旧 AppData DB 存在时会打印一次明确提示（`doctor` 也提示）。
- **兼容性**：旧 17 个命令、旧参数、旧 `cli.*` 名字与共享状态入口（GUI 读取 `cli._LAST_REPORT_DIR` 等）、
  旧 DB、旧报告继续兼容；`args.func` 兼容；effective config golden
  `tests/golden/effective_config_v134.json` **逐字段不变**（0 mismatch，文件未改写）。
- **测试**：新增 `tests/test_v140_paths.py` 14 项 + `tests/test_v140_cli_split.py` 8 项 =
  **22 项**；全量 **350 项通过**。V1.3.3 check 修复已在 H: 真机复测通过（2026-12-17）；
  H: 镜像尚未跑完，本版不宣称镜像真机通过。
- **不包含（留待后续版本）**：YAML 配置、ModeSpec/StageSpec 流水线、GUI 目录选择器、
  旧 AppData DB 自动迁移。
- **发布产物**：`dist/resilientdisk-V1.4.0-win64.zip`（onedir 953 文件，`FileVersion=1.4.0.0`）；
  冻结版冒烟 20 项通过；大小/SHA256 见 `docs/RELEASE_NOTES_V1.4.0.md` 与 `PROGRESS.md` 零补五。

## V1.3.4 变更

- **定位：纯护栏 + 最小试点，无 CLI 行为变化。** V1.3.4 是 V1.4.0 工程易用化重构前的
  PATCH 版本：不改命令分发、不拆 `cli.py`、不改 `scan.py` 健康判定/逃逸/熔断状态机、
  不改 GUI、不加 YAML、不改 DB schema；
- **最小试点（`resilientdisk/config_merge.py`）**：把“CLI 显式 > 预设 > 内置默认”的字段级
  合并抽成独立纯函数 `resolve_effective_config`（返回 `EffectiveConfig`，含 `ScanConfig` 与
  image/final-surgical 等有效开关），`cli._scan_config` / `cli._check_config` 只保留原校验与
  错误文案并调用它。重构前后对 26 个场景逐字段比较完全一致，CLI 行为不变；
- **参数合并 golden 快照（`tests/golden/effective_config_v134.json`）**：5 档预设
  （quick-check / standard-check / conservative-scan / gentle-rescue / very-slow-rescue）×
  常见覆盖，共 **26 个场景**：每档 `base`、`explicit_core`（block-size/timeout/slow-ms/
  cooldown/retries 显式覆盖）、`image_on`、`explicit_plus_image`；scan 预设另加
  `no_image_cancel`（make-image 与 no-image 同给）和 `inline_final_toggle`
  （inline-surgical/final-surgical）。每条快照含 argv、command、33 个 `ScanConfig` 字段、
  image_enabled/image_path/final_surgical 有效开关；后续重构必须逐字段一致；
- **CLI 行为冒烟护栏**：`--version`；check/scan/resume/surgical/verify `--help` 退出码 0；
  `scan --plan-only` 关键输出行且不创建 DB；check 对合成镜像端到端三档结论
  （健康/注意/建议尽快备份）；体检报告文件名与 JSON 关键字段；
- **check 修复复验**：用合成镜像复验 V1.3.3：在线遇到连续坏块时继续读取健康尾部、不误熔断，
  报告已验证坏块与逃逸未验证分开、坏块率不再 72% 类失真；离线正确 `device_lost`、退出 3、
  报告未完成“无法判断”；同一合成场景 check 与 scan 三档结论一致。**未发现 check 复验异常，
  本版未改 check / scan 行为**；
- **测试与版本**：新增 `tests/test_v134_config_guardrails.py`（4）、
  `tests/test_v134_cli_smoke.py`（5）、`tests/test_v134_check_reverify.py`（3），共 **12 项**；
  全量 **328 项通过**；版本 1.3.4（`FileVersion 1.3.4.0`），新增 annotated tag `v1.3.4`；
  本版仍只经过合成/单元测试，真机复测状态见 `docs/HANDOFF_NEXT_SESSION.md`。

## V1.3.3 变更

- **背景（真实 H: check #9）**：标准体检约 8.07 GB 后设备连续返回 `ERROR_MEDIA_CHANGED(1110)`；
  两次 512K 失败后进入逃逸，逃逸探测 39 ms 内 669 次快速失败。`_note_failure` 的 5 秒
  `health_min_interval_s` 节流把本应发生的掉盘健康检查吞掉，`_escape` 又忽略返回值一路加倍步长到
  区域末尾，把后 22.3 GB 未逐 4K 验证区间记成 bad，`check` 固定无 Pass 2 纠正，最终以 `done` 报告
  72.053% 坏块率——这不是真实坏块；
- **逃逸健康判定修复（`resilientdisk/scan.py`）**：新增失败串状态机。读成功清零失败串；同一串连续失败
  第一次达到 `lost_after` 时必须做真实健康检查（即使距上次检查不足 `health_min_interval_s`），
  检查在线后同一串失败内后续阈值仍按 interval 节流，避免“每个坏 4K/探针都强检”的复位风暴；
  `_escape` 在探测全失败、记录逃逸区间前再做一次最终健康确认（`force_check`，最多一次），确认离线
  即抛 `DeviceLost`：保存断点、DB `device_lost`、退出 3，不记录尾部坏块/逃逸区间。在线逃逸语义不变，
  仍记录保守区间并交 Pass 2；
- **1110 诊断与分级**：`eventlog` 增加 `1110: ERROR_MEDIA_CHANGED`；`DEVICE_HARD_WINERRORS`
  加入 1110 以触发即时健康检查，但**不**加入 `FATAL_WINERRORS`（1110 可能是瞬时媒体变化，
  只有健康检查确认离线才熔断）；
- **体检报告口径（`check.py` / `cli.py`）**：JSON 新增 `verified_bad_bytes`、
  `escaped_unverified_bytes`、`total_bad_bytes`，`rates` 同步两项；`bad_percent` 分母改为
  已验证已检查字节（健康 + 慢块 + 已验证坏块），逃逸未验证跳过字节单列且不计入坏块率。只含逃逸未验证
  区间时不再报“健康”，保守给出“建议尽快备份/复查”并标注 `verify_unverified_region`；
  Markdown/终端明确写“坏块率（已验证）”“逃逸未验证跳过”“不是已确认坏块”。未完成
  （`device_lost` / `paused` / `aborted`）时结论固定为“无法判断”，不会因只读到健康前缀而报健康。
  旧报告字段保持兼容（新增字段均有默认值口径）；无 CLI 参数变化、无 DB schema 变更；
- **测试与版本**：新增 `tests/test_v133_check_escape.py` **11 项**（跨阈值强检不被节流吞掉、
  同一失败串检查在线后仍节流、新失败串重新确认、快速失败离线逃逸熔断、1110 名称/分级、
  在线全失败逃逸 + Pass 2、体检报告已验证/未验证分离、只含逃逸不报健康、未完成无法判断、check CLI
  端到端退出 3）；全量 **316 项通过**；版本 1.3.3（`FileVersion 1.3.3.0`），新增 annotated tag
  `v1.3.3`。本版只经过合成/单元测试，真机复测前不宣称实盘通过。

## V1.3.2 变更

- **背景（真实 H: scan #8）**：整盘 31,004,295,168 B 在 414.23s 内完成，`final 4K` 跑完 19/19 任务
  确认残余坏块 1,187,840 B（inline 找回 6,938,624 B）；但日志 51 次 `[LOST]`，全部发生在 inline
  块内部，且 System 日志无 USB 断开事件。核对发现：所有 `[LOST]` 的 health 都是
  `check_verify WinError 5`、没有一次“盘符已消失”；在线时 CHECK_VERIFY 也一直失败（靠 LBA 0 读成功
  才算在线），仅单次 LBA 0 探测失败就被判离线 → `pnputil` 软复位 → 第 1 次探测就绪；
- **健康检查诊断补齐**：`HealthCheck` 新增并记录 `drive_letter`、`check_verify_winerror`、
  `check_verify_message`、`lba0_winerror`、`lba0_message`；`describe()` 分别输出两次探测的成败/错误码/
  原因，不再把“盘符仍在但 IO 探活失败”笼统写成“盘符消失或 LBA 0 不可读”；
- **CHECK_VERIFY `access=0` 回退**：`GENERIC_READ` 句柄的 `CHECK_VERIFY` 返回 `ERROR_ACCESS_DENIED(5)`
  时，改用 `access=0` 的句柄再试一次 CHECK_VERIFY（此前打开成功就 break，从不尝试 0 权限句柄）；
- **离线短退避复测**：首次 `verified + online=False` 后，隔 `OFFLINE_CONFIRM_DELAY_S=0.5s` 复测最多
  `OFFLINE_CONFIRM_RETRIES=2` 次（Ctrl+C 可打断），全部失败才判离线；ScanEngine 与 SurgicalRunner
  共用 `confirmed_health_check`，瞬时探活失败不再直接触发软复位；
- **inline 健康检查节流**：inline 块内失败的 4K 不再 `hard_immediate=True` 每个坏块都强检，
  改为 `lost_after` 连续失败阈值 + `health_min_interval_s` 节流（致命错误码仍在 `_read_block`
  中立即熔断），避免“每个坏 4K → 健康检查 → 软复位 → 重读同一块”的风暴；
- **兼容性**：无 CLI 参数变化、无 DB schema 变更；`[LOST]`/异常文案保留“疑似假死”关键字，
  新增更精确的中文原因；`HealthCheck` 新字段都有默认值，旧测试/旧调用不受影响；
- **测试与版本**：新增 `tests/test_v132_health.py` 9 项（access=0 回退、LBA0 错误/超时诊断、
  describe 区分盘符与 IO、Win32Reader 透传、瞬时离线复测恢复、持续离线复测后熔断、inline
  不再每坏 4K 强检），全量 **305 项通过**；版本 1.3.2（`FileVersion 1.3.2.0`），新增 tag `v1.3.2`；
  版本标签流程归档到 `docs/RELEASE_WORKFLOW.md`。

## V1.3.1 变更

- **抢救预设两段式 4K 回收**：GUI 的“温柔抢救”预设自动启用 `--inline-surgical`
  （512K 失败且设备在线时当场降级 4K，每成功 64 块暂停 0.5s）与 `--final-surgical`
  （首轮 + Pass 2 完成后对残余坏块自动再跑 4K 确认，每成功 64 块暂停 1.0s）；
  GUI 的“极慢抢救（4K 起步）”预设自动启用 `--final-surgical`（自身已是 4K，不启用 inline）。
  找回字节继续记入 `surgical_*`，与 Pass 2、inline 独立记账；
- **新增显式开关**：`scan --final-surgical`、`--final-surgical-pause-every`（默认 64）、
  `--final-surgical-pause-seconds`（默认 1.0）；`--final-surgical` 必须与 `--make-image` 同用。
  旧的 `scan --gentle --make-image PATH` 默认行为不变（不 inline、不自动追加 final surgical），
  体检/保守扫描预设不变；无 DB schema 变更；
- **修复真实设备 inline 永不生效的 Win32 错误码问题**：`Win32Reader.read_at` 捕获的
  `OSError(1117, ...)` 错误码在 `.errno` 而 `.winerror` 为 `None`，现归一化传入
  `ReadError.winerror`，inline 的资格判断与日志 `winerror=1117` 在真实设备上恢复；
- **真实 H: 盘源码实盘（部分验证）**：修复后 inline 已真实生效：3 次 inline 事件、找回
  **1,511,424 B（1.44 MB，369 个 4K 块）**，扫描到 8.04 GB 后设备再次掉线（CHECK_VERIFY
  WinError 5 + LBA 0 失败，pnputil 返回 50 待系统重启）；Pass 2 与自动 final 4K 阶段
  **尚未在真机上跑到**，不能视为完整实盘通过。测试目录断点 `scan_id=1` 保留，待用户
  手动拔插/重启后继续实盘；
- **风险提示**：见上方“模式预设”一节的“极端濒死设备注意”；旧命令仍可避开新增的 inline 与 final 阶段；
- 全量 **296 项测试通过**；版本号 1.3.1（`FileVersion 1.3.1.0`），新增 tag `v1.3.1`，
  原 `v1.3.0` 保持不动。

## V1.3.0 变更

- **体检 vs 抢救双模式**：新增只读体检 `check <盘符>`，单遍扫描、不跑 Pass 2 / inline surgical /
  surgical，输出简化 Markdown + JSON 到 `ResilientDisk_Reports/check_<时间戳>/`，含
  健康率/慢块率/坏块率、三档结论（健康 / 注意 / 建议尽快备份）、Top 5 受影响文件与下一步建议；
  体检默认不建镜像，`--create-image <PATH>`（别名 `--make-image`）可同时建镜像；
- **5 档模式预设 CLI 与 GUI 共用**（`resilientdisk/presets.py`）：快速体检、标准体检、
  保守扫描（新增 `scan --conservative`：64K / 10s / 1500ms / 1s）、温柔抢救、极慢抢救（4K 起步）；
  `scan --no-image` 可取消与 `--make-image` 同给的镜像；
- **`resume` 无需记 scan_id**：无参数列出所有 `paused / device_lost / running` 未完成扫描
  （scan_id、目标盘、文件系统、进度、最后活动时间、是否已建镜像）并交互选择；非 TTY 报错并提示
  `resume <id>`；`resume --latest` 直接续传最近活动时间最新的未完成扫描；旧 `resume <id>` 行为不变；
- **Tkinter GUI 向导为默认入口**：无参数运行 `resilientdisk` / 双击 exe 打开；设备下拉框、
  5 档模式单选、“同时创建磁盘镜像”复选框（体检默认不勾可勾，抢救默认勾且不可取消）、
  镜像路径输入框（默认 `ResilientDisk_Images/rescue_<时间戳>.img`）、开始/恢复上次/
  高级参数折叠面板/退出；运行时简易进度窗口，完成后自动打开报告目录；无 tkinter 自动回退文本向导，
  原文本向导保留为 `resilientdisk wizard`；打包仍 onedir、无新增第三方依赖；
- **兼容性与测试**：CLI 全部保留、旧 DB 完全可用、无 schema 变更；不改 V1.1.0 三态健康判定、
  强制逃逸、盘符纠正，不改 `surgical` / `verify`。新增 `tests/test_v130_features.py`（20 项），
  全量 **289 项通过**；版本号 1.3.0，仅新增 `v1.3.0` 标签。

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
# 全量测试（360 项）
python -m unittest discover -s tests -t tests -v

# 构建 Windows onedir 包（输出 dist\resilientdisk\）
.\build_exe.bat

# 打包发布 zip
Compress-Archive -Path dist\resilientdisk\* `
  -DestinationPath dist\resilientdisk-V1.4.1-win64.zip
Get-FileHash dist\resilientdisk-V1.4.1-win64.zip -Algorithm SHA256
```

- 架构、数据表、底层 API 踩坑记录、软复位原理与历史修复，统一放在
  [`docs/DEVLOG.md`](docs/DEVLOG.md)；
- 构建参数固定为 `--onedir --noupx --version-file version_info.txt`，
  避免单文件自解压与压缩壳带来的杀软误报。
- 版本标签规则见 [`docs/RELEASE_WORKFLOW.md`](docs/RELEASE_WORKFLOW.md)：每个交付包一个新 tag 并立即
  推送；已推远端 tag 只读；小版本“合并”只做 Release 说明/展示层。

---

## 边界与忠告

以下边界来自真实设备实测（含 CSDN 文章《弹窗说你的盘有坏道？别急着点“修复”，先跑一次全量体检》的
“边界与忠告”一节），买盘、验货或救数据前请先看：

- **只读、不修盘**：只读访问源设备，不写源设备、不格式化、不执行 `chkdsk /f`；不做坏道重映射、
  不做文件系统修复、不做分区表重建。
- **定位小容量移动存储**：TF / SD / U 盘 / 录音笔 / 行车记录 / 运动相机等记录设备；
  >128 GB 会警告并默认拒绝全量镜像（确实需要时加 `--allow-large`）。内置 SATA / NVMe 系统盘、
  硬件 RAID、服务器存储不在支持范围。
- **RAID 不处理**：RAID 故障请先在阵列/存储层重组出可访问的逻辑卷，再对逻辑卷做只读扫描/镜像；
  本工具不重建 RAID。
- **MTP / iPhone 不是块设备**：老手机、相机若只以 MTP/PTP 出现，请取出 SD/TF 卡用读卡器连接电脑；
  工具面向可寻址的块设备/卷。
- **只到 LBA 层，不处理 FTL 残留**：本工具只镜像 LBA 层面的块数据；SSD/U 盘主控 FTL 层残留、
  芯片级数据提取需要专门的硬件/数据恢复手段，超出本工具的能力边界。
- **扩展坞 / USB Hub**：CSDN 文章的说法是“非绝对禁用，建议直连主板后置 USB 口”；本 README 的
  “最佳实践”仍把**抢救时绝对禁止使用扩展坞 / USB Hub** 作为硬规则——两者不矛盾：物理上不是
  不能用，而是 Hub 会增加电源与枚举层、让掉盘和误判更严重，抢救时不应承担这个风险。
- **镜像放另一块健康盘**：目标位置剩余空间 ≥ 目标容量 + 64 MiB；不要保存到正在抢救的源盘。
- **全盘扫描本身会消耗盘的寿命**：虚弱盘建议先快速体检（`check --quick`）或抽样（`--max-bytes`），
  确认状态后再决定是否做全量镜像/抢救；不要为了“测着玩”反复全盘读。
- **SMART 是宏观趋势，不是文件级诊断**：`05 / C5 / C6` 等属性持续增长或出现值得警惕，但 SMART
  正常也不能排除读取坏块；“哪个文件哪一段读不出”需要实际只读扫描 + 文件系统映射。
- **体检是技术参考，不是法律/鉴定结论**：不同设备差异很大，历史实测只代表被测试的那支设备；
  体检异常时请用温柔抢救/完整扫描复核，并保留原始日志、镜像与数据库。
- **坏块处的 0x00 不是原始数据**：它只是镜像占位；镜像的完整性取决于实际读取成功的比例，
  报告和镜像不会把占位 0 当成恢复出来的内容。

---

## 安全与合规

- 仅用于你拥有或获得授权的设备；
- 只读访问，不修改系统设置，也不访问你无权访问的数据；
- 不联网、不上传、不常驻、不开机自启；
- 设备访问全程只读；唯一允许的“写”是镜像文件、报告/日志、设备复位命令、
  以及可选的 `mountvol /D`（只删挂载点，不写设备数据）；
- MIT License，见 [LICENSE](LICENSE)。

---

*ResilientDisk 是“只读体检 + 温柔抢救工具”，不是“数据恢复软件”。它不能保证把坏块变好，但能保证：
健康时只读体检给出诚实的健康度判断；设备彻底死掉之前，把还能读到的字节按原位置、可复现地保存下来，
并诚实地标注哪里没读到。*
