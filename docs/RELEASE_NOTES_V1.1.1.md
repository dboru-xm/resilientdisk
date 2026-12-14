# ResilientDisk V1.1.1

> surgical 续传进度口径 · 主动冷却 · 范围/文件过滤 · 报告口径清晰化

V1.1.0 已在真实濒死录音笔（scan #2）上完成完整实测：`surgical` 4K 定点回扫成功，
512K 扫描时不可读 235.4 MB → surgical 完成后 195.9 MB，**定点找回 39.5 MB**；
受影响文件 26 / 62 → 20 / 62；坏块/慢块区域 523 → 556；平均每 1~3 MB 掉盘一次，
20+ 次人工拔插完成 39.5 MB。

V1.1.1 是针对实测暴露的体验与报告口径问题的**增量修补**，不改核心扫描逻辑，
不改 V1.1.0 的三态健康判定、强制逃逸与盘符纠正。只读边界不变。

## 修复与优化

### 1. surgical 续传进度不再误导（P0）

- 进度百分比与 `累计` 改为**跨会话累计口径**，`本次` 单独显示当前会话新扫字节：
  `定点 19.8%  累计 38.7 MB / 195.9 MB（本次 512 KB）  本次均速 704 KB/s
  本次剩余 …（均速/ETA 按本次会话）  找回(累计) 38.7 MB  仍坏 12 KB`
- 均速 / ETA 保持按**本次会话**计算（会话字节 / 本次 io_elapsed），并在终端进度行、
  `[SURGICAL]`、`[SURGICAL_CHECKPOINT]`、`[END]` 日志里注明
  `rate_basis=session` / `eta_basis=session`；
- 每次掉盘/中断/`--max-bytes` 保存断点的 `[SURGICAL_CHECKPOINT]` 日志，以及
  `surgical` 命令的 `[END]` 日志，记录 `surgical_cumulative_done`、
  `surgical_cumulative_recovered`、`surgical_cumulative_bad`；
- 新增 `surgical_io_elapsed_s`、`surgical_cooldown_s`、
  `surgical_session_done_bytes`、`surgical_session_rate_bps` 等统计。

### 2. 主动冷却缓解 surgical 掉盘（P1）

- 新增 `--surgical-pause-every <N>`（默认 **0**，不启用）与
  `--surgical-pause-seconds <S>`（默认 **2.0** 秒）；
- 每成功读取 N 个 4K 块后主动 `time.sleep(S)` 让主控喘息；
- 暂停时间计入冷却、**不计入 IO 耗时**（`surgical_io_elapsed_s`），
  均速只用扣除冷却后的 IO 耗时，与 V1.0 的 `cooldown_s` 口径一致；
- **濒死设备建议**使用
  `--surgical-pause-every 64 --surgical-pause-seconds 1.0` 降低掉盘频率。

### 3. 报告口径清晰化（P1）

- HTML 报告顶部卡片把 `补扫找回` 与 `定点找回` 合并为 `深度找回合计`，
  子项显示 `补扫 X B / 定点 Y MB`；
- “坏块/慢块区域”表上方加说明：`4K 定点回扫后，原 512K 坏区被切碎为更精确的
  4K 粒度坏块，区域数会上升，属正常现象`；
- Markdown / JSON 报告明确区分 `rescued_bytes`（Pass 2 自动补扫找回）与
  `surgical_recovered_bytes`（显式 surgical 4K 定点重扫找回），两者独立记账、
  互不包含；JSON 新增 `recovery_accounting` 口径对象，Markdown 新增
  “深度找回合计”行与字段说明；
- `docs/DEVLOG.md` 新增 3.14“Pass 2 与 surgical 的区别”：Pass 2 是第一轮逃逸区间
  的自动补扫，surgical 是显式命令对 `bad_blocks` 的 4K 重扫，两者独立记账。

### 4. surgical 按范围 / 文件筛选（P2）

- 新增 `--offset-start <字节>` 与 `--offset-end <字节>`：只重扫半开区间
  `[offset-start, offset-end)` 内的坏块（支持 `64M` 等写法，按 `--step` 向外对齐）；
- 新增 `--file <路径>`：只重扫与 `files` 表中该文件 Runlist 相交的坏块
  （全路径或路径后缀、大小写不敏感；路径可用 `files <id> --grep` 查看）；
- 过滤后 `surgical_queue` 按命中的坏块重建（新增 `filter_key` 列，旧库自动迁移）；
  带过滤的命令完成后，直接再执行一次不带过滤的 `surgical <id>` 即可继续扫剩下的坏块；
- 过滤条件不变时仍支持断点续传；参数错误在打开镜像前报错退出（返回 2）。

## 验证

- 新增 `tests/test_v111_features.py`（11 项）：续传累计/本次进度显示与终端文案、
  主动冷却不污染 io_elapsed、偏移/文件过滤与队列重建、累计日志字段、
  HTML 卡片合并与说明文案、Markdown/JSON 口径区分；
- 全量：`python -m unittest discover -s tests -t tests` → **248 项全部通过**
  （原 237 + 新增 11）；
- onedir 冻结版冒烟：`resilientdisk.exe --version` → `ResilientDisk 1.1.1`；
  `surgical --help` 含 `--surgical-pause-every` / `--surgical-pause-seconds` /
  `--offset-start` / `--offset-end` / `--file`；合成镜像端到端扫描、带过滤的
  surgical、报告生成均退出码 0。

## 发布包

- 文件：`resilientdisk-V1.1.1-win64.zip`
- 大小：**8,728,303 字节**
- 文件数：23 个（含 `fix_drive_letter.bat`、`README.md`、`LICENSE` 与
  `resilientdisk.exe`；`_internal\` 为 PyInstaller onedir 运行时）
- SHA256：`F7CB69A657C47506528BBE05807F88A764308B67EB1FB3338B16CB933E9ECF82`
- exe 版本资源：`1.1.1.0`（Company / Product：ResilientDisk）

## 已知限制

- 主动冷却与过滤逻辑由单元测试与合成镜像覆盖，仍需真实濒死设备复测；
- `--file` 依赖 `files` 表已保存的 Runlist，未解析的 NTFS 压缩/加密/属性列表等
  区间可能不完整（只影响筛选范围，不影响只读安全）；
- 过滤边界按 `--step` 向外对齐，可能略超出用户给出的精确字节范围；
- 切换过滤条件会重建 `surgical_queue`，旧过滤条件的队列进度不再保留；
- 未签名发布，SmartScreen 可能提示“未知发布者”。
