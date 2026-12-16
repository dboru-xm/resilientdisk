# ResilientDisk V1.3.3

> 修复 check 模式“坏块后 20GB 全判坏”的逃逸误判 · 失败串跨阈值必做健康检查 ·
> 逃逸退出前最终健康确认 · `ERROR_MEDIA_CHANGED(1110)` 诊断 ·
> 体检报告区分已验证坏块与逃逸未验证跳过

**V1.3.3 是 V1.3.2 的补丁版本：无 CLI 参数变化、无数据库 schema 变更、不写源设备。**

---

## 为什么要出 V1.3.3

冻结版 V1.3.2 的 H: 盘（NTFS，31,004,295,168 B）标准 `check` 跑了 97.58 s，
`status=done`，报告健康 8.07 GB、坏块 20.8 GB、坏块率 **72.053%**。真实原因不是后 20 GB 都坏了：

1. check 配置 `escape_after=2 < lost_after=3`、`health_min_interval_s=5.0`；
2. 15:30:48 连续两次 512K 读取返回 `WinError 1110`（`ERROR_MEDIA_CHANGED`）后，streak=2 尚未到
   `lost_after=3`，但 `bad_streak>=escape_after=2` 已直接进入 `_escape`；
3. `_note_failure` 因 1.4 s 前刚做过健康检查（< 5 s 节流）直接返回 `"continue"`，把跨阈值的
   掉盘健康检查吞掉；`_escape` 又忽略返回值，669 次 4K 探测在 **39 ms** 内全部快速失败，
   一路加倍步长到区域末尾；
4. `check` 固定 `rescan_enabled=False`，没有 Pass 2 纠正，最后把
   `8,679,337,984–31,004,295,168`（22,324,957,184 B）整段记成“逃逸模式跳过（未逐 4K 验证）”的 bad，
   以 `done`、退出 0 结束；`health_checks` 停在 3、`health_offline=0`、日志无 `[LOST]`。

