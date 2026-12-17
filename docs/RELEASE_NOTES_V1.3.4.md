# ResilientDisk V1.3.4

> PATCH：**纯测试护栏 + 最小配置合并试点，无 CLI 行为变化**
> V1.3.3 check 修复复验无异常 · effective config golden 快照（5 档 × 26 场景）·
> `config_merge.resolve_effective_config` 字段级合并纯函数 · CLI 行为冒烟与 check 复验护栏

---

## 定位

V1.3.4 是 V1.4.0 工程易用化重构前的最小改动试验，用来建立测试护栏与验证方向：

- **不改命令分发、不拆 `cli.py`**；
- **不改 `scan.py` 健康判定 / 逃逸 / 熔断状态机**；不改 check 行为；
- **不改 GUI、不加 YAML 配置（留 V1.4.0）、不改 DB schema**；
- 版本号为 **1.3.4**（PATCH），CLI 参数与默认行为逐字段保持不变。

## 一、先复验 V1.3.3 的 check 修复（结论：未发现异常）

新增 `tests/test_v134_check_reverify.py`（3 项），用合成故障盘复验：

1. **在线连续坏块**：16 MiB 合成盘，0–2 MiB 健康、2–6 MiB 连续坏（读取抛 WinError 23）、
   6–16 MiB 健康，健康检查始终在线。check 默认参数运行后：
   - `status=done`、`health_online>=1`、`health_offline=0`，**不误熔断**；
   - `healthy_bytes>8 MiB`、读取偏移包含 ≥10 MiB 的健康尾部，**坏区之后继续读完整健康尾部**；
   - `escaped_bytes` 仅覆盖有界坏区（不是整段尾部）；报告
     `verified_bad_bytes>0`、`escaped_unverified_bytes>0`、两者之和等于 `total_bad_bytes`；
   - `bad_percent<50%`（该合成场景约 7.7%），**不再出现 72% 类严重误报**；结论“建议尽快备份”。
   - 说明：设备在线时，连续坏区仍走 V1.1.0 既有“健康确认在线 → 强制逃逸（保守跳过）→ 继续扫描”
     语义，不是逐块读取坏区；V1.3.3 保证的是不把它误判离线、不把未验证尾部计入已验证坏块率。
2. **离线熔断**：24 MiB 合成盘，2 MiB 后所有读取返回 1110，首次健康检查在线、随后持续离线。
   check 退出码 **3**、DB `status=device_lost`、`escaped_bytes=0`、`bad_bytes<4 MiB`、
   `health_offline>=1`、`health_checks>=2`；报告 `complete=false`、`conclusion=无法判断`、
   `escaped_unverified_bytes=0`，Markdown 标注未完整完成。
3. **三档与 scan 一致**：同一合成盘（1 MiB、4K 块、slow_ms=100）分别跑 check 与 scan：
   健康 / 注意（4096B 慢块，慢块率 0.39%）/ 建议尽快备份（单个 4K 坏块）三档结论逐一相等。

**结论：V1.3.3 check 修复复验通过，未发现异常；V1.3.4 未改 check/scan 代码。**

## 二、新增测试护栏

### 1. 参数合并 golden 快照（`tests/test_v134_config_guardrails.py`，4 项）

- 新增 `resilientdisk/config_merge.py`：
  - `EffectiveConfig(command, config: ScanConfig, image_enabled, image_path, final_surgical)`，
    `to_dict()` 输出 `{"command", "flags":{image_enabled,image_path,final_surgical}, "config": ScanConfig.to_dict()}`；
  - `resolve_effective_config(args, command=None)`：`command` 可显式 `"scan"` / `"check"`，省略时按
    argparse Namespace 是否含 check 专属 `quick` 推断；另提供
    `resolve_scan_effective_config` / `resolve_check_effective_config`；
  - 纯数据函数：不解析 argv、不访问文件/设备/数据库、不导入 cli/gui；保留 V1.0–V1.3 全部缺省联动。
- `cli._scan_config` / `cli._check_config` 只保留原参数校验与错误文案，字段级合并改调该函数；
- golden 文件 `tests/golden/effective_config_v134.json`（46,792 字节）：
  - **5 档预设 × 常见覆盖 = 26 场景**：
    - 每档 ×4：`base`、`explicit_core`（`--block-size 128K --timeout 7.5 --slow-ms 777
      --cooldown 0.25 --retries 2`）、`image_on`（check `--create-image rescue_on.img` /
      scan `--make-image rescue_on.img`）、`explicit_plus_image`；
    - scan 预设另加 ×2：`no_image_cancel`（`--make-image ... --no-image` 取消并回普通默认）、
      `inline_final_toggle`（`--inline-surgical --final-surgical` 有效开关）；
  - 每条快照含 argv、command、**33 个 `ScanConfig` 字段**、3 个 flags；后续重构必须逐字段一致；
  - 快照基线在重构前由 V1.3.3 CLI 生成并冻结；重构后用 `config_merge` 与
    `cli._scan_config/_check_config` 复比：26/26 场景逐字段完全一致（`cli_baseline_equal=True`，
    0 mismatch）；
  - 仅在确认行为有意变更后设置 `RESILIENTDISK_UPDATE_GOLDEN=1` 重写并复核 diff。

