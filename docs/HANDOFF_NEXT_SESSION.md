# ResilientDisk 会话交接：V1.3.3 已修复 check 逃逸误判（待真机复测）

> 更新时间：2026-12-16 19:00（Asia/Shanghai）
> 仓库：`D:\DeepSeek Harness工作区\ResilientDisk`
> 上一版现场基线：tag `v1.3.2` = `643b683`（tag 对象 `3854c51`）；本版：`v1.3.3`（annotated tag，
> 提交见 `git log -1` / `git ls-remote --tags origin`）。
> 本轮目标（已完成）：修复 V1.3.2 check 模式“坏块后 20GB 全判坏”的逃逸误判，补测试，出 **V1.3.3**。
> **未在真机 H: 复测**：本版只经过合成/单元测试与冻结版合成镜像冒烟；真机复测前不要宣称实盘通过。

---

## 0. 一页结论

- V1.3.2 check #9（H:，NTFS 31,004,295,168 B，标准体检）97.58s、`done`、报告坏块率 **72.053%**，
  实际根因是：逃逸探测在 39ms 内 669 次快速失败，`health_min_interval_s=5s` 节流把跨阈值健康检查
  吞掉，`_escape` 忽略 `_note_failure` 返回值，一路走到区域末尾把后半段 22,324,957,184 B 记成未验证 bad；
  check 无 Pass 2 纠正，以 `done` 计入报告。**不是后 20GB 都坏。**
- V1.3.3 已修（代码/测试/文档/构建/发布流程）：
  1. `scan.py` 失败串状态 `_streak_health_checked`：新的连续失败串首次达到 `lost_after` 必须真实健康检查，
     不受 `health_min_interval_s` 节流吞掉；同一串检查在线后后续阈值仍按 interval 节流；读成功清零；
  2. `_escape` 探测全失败、记录逃逸区间前 `force_check=True` 做最终健康确认；离线抛 `DeviceLost`
     （保存断点、DB `device_lost`、CLI 退出 3），绝不把尾部记坏块/逃逸；在线才记录并交 Pass 2；
  3. `eventlog` 增 `1110: ERROR_MEDIA_CHANGED`；`DEVICE_HARD_WINERRORS` 加入 1110 触发即时健康检查，
     但**不**加入 `FATAL_WINERRORS`（1110 可为瞬时媒体变化，健康检查判离线才熔断）；
  4. check 报告 JSON/MD 区分 `verified_bad_bytes`（已验证坏块）与 `escaped_unverified_bytes`
     （逃逸未验证跳过，不计入坏块率/已检查字节）；只含逃逸未验证不报健康；未完成结论固定“无法判断”；
  5. 新增 `tests/test_v133_check_escape.py` **11 项**；全量 **316 项通过**（原 305 + 11）。
