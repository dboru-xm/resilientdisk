# ResilientDisk 交接（V1.3.1 已收尾打包，待用户真机续测）

> 更新时间：2026-12-15（Asia/Shanghai）
> 仓库：`D:\DeepSeek Harness工作区\ResilientDisk`
> 状态：**源码收尾、全量回归、文档、重新打包、本地提交 + tag 均已完成**。
> 接下来由用户手动拔插 H: / 重启 Windows 后继续真机实盘；无遗留源码/打包待办。

## 0. 一句话状态

V1.3.1 已打包为 `dist\resilientdisk-V1.3.1-win64.zip`（953 文件，SHA256 见下），
本地提交并新增 annotated tag `v1.3.1`；原 `v1.3.0` / `v1.2.0` / `v1.0.1` 未动，未推送。
真实 H: 盘上 **inline 4K 已验证生效并找回 1,511,424 B**；设备在约 8.04 GB（8,628,994,048）
掉线并进入 `pnputil` 返回 50“设备等待系统重启”状态，**Pass 2 与自动 final 4K 尚未在真机跑到**，
所以不能宣称完整实盘通过。旧的 `D:\ResilientDisk Releases\resilientdisk-V1.3.0-win64` 目录
（含旧 exe 与扫描证据）未覆盖、未移动；本次真机数据只在新增的 `测试目录`。

## 1. 本会话已完成

- **全量回归**：`python -m unittest discover -s tests -t tests -v` → **Ran 296 tests — OK**
  （日志 `tests\.tmp\full_final.log`；版本 bump 后再跑 `tests\.tmp\full_v131.log`，仍 296 OK）；
- **版本 bump 到 1.3.1**：`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`
  （`(1,3,1,0)` / `1.3.1.0`）、`tests/test_v110_features.py` 版本断言同步；
- **重新构建**：`build_exe.bat --skip-smoke`（日志 `tests\.tmp\build_v131_final.log`），
  onedir + `--noupx` + version resource，含 Tk/Tcl（`_tkinter.pyd` / `tcl86t.dll` / `tk86t.dll`），
  `dist\resilientdisk` 不含 logs/db；包内 README 与仓库 README SHA-256 一致；
- **文档回填**：`PROGRESS.md`（零补一节：真实结果 + 收尾/构建/发布命令）、`README.md`
  （V1.3.1 变更、预设、风险提示、构建命令/测试数）、`docs/DEVLOG.md`（版本历史 + 3.17 真实结果）、
  `AGENTS.md`、新增 `docs/RELEASE_NOTES_V1.3.1.md`、本文件更新；
- **风险决定**：保留当前预设行为（inline 4K + final 4K），在 README / Release Notes / AGENTS /
  PROGRESS 明确写明极端濒死设备风险与旧命令回退方式（不改变 V1.2.0 inline 机制，未在未重测下改核心 IO）；
- **提交与 tag**：本地 commit + annotated tag `v1.3.1`（提交号见 `git log -1`），未 `git push`。

## 2. 产物与校验

