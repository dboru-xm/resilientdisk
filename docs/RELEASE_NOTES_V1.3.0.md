# ResilientDisk V1.3.0

> 体检 vs 抢救双模式 · `check` 只读体检 · 5 档模式预设 · `resume` 无参/`--latest` · 默认 Tkinter GUI 向导

**V1.3.0 是交互与易用性版本：完全不破坏现有 CLI，不修改数据库 schema，旧库与旧命令全部可用。**
只新增标签 `v1.3.0`，已有 `v1.0.0 / v1.0.1 / v1.2.0` 保持不动。

---

## 为什么做 V1.3.0：把“体检”和“抢救”分开

V1.2.0 的功能已经完整，但普通用户仍然难用：

- 要自己拼 `--block-size / --timeout / --slow-ms / --cooldown` 才知道“扫描模式”；
- 工具被写窄成“掉盘抢救”，没有日常“体检”入口。U 盘弹“是否扫描修复”时，
  用户容易急着点 `chkdsk /f`（会写盘）或做全盘镜像；
- 恢复必须记得 `scan_id`；
- 开始前无法勾选“同时创建磁盘镜像”。

V1.3.0 在不改任何扫描/抢救核心语义的前提下补上：**只读体检入口、模式预设、恢复引导、
默认 GUI 向导**。一句话：**先体检，后抢救；CLI 全保留。**

---

## 两类用法

| | 体检模式（日常/验货/U 盘提示扫描修复后） | 抢救模式（已经掉盘/濒死） |
|---|---|---|
| 入口 | `check E:` / `check E: --quick`；GUI 快速/标准体检 | `scan --gentle --make-image PATH`；GUI 温柔/极慢抢救 |
| 做什么 | 只读扫一遍，给健康率/慢块率/坏块率、三档结论、Top 5 受影响文件、下一步 | 分块温柔读取、冷却、掉盘续传，写全量 `.img` 并出完整报告 |
| 镜像 | 默认不建；`--create-image PATH`（别名 `--make-image`）或 GUI 勾选可建 | 默认建；GUI 抢救模式默认勾选且不可取消；CLI `--make-image PATH`，`--no-image` 可关闭 |
| 后续阶段 | 不跑 Pass 2 / inline surgical / surgical | 保留原有抢救流程 |
| 源设备 | 只读，不写盘、不修复 | 只读，不写盘、不修复 |

---

## V1.3.0 新增

### 1. 只读体检 `check`（新子命令）

```powershell
.\resilientdisk.exe check E:
.\resilientdisk.exe check E: --quick
.\resilientdisk.exe check E: --create-image D:\rescue\E.img
.\resilientdisk.exe check --help
```

- 默认标准体检：512K 块 / 10s 超时 / 1000ms 慢块阈值 / 冷却 0 / 默认不建镜像；
- `--quick`：1M 块 / 10s 超时 / 500ms 慢块阈值 / 冷却 0；
- **只读单遍**：固定 `rescan_enabled=False`、`inline_surgical=False`，不调用 `surgical`，
  不使用历史坏块黑名单跳过文件；
- `--create-image <PATH>`（别名 `--make-image`）复用原镜像写入链路，边体检边建镜像；
- 输出**简化体检报告**到 `ResilientDisk_Reports/check_<时间戳>/`：
  `check-<scan_id>-report.md` + `check-<scan_id>-report.json`；不生成完整 scan 的
  `report.html` / CSV / 完整 JSON/MD；
- 报告内容：**健康率 / 慢块率 / 坏块率**、三档结论、**Top 5 受影响文件**、
  下一步建议。比例分母为已检查字节（健康+慢+坏）。

**三档结论（无坏块且慢块率 <0.1% 健康；无坏块且 0.1%~1% 注意；有坏块或慢块率 >1% 建议尽快备份）**：

