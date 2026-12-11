# ResilientDisk 项目规则（给后续会话）

## 一句话定位

面向 Windows 11 的**只读**磁盘-文件关系分析与温柔抢救工具：对“能识别但拷贝掉盘”的
U 盘 / SD 卡 / 录音笔 / 移动硬盘做健康扫描、掉盘续传、软复位、文件级跳过标注，
并在有限时间内基于文件系统元数据做坏块→文件归属分析。

当前版本 **V1.0.1**。旧项目 `DiskScope/` 是历史代码，**不要在新项目里引用或回改**。

## 硬规则

- **绝不写源设备**：所有设备句柄只请求 `GENERIC_READ`；没有写盘修复/重映射逻辑。
  额外允许的“写”操作只有：写镜像文件、写报告/日志、`pnputil` / Hub 端口 / SetupAPI
  的设备复位、以及可选的 `mountvol <盘符>: /D` 删除**挂载点**（V1.0.1 默认关闭，
  需 `--mountvol-reset`；V1.0.0 曾默认开启，实测只会让盘符消失）。
- **先 CLI 后 GUI**：可视化是自包含 HTML（Canvas），Qt 桌面端未做。
- **修改底层 IO 时不要动 `fs/` 解析逻辑**；反之亦然，分开验证。
- **精确 vs 推断必须分开**：坏块/文件区间来自实际读取与当前元数据；
  删除残留、覆盖次数、时间线属于未实现的后续阶段，不能伪装成结论。
- 数据与报告只存本地，不联网、不常驻、不开机自启。
- 测试：`cd ResilientDisk; python -m unittest discover -s tests -t tests -v`（当前 **186** 项）。
- **SQLite 行是 `sqlite3.Row`，只有 `row["key"]` 下标，没有 `.get()`**；
  需要 `.get()` 语义时必须用 `store.row_dict()` / `store.row_get()`。
- 改动后同步 `PROGRESS.md`；发布前跑全量测试并重新构建 onedir。

## 技术形态

- Python 3.10+，无第三方运行时依赖（标准库 + ctypes）。
- 分层：`winio`（Win32 只读句柄/IOCTL/重叠 IO）→ `readers`（BlockReader）→
  `fs`（NTFS/FAT32/exFAT/MBR/GPT）→ `scan`（计划/扫描/断点/冷却记账）→
  `store`（SQLite）→ `cluster`/`trend`/`report`/`viz` → `cli`；
  `eventlog` 提供异步结构化日志（`logs/resilientdisk_*.log`），
  只记状态跃迁与关键异常。
- 数据目录：`%LOCALAPPDATA%\ResilientDisk`（`--db` / `RESILIENTDISK_DATA` 可覆盖）。
- 环境变量：`RESILIENTDISK_DATA`、`RESILIENTDISK_LOG_DIR`、`RESILIENTDISK_NO_OPEN`、
  `RESILIENTDISK_TEST_TMP`。
- 坐标：所有偏移为目标区域相对字节偏移，`LBA = offset / sector_size`。

## 关键流程

1. 选择目标 → 只读打开 → 探测文件系统 → 建立文件→LBA 映射。
2. 按“健康文件 → 空闲/元数据 → 高风险文件”生成计划；完全命中历史坏块的文件跳过。
3. 分块读取：超时/介质错误重试并冷却；掉线保存 `(区域, 偏移, 统计)` 后退出。
4. 掉盘后最多尝试 **1 次** `pnputil /restart-device`；失败即熔断（`--reset-fail-limit`，
   默认 1，0=不熔断），本次运行后续掉盘不再自动复位。复位后每 0.5s 轮询
   「CreateFile + IOCTL_STORAGE_CHECK_VERIFY」，默认最多 15s；连续
   `ERROR_ACCESS_DENIED(5)` 只再给 5s 就转人工。默认**不执行** `mountvol /D`
   （它会把盘符删掉，濒死设备只能靠拔插恢复）；需要时加 `--mountvol-reset`。
5. 人工拔插提示默认只等 **10 分钟**（`--manual-wait`，0=永久），超时保存断点并退出；
   提示里必须保留“拔插后没盘符 → 打开【磁盘管理】手动分配”的说明；软复位失败时还要
   绿色提示同目录的 `fix_drive_letter.bat`（`mountvol /R` + `diskpart automount scrub`）。
6. 重新插拔后 `resume`，从断点继续，不重复已完成部分。

## 统计口径

- `elapsed_s` 是墙钟时间（含冷却）；`io_elapsed_s` 扣除了引擎主动冷却；
  吞吐 `rate_bps` 只用 `io_elapsed_s` 计算。
- 慢块判定：普通模式 `slow_ms=300`；`--gentle`/`--make-image` 默认 `slow_ms=1500`
  （濒死设备 512K 读 0.5s 属正常），可用 `--slow-ms` 显式覆盖。
- 连续坏块在日志里只记一条 `[BAD_BLOCK]` 区间；慢块只进 SQLite/报告，不逐块写日志。

## 常用命令

```powershell
cd "D:\ResilientDisk"
python -m resilientdisk                 # 无参数：交互向导
python -m resilientdisk doctor
python -m resilientdisk bind --volume G # 健康插入时捕获 InstanceID
python -m resilientdisk scan --volume G --plan-only
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img --reset-wait 15
python -m resilientdisk visualize 1
python -m unittest discover -s tests -t tests -v
.\build_exe.bat                          # onedir + --noupx + version_info.txt
```

## 已知问题

- 真实濒死设备上软复位成功率极低：V1.0.0 实测 131 次软复位 / 0 次成功、
  130 次靠物理拔插恢复（见 `docs/FIELD-TEST-2026-12-11.md`）。V1.0.1 已改为失败即熔断。
- 软复位后 Windows 可能重分配盘符；程序不会猜测其他盘符，需要人工用新盘符 `resume`。
- 逃逸模式会把坏区边界外最多一个跳跃步长保守标记为坏块，第二轮 4K 补扫会修正。
- 4Kn 设备未实机验证；代码已覆盖对齐与两种几何布局。
- 未签名发布：SmartScreen 可能提示“未知发布者”，签名工作流见
  `.github/workflows/release-signing.yml`（待 SignPath OSS 审核）。

## 文档地图

- `README.md`：面向用户的定位、最佳实践、命令、FAQ、V1.0.1 变更。
- `docs/DEVLOG.md`：架构、数据表、底层 API 踩坑、软复位原理、Known Issues、历史修复。
- `docs/FIELD-TEST-2026-12-11.md`：真实濒死录音笔实测战报（131 次软复位/0 成功）。
- `docs/PHASE1-2-ACCEPTANCE.md`：阶段一/二逐项验收对照（历史文档）。
- `PROGRESS.md`：V1.0.1 修复记录、验证、构建产物、待办（SignPath）。
- `version_info.txt`：PE 版本资源（打包时 `--version-file` 引入）。
