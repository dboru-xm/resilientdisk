# ResilientDisk 下一会话交接：V1.3.2 check 模式“坏块后 20GB 全判坏”误判（待修复）

> 更新时间：2026-12-16 18:40（Asia/Shanghai）
> 仓库：`D:\DeepSeek Harness工作区\ResilientDisk`
> 代码基线：tag `v1.3.2` = 提交 `643b683`（已推 Gitee；`v1.3.2` tag 对象 `3854c51`）。
> 本轮（2026-12-16）**只修改了 `README.md` 与本交接文件**（docs-only 提交），**没有改任何源码/测试**。
> 下一会话目标：修复本交接描述的 check 模式误判，补测试，按 `docs/RELEASE_WORKFLOW.md` 出 **V1.3.3**。

---

## 0. 一句话结论

V1.3.2 真机 `check`（H:，NTFS，31,004,295,168 B，标准体检）跑了 97.58 s，状态 `done`；
报告说健康 8.07 GB、坏块 20.8 GB（坏块率 72.053%）。**真实原因不是后 20 GB 都坏了**：
设备在 `8,678,289,408` 附近连续返回 `WinError 1110`（`ERROR_MEDIA_CHANGED`，FormatError:
“驱动器中的媒体可能已更改。”），两次 512K 失败后先触发逃逸；逃逸探测全部快速失败，但
`_note_failure` 的 5 秒健康检查节流把本应发生的掉盘判定吞掉了；`_escape` 39ms 内跑完 669 次
探测，循环到区域末尾，把 `8,679,337,984–31,004,295,168` 整段 **22,324,957,184 B**
记成“逃逸模式跳过（未逐 4K 验证）”的 bad；check 固定 `rescan_enabled=False`，不会补扫/纠正，
最终以 `done` 结束并计入报告坏块率。**这是程序判定链路的 bug，不是 20GB 真的坏块。**

---

## 1. 旧真机证据（不要覆盖或移动）

位置：`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`（V1.3.2 冻结版，`argv=wizard`）。

### 1.1 H: 标准体检 scan #9（本次 bug 现场）