| 结论 | 判定 | 建议下一步 |
|---|---|---|
| **健康** | 无坏块，慢块率 < 0.1% | 继续使用，保留备份并定期复查 |
| **注意** | 有慢块但无坏块（阈值区间 0.1%~1%，含边界） | 先备份重要数据，再考虑换盘；可用温柔抢救做镜像 |
| **建议尽快备份** | 有坏块，或慢块率 > 1% | 立即停止写入源设备，尽快备份并换盘；用温柔抢救做镜像 |

### 2. 5 档模式预设（CLI 与 GUI 共用 `resilientdisk/presets.py`）

| 模式 | 等价参数 | 块大小 | 超时 | 慢块阈值 | 冷却 | 镜像默认 |
|---|---|---:|---:|---:|---:|---|
| 快速体检 | `check --quick` | 1M | 10s | 500ms | 0 | 否 |
| 标准体检 | `check` | 512K | 10s | 1000ms | 0 | 否 |
| 保守扫描 | `scan --conservative` | 64K | 10s | 1500ms | 1s | 可选（默认否） |
| 温柔抢救 | `scan --gentle --make-image` | 512K | 3s | 1500ms | 1.5s | 是 |
| 极慢抢救（4K 起步） | `scan --gentle --block-size 4K --make-image` | 4K | 3s | 1500ms | 1.5s | 是 |

- 新增 `scan --conservative` 预设参数组；显式块大小/超时/慢块阈值/冷却/重试可覆盖；
- 体检默认不建镜像，`--create-image PATH`（别名 `--make-image`）开启；
- 抢救模式（GUI）默认建镜像且不可取消；CLI 新增 `scan --no-image`，
  与 `--make-image` 同时给出时以 `--no-image` 为准；
- 未指定预设的旧 `scan` 参数与默认行为不变。

### 3. `resume` 无参数与 `--latest`

```powershell
.\resilientdisk.exe resume                 # 列出所有未完成扫描并交互选序号
.\resilientdisk.exe resume --latest        # 直接续传最近活动时间最新的未完成扫描
.\resilientdisk.exe resume 12              # 原行为不变
```

- 无参数列出 `status` 为 `paused / device_lost / running` 的未完成扫描：
  **scan_id、目标盘、文件系统、进度、最后活动时间、是否已建镜像**；
- 非 TTY（脚本/管道）不交互：报错并提示用 `resume <id>`（退出码 2）；
- `--latest` 按最后活动时间 `updated_at` 倒序、同时间按 ID 倒序，自动忽略已完成扫描；
- `<id>` 与 `--latest` 同给返回 2；没有未完成扫描时提示并返回 0；
- 复用原断点、续写镜像、盘符纠正、进度与报告逻辑；无数据库 schema 变更。

### 4. Tkinter GUI 向导成为默认入口

```powershell
.\resilientdisk.exe        # 无参数默认 GUI
.\resilientdisk.exe wizard # 原文本交互向导仍保留
```

- 设备下拉框：当前所有有容量的卷（盘符 + 文件系统 + 容量 + 标签）；
- 模式单选：快速体检 / 标准体检 / 保守扫描 / 温柔抢救 / 极慢抢救（4K 起步）；
- 复选框“同时创建磁盘镜像”：体检/保守扫描默认可选；抢救模式默认勾且不可取消；
- 镜像路径输入框：勾选后可用，默认 `ResilientDisk_Images/rescue_<时间戳>.img`，禁止写到源盘；
- 底部按钮：开始 / 恢复上次 / 高级参数（折叠面板，显示预设摘要与等价 CLI）/ 退出；
- 运行时简易进度窗口（worker 线程执行原 CLI，不复制扫描逻辑）；完成后自动打开报告目录；
- 无 tkinter 或 Tk 初始化失败时默认入口自动回退原文本向导；
- GUI 不联网、不常驻、不写源设备；最终仍只执行原 CLI 参数。
- 打包仍 `--onedir --noupx`；tkinter 为标准库，无新增第三方依赖；构建脚本已去掉
  `--exclude-module tkinter`，冻结版包含 Tk 运行时。