- 版本号已升 `1.3.3`（`__init__.py` / `pyproject.toml` / `version_info.txt` / 版本断言测试）；
  已构建 `dist\resilientdisk\` 与 `dist\resilientdisk-V1.3.3-win64.zip`；测试/构建/冒烟记录见 `PROGRESS.md`
  零补三节与 `docs/RELEASE_NOTES_V1.3.3.md`；已按 `docs/RELEASE_WORKFLOW.md` 提交、打 annotated tag
  `v1.3.3`、推送 `master` 与 `refs/tags/v1.3.3`（旧 `v1.3.0/v1.3.1/v1.3.2` tag 未动）。
- Gitee Release 页与 zip 附件上传由用户执行/确认（zip 不提交 Git）。

---

## 1. 本版代码改动索引

- `resilientdisk/scan.py`
  - `ScanEngine.__init__`：新增 `_streak_health_checked = False`；
  - 新增 `_reset_failure_streak()`（读成功清零 `_consecutive_failures` 与 `_streak_health_checked`）；
  - `_note_failure`：跨阈值检查不再仅靠节流返回；节流分支增加 `and self._streak_health_checked`；
    真正健康检查后置 True（保持 V1.3.2 0.5s×2 离线复测与 health_checks 逻辑计数）；
  - `_escape`：`finish_all_failed()` 在探测全失败、`_record_escape` 前 `force_check=True` 做最终确认；
    成功探测/健康块/inline/Pass 2 成功均走 `_reset_failure_streak()`；
- `resilientdisk/readers.py`：`DEVICE_HARD_WINERRORS = ... | {31, 1110, 1117}`，未改 FATAL；
- `resilientdisk/eventlog.py`：`_WINERROR_NAMES[1110] = "ERROR_MEDIA_CHANGED"`；
- `resilientdisk/check.py`：新增 `CONCLUSION_UNKNOWN`、`INCOMPLETE_NEXT_STEP`、`UNVERIFIED_NEXT_STEP`；
  `build_check_report` 计算 verified/escaped，`bad_percent` 用已验证口径；未完成→“无法判断”；
  `render_check_markdown` 显示“坏块率（已验证）”“逃逸未验证跳过（不计入比例）”“不是已确认坏块”；
- `resilientdisk/cli.py`：`_print_check_summary` 同口径输出与未完成/未验证警告；
- `tests/test_v133_check_escape.py`（新增 11 项）；
  `tests/test_v110_features.py::TestVersion` 版本断言同步 1.3.3；
- 文档：`README.md`、`docs/DEVLOG.md`（3.19）、`docs/RELEASE_NOTES_V1.3.3.md`、`PROGRESS.md`（零补三）、
  `AGENTS.md`、`docs/RELEASE_WORKFLOW.md`、本交接文件。

## 2. 验证记录（本机，2026-12-16）

- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 316 tests — OK**
  （`tests\.tmp\full_v133.log`）；
- 构建：`build_exe.bat --skip-smoke`（日志 `tests\.tmp\build_v133.log`）；
  - `resilientdisk.exe`：**2,308,589 字节**，SHA256
    `C5E470FC755795B146F8A58A8D9E1890A42D536075ABBD207E231C4D9F8F1756`，
    PE `FileVersion=1.3.3.0` / `ProductVersion=1.3.3.0`；
  - onedir：`dist\resilientdisk\`，**27,812,680 字节**，**953 文件**（含 Tk/Tcl，无 logs/db）；
  - zip：`dist\resilientdisk-V1.3.3-win64.zip`，**11,982,414 字节**，**954 条目 = 953 文件 + 1 目录**，
    SHA256 `369CC109067F2C23ED2F3EC434E5258D4E189EF48E220677227CDC5A16FC08AF`；
- 冻结版冒烟：`--version` → `ResilientDisk 1.3.3`；`--help` 与 `scan/check/resume/surgical --help`
  退出 0；PE 版本 1.3.3.0；zip 解压到 `tests\.tmp\v133_extract`（953 文件、exe SHA 一致、`--version` 0）；
- 冻结版合成 2 MiB 镜像：`check` 退出 0、`status=done`、`complete=true`、结论“健康”、
  `bad=0`、`escaped_unverified=0`、2 份报告；`scan --gentle --final-surgical` 退出 0、
  `status=done`、`bad_bytes=0`、镜像 SHA-256 与源一致；
- **没有跑真实设备**；没有覆盖/移动 V1.3.2 旧证据目录。

## 3. 旧真机证据（保持只读，不要覆盖/移动）

- `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`
  - bug 现场日志：`logs\resilientdisk_20261216_152910.log`（15 行，15:29:10 → 15:30:48）
  - bug 现场报告：`ResilientDisk_Reports\check_20261216_152910\check-9-report.md/.json`
  - 对照盘 K: scan #10（真掉盘，非本 bug）：`logs\resilientdisk_20261216_154642.log`、
    `ResilientDisk_Reports\scan_20261216_154644\scan-10-report.*`
  - 旧 bug 根因与证据完整描述已归档在 `docs/DEVLOG.md` 3.19 与 `PROGRESS.md` 零补三；
- 不要覆盖/移动 `D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\`、`resilientdisk-V1.3.0-win64\`。

## 4. 下一会话待办（用户手工真机复测）

1. 确认 H: 是否恢复可用；**不要在未确认设备状态时反复读坏盘**；
2. 用新目录/新 DB/新日志/新报告目录测试 V1.3.3 冻结版或在仓库源码下运行，不要污染旧 DB/日志/报告：
   - 预期：当逃逸快速失败且健康检查确认离线时，DB `status=device_lost`、CLI 退出 3、
     日志含 `WinError 1110` / `winerror_name=ERROR_MEDIA_CHANGED` 与 `health_offline>=1`、
     `escaped_bytes` 不应是整段尾部；报告 `complete=false`、结论“无法判断”，不是 `done/健康`；
   - 若设备在线只是物理坏区：应正常记录逃逸区间（check 单遍会单列“逃逸未验证跳过”，
     不把它算作已验证坏块率；scan 模式启用 rescan 时仍交 Pass 2 补扫）；
3. 把真机结果回填 `PROGRESS.md` / `README.md`（更新“待真机复测”状态），如再发现新问题请开新版本，
   不要改已推 tag 指向；
4. 如用户要上传 Gitee Release：zip 在 `dist\resilientdisk-V1.3.3-win64.zip`，
   SHA256 见上（构建后 `dist` 不进 Git；本机旧 V1.3.2 zip 在重建 dist 时被清理，旧证据目录仍在）。

## 5. 约束 / 项目规则

- 先读 `AGENTS.md`（当前版本 V1.3.3、测试 316、标签流程）；硬规则：绝不写源设备、只读源盘；
  修改底层 IO 不动 `fs/`；精确 vs 推断分开；`PROGRESS.md` 同步；发布按 `docs/RELEASE_WORKFLOW.md`；
- SQLite 行是 `sqlite3.Row`，只有下标，没有 `.get()`；
- 事件/日志规则：保留 V1.3.2 `confirmed_health_check` 0.5s×2 复测语义与 `health_checks` 逻辑计数；
  同一失败串检查在线后仍按 interval 节流，不要重新引入每坏 4K/每探针强检；
- 旧真机材料只读；新真机测试用新镜像/新报告目录/新 DB，不要覆盖旧版本证据；
- 不联网、不常驻、不开机自启；源设备仍只请求 `GENERIC_READ`（健康检查 IOCTL 优先 `GENERIC_READ`，
  被拒后才用 `access=0` 只读查询；LBA 0 用 `GENERIC_READ`）。

## 6. 快速核对命令

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -4
git status --short
python -m unittest discover -s tests -t tests -v
Select-String tests\.tmp\full_v133.log -Pattern '^Ran |^OK$|^FAILED'
.\dist\resilientdisk\resilientdisk.exe --version
Get-FileHash dist\resilientdisk-V1.3.3-win64.zip -Algorithm SHA256
# 旧真机证据（只读）：
Get-Content "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\logs\resilientdisk_20261216_152910.log"
Get-Content "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\ResilientDisk_Reports\check_20261216_152910\check-9-report.md"
```