- 日志：`logs\resilientdisk_20261216_152910.log`（15 行，15:29:10 → 15:30:48）
- 报告：`ResilientDisk_Reports\check_20261216_152910\check-9-report.md` / `.json`
- DB：`%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 的 scan #9；
  plan：`%LOCALAPPDATA%\ResilientDisk\scans\9\plan.jsonl`（14 个 region；region 13 = 3,221,487,616–31,004,295,168 free）
- 报告内容：结论 **建议尽快备份**；健康率 27.947% / 8.07 GB，慢块率 0，坏块率 72.053% / 20.8 GB；
  “状态 done / 已检查 28.9 GB”；Top5 受影响文件未定位到。
- DB `config_json`（关键）：`mode=check`、`check_preset=standard-check`、`block_size=524288`、
  `timeout_s=10.0`、`retries=0`、`slow_ms=1000`、`lost_after=3`、`probe_timeout_s=5.0`、
  `escape_after=2`、`escape_step=1048576`、`escape_max_step=33554432`、`probe_size=4096`、
  `forced_escape_step=4194304`、`health_min_interval_s=5.0`、`cooldown_s=0`、`gentle=false`、
  `rescan_enabled=false`、`inline_surgical=false`、强制 `--no-rescan`/`--no-blacklist`。
- DB `stats_json`（关键）：`status=done`、`elapsed_s=97.58`、
  `scanned_bytes=healthy_bytes=8,664,657,920`、`bad_bytes=22,339,637,248`、
  `slow_bytes=0`、`escaped_bytes=22,336,491,520`、`escape_count=4`、`escape_probes=673`、
  `forced_escapes=2`、`blocks=16543`、`health_checks=3`、`health_online=3`、`health_offline=0`、
  `rescan_jobs=0`、`rescued_bytes=0`、`inline_surgical_events=0`。
- DB `bad_blocks` 10 行（6 行真实 512K 失败 + 4 行逃逸跳过，合计 bad 22,339,637,248 B）：
  - `4,093,902,848–4,094,427,136` 512K（winerror 1117） + 逃逸 `4,094,427,136–4,098,621,440` 4MB
  - `8,608,550,912–8,609,075,200` 512K（1110） + `8,609,075,200–8,609,599,488` 512K（1110） + 逃逸 `8,609,599,488–8,612,745,216` 3MB
  - `8,629,002,240–8,629,526,528` 512K（1117） + 逃逸 `8,629,526,528–8,633,720,832` 4MB
  - `8,678,289,408–8,678,813,696` 512K（1110） + `8,678,813,696–8,679,337,984` 512K（1110）
  - **`8,679,337,984–31,004,295,168` = 22,324,957,184 B，attempts=669，error=“逃逸模式跳过：该区间未逐 4K 验证（坏区边界为保守估计）”**

### 1.2 日志时间线（`resilientdisk_20261216_152910.log`）

- `15:29:52.575` 第一次 `[BAD_REGION]`：offset 4,093,902,848，winerror=1117，health 正常（lba0），设备在线
  → `[BAD_BLOCK]` 512K；`15:29:52.578` 逃逸 4MB（未验证）。
- `15:30:45.308` `[BAD_BLOCK]` 1MB（2×512K，attempts=2），起始 8,608,550,912，**winerror=1110**；
  `15:30:45.316` 健康检查在线（lba0）→ 逃逸 3MB（probes=2）→ 之后继续健康扫描。
- `15:30:46.957` `[BAD_REGION]` offset 8,629,002,240，winerror=1117，health 正常（lba0）→ 逃逸 4MB。
- `15:30:48.306` `[BAD_BLOCK]` 1MB，起始 8,678,289,408（2×512K，attempts=2），**winerror=1110**。
  此时连续失败 `streak=2`：`< lost_after=3`，尚未做健康检查；但 `bad_streak >= escape_after=2`
  → 主循环直接进入 `_escape`。
- `15:30:48.346` `[BAD_BLOCK]` 逃逸模式跳过：8,679,337,984–31,004,295,168，22,324,957,184 B，
  **probes=669，duration_ms=39**，unverified=true。
- `15:30:48.348` `[END] status=done exit_code=0`。**`15:30:46.957` 之后再无 `[BAD_REGION]` / `[LOST]`**，
  `health_checks` 停在 3（`health_online=3`、`health_offline=0`）。

### 1.3 同目录 K: 的 scan #10（不是本 bug；用作 V1.3.2 诊断字段的正面证据）

- 日志：`logs\resilientdisk_20261216_154642.log`（15:46:42 → 16:24:33，31 行）；
  报告：`ResilientDisk_Reports\scan_20261216_154644\scan-10-report.*`；镜像
  `ResilientDisk_Images\rescue_20261216_154624.img`（16,007,561,216 B，FAT32，`aigo R3366`）。
- 结果：`status=device_lost`，退出 3；scanned 1,229,357,056、healthy 1,209,434,112、slow 19,922,944、
  bad 524,288；`auto_reset_attempts=1`、`auto_reset_success=false`、`auto_reset_skipped=2`、
  `auto_reset_circuit_broken=1`；15:58:54、16:12:42、16:14:36 三次 `[LOST]`。
- 日志中的 **V1.3.2 新诊断已生效**：
  `health="失败（check_verify，WinError 5）；CHECK_VERIFY 失败（WinError 5）：[Errno 5] 拒绝访问。；
  LBA 0 失败（WinError 21）：[Errno 21] 设备未就绪。；盘符仍在，但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）"`。
  这是真正设备离线/未就绪的案例；说明新增诊断字段能区分“盘符仍在但 IO 无响应”。
- 注意：这一条是另一个盘的温柔抢救（有 inline+final），**不是** check #9 的根因；不要把它和 H: 的 bug 混在一起。

---

## 2. 根因（代码级）

1. **check 的参数组合天然容易踩坑**（`resilientdisk/cli.py::_check_config`，约 401–466 行）：
   `escape_after=2`、`lost_after=3`、`rescan_enabled=False`、`inline_surgical=False`、`gentle=False`、
   `cooldown_s=0`、`probe_timeout_s=5.0`、`health_min_interval_s` 未显式给（默认 5.0）。
   `escape_after(2) < lost_after(3)`：第 2 次 512K 失败就已经满足逃逸条件，第 3 次失败才会触发
   健康检查。主循环 `resilientdisk/scan.py` 约 1337–1340 行：
   `if forced or (self._bad_streak >= escape_after and remaining > escape_step): ... self._escape(...)`。
   因此两次 1110 后**没做健康检查**就进了 `_escape`。