旧真机证据目录 `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 未被本版覆盖或移动。

## V1.3.3 修改

### 1. 逃逸健康判定：跨阈值必检 + 退出前最终确认（`resilientdisk/scan.py`）

- 新增失败串状态 `_streak_health_checked` 与 `_reset_failure_streak()`：
  - 成功读取（512K/4K/inline/probe/Pass 2）清零连续失败串，并置 `_streak_health_checked=False`；
  - 同一串连续失败**第一次**达到 `lost_after` 阈值时，即使距上次健康检查不足
    `health_min_interval_s` 也必须执行真实健康检查（`confirmed_health_check`，离线仍 0.5s×2 复测）；
  - 检查在线后置 `_streak_health_checked=True`；同一串失败后续再达到阈值仍按 interval 节流，
    保持 V1.3.2 “不每个坏 4K/探针都强检”的语义；
- `_escape` 探测全部失败、调用 `_record_escape(start, region.end)` 前，若本轮有探测失败则
  `_note_failure(..., force_check=True)` 做一次最终健康确认：
  - 离线/IO 无响应 → `DeviceLost`：保存断点、DB `status=device_lost`、CLI 退出 3，**不记录**尾部
    逃逸/坏块区间；
  - 在线 → 才允许记录逃逸保守区间；启用 rescan 的 scan 配置继续交 Pass 2 补扫（V1.1.0 语义不变）；
- 不改变 `check` 的参数组合（仍单遍、无 Pass 2/inline/surgical），也不需要调整 CLI。

### 2. 1110 诊断与错误分级（`readers.py` / `eventlog.py`）

- `eventlog._WINERROR_NAMES` 新增 `1110: "ERROR_MEDIA_CHANGED"`，日志 `winerror_name` 可读；
- `DEVICE_HARD_WINERRORS` 加入 1110：遇到 1110 立即触发健康检查（而不是等普通阈值）；
- **不加入** `FATAL_WINERRORS`：真机中 1110 后 LBA 0 仍可能可读，它可能是瞬时媒体变化，
  只有健康检查确认离线才熔断，不无条件判掉盘。

### 3. 体检报告口径：已验证坏块 vs 逃逸未验证跳过（`check.py` / `cli.py`）

- JSON 新增：`verified_bad_bytes`、`escaped_unverified_bytes`、`total_bad_bytes`；
  `rates` 同步 `verified_bad_bytes` / `escaped_unverified_bytes`；
- `rates.bad_bytes` / `checked_bytes` / `bad_percent` 现在只按**已验证**坏块计算：
  分母 = 健康 + 慢块 + 已验证坏块；逃逸跳过、未逐 4K 验证的字节从 `bad_bytes` 中剔除并单列，
  **不计入坏块率，也不等于已确认坏块**；
- 完整体检若只含逃逸未验证区间，不再报“健康/注意”，保守给出“建议尽快备份”并标注
  `verify_unverified_region`；若已有已验证坏块仍按原“建议尽快备份”；
- 未完成（`device_lost` / `paused` / `aborted`，或已检查字节为 0）时结论固定“无法判断”，
  下一步建议 `incomplete`，不会因为只读到健康前缀而报“健康”；
- Markdown/终端明确显示“坏块率（已验证）”“逃逸未验证跳过”“不是已确认坏块”；
- 旧报告仍可读（新增字段为附加口径）；Top 5 对逃逸区间仍按保守坏块估算，需以复查/4K 补扫确认。

## 兼容性

- CLI 命令与参数无新增/无变化，旧命令全部可用；
- DB schema 不变（只写 `stats_json` / `config_json`），旧 DB 可直接使用；
- 保留 V1.1.0 三态健康判定/在线强制逃逸、V1.3.2 诊断字段/CHECK_VERIFY `access=0` 回退/离线
  0.5s×2 复测/inline 节流；在线逃逸 + Pass 2 语义保持；
- 源设备仍只请求 `GENERIC_READ`（健康检查 IOCTL 优先 `GENERIC_READ`，被拒后才用 `access=0`
  只读查询；LBA 0 用 `GENERIC_READ`）；不联网、不常驻、不开机自启。

## 验证

- 新增 `tests/test_v133_check_escape.py` **11 项**：
  - 上次检查在 interval 内但新失败串达到 `lost_after=3` → 仍真实检查，离线抛 `DeviceLost`，
    `health_offline=1`，health_calls=`1 + OFFLINE_CONFIRM_RETRIES`；
  - 同一失败串检查在线后，后续失败仍返回 `continue` 且 `health_calls=1`（节流不回退）；
  - 读成功清零失败串后，新失败串跨阈值会再次检查；
  - 快速失败（非 hard 23 / 1110）离线逃逸：`device_lost`、`escaped_bytes=0`、`bad_bytes<4MB`、
    断点停在逃逸起点前；1110 名称/硬错误/非 fatal；
  - 在线全探针失败：仍 `done`、`escaped_bytes>0`、`health_online>=1`、`rescan_complete=true`，
    `health_calls=2`（阈值检查 + 退出前最终确认）；
  - 体检报告口径（20,000 bad / 18,000 escaped → verified 2,000、checked 902,000，
    bad_percent=2000/902000；MD/JSON 标明“已确认/未验证”）；只含逃逸不报健康；
    `device_lost` 未完成报告 `complete=false/conclusion=无法判断`；
  - check CLI 端到端（合成故障 reader）：退出码 3、DB `device_lost`、`escaped_bytes=0`、
    无逃逸坏块行、stdout“结论: 无法判断”、报告 `complete=false`;
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 316 tests — OK**
  （原 305 + 新增 11；日志 `tests\.tmp\full_v133.log`）；
- 冻结版冒烟：`resilientdisk.exe --version` → `ResilientDisk 1.3.3`；`--help` 与
  `scan/check/resume/surgical --help` 退出码均 0；PE 版本资源
  `FileVersion=1.3.3.0` / `ProductVersion=1.3.3.0`；合成 2 MiB 健康镜像 `check` 退出 0、
  `status=done`、`complete=true`、结论“健康”、`bad=0`、`escaped_unverified=0`，输出 2 份体检报告；
  `scan --gentle --final-surgical` 合成镜像退出 0、`status=done`、`bad_bytes=0`、镜像 SHA-256 与源一致；
- **本版修复只经过合成/单元测试，尚未在真机 H: 盘复测**；真机证据目录保持不动。真机复测前
  不宣称实盘通过。

## 发布包

- 文件：`dist\resilientdisk-V1.3.3-win64.zip`
- 大小：**11,982,414 字节**
- 条目：**954 条目 = 953 个文件 + 1 个目录条目**
- SHA256：`369CC109067F2C23ED2F3EC434E5258D4E189EF48E220677227CDC5A16FC08AF`
- onedir 目录：`dist\resilientdisk\`，**27,812,680 字节**，**953 个文件**（含 Tk/Tcl 与
  `fix_drive_letter.bat`，无 logs/db）
- `resilientdisk.exe`：**2,308,589 字节**，SHA256：
  `C5E470FC755795B146F8A58A8D9E1890A42D536075ABBD207E231C4D9F8F1756`
- 解压版冒烟：zip 解压 953 文件，顶层 `_internal/fix_drive_letter.bat/LICENSE/README.md/
  resilientdisk.exe`，exe SHA 与 onedir 一致，`--version` → `ResilientDisk 1.3.3`，无 logs/db；
- 已推标签：`v1.3.0` / `v1.3.1` / `v1.3.2` / `v1.3.3`（旧 tag 指向未动；本版为 annotated tag
  `v1.3.3`）。Gitee Release 页与 zip 附件上传由用户执行/确认。

## 已知限制

- V1.3.3 修复尚无真机复测；真机复测请使用新目录/新 DB/新报告目录，不要覆盖 V1.3.2 现场证据；
- 逃逸模式仍会把坏区边界外最多一个跳跃步长保守标记为坏块；check 报告里逃逸未验证字节单列，
  scan 模式启用 Pass 2 时由 4K 补扫修正；
- 4Kn 设备未实机验证；未签名发布，SmartScreen 可能提示“未知发布者”。
