# ResilientDisk V1.3.1

> 温柔抢救 / 极慢抢救预设：现场 inline 4K + 结束后残余 4K 确认 · 真实设备 Win32 错误码归一化
> 发布日期：2026-12-15

**V1.3.1 是 V1.3.0 的抢救预设增强补丁：旧 CLI 命令与默认行为保持兼容，不修改数据库 schema。**
新增 tag `v1.3.1`；`v1.3.0` / `v1.2.0` / `v1.0.1` 保持不动。

---

## 相对 V1.3.0 的变更

### 1. 两个抢救预设启用两段式 4K 回收

| 模式 | 预设新增的显式参数 |
|---|---|
| 温柔抢救（512K 起步） | `--inline-surgical --inline-surgical-pause-every 64 --inline-surgical-pause-seconds 0.5 --final-surgical --final-surgical-pause-every 64 --final-surgical-pause-seconds 1.0` |
| 极慢抢救（4K 起步） | `--block-size 4K --final-surgical --final-surgical-pause-every 64 --final-surgical-pause-seconds 1.0`（自身已 4K，不启用 inline） |

- GUI 的“温柔抢救 / 极慢抢救”与 CLI 预设走同一份 `extra_scan_args`，会自动带上这些参数；
- **第一段 inline 4K**：512K 读取失败且三态健康检查确认设备在线时，仅对当前块临时降级 4K
  （每成功读 64 个 4K 块暂停 0.5s），读出内容写回同一镜像，计入
  `inline_surgical_recovered_bytes`；
- **第二段 final 4K 确认**：首轮扫描 + Pass 2 都完成后，若 `bad_blocks` 仍有残余，自动调用
  现有 `SurgicalRunner` 以 4K 步长再扫一遍；每成功 64 块暂停 1.0s；读出的数据写回同一镜像、
  裁剪坏块表、写入 `recovered_ranges(source='surgical')`，统计沿用 `surgical_*` 与
  “深度找回合计”；
- 成功结束：`status=done`、刷新 `finished_at` 与 `verified_bad_bytes`、
  `final_surgical_complete=true`；中途掉盘/中断：`status=device_lost`/`paused` 并保存
  pending `surgical_queue`，设备恢复后可 `resume <id>` 或 `surgical <id>` 续跑；
- 日志新增 `[FINAL_SURGICAL]`（开始 / 完成 / 掉线 / 中断；无残余坏块时记一条跳过日志）；
- **旧命令 `scan --gentle --make-image PATH` 默认行为不变**（不 inline、不自动追加 final
  surgical）；体检 / 保守扫描预设不变；无 DB 表/列变更。

### 2. 新增显式 CLI 开关（`scan`）

- `--final-surgical`（默认关）：必须同时给出 `--make-image` / `--create-image`，否则退出码 2
  且不建 DB；
- `--final-surgical-pause-every N`（默认 64）：最终 4K 确认每成功 N 个块主动暂停（0 = 不暂停）；
- `--final-surgical-pause-seconds S`（默认 1.0）：暂停秒数（禁止负数）；暂停时间计入
  surgical 冷却字段，不计入 IO 耗时；
- 参数随 `config_json` 持久化；`resume` 在续传引擎收尾后也会对 `final_surgical=true` 的
  非体检扫描执行最终阶段。

### 3. 修复真实设备 inline 永不生效的 Win32 错误码问题

`winio.read_overlapped` 在真实设备错误时抛 `OSError(1117, message)`：Python 把错误码存在
`.errno=1117`，而 `.winerror=None`。`Win32Reader.read_at` 原来只读 `.winerror`，导致
`ReadError.winerror=None`，inline 资格判断 `winerror is not None` 恒失败（实盘
`inline_surgical_events=0`）。现已用 `winerror or errno` 归一化，并增加真实 `OSError`
形态的回归测试。此前实盘日志里的 `winerror=1117 winerror_name=ERROR_IO_DEVICE` 与
`inline_surgical_events=3` 证明修复有效。

---

## 真实设备验证范围（重要，不是“完整实盘通过”）

### 已确认

- 旧冻结版 V1.3.0 完成扫描后，手动
  `surgical 7 --step 4K --surgical-pause-every 64 --surgical-pause-seconds 1.0`
  找回 331,776 B（324 KiB，81 个 4K 块），剩余 19,607,552 B；证明 Pass 2 后残余坏块内仍有
  可读 4K 页；
- V1.3.1 源码（H:，NTFS，31,004,295,168 B，测试目录隔离 DB/镜像）真实生效：
  - `inline_surgical_events=3`，`recovered_ranges` 中 369 段 `source='inline_surgical'`；
  - inline 累计找回 **1,511,424 B（1.44 MB，369 个 4K 块）**，inline 确认坏
    **61,440 B（60 KB，15 个 4K 块）**；
  - 第一个 512K 失败块 `4,093,902,848–4,094,427,136` 当场找回 507,904 B / 524,288 B，
    仅剩 16,384 B 坏（旧冻结版同偏移手动 surgical 只能找回 163,840 B）；
  - `bad_blocks`/`recovered_ranges`/日志 `[INLINE_SURGICAL]`/报告均反映上述计数。

### 尚未在真机跑到