2. **`_note_failure` 的节流只在“没过阈值”之外生效，会吞掉跨阈值那次检查**
   （`scan.py::_note_failure` 约 675–777 行）：`15:30:46.957` 刚做过一次在线健康检查；
   到 `15:30:48` 仅约 1.4 s，小于 `health_min_interval_s=5.0`。进 `_escape` 后第一次 4K 探测失败
   使 `_consecutive_failures` 达到 3，但 `_note_failure` 在约 706–713 行的节流分支
   `if ... interval > 0 and (time.monotonic() - self._last_health_check_at) < interval: return "continue"`
   直接返回，不调用 `_health_check`，也不重置 streak。`_escape` 的循环（约 833–898 行）
   忽略了 `_note_failure` 的返回值；探测失败（`_read_probe` 返回 None）继续加倍步长。
3. **失败发生得太快，节流窗口永远走不出去**：669 次探测共用 39 ms（1110 立即失败），远小于 5 s；
   每次 `_note_failure` 都在节流分支返回 "continue"；整个逃逸循环没有任何一次健康检查/`[LOST]`。
4. **循环到区域末尾就直接整段记坏**：`_escape` 的最后 `_record_escape(start, region.end, probes, ...)`，
   把从 8,679,337,984 到卷末尾 31,004,295,168 都记为 bad（`error=逃逸模式跳过：该区间未逐 4K 验证`），
   同时 `escaped_bytes/bad_bytes` 巨大；因为 `rescan_enabled=False`（check 固定 `--no-rescan`），
   没有 Pass 2 补扫来纠正，`status` 仍为 `done`，报告按已检查字节算坏块率 72.053%。
5. **附加因素**：`WinError 1110` 不在 `readers.py::DEVICE_HARD_WINERRORS`
   (`set(winio.NOT_READY_WINERRORS) | {31, 1117}`) / `FATAL_WINERRORS` 中，事件名映射
   `eventlog._WINERROR_NAMES` 也没有 1110（日志 `winerror_name=""`）。这使 1110 走普通
   “连续失败阈值”路径；它本身不一定是必须立即熔断的错误（15:30:45/46 两次 1110 后 LBA0 仍可读），
   但应该被诊断和正确处理。**仅把 1110 加进硬错误并不够**，因为 escape 内的节流/忽略问题对任何
   非 hard 错误（或健康检查稍后失联）都成立。

### 2.1 一句话重现条件

`escape_after < lost_after` + `health_min_interval_s` 内的失败 + 设备之后所有 4K 探测快速失败
（如 `ERROR_MEDIA_CHANGED`/`ERROR_NOT_READY`）→ 进入 `_escape` 后节流吞掉跨阈值健康检查 →
整段尾部被记为未验证坏块且 `done`；check 因 `rescan_enabled=False` 无法补扫纠正。

---

## 3. 修复方向建议（交给下一会话评估/实现，尚未改代码）

**P0（必须）：逃逸路径不能再把“连续失败达到阈值但节流中”静默吞掉。**

可选实现方向（任选/组合，但必须覆盖以下不变量）：

- `_escape` 中不能忽略 `_note_failure` 的责任：当逃逸探测连续失败使 streak 达到 `lost_after` 时，
  即使距上次健康检查不到 `health_min_interval_s`，也必须做一次真实健康检查（例如在 `_escape`/`_note_failure`
  增加“跨阈值时强制检查”的规则，或提供 `force_check` 给逃逸调用）。检查确认离线（V1.3.2 的
  `confirmed_health_check` 复测后仍离线）→ 抛 `DeviceLost`，保存断点，状态 `device_lost`，退出 3，
  绝不能继续把整段尾部记成坏块然后 `done`；
- 如果健康检查在线，才允许继续逃逸/记录逃逸区间；同时要保证逃逸探测全失败时 **退出 `_escape`
  前有最后一次健康确认**，避免“循环在节流窗口内跑完 → 从没检查 → 整段当坏”的任何变体；
- 注意不要破坏正常“健康检查在线 → 强制逃逸 → Pass 2 补扫”的既有语义（V1.1.0/V1.2.0 测试），
  也不要重新引入每次坏 4K 都强制检查造成 51 次复位的问题；设计“跨阈值必须检查、之后仍按
  interval 节流”的状态机更合适；
