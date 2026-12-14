# ResilientDisk V1.2.0

> 系列收官版：inline surgical · verify 镜像自检 · 三类找回统计口径

**本版本整合了 V1.1.0 / V1.1.1 / V1.2.0 全部改动，从 V1.0.1 直接升级即可。**
远程标签顺序为 `v1.0.0` → `v1.0.1` → `v1.2.0`，不补打 `v1.1.x` 标签
（V1.1.0 / V1.1.1 作为开发过程记录在 `PROGRESS.md` / `docs/DEVLOG.md` 中）。

---

## 为什么做 V1.2.0：真实濒死录音笔实测

在真实濒死录音笔（scan #2，FAT32，14.9 GB）上：

| 指标 | V1.0.1 512K 扫描 | 4K 精读完成后 |
|---|---|---|
| 不可读 | 235.4 MB | **768 KB** |
| 累计找回 | - | **234.9 MB**（找回率约 99.7%） |
| 受影响文件 | 26 / 62 | **9 / 62** |

原因：NAND 闪存的 ECC 纠错单位是 Page（4K/8K），512K 一次读取经过 128 个 4K
Page；只要 1 个 Page 坏，整个 512K 就判坏——**1 个坏 Page 连坐 127 个好 Page**。
512K 适合健康区快速扫，坏区必须降级到 4K 精读。V1.2.0 让新用户
**一次 `scan` 就得到 4K 精度坏块表**，不用再事后手动跑 `surgical`。

---

## V1.2.0 新增

### 1. inline surgical：512K 失败时在线降级到 4K（`--inline-surgical`，默认关闭）

`scan` 主循环新增按块降级状态机（保留原逻辑，不改三态健康判定、强制逃逸、盘符纠正）：

- **触发**：块读取失败 + 非超时（有 Win32 介质/设备级错误码）+ 三态健康检查确认
  **设备在线**（盘符在 + LBA 0 可读）；设备离线仍熔断，不进入 inline；
- **降级**：仅对失败的当前块按 `--inline-surgical-step`（默认 **4K**）重读；读出的
  4K 写回镜像并计入 `inline_surgical_recovered_bytes`，读不出的 4K 记精确坏块并计入
  `inline_surgical_bad_bytes`；处理完当前块**立刻回到 512K 步长**，不会退化成全局 4K；
- **块内断点续传**：4K 降级中途掉盘/中断时，保存“当前块 + 当前 4K 子偏移”与
  `inline_resume_*` 状态；`resume` 直接从当前 4K 继续，不重读 512K 头；
- **保护机制**：
  - `--inline-surgical-max-bytes`（默认 **1M**）：单个 512K 块最多降级扫描量，
    超出后剩余部分直接标 bad 交给后续 `surgical`；
  - `--inline-surgical-escape-after`（默认 **8**）：连续 N 个块进入 inline 降级 →
    强制按 `--forced-escape-step`（4M/8M）逃逸并转入 Pass 2 队列；
  - `--inline-surgical-fail-stop`（默认 **16**）：单块内连续 N 个 4K 失败 → 提前终止
    该块降级，剩余部分直接标 bad；
- **冷却**：`--inline-surgical-pause-every`（默认 0 不启用）、
  `--inline-surgical-pause-seconds`（默认 0.5s）；每成功读 N 个 4K 后暂停 S 秒，
  计入 `inline_surgical_cooldown_s`，**不计入 `io_elapsed_s`**；
- **默认关闭（opt-in）**：不加 `--inline-surgical` 时行为与 V1.1.1 完全一致。
  **推荐场景：濒死设备、512K 扫描已经出现大量坏块时启用**；
- **统计/日志**：`inline_surgical_events`、`inline_surgical_recovered_bytes`、
  `inline_surgical_bad_bytes`、`inline_surgical_cooldown_s`、
  `inline_surgical_forced_escapes`；新增 `[INLINE_SURGICAL]` 日志标签
  （进入降级、完成/续跑、单块成功/失败计数、提前终止原因）。

```powershell
# 推荐给濒死设备：扫描时启用，并在降级期间主动冷却
.\resilientdisk.exe scan --volume G --make-image D:\rescue\G.img `
  --inline-surgical --inline-surgical-pause-every 64 --inline-surgical-pause-seconds 0.5