- 设备在约 8.04 GB（`resume_offset=8,628,994,048`，`scanned_bytes=8,628,932,608`，
  `bad_bytes=61,440`）再次掉线：4K 读取 Error 1117 → 健康检查 CHECK_VERIFY WinError 5 +
  LBA 0 失败 → `pnputil /restart-device` 返回 **50（设备等待系统重启）**；多次 resume 在
  同一位置附近失败退出 3；最终需要手动拔插 H: 或重启 Windows 清除 pnputil 待重启状态；
- **Pass 2、自动 final 4K 阶段没有在真实 H: 盘上执行到**（`rescan_queue`/`surgical_queue`
  为空，无 `surgical_*` 与 `final_surgical_complete` 字段）。final 4K 阶段只由合成介质
  4K 故障注入测试做端到端验证（含镜像写回、报告三类找回口径、掉盘保存断点）；
- 因此本版不能宣称“完整实盘通过”；测试目录断点 `scan #1` 保留，供用户手动拔插/重启后继续
  实盘（详见 `PROGRESS.md` 零补一节与 `docs/HANDOFF_NEXT_SESSION.md`）。

### 风险提示

- 新抢救预设默认启用 inline 4K；inline 的每次 4K 失败会复用原有健康检查/硬错误立即判定
  路径，比对旧 512K 扫描更多出健康检查与可能的软复位尝试，极端濒死设备更易进入 pnputil
  返回 50/3010 的“待系统重启”状态；
- 若设备已极不稳定或不想承担额外复位尝试，请使用旧命令
  `scan --gentle --make-image PATH`（不带 `--inline-surgical --final-surgical`），
  或等设备恢复后手动 `surgical <id>`；
- `--final-surgical` 只在首轮 + Pass 2 完成后才会启动；中途掉盘时先 `resume <id>`
  （恢复设备后）或直接 `surgical <id>` 续跑 4K 队列。

---

## 兼容性

- CLI 命令全保留；`scan` 只新增 3 个可选参数；旧 `scan --gentle --make-image` 默认行为不变；
- 体检 / 保守扫描预设不变；`check` 仍固定不跑 Pass 2 / inline / surgical；
- DB schema 不新增表/列；`final_surgical*` 只存在 `scans.config_json`，
  `final_surgical_complete` 只存在 `scans.stats_json`；V1.3.0 数据库可直接打开；
- 源设备仍只请求 `GENERIC_READ`，不写源盘；不联网、不常驻、不开机自启。

## 验证

- 全量测试：`python -m unittest discover -s tests -t tests -v` → **Ran 296 tests — OK**
  （含新增 `tests/test_rescue_final4k.py` 7 项：预设/GUI 参数与旧 CLI 默认、必须配镜像、
  合成介质 inline+final 端到端、无残余跳过、final 掉盘保存断点、真实 OSError 形态）；
- 冻结版 `resilientdisk.exe --version` → `ResilientDisk 1.3.1`；
- 冻结版 `scan --help` 含 `--final-surgical / --final-surgical-pause-every /
  --final-surgical-pause-seconds` 及 inline 参数；`check --help` / `resume --help` /
  `surgical --help` 退出码 0；
- 冻结版合成 2 MiB 镜像 `scan --image ... --no-fs --block-size 64K --make-image ... --final-surgical
  --final-surgical-pause-every 0 --yes --no-open` 退出码 0，`status=done`，
  `config_json.final_surgical=true`、`final_surgical_pause_every=0`；无残余坏块时 final 阶段
  跳过（无 `surgical_*` / `final_surgical_complete`）；镜像 2 MiB 且 SHA-256 与源一致；
  输出 6 份报告（HTML/JSON/MD/3 CSV）；数据/日志重定向到 `tests\.tmp\v131_frozen`，
  发布目录不含 logs/db；
- 冻结版 PE 版本资源：`FileVersion=1.3.1.0`、`ProductVersion=1.3.1.0`、
  Company/Product=`ResilientDisk`；onedir 含 `_tkinter.pyd` / `tcl86t.dll` / `tk86t.dll`；
- 全量测试日志：`tests\.tmp\full_final.log`（修复后 296）与 `tests\.tmp\full_v131.log`（最终）。

## 发布包

- 文件：`dist\resilientdisk-V1.3.1-win64.zip`
- 大小：**11,974,406 字节**
- 文件数：**953 个文件**（zip 另含 1 个 `_internal/` 目录条目，共 954 条目）
- SHA256：`E42C1966A658A463AD2389B59C60A5EE8BF9EA2684F5D0E6742B44A64680BC8F`
- onedir 目录：`dist\resilientdisk\`，**27,799,201 字节**（953 个文件，含 Tk/Tcl 运行时与 `fix_drive_letter.bat`）
- `resilientdisk.exe`：**2,305,073 字节**，SHA256：`0921D2681EA35C6C7D810A331E9480F95E4BF4A88CDDB030AFA1EA4363FD5BC0`
- 解压版冒烟：`--version` → `ResilientDisk 1.3.1`，help 退出码 0，无 logs/db。

## 已知限制

- 真实 H: 盘上 Pass 2 与自动 final 4K 尚未跑到，待用户手动拔插/重启后继续实盘；
- inline 4K 在极端濒死设备上的软复位/待重启风险见上；
- 4Kn 设备仍未实机验证；未签名发布，SmartScreen 可能提示“未知发布者”。