- 检查 `DEVICE_HARD_WINERRORS` / `FATAL_WINERRORS` / `eventlog._WINERROR_NAMES` 是否加入
  1110（`ERROR_MEDIA_CHANGED`）。注意它可能是瞬时媒体变化：15:30:45/46 两次 1110 后 LBA0 仍然可读，
  所以不要简单见到 1110 就无条件认为掉盘；但必须保证健康检查机会不被节流吞掉、事件名可读。

**P0（check 语义/验收）：check 模式不能再把大段未验证逃逸字节当成“已确认坏块”并给出误导性 done 报告。**

- 至少保证设备失联时 `status=device_lost`、退出 3、报告标注未完成/中断，而不是 done；
- 检查 check 报告/结论对 `escaped_bytes` 的措辞：报告当前写“已检查 28.9 GB / 坏块率 72.053%”，
  但实际 `scanned_bytes` 仅 8.66 GB，剩余 22.3 GB 是 unverified escape 跳过；修复后如果仍有逃逸区间，
  建议在报告/JSON 明确区分“已验证坏块”和“逃逸未验证跳过”，不要让 20GB 看起来像已确认坏块；
- 是否调整 check 的 `escape_after`/`lost_after` 顺序/逃逸策略（例如 check 不用激进的 32MB 逃逸，
  或 check 也要确认在线后才逃逸）请下一会话评估，但要以“不能把离线/未响应当坏区跳过”为首要约束。

**P1（可选但建议）：**
- `eventlog._WINERROR_NAMES` 加 `1110: "ERROR_MEDIA_CHANGED"`；
- 给 `check` 的日志/报告增加 `escaped_unverified_bytes` 口径或 UI 警告（若改动报告 schema，需要兼容旧报告）；
- 如果新版本有新增测试/文档，按发布流程 bump 1.3.3、更新 README/PROGRESS/DEVLOG/Release Notes，重打包、
  打新 tag 推送（**不要动 v1.3.2 已有 tag**）。

### 3.1 必须补的回归测试（建议新建 `tests/test_v133_check_escape.py` 或扩展 `tests/test_v132_health.py`）

当前全量：**305 tests OK**（V1.3.2 的 296 + test_v132_health 9）。新增测试后同步更新文档中的总数。

1. **快速失败 + 离线 → DeviceLost，不得 done**：
   构造 reader/合成镜像：先正常读一段（health online），到某偏移后所有读（512K 与 4K probe）立即抛
   `ReadError(..., winerror=1110)`，`health_check` 返回 verified-offline（确认复测 3 次都离线）。
   config 要与 check 类似：`block_size=512K`, `escape_after=2`, `lost_after=3`, `health_min_interval_s=5.0`
   （或更大），`rescan_enabled=False`, `cooldown_s=0`, `probe_timeout_s=5.0`, `max_step=32M`；
   先用一次在线健康检查把 `_last_health_check_at` 设为近期，再让失败发生。断言：
   `ScanEngine.run` 抛 `DeviceLost`（或 CLI 退出 3），DB `status=device_lost`，
   `escaped_bytes` 不应是整段 20GB+的量，`health_offline>=1`，`health_checks` 确实增加。
2. **逃逸内跨阈值强制检查**：可以直接测 `_escape`/`_note_failure` 状态：上一次检查在 5s 内，连续失败到达
   `lost_after`，不能返回 "continue" 而没有一次新的 health_check；断言 health_calls 增加、离线时抛错。
3. **在线逃逸语义保持**：逃逸探测失败但 health_check 在线（LBA0 可读）时，仍应正常记录逃逸区间并把
   区间交给 Pass 2（启用 rescan 的 scan 配置），不得误抛 DeviceLost；旧 `test_escape_online` 等 305 项必须继续过。
4. **CLI check 端到端**：可用 `cmd_check` + monkeypatch `_open_target` 或现有合成测试工具，验证设备离线路径
   的退出码/报告状态不会是 done；如果改动报告字段，更新 `test_v130_features` 的相关断言。
5. **1110 诊断名**（若加映射）：断言 `eventlog.winerror_name(1110) == "ERROR_MEDIA_CHANGED"` 或日志可读。