| 项目 | 值 |
|---|---|
| 发布包 | `dist\resilientdisk-V1.3.1-win64.zip`，**11,974,406 字节**（953 文件 + 1 目录条目） |
| 发布包 SHA256 | `E42C1966A658A463AD2389B59C60A5EE8BF9EA2684F5D0E6742B44A64680BC8F` |
| onedir | `dist\resilientdisk\`，**27,799,201 字节**，953 文件 |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,305,073 字节**，SHA256 `0921D2681EA35C6C7D810A331E9480F95E4BF4A88CDDB030AFA1EA4363FD5BC0` |
| PE 版本 | `FileVersion=1.3.1.0`、`ProductVersion=1.3.1.0`、Company/Product=ResilientDisk |

冻结版冒烟（数据/日志重定向到 `tests\.tmp\v131_frozen_final`；`tests\.tmp\v131_extract` 为 zip 解压）：

- `resilientdisk.exe --version` → `ResilientDisk 1.3.1`（退出码 0）；
- `scan --help` 含 `--final-surgical` / `--final-surgical-pause-every` /
  `--final-surgical-pause-seconds` 与 inline 参数；`check/resume/surgical --help` 退出码 0；
- 冻结版合成 2 MiB 镜像 `scan --image ... --no-fs --block-size 64K --retries 0 --cooldown 0
  --make-image ... --final-surgical --final-surgical-pause-every 0 --yes --no-open` 退出码 0：
  `status=done`、`config_json.final_surgical=true`、`final_surgical_pause_every=0`；
  无残余坏块时 final 阶段跳过（无 `surgical_*` / `final_surgical_complete`）；
  镜像 2,097,152 B 且 SHA-256 与源一致，输出 6 份报告；数据/日志未写进发布目录；
- 冻结版 `--final-surgical` 不配 `--make-image` → 退出码 2，不建 DB；
- 解压 zip 得 953 文件，含 `fix_drive_letter.bat`，无 logs/db，`--version` 为 1.3.1，help 退出码 0。

## 3. 真实 H: 盘结果（测试目录，最终 DB 快照）

- 目录：`D:\ResilientDisk Releases\resilientdisk-V1.3.0-win64\测试目录`
- DB：`测试目录\data\resilientdisk.db`（scan_id=1；测试隔离，未动 `%LOCALAPPDATA%` DB）
- 镜像：`测试目录\ResilientDisk_Images\rescue_source_test.img`（31,004,295,168 B）
- 日志：`测试目录\logs\resilientdisk_20261215_200658.log`（主 run）及
  `…201122.log` … `…201304.log`（多次 resume）
- 报告：`测试目录\ResilientDisk_Reports\scan_real\`（掉盘时生成的 partial）
- 最终 DB 快照（`updated_at=2026-12-15T20:13:07+08:00`）：
  - `status=device_lost`、`resume_pass=1`、`resume_region=13`、`resume_offset=8,628,994,048`
  - `scanned_bytes=healthy_bytes=8,628,932,608`、`bad_bytes=61,440`
  - `inline_surgical_events=3`、`inline_surgical_recovered_bytes=1,511,424`
    （369 个 4K 块 / `recovered_ranges` 369 段 `source='inline_surgical'`）、
    `inline_surgical_bad_bytes=61,440`（15 个 4K 坏块）、`inline_surgical_cooldown_s=2.0`
  - `rescued_bytes=0`、`rescan_queue` 为空（Pass 2 未开始）、`surgical_queue` 为空、
    无 `surgical_*` / `final_surgical_complete`（自动 final 4K 未执行）
  - `auto_reset_attempts=17`（多次 resume 累计）、`auto_reset_success=true`、`auto_reset_circuit_broken=1`
- 三次 inline 事件（512K 失败块起止 → 找回 / 确认坏）：
  - `4,093,902,848–4,094,427,136` → 507,904 B / 16,384 B
  - `8,608,022,528–8,608,546,816` → 512,000 B / 12,288 B
  - `8,609,071,104–8,609,595,392` → 491,520 B / 32,768 B
- 最后一次（20:13:07）在 8,628,994,048 读 4K 得到 Error 1117 → 健康检查离线
  （CHECK_VERIFY WinError 5 + LBA 0 失败）→ `pnputil /restart-device` 返回 50
  （设备等待系统重启）；该次日志无 `[END]`，`run_status_loop.txt` attempt=4 无退出记录
  （进程随后被中止）。之后多次 resume 同一 offset 附近失败退出 3；USB Hub 复位尝试被用户中止。
- 已确认无残留 python / powershell / resilientdisk 测试进程（本会话最后检查）。

## 4. 下一步（用户手工，仍是未完成的关键验证）

1. 手动拔插 H:，或重启 Windows 清除 `pnputil` 待重启状态；恢复前不要再反复读坏盘。
2. 以管理员身份用**新 V1.3.1 包**（或仓库源码）在测试目录同一 DB/镜像上续传：例如设置
   `RESILIENTDISK_DATA=<测试目录>\data`、`RESILIENTDISK_LOG_DIR=<测试目录>\logs`，
   运行 `resilientdisk.exe resume 1 --manual-wait 5 --no-open`；先前用过的源码 runner 在
   `tests\.tmp\run_real_resume_final4k.py` 等（未提交、保留）。
3. 重点观察：设备恢复后能否走完首轮 → Pass 2 → `[FINAL_SURGICAL]` 自动 final 4K；
   最终 `status=done`、`final_surgical_complete=true`、`verified_bad_bytes` 与报告口径。
   只有真实跑到并核对后才能把“final 4K 真机未跑到”的说明改为已通过；
   按实际结果回填 `PROGRESS.md`（不要提前写成功）。
4. 如设备再次进入 pnputil 待重启，按 README 风险提示处理；不要覆盖/移动
   `D:\ResilientDisk Releases\resilientdisk-V1.3.0-win64` 旧证据与旧 exe。
5. 推送/发布由用户在有凭据网络环境执行（命令见 `PROGRESS.md` 零补第 4 节）；`v1.3.1` tag 已在本地。

## 5. 关键文件

- `resilientdisk/presets.py`：两个抢救预设 `extra_scan_args`；
- `resilientdisk/cli.py`：`_run_final_surgical`、`cmd_scan` / `cmd_resume` 收尾调用、
  `--final-surgical*` 参数；
- `resilientdisk/readers.py`：`winerror or errno` 归一化；
- `tests/test_rescue_final4k.py`（新，7 项）；`tests/test_v110_features.py`（版本断言）；
- `PROGRESS.md` 零补一节（真实结果 + 收尾/构建）；`docs/RELEASE_NOTES_V1.3.1.md`；
- `docs/DEVLOG.md` 3.17；`README.md`；`AGENTS.md`。
