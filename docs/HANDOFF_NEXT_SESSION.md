# ResilientDisk 交接（V1.3.2 已收尾打包推送，待真机复测）

> 更新时间：2026-12-16（Asia/Shanghai）
> 仓库：`D:\DeepSeek Harness工作区\ResilientDisk`
> 状态：**V1.3.2 代码、回归测试（305 OK）、文档、打包、本地提交与推送 `master` + tag 已完成**。
> 下一步是用户用 V1.3.2 冻结版在 H: 盘上复测健康判定修复；无遗留源码/打包待办。

## 0. 当前版本与 Git

- 当前版本 **1.3.2**；提交/ tag 见 `git log -1` 与 `git ls-remote --tags origin`；
- 已推送 Gitee `origin`（`git@gitee.com:dboru/resilientdisk.git`）：
  - `v1.3.1`（提交 `dc74d9b`）先推；`v1.3.0` tag 已补推（提交 `103628a`，此前已随 master 在远端）；
  - `v1.3.2`（本版，commit + annotated tag）已推 `master` 与 tag；
  - 旧 tag 均未改写；发布流程已写入 `docs/RELEASE_WORKFLOW.md`。
- **已推 tag 只读**：不改指向/不删除/不重命名/不 force-push；每个交付包一个新 tag 并立即推送。
  小版本“合并”只放在 Gitee Release 说明/展示层，底层 tag 全保留。

## 1. 上轮真机结果（V1.3.1 冻结版 scan #8，为什么发 V1.3.2）

- 运行位置：`D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\`；证据**:不要覆盖或移动**：
  - 日志 `logs\resilientdisk_20261215_203353.log`（573 行）
  - 报告 `ResilientDisk_Reports\scan_20261215_203353\scan-8-report.md/.json`（6 份）
  - 镜像 `ResilientDisk_Images\rescue_20261215_203322.img`（31,004,295,168 B）
  - DB `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 的 scan #8；
- 结果：20:34:34→20:43:21（414.23 s），`status=done`，`scanned=healthy=31,003,107,328`，
  `bad_bytes=1,187,840`，慢块 0；inline 15 次事件、找回 6,938,624 B（1,694 个 4K 段）；
  自动 final 4K 跑完 19/19（扫 1,187,840 B、找回 0）；`escaped_bytes=0`、`rescan_jobs=0`；
- 异常：`auto_reset_attempts=51`、`health_checks=124`、`health_online=72`、`health_offline=51`；
- 原因：51 条 `[LOST]` 的 health 全是 `check_verify WinError 5`，**没有一条“盘符已消失”**（判离线时
  盘符位图仍在）；72 条在线也全部 `check_verify_ok=false lba0_ok=true` → CHECK_VERIFY 从未成功，
  在线只靠单次 LBA 0；`[LOST]` 全在 inline 块内（每个失败 4K 原本都 `hard_immediate=True` 强检）。
  51 次 pnputil 软复位全部成功（3 次主节点 3010 后 USB 父节点成功）；每次轮询第 1 次就绪；
  System 日志无 USB 断开事件（只有 2 条 disk 51、3 条 Kernel-PnP 225 对应 3010 回退）。
  → 不是物理掉盘，是“盘符仍在但 CHECK_VERIFY 与单次 LBA 0 探活都失败”被判离线并自动软复位。
- 数据差异：scan #7 坏 19,607,552 B → scan #8 坏 1,187,840 B。旧坏区中 5,390,336 B 被 inline 找回、
  1,073,152 B 仍坏、13,144,064 B 本次直接 512K 读成功；另有 1,548,288 B inline 找回不在旧坏区、
  114,688 B 新坏块不在旧坏区。新预设不再逃逸 + 同位置异时读成败有波动 → 不能逐字节直接比。

## 2. V1.3.2 改了什么（详见 RELEASE_NOTES_V1.3.2.md / DEVLOG 3.18）

- `readers.HealthCheck` 新增 `drive_letter/check_verify_winerror/check_verify_message/lba0_winerror/lba0_message`
  （默认值兼容）；`describe()` 分别打印两次探测的错误/原因，区分“盘符已消失”与
  “盘符仍在但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）”；`Win32Reader.health_check` 透传；
- `winio.check_volume_ready`：GENERIC_READ 的 CHECK_VERIFY 返回 `ERROR_ACCESS_DENIED(5)` 后，
  用 `access=0` 句柄再试 CHECK_VERIFY（旧代码打开成功就 break）；成功则 check_verify_ok=true；
- `scan.confirmed_health_check`：首次 `verified + online=False` 后隔 0.5 s 复测最多 2 次（共 3 次；
  Ctrl+C 可打断），任一次在线即在线，全失败才离线；ScanEngine 与 SurgicalRunner 共用；