---

## 兼容性（重要）

- **CLI 全部保留**：`devices / volumes / bind / scan / resume <id> / surgical / verify /
  scans / info / files / cluster / compare / report / visualize / doctor` 及原参数继续可用；
  `scan` 仅新增 `--conservative`、`--no-image`、`--create-image` 别名；`resume` 的
  `scan_id` 变为可选并新增 `--latest`；无参数默认入口从文本向导改为 GUI，原文本向导显式
  `resilientdisk wizard` 保留。
- **旧 DB 完全可用**：无新增表/列，不迁移、不改 schema；`scans`、`bad_blocks`、`files`、
  `rescan_queue`、`surgical_queue`、`recovered_ranges`、`device_bindings` 均按原格式读写；
  V1.2.0 数据库可直接由 V1.3.0 打开并 `resume`。
- **核心语义不变**：不改 V1.1.0 三态健康判定（盘符在 + LBA 0 可读 = 在线）、
  强制逃逸、盘符纠正；不改 `surgical` 与 `verify` 子命令；源设备仍只请求 `GENERIC_READ`。
- 新增测试 `tests/test_v130_features.py`（20 项）；全量回归 **289 项通过**
  （V1.2.0 的 269 项 + 新增 20 项，含同步更新的版本断言）。

---

## 验证与冻结版冒烟

- `python -m unittest discover -s tests -t tests -v` → **Ran 289 tests — OK**；
- 冻结版 `resilientdisk.exe --version` → `ResilientDisk 1.3.0`；
- 冻结版 `check --help` 包含 `--quick / --create-image / --make-image`（及体检覆盖参数）；
- 冻结版 `resume --help` 包含可选 `scan_id / --latest`；
- 冻结版合成镜像 `check --image ... --no-fs --max-bytes ... --yes --no-open --create-image ...`
  退出码 0，只产出 `check-<id>-report.md/.json`，镜像内容与源前段一致；
- 冻结版 GUI 运行时包含 `_internal\_tkinter.pyd`、`tk86t.dll`、`tcl86t.dll` 与 Tcl 数据；
  无参数启动实际出现可见窗口 `ResilientDisk 向导` 且主循环存活（冒烟后终止进程）；
  无显示/无 tkinter 时回退文本向导逻辑由单测覆盖。

## 发布包

- 文件：`resilientdisk-V1.3.0-win64.zip`
- 大小：**11,969,200 字节**
- 文件数：**953 个文件**（zip 另含 1 个 `_internal/` 目录条目）
- SHA256：`5403A84FCBE11FC859D4E2D6394923F804C88E909D36596251EFC17F74415DAF`
- exe 版本资源：`1.3.0.0`（Company / Product：ResilientDisk）
- onedir 目录：`dist\resilientdisk\`，27,791,961 字节（953 个文件，含 Tk/Tcl 运行时与 `fix_drive_letter.bat`）；
  `resilientdisk.exe` 2,301,745 字节；自包含、无需另装 Python/tkinter。
- `resilientdisk.exe` SHA256：`FE1C799072A97F8EBF9A973FDDD8DA81503DB230E1C1467DC36601D1982FDE4D`

## 已知限制

- 体检是单遍只读分诊，不运行 Pass 2 / inline surgical / surgical，坏区边界可能受读取块粒度与逃逸保守估计影响；
  体检结论不能替代抢救镜像或 `surgical` 精读；
- 慢块率阈值按“已检查字节”计算；`--max-bytes` 抽样或中途中断会在报告标注未完整完成；
- GUI 是朴素向导，不是完整桌面数据分析器；详细可视化仍看离线 HTML 报告；
- 真实设备上的体检/抢救行为仍建议用计划报废的移动存储验证，不要在唯一数据副本上试验；
- 未签名发布，SmartScreen 可能提示“未知发布者”。