### 2. CLI 行为冒烟（`tests/test_v134_cli_smoke.py`，5 项）

- `--version` → `ResilientDisk 1.3.4`（退出 0）；
- `check/scan/resume/surgical/verify --help` 全部退出 0 且含 `usage: resilientdisk <cmd>`；
- `scan --image ... --no-fs --plan-only` 退出 0、不创建 DB；关键行：
  `目标范围: 0 B - 2 MB（共 2 MB）`、`扫描区域: 1 个，计划读取 2 MB`、
  `文件: 0 个（高风险 0，跳过 0）`、`跳过黑名单文件: 0 B`、
  `空闲/元数据: 1 段 / 2 MB`、`约 4096 个 LBA 扇区待读取`；
- check 合成镜像端到端三档：健康（无故障）→ `健康`；注意（4K 慢块 0.03s / slow_ms=10，
  慢块率 0.39%）→ `注意`；建议尽快备份（首 512K 坏块）→ `建议尽快备份`；
- 报告文件名严格为 `check-1-report.md` / `check-1-report.json`（无 HTML/CSV）；JSON 关键字段：
  `report_type=check`、`tool.version=1.3.4`、`scan.status=done`、`complete=true`、`conclusion`、
  `mode.key=standard-check`、`next_step.key=continue_using`、`verified_bad_bytes=0`、
  `escaped_unverified_bytes=0`、`total_bad_bytes=0`、`rates.checked_bytes=size`、
  `rates.verified_bad_bytes`、`rates.escaped_unverified_bytes`；Markdown 含“坏块率（已验证）”
  与“逃逸未验证跳过”。

### 3. 测试数量与版本

- 新增 3 个测试文件共 **12 项**：
  - `tests/test_v134_config_guardrails.py` **4 项**；
  - `tests/test_v134_cli_smoke.py` **5 项**；
  - `tests/test_v134_check_reverify.py` **3 项**；
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 328 tests — OK**
  （原 316 + 新增 12；日志 `tests\.tmp\full_v134.log`）；
- 版本号三处升 1.3.4：`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`
  `(1,3,4,0)` / `1.3.4.0`；`tests/test_v110_features.py` 版本断言同步；
- 文档：`README.md`、`docs/DEVLOG.md` 3.20、`PROGRESS.md` 零补四、`AGENTS.md`、
  `docs/RELEASE_NOTES_V1.3.4.md`、`docs/HANDOFF_NEXT_SESSION.md`、`docs/RELEASE_WORKFLOW.md`。

## 兼容性 / 约束

- 无 CLI 参数新增/删除/默认值变化；`_scan_config` / `_check_config` 的校验与错误文案保持原样；
- 无 DB schema 变更；不加 YAML；不改 GUI、不改 scan 健康判定/逃逸/熔断、不改 check 行为；
- 新模块只依赖 `presets` / `scan.ScanConfig` / `util.parse_size`，不产生循环导入；
- 源设备仍只读（`GENERIC_READ`）；不联网、不常驻、不开机自启。

## 构建与发布

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter/Tcl/Tk；
  日志 `tests\.tmp\build_v134.log`）；
- 冻结版冒烟（日志重定向到临时目录，未污染 dist）：`--version` → `ResilientDisk 1.3.4`；
  `--help` 与 scan/check/resume/surgical/verify `--help` 退出 0；PE `FileVersion=1.3.4.0` /
  `ProductVersion=1.3.4.0`；合成 2 MiB 健康镜像 check 退出 0、`status=done`、`complete=true`、
  结论“健康”、`bad=0`、`escaped=0`、2 份体检报告；`scan --gentle --final-surgical` 退出 0、
  `status=done`、`bad_bytes=0`、镜像 SHA-256 与源一致、6 份报告；zip 解压 953 文件、
  exe SHA 一致、`--version` 0。

| 项目 | 结果 |
|---|---|
| exe | `resilientdisk.exe`，**2,311,802 字节** |
| exe SHA256 | `7B5CA07CE67D0167400859DB7960AB7EA1B278710A3A1F8AC7260ECE2FE605B3` |
| onedir 目录 | `dist\resilientdisk\`，**27,818,396 字节**，**953 个文件**（无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.3.4-win64.zip`，**11,984,330 字节**，**954 条目 = 953 文件 + 1 目录** |
| 发布包 SHA256 | `321A5E7E1274F73B74D9D0E5C95A4D1DD2D4B0710FB52D15C33FAA0B4337EA09` |

- Git：提交 `release: V1.3.4 - ...`，annotated tag `v1.3.4`，推送 `master` 与
  `refs/tags/v1.3.4`；旧 tag `v1.3.0/v1.3.1/v1.3.2/v1.3.3` 指向未动；zip 不进 Git，
  Gitee Release 附件由用户上传/确认；
- 真机状态：V1.3.3 check 修复仍**待真机 H: 复测**；本版未跑真实设备，旧 V1.3.2 证据目录未动。