- inline 块内失败 4K 由 `hard_immediate=True` 改为 `False`：沿用 `lost_after` 连续失败阈值 +
  `health_min_interval_s`（默认 5 s）节流；致命错误码仍在 `_read_block` 立即熔断；
  `inline_surgical_fail_stop` 默认 16 仍限制；
- 无 CLI 参数/DB schema 变化；不写源设备。

## 3. 测试 / 构建产物

- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 305 tests — OK**
  （`tests\.tmp\full_v132.log` 最终；`full_v132_pre.log` 版本 bump 前也 305 OK）；
  新增 `tests/test_v132_health.py` 9 项；`tests/test_health_rescan.py` exact `health_calls` 断言已更新；
- 构建：`build_exe.bat --skip-smoke`（日志 `tests\.tmp\build_v132.log`）；
- 冒烟：`tests\.tmp\v132_frozen`（数据/日志重定向）、`tests\.tmp\v132_extract`（zip 解压）：

| 项目 | 值 |
|---|---|
| 发布包 | `dist\resilientdisk-V1.3.2-win64.zip`，**11,976,985 字节**，953 文件 + 1 目录条目（954 条目） |
| 发布包 SHA256 | `C58F6385E54AA90032627E892347FA4ADF1CE902C4939F6056C57CD0E1015D96` |
| onedir | `dist\resilientdisk\`，**27,803,765 字节**，953 文件 |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,306,739 字节**，SHA256 `CED672A846B14E611201498543564D7832505D90CD9A64C3C1CD15832D0018A6` |
| PE 版本 | `FileVersion=1.3.2.0`、`ProductVersion=1.3.2.0`、Company/Product=ResilientDisk |

- 冻结版 `--version` → `ResilientDisk 1.3.2`；`scan/check/resume/surgical --help` 退出码 0；
  合成 2 MiB `--final-surgical` 端到端退出码 0、`status=done`、`bad_bytes=0`、final 跳过、
  镜像 SHA256 与源一致、6 份报告；`--final-surgical` 缺镜像退出 2 不建 DB；解压 953 文件、含
  `fix_drive_letter.bat`、无 logs/db、README 与仓库一致、含 Tk/Tcl；
- 另已放一份解压目录+zip 到 `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 与
  `resilientdisk-V1.3.2-win64.zip`（如存在）；旧 v1.3.1 / v1.3.0 目录未动。
- 文档：`docs/RELEASE_WORKFLOW.md`（新，tag 流程）、`docs/RELEASE_NOTES_V1.3.2.md`（新）、
  `README.md`、`docs/DEVLOG.md` 3.18、`AGENTS.md`、`PROGRESS.md` 零补二节、本文件。

## 4. 下一步（用户真机复测，唯一待办）

1. 用 `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\resilientdisk.exe`（管理员）在 H: 上
   做一轮温柔抢救/或针对已知坏区验证；**不要覆盖/移动 v1.3.1 的 scan #8 证据**；
2. 重点观察新日志：
   - `[BAD_REGION]`/`[LOST]` 的 `health=` 是否分别打印 `CHECK_VERIFY 失败(...)` 与
     `LBA 0 失败（WinError X）：...` 或 `LBA 0 失败：读取偏移 0 超时（>3s）`；
   - 是否出现 `check_verify_ok=true`（access=0 回退成功）；`auto_reset_attempts` 是否明显下降；
   - 是否仍能整盘完成并跑 final 4K；
3. 若结果出来：按实际回填 `PROGRESS.md`（V1.3.2 真机结果）与 release notes，不要提前写“真机通过”；
   如仍需修复 → 新版本 `v1.3.3`（新 tag，不改 v1.3.2）；Gitee Release 附件上传由用户确认。
4. 旧 `测试目录`（`resilientdisk-V1.3.0-win64\测试目录` scan #1，V1.3.2 改动前中断）与 v1.3.1 的
   scan #8 证据都在；V1.3.2 新测试建议使用新的数据/镜像路径，不动旧证据。

## 5. 关键文件

- `resilientdisk/winio.py`、`resilientdisk/readers.py`、`resilientdisk/scan.py`、`resilientdisk/surgical.py`；
- `tests/test_v132_health.py`（新，9 项）、`tests/test_health_rescan.py`、`tests/test_v110_features.py`；
- `docs/RELEASE_WORKFLOW.md`、`docs/RELEASE_NOTES_V1.3.2.md`、`docs/DEVLOG.md` 3.18；
- `PROGRESS.md` 零补二节；`README.md`；`AGENTS.md`。