### 3.2 修复后的交付

- 版本升 **1.3.3**（`__version__`、`pyproject.toml`、`version_info.txt`、版本断言测试）；
- 更新 README（已知问题段落、V1.3.3 变更）、DEVLOG 新节、PROGRESS、RELEASE_NOTES_V1.3.3.md、本 HANDOFF；
- 全量测试、构建 onedir、zip/SHA256、冻结版冒烟；
- 按 `docs/RELEASE_WORKFLOW.md`：提交 → annotated tag `v1.3.3` → `git push origin master` →
  `git push origin refs/tags/v1.3.3`；不要改 `v1.3.0/v1.3.1/v1.3.2` 任何 tag；Gitee Release 附件由用户上传/确认。
- 修好并复测真机前，README 已写“V1.3.2 check 已知问题，待 V1.3.3 修复”；别提前宣称真机通过。

---

## 4. 约束 / 项目规则（务必遵守）

- 先读 `AGENTS.md`（当前版本 V1.3.2、测试 305、标签流程）；硬规则：绝不写源设备；只读源盘；
  修改底层 IO 不动 `fs/`；精确 vs 推断分开；`PROGRESS.md` 同步；发布按 `docs/RELEASE_WORKFLOW.md`；
- **不要覆盖/移动** `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`（本轮证据）、
  `resilientdisk-V1.3.1-win64\`（scan #8）、`resilientdisk-V1.3.0-win64\`（旧证据）。
  新真机测试用新镜像/新报告目录（或新 DB 路径），不要污染旧 DB/报告/日志；
- 不要重新跑/写真实设备来“验证修复”除非用户另行授权并确认设备状态；用合成/单元测试先验证。
- 事件/日志规则：不要改坏现有 305 项测试；`test_health_rescan` 的 `health_calls` 精确断言现为
  `1 + OFFLINE_CONFIRM_RETRIES`；V1.3.2 新增 `confirmed_health_check` 的 0.5s×2 复测语义要保留。
- 本轮仅 docs：`README.md` 新增“边界与忠告”（来自用户 CSDN 文章
  `https://blog.csdn.net/dboru_ito/article/details/172562926`）及 check 已知问题提示；未改代码。

---

## 5. 快速核对命令（只读，供下一会话）

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -3
git status --short
# 现场日志/报告（只读查看）：
Get-Content "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\logs\resilientdisk_20261216_152910.log"
Get-Content "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\ResilientDisk_Reports\check_20261216_152910\check-9-report.md"
# DB（先复制到 workspace tests\.tmp\ 再查；%LOCALAPPDATA%\ResilientDisk\resilientdisk.db 的 scan 9）
# 关键字段：stats_json: scanned_bytes=8664657920, bad_bytes=22339637248,
# escaped_bytes=22336491520, escape_probes=673, health_checks=3, health_offline=0
# bad_blocks最后一行的 attempts=669, start=8679337984, end=31004295168
```

## 6. 关键文件/位置索引

- `resilientdisk/scan.py`：`_note_failure`（约 675–777，节流 706–713）、`_escape`（约 833–898，
  忽略返回/最后 `_record_escape`）、主循环逃逸条件（约 1337–1340）、`_read_probe`（约 602）
- `resilientdisk/cli.py::_check_config`（约 401–466）：check 参数组合
- `resilientdisk/readers.py`：`DEVICE_HARD_WINERRORS` 25 行、`FATAL_WINERRORS` 20 行
- `resilientdisk/eventlog.py`：`_WINERROR_NAMES` 约 59 行起（无 1110）
- `tests/test_v132_health.py`（V1.3.2 新增 9 项）；`tests/test_escape_online.py`、`tests/test_health_rescan.py`、
  `tests/test_inline_surgical.py`（旧行为回归）
- `docs/RELEASE_WORKFLOW.md`；`PROGRESS.md` 零补二节（V1.3.2 记录）；`docs/DEVLOG.md` 3.18；
  `docs/RELEASE_NOTES_V1.3.2.md`
- 旧真机材料：`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\logs\resilientdisk_20261216_152910.log`、
  `...\resilientdisk_20261216_154642.log`、`...\ResilientDisk_Reports\check_20261216_152910\check-9-report.*`、
  `...\ResilientDisk_Reports\scan_20261216_154644\scan-10-report.*`