```

### 2. `verify` 子命令：镜像完整性自检（不打开任何物理设备）

```powershell
.\resilientdisk.exe verify 2
.\resilientdisk.exe verify 2 --image D:\rescue\G.img --output D:\rescue\verify --sample-count 32
```

- 计算整份镜像 **SHA-256**；
- 按引导扇区与文件系统类型抽检 **BPB / FAT 表 / MFT / MFTMirr / exFAT 根目录簇**
  等元数据偏移；
- 抽检“**先判坏后找回**”的 4K 区间，确认**不是全零**（来自 V1.2.0 新表
  `recovered_ranges`，旧库回退到 Pass 2 / surgical 队列中 `recovered_bytes > 0`
  的区间并减去当前仍 bad 的部分）；
- 输出 **Markdown / JSON** 报告（默认 `scan-<id>-verify.md/.json`），结果写入
  `scans` 表新增字段 **`verify_json`**；
- 参数：`--image`（默认复用扫描记录的镜像）、`--output`（目录或 `.json`/`.md`
  基名）、`--sample-count`（默认 32）；
- 只读镜像文件（普通文件 IO），**不会打开任何物理设备、不写源设备**。
  退出码：0 通过 / 1 校验未通过 / 2 参数或文件错误。

### 3. 报告口径统一为三类找回

- `rescued_bytes`：Pass 2 自动补扫找回；
- `surgical_recovered_bytes`：显式 `surgical` 命令 4K 定点找回；
- `inline_surgical_recovered_bytes`：V1.2.0 扫描内联 4K 降级找回；
- **深度找回合计 = 三者之和**；三者独立记账、互不包含、不重复计入；
- HTML 顶部卡片新增“内联找回”，**为 0 时隐藏**；
- HTML / Markdown 新增“统计口径”一节，说明三类找回的差异；JSON 的
  `recovery_accounting` 同步加入 `inline_surgical_recovered_bytes` 与三项合计；
- 新增 `recovered_ranges` 表，记录 Pass 2 / surgical / inline surgical 找回区间；
- 终端摘要、`info`、`[END]` 日志同步输出内联降级统计。

---

## 同时包含：V1.1.0 与 V1.1.1（从 V1.0.1 升级请留意）

### V1.1.0

- **新增 `surgical` 子命令（4K 极限定点回扫）**：只重读已知坏块，4K 一步，写回
  `.img` 并裁剪 `bad_blocks`；支持断点续传；统计 `surgical_recovered_bytes`；
- **修复“逃逸逻辑失效 / Pass 2 没跑起来”**：三态健康检查
  （盘符在 + LBA 0 可读 = 在线）→ 判定物理坏区并立即 4M/8M 强制逃逸入 Pass 2，
  不再误熔断；只有设备真的离线才熔断。新增 `--forced-escape-step`；
- **盘符漂移自动纠正**：拔插后 E: → F: 时按健康插入时捕获的 InstanceID /
  USB 序列号 / 卷序列号自动定位，唯一命中才接受；
- **幽灵盘符清理**：安全模式自动 `mountvol /R`，正常模式新增 `--mountvol-scrub`；
  发布包含 `fix_drive_letter.bat`（与 exe 同级）；
- README 写死三条最佳实践（大容量警告、镜像保留底层结构属性、禁用扩展坞/Hub）。

### V1.1.1

- **surgical 续传进度不再误导**：百分比与“累计”为累计口径，“本次”单独显示；
  均速 / ETA 只按本次会话计算并在终端和日志注明；每次掉盘保存断点与 `[END]`
  日志记录 `surgical_cumulative_done/recovered/bad`；
- **surgical 主动冷却**：`--surgical-pause-every`（默认 0）与
  `--surgical-pause-seconds`（默认 2.0）；暂停计入冷却、不计入 IO 耗时；
  濒死设备建议 `--surgical-pause-every 64 --surgical-pause-seconds 1.0`；
- **报告口径清晰化**：HTML 顶部卡片合并为“深度找回合计”（子项 `补扫 X / 定点 Y`），
  坏块/慢块区域表上方说明 4K 回扫后区域数上升属正常现象；Markdown / JSON 明确区分
  `rescued_bytes` 与 `surgical_recovered_bytes`，新增 `recovery_accounting`；
- **surgical 范围/文件筛选**：`--offset-start` / `--offset-end` / `--file`；
  过滤后按命中坏块重建 `surgical_queue`，随后可再跑不带过滤的命令继续扫剩余坏块。

---

## 验证

- 新增 `tests/test_inline_surgical.py`（11 项）：512K 失败在线降级 4K 部分成功/失败、
  离线熔断不进入 inline、`--inline-surgical-max-bytes`、`--inline-surgical-fail-stop`、
  连续 N 块强制逃逸入 Pass 2、默认关闭与 V1.1.1 一致、4K 降级中途掉盘从当前 4K 续传、
  内联暂停计入冷却不污染 `io_elapsed_s`、超时不触发 inline、CLI 参数与帮助、ScanConfig 往返；
- 新增 `tests/test_verify.py`（10 项）：SHA-256、FAT32/NTFS 元数据抽检不误报、
  先坏后好 4K 非零/全零失败、队列回退、CLI 写报告与 `verify_json` 且不打开物理设备、
  报告路径解析、三类找回独立记账/合计/HTML 卡片隐藏/统计口径；
- 全量回归：**269 项全部通过**（原 248 + 新增 21）；
- onedir 冻结版冒烟：`--version` → `ResilientDisk 1.2.0`；`scan --help` 含全部
  `--inline-surgical*` 参数；`verify --help` 含 `--image / --output / --sample-count`；
  合成镜像端到端 scan（含 `--inline-surgical`）→ verify → 报告生成退出码 0。

## 发布包

- 文件：`resilientdisk-V1.2.0-win64.zip`
- 大小：**8,756,571 字节**
- 文件数：23 个（含 `fix_drive_letter.bat`、`README.md`、`LICENSE` 与
  `resilientdisk.exe`；`_internal\` 为 PyInstaller onedir 运行时）
- SHA256：`5E4813218B5AF63FF358DDCD584CD1A5F7173B979B632A43ABCD49C5B2CB4D4C`
- exe 版本资源：`1.2.0.0`（Company / Product：ResilientDisk）

## 已知限制

- inline surgical 的保护参数与降级逻辑由单元测试/合成镜像覆盖，仍建议在计划报废的
  真实濒死设备上按推荐参数复测；
- `--inline-surgical` 默认关闭；不开启时不会自动获得 4K 粒度，请按需显式启用；
- `verify` 是镜像完整性自检，不是数据恢复证明：找回的 4K 区间可能合法包含全零
  （例如原本就是全零的文件内容），若报告全零需结合文件语义判断；
- 元数据抽检为锚点抽样（BPB/FAT/MFT 等），不是完整文件系统校验；
- 未签名发布，SmartScreen 可能提示“未知发布者”。
