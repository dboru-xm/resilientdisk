# ResilientDisk V1.3.2

> 健康判定修复 · 真实 scan #8 的“假掉盘 / 51 次软复位”复盘 · 健康检查诊断字段 · CHECK_VERIFY access=0 回退 ·
> 离线短退避复测 · inline 块内健康检查节流

**V1.3.2 是 V1.3.1 的补丁版本：无 CLI 参数变化、无数据库 schema 变更、不写源设备。**

---

## 为什么要发 V1.3.2

在冻结版 V1.3.1（`D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\`）上，整盘 scan #8 已完成：
`status=done`、414.23 s、31,004,295,168 B 全部处理，`bad_bytes=1,187,840`，inline 15 次找回 6,938,624 B，
自动 final 4K 也跑完（19/19 个任务，确认 residual 1,187,840 B、找回 0 B）。

但用户观察到：

- 资源管理器一直显示 H: 在，没有掉盘；
- 日志却有 **51 条 `[LOST] 触发掉盘熔断`** 与 **51 次 `pnputil` 软复位**（全部成功，平均 0.771 s 恢复）。

复盘日志/DB/Windows System 日志后的原因：

1. 51 条 `[LOST]` 的 health 全部是 `失败（check_verify，WinError 5）`，**没有一条 `盘符已消失`**；
   判离线时 `GetLogicalDrives` 仍报告 H: 存在——所以资源管理器看到盘是合理的；
2. **72 条“在线”BAD_REGION 也全部 `check_verify_ok=false lba0_ok=true`**：CHECK_VERIFY 在这次运行中
   从未成功过一次，“在线”实际只靠单次 LBA 0 读成功；
3. 51 条 `[LOST]` **全部发生在 inline 4K 区块内部**；inline 每个失败的 4K 都立即做健康检查，
   一旦紧接的 LBA 0 单次探测失败，就判 `online=False` → `DeviceLost` → 自动软复位 → 第 1 次探测就绪
   → 从同一 4K 继续；
4. System 日志窗口内没有 USB 断开事件；只有 2 条 disk 51 与 3 条 Kernel-PnP 225（正好对应 3 次 pnputil
   主节点返回 3010、改重启 USB 父节点成功的时刻）。

准确描述是：**盘符仍在、但 CHECK_VERIFY 与单次 LBA 0 探测都失败，程序把它当设备离线并自动软复位**，
不是真的拔盘。旧 `HealthCheck` 没保存 `lba0_winerror/lba0_message`，日志无法再区分 LBA 0 是超时、
拒绝访问还是 1117，这是一处诊断缺口。

> 数据差异说明：scan #7（V1.3.0）坏 19,607,552 B，scan #8（V1.3.1）坏 1,187,840 B。对齐旧坏区后，
> 5,390,336 B 被本次 inline 找回，1,073,152 B 仍坏，13,144,064 B 本次直接 512K 读成功；同时有
> 1,548,288 B inline 找回和 114,688 B 新坏块不在旧坏区内。新预设 512K 失败即 inline 4K、不再逃逸，
> 且同一位置异时读成功/失败本身有波动，因此各次坏块总量不能逐字节直接比较；坏块仍全部来自实际读取，
> final 4K 已复核。

---

## V1.3.2 修改

### 1. 健康检查诊断补齐（`resilientdisk/readers.py`）

`HealthCheck` 新增（均有默认值，兼容旧构造）：

- `drive_letter: bool | None`
- `check_verify_winerror: int | None`、`check_verify_message: str`
- `lba0_winerror: int | None`、`lba0_message: str`

`Win32Reader.health_check` 从 `winio.check_volume_ready` 透传这些字段。
`HealthCheck.describe()` 现在分别打印 CHECK_VERIFY 与 LBA 0 的成败、错误码和原因，并区分：

- `盘符已消失（设备不在线）`；
- `盘符仍在，但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）`；
- 在线时也会提到 `LBA 0 成功` / `CHECK_VERIFY 失败` 以及各自 WinError。

### 2. CHECK_VERIFY 改用 access=0 再试一次（`resilientdisk/winio.py`）

旧 `check_volume_ready` 用 `GENERIC_READ` 打开句柄成功后就 `break`，从不尝试 `access=0`。
实测 `GENERIC_READ` 句柄的 CHECK_VERIFY 一直返回 `ERROR_ACCESS_DENIED(5)`——即使在线时也是它。
现在：第一次 CHECK_VERIFY 返回 5 时，关闭句柄，用 `access=0` 开一个新句柄再调一次 CHECK_VERIFY；
若成功则 `check_verify_ok=true`（多一个不依赖 LBA 0 的独立在线信号）；两者都失败才记录失败。
`check_verify_message` / `lba0_message` 随结果返回给 `HealthCheck`。

> 说明：这是只读查询权限（`access=0`）的 IOCTL 句柄，不请求写入权限，不写源设备。

### 3. 判离线前短退避复测（`resilientdisk/scan.py`）

新增：

- `OFFLINE_CONFIRM_RETRIES = 2`
- `OFFLINE_CONFIRM_DELAY_S = 0.5`
- `confirmed_health_check(reader, timeout_s, control=None)`

首次健康检查为 `verified + online=False` 时，隔 0.5 s 复测（最多再加 2 次，共 3 次）；等待通过
`ScanControl.wait` 可被 Ctrl+C 立即打断。任一次返回在线就按在线处理（不再触发软复位）；三次都失败
才判离线。`ScanEngine._health_check` 与 `SurgicalRunner._check_health` 共用该函数
（`health_checks` 仍按一次逻辑检查计数）。`[LOST]`/`DeviceLost` 文案保留“疑似假死”关键字，
并按 `drive_letter` 说明是盘符消失还是盘符仍在但 IO 探活失败。

### 4. inline 块内健康检查节流（`resilientdisk/scan.py`）

旧逻辑：inline 里每个失败的 4K 都调用 `_note_failure(..., hard_immediate=True)` → 每个坏 4K 都做健康检查
→ 本次出现 124 次健康检查 / 51 次软复位。

新逻辑：进入 inline 前的 512K 失败已经 `force_check` 确认在线；块内 4K 失败改为
`hard_immediate=False`，沿用 `lost_after`（默认 3）连续失败阈值 + `health_min_interval_s`（默认 5 s）
时间节流，达到阈值且过冷却期才做一次健康检查。致命错误码（设备句柄失效/盘符消失等）仍在
`_read_block` 中直接熔断；`inline_surgical_fail_stop`（默认 16）继续限制块内最坏情况。
目标：避免“每个坏 4K → 健康检查 → 软复位 → 重读同一块”的风暴。

---

## 兼容性

- CLI 命令与参数无新增/无变化，旧命令全部可用；
- DB schema 不变（只读 `stats_json`/`config_json`）；旧 DB 直接可用；
- `HealthCheck` 新增字段都在末尾且有默认值；
- `surgical` / `verify` / `check` 子命令语义不变；`ScanEngine` 与 `SurgicalRunner` 共享离线复测；
- 源设备仍只请求 `GENERIC_READ`（健康检查的 IOCTL 优先 `GENERIC_READ`，被拒后才用 `access=0` 只读查询；
  LBA 0 探测用 `GENERIC_READ`）；不联网、不常驻、不开机自启。

## 验证

- 新增 `tests/test_v132_health.py` **9 项**：CHECK_VERIFY `access=0` 回退成功；LBA 0 OSError(1117)
  错误码/消息保留；LBA 0 超时 message 且 `lba0_winerror=None`；`describe()` 区分盘符消失/盘符仍在 IO
  无响应/在线时提到 CHECK_VERIFY 失败与 LBA0 成功；`Win32Reader.health_check` 透传字段；首次离线后
  复测在线 → 返回 `escape` 不抛 `DeviceLost`；持续离线 → 3 次检查后抛 `DeviceLost`（含“盘符仍在”
  与“疑似假死”）；inline 合成 1 MiB 坏块前 512K → `health_calls=1`（旧逻辑 17）；
- 同步更新 `tests/test_health_rescan.py` 两处 exact `health_calls` 断言为 `1 + OFFLINE_CONFIRM_RETRIES`；
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 305 tests — OK**；
- 冻结版冒烟：`resilientdisk.exe --version` → `ResilientDisk 1.3.2`；help 退出码 0；合成镜像
  scan/--final-surgical 端到端通过；PE 版本资源 `FileVersion=1.3.2.0` / `ProductVersion=1.3.2.0`。

> **本版修复尚未在真实 H: 盘上复测**，以上仅为合成/单元测试结果；真机复测建议见
> `docs/HANDOFF_NEXT_SESSION.md` 与 `PROGRESS.md` 零补二节。

## 发布包

- 文件：`dist\resilientdisk-V1.3.2-win64.zip`
- 大小：**11,976,985 字节**
- 文件数：**953 个文件**（zip 另含 1 个目录条目，共 954 条目）
- SHA256：`C58F6385E54AA90032627E892347FA4ADF1CE902C4939F6056C57CD0E1015D96`
- onedir 目录：`dist\resilientdisk\`，**27,803,765 字节**（953 个文件，含 Tk/Tcl 与 `fix_drive_letter.bat`）
- `resilientdisk.exe`：**2,306,739 字节**，SHA256：`CED672A846B14E611201498543564D7832505D90CD9A64C3C1CD15832D0018A6`
- 解压版冒烟：`--version` → `ResilientDisk 1.3.2`，help 退出码 0，无 logs/db。

## 发布流程（自 V1.3.2 起）

见 `docs/RELEASE_WORKFLOW.md`：每个交付包一个新 annotated tag 并立即推送 `master` + tag；已推远端 tag
只读，不改指向/不删除/不重命名/不 force-push；小版本“合并”只在 Gitee Release/展示层汇总，底层 tag 全保留。
已推送：`v1.3.0`（补推）、`v1.3.1`、`v1.3.2`（本版）。

## 已知限制

- V1.3.2 修复待真机复测；LBA 0 在当时的具体错误原因只有重测后才能确认；
- inline 4K 在极端濒死设备上仍可能触发软复位；`pnputil` 返回 50/3010 时需手动拔插或重启 Windows；
  不想承担可用旧命令 `scan --gentle --make-image PATH`（不带 `--inline-surgical --final-surgical`）；
- 4Kn 设备仍未实机验证；未签名发布，SmartScreen 可能提示“未知发布者”。
