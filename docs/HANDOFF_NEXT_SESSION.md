# ResilientDisk 会话交接：V1.4.1 已发布；下一步 P2（ParameterSpec + 配置外置）讨论/实施

> 更新时间：2026-12-17（Asia/Shanghai）
> 当前版本：**V1.4.1**（已打包、实测、回填、创建 tag `v1.4.1` 并推送 Gitee）
> 基线提交：`c85a2e7`（V1.4.1 测试构建：GUI 数据根目录 + 源盘护栏）；发布提交见 `git log -1` /
> `docs/RELEASE_WORKFLOW.md`；全量 **360** 项通过，`effective_config_v134.json` 逐字段不变、文件未改。
> 旧 `v1.4.0` tag 指向 `bd513c1` 不动，旧 tag 全部保留、不可改写/删除/force-push。
>
> 本文件是给下一次新会话的交接：先读本文件 + `AGENTS.md` + `README.md` 顶部/GUI/V1.4.1 变更；
> 不要重复本轮已完成项，不要覆盖任何旧真机证据目录，H: 实测盘只读。

---

## 0. 一页结论

- **V1.4.0**：可携带数据根目录（`PathResolver` / `--data-dir`）+ CLI 结构最小拆分（façade + 5 模块），
  H: 标准/快速体检真机完成，**V1.3.3 check 修复真机复测通过（2026-12-17）**；golden 未改。
- **V1.4.1**：针对实测反馈补上 **GUI 数据根目录选择/新建入口**与 **CLI 源盘数据目录护栏**；
  H: **全量温柔抢救镜像真机完成**（`status=done`、镜像写入 31,004,295,168 B、一次掉盘→软复位失败熔断→
  人工拔插从断点恢复→final 4K 完成）；**未执行 `verify`，不宣称镜像完整性校验通过**。
- 判读：V1.4.x 的 root/facade/GUI 数据目录/源盘护栏/真机链路均已有证据；scan/check 行为与 DB/报告兼容性未破。
- **下一步建议（新会话从这里开始）**：**P2 = ParameterSpec 参数目录 + 可选配置文件（TOML 或 JSON，默认不加载）**。
  先在设计上收口（参数目录、白名单、优先级、错误文案、golden 扩展），再实现；P3 ModeSpec/StageSpec 留到 P2 后。
- 可选的立即小验证（不改代码、不碰 H:）：用当前 V1.4.1 exe 对 28G 数据目录跑 `verify 1`，确认镜像
  SHA-256/元数据抽检并回填 `verify_json`；当前该记录为空，所以文档不能写“verify 通过”。

---

## 1. 当前已交付状态

### 1.1 V1.4.0（已发布，tag `v1.4.0`）

- `resilientdisk/paths.py`：`PathResolver`；优先级 `--data-dir` > `RESILIENTDISK_DATA` > 默认
  （冻结 exe 同目录 / 源码运行 CWD）；统一 `<data_root>` 下 `resilientdisk.db`、`scans/<id>/plan.jsonl`、
  `ResilientDisk_Reports/`、`ResilientDisk_Images/`、`logs/`；`--db` 只覆盖 DB、父目录仍作 data_dir/scans，
  `--output-dir/--out` 只覆盖单次报告，`RESILIENTDISK_LOG_DIR` 只覆盖日志；只读根目录退出 2 提示
  `请用 --data-dir 指定可写目录`；旧 AppData DB 仅提示不自动迁移/合并。
- CLI 拆分：`cli.py` façade（旧名字重导出 + 可变状态通过 `__getattr__/__setattr__` 转发到 `cli_support.py`，
  旧 mock.patch 也转发）；`cli_parser.py` / `cli_dispatch.py`（17 命令 `DISPATCH`，无参数仍 `cmd_gui`）/
  `cli_commands.py` / `cli_wizard.py` / `cli_support.py`。`args.func` 兼容。
- 真机：H: 标准体检健康率 99.981%（scan #1，done）、快速体检 99.964%（done）；在线逃逸 11/9 次、离线 0 次；
  V1.3.3 check 修复真机复测通过。`--data-dir` 新目录（D:）自动创建，plan-only 不建 DB。

### 1.2 V1.4.1（已发布，tag `v1.4.1`）

代码改动（相对 V1.4.0 仅 GUI + 最小安全护栏 + 版本号）：

- `resilientdisk/gui.py`：
  - 窗口新增「数据目录」输入框 +「选择…」(`filedialog.askdirectory`) +「新建…」(`simpledialog.askstring`)；
  - 「新建…」用 `PathResolver.resolve(data_dir=...)` + `ensure_writable()` 自动创建
    `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`scans/` 并做真实写入探针；
  - `validate_data_dir`（空/普通文件/所选源盘拒绝）纯逻辑校验，不创建目录；
  - 开始/恢复上次都传 `--data-dir`；`_resume_latest` 用 `Store(paths.db_path)`，并拒绝恢复目标在源盘且
    data root 同盘的场景；
  - 数据目录变化时自动默认镜像路径同步为 `<新 root>\ResilientDisk_Images\rescue_<原时间戳>.img`
    （仅当镜像路径仍为自动默认；手改过的不动）；高级参数预览同步显示 `--data-dir`；
  - `job_argv_for(..., data_dir=None)` 可选参数（不传输出形状与 V1.4.0 完全相同）；
    `default_image_path/default_report_dir(..., data_root=...)` 支持显式根目录。
- `resilientdisk/cli.py`：`main()` 对 `scan/check/bind` 在 `paths.ensure_writable()` **之前**检查
  `_source_volume_letter_for_command`；若 `paths.root.drive` 与目标源盘同盘，打印错误并退出 **2**，
  不创建目录/DB/日志（堵住 `--data-dir H:\...` 误写 H: 的风险）。
- 版本：`resilientdisk.__version__ = "1.4.1"`、`pyproject.toml`、`version_info.txt`（`1.4.1.0`）；
- 测试：新增 `tests/test_v141_gui_data_dir.py` **10 项**；全量 **360** 项通过；golden 未改；
- 文档：`README.md`、`docs/DEVLOG.md` 3.22、`docs/RELEASE_NOTES_V1.4.1.md`、`PROGRESS.md` 零补六、`AGENTS.md`、
  `docs/RELEASE_WORKFLOW.md`、本文件。`docs/RELEASE_NOTES_V1.4.0.md` 是历史发布说明，未改。

### 1.3 V1.4.1 真机实测记录（2026-12-17）

- **数据根目录（GUI 新建）**：`D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G`
  （用户点 GUI「新建…」创建；该目录下程序生成 `resilientdisk.db`、`scans\1\plan.jsonl`、
  `ResilientDisk_Images\`、`ResilientDisk_Reports\`、`logs\`；exe 在同一 release 目录的上一级）。
- **模式**：H:（TECLAST USB3.0，NTFS，31,004,295,168 B / 28.9 GB）全量温柔抢救模式：
  512K / timeout 3s / retries 0 / slow 1500ms / gentle / cooldown 1.5s / rescan / inline-surgical /
  final-surgical / make-image。
- **结果**：`status=done`、退出 0、`image_written_bytes=31,004,295,168`（镜像
  `ResilientDisk_Images\rescue_20261217_202058.img` 实际大小 31,004,295,168 B）；耗时 **427.19 s**；
  `scanned_bytes=31,002,464,256`、`healthy_bytes=31,002,464,256`、慢块 0；
  `bad_bytes=1,830,912`、最终 `verified_bad_bytes=1,474,560`、`escaped_bytes=0`；
  inline 15 次、找回 **6,295,552 B**；final 4K 13 jobs 完成、找回 **356,352 B**；深度找回合计
  **6,651,904 B**；最终报告 bad_blocks 93 / clusters 12 / files 20 / affected 0。
- **掉盘/恢复**：20:24:56 发生 1 次掉线（`health_offline=1`、online 26、offline 1）；
  自动软复位 1 次失败（`auto_reset_success=0`、`auto_reset_circuit_broken=1`，pnputil 返回成功但轮询
  ACCESS_DENIED/最终盘符消失）；人工拔插后 20:28:49:912 从断点 **LBA 17006480 / offset 8,707,317,760**
  恢复，继续完成扫描与 final 4K。
- **报告/日志**：`28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-report.md/.json/.html` 及 CSV；
  `28G\logs\resilientdisk_20261217_202139.log`；`tool.version=1.4.1`。
- **边界**：H: 全程只读，无写入/新建目录测试；**未执行 `verify`**（`verify_json` 空），不得宣称镜像完整性
  校验通过。`--data-dir`/GUI「新建…」的新目录验证在 D: 的 `28G`。

证据目录（**只读，严禁覆盖/移动**）：
`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`、`...\resilientdisk-V1.4.0-win64\`、
`...\resilientdisk-V1.4.1-win64\`（含 `28G` 全量镜像/DB/报告/日志）；`...\v140-h-cli-test`（V1.4.0 快速体检数据）。
H: 实测盘只读；写入功能验证只能在废弃测试盘/新数据目录做，绝不能用 H:。

---

## 2. 下一步计划（建议新会话先做 P2）

### P2（建议先做）：`ParameterSpec` 参数目录 + 可选配置文件（TOML 或 JSON，YAML 非必须）

目标：把预设/CLI 默认值/配置 schema/文档统一到一个单一参数源，并允许受控外置常用参数；**不改扫描行为**。

设计要点（继承上一轮未执行讨论，仍需新会话先和用户确认）：

1. **先建代码内 `ParameterSpec` 参数目录**：字段至少 name / type / default / range / 适用命令（scan/check）/
   CLI 参数 / 是否可外置 / 风险级别。CLI help、配置 schema、文档从目录生成或校验，避免
   `presets.py` 与配置/参数目录多份维护。
2. **三级分类**：
   - 硬编码不变量/模式能力/安全边界：不允许配置文件改动；
   - 仅 CLI 显式可改的安全护栏（配置出现必须退出 2 并提示用 CLI）：`lost_after`、
     `health_min_interval_s`、`reset_fail_limit`、`manual_wait`、`escape_*`、`probe_*`、
     inline surgical 保护参数（max_bytes/fail_stop/step/escape_after/pause_*）、`allow_large` 等
     （完整清单实现前再核对现有参数，宁可保守）；
   - 可外置白名单（示例，需最终确认）：`block_size/timeout_s/slow_ms/cooldown_s/retries`、
     `rescan_step/rescan_timeout_s`、报告/镜像路径等；`allow_large` **不要**放进允许示例。
3. **预设权威**：`presets.py` 官方 5 档唯一权威；配置只能 `overrides` + `custom_presets`；custom 不得冒用
   官方名；建议必填 `command: scan|check`、可选 `extends`；官方定义不在配置文件写第二份。
4. **格式/校验**：
   - 优先评估 TOML（Python 3.11+ `tomllib`，exe 3.12；Python 3.10 需降级/明确最低版本）或 JSON
     （Python 3.10 标准库无依赖）；不要为 YAML 新引 PyYAML，除非用户明确要求；
   - 带 `schema_version`；白名单/重复 key/类型/范围/命令兼容都校验；非法时**退出 2 并报字段路径**；
   - 配置中的相对路径相对配置文件目录解析。
5. **优先级**：`CLI 显式 > 配置 options > 配置 overrides > 选中预设 > 内置默认`；
   `--config` 默认不加载任何文件（不自动读 CWD），仅显式 `--config PATH` 才读；只对 `scan/check` 生效；
   `resume` 沿用 DB 中保存的 config；建议可选 `--preset KEY`（CLI > 配置）；
   argparse 配置字段默认要改哨兵以检测显式值；布尔反向显式覆盖（如 `--open/--no-open`）需另拍板。
6. **测试/golden**：保留 `effective_config_v134.json` 原 26 场景逐字段不变；新增配置合并/校验/优先级/
   custom preset/错误路径的 golden 或表驱动测试；先补测试再改 `cmd_scan`/`cmd_check` 业务前确保默认行为不变。
7. 其他约束：`config_merge/config_schema` 不依赖 CLI（依赖方向 `cli → cli_parser/cli_dispatch →
   cli_commands → 核心`）；任何 golden mismatch 必须回退修复，不能更新 golden 掩盖行为差异。

### P3（P2 稳定后再做）：ModeSpec / StageSpec 函数组合执行

- 表结构 + 声明式 `ModeSpec/StageSpec`：`scan` 可 rescan/inline/final/镜像；`check` 固定单遍、禁止
  rescan/inline/final；`build_execution_plan(effective, mode_spec, paths)` 组合阶段函数；
- 把 `cmd_check` 伪拼 scan argv / `_check_mode`/`_config_override` 私有属性改为显式 `RunSpec/ExecutionContext`；
- 阶段表硬编码在代码，不开放给配置文件/YAML；不做插件/动态导入；
- 必须保持 golden/CLI/报告/check 结论完全一致，不改 `scan.py` 健康判定/逃逸/熔断/4K 状态机。

### P4（更后面，按优先级再定）

- `cli_commands.py` 领域级细拆（scan/check、inspect、device、surgical 等）；
- GUI 自定义预设展示/编辑；
- 旧 AppData DB 迁移辅助（只做明确提示/可选复制命令，不做静默默认合并/自动迁移）；
- 完整 YAML 支持（只在确有锚点/多文档/复杂 YAML 需求时评估）。

### 可选立即验证（不属 P2 代码）

- 用当前发布包对 `28G` 数据根目录执行 `verify 1`（只读镜像，不打开物理设备）：
  ```powershell
  cd "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64"
  .\resilientdisk.exe verify 1 --data-dir ".\28G"
  ```
  预期读取 31 GB 镜像文件，写 `scans.verify_json` 并输出 `scan-1-verify.json/.md`（会写该测试数据根目录；
  不在旧 V1.3.2 证据目录上做）。这一步未执行，所以当前文档只写“镜像完成/写入大小一致”，不写 verify 通过。

---

## 3. 约束 / 硬规则（新会话必须遵守）

- 先读 `AGENTS.md`、`PROGRESS.md` 零补六 / `docs/RELEASE_NOTES_V1.4.1.md`；版本历史/旧 tag 不改写。
- **绝不写源设备**：设备句柄只 `GENERIC_READ`；H: 只做只读实测，不在 H: 新建目录/写文件；
  写入功能验证只用废弃测试盘/新 D: 数据目录；最终报告/镜像不写回源盘（GUI/CLI 已有护栏，不要削弱）。
- 不改 `scan.py` 健康判定/逃逸/熔断/4K 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、
  CLI 默认配置值/校验文案（新增可选配置字段/开关除外，但需先确认设计）。
- golden `tests/golden/effective_config_v134.json` 逐字段不变（除非用户明确确认有意行为变更并记录原因）；
  出现 mismatch 回退修复，不更新 golden。
- 发布流程见 `docs/RELEASE_WORKFLOW.md`：每个交付包一个新 annotated tag、立即推 master/tag；
  已推 tag 只读；旧真机证据目录只读；未发版本本地提交可 squash/amend。
- V1.4.1 已包含的 GUI 数据目录/源盘护栏不要回退；`job_argv_for` 不传 `data_dir` 的旧调用形状必须保持。

---

## 4. 快速核对命令（只读）

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -8
git tag --list 'v1.4.*'
git ls-remote --tags origin        # 需要网络；确认 v1.4.0/v1.4.1 指向、旧 tag 未动
python -m unittest discover -s tests -t tests -v
Select-String tests\.tmp\full_v141_first.log -Pattern '^Ran |^OK$|^FAILED'
python -c "from resilientdisk import __version__; print(__version__)"
.\dist\resilientdisk\resilientdisk.exe --version
Get-FileHash dist\resilientdisk-V1.4.1-win64.zip -Algorithm SHA256
# 本轮真机证据（只读）：
Test-Path "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G\ResilientDisk_Images\rescue_20261217_202058.img"
Test-Path "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-report.json"
```

---

## 5. 关键文件/入口地图（V1.4.1 状态）

- `resilientdisk/paths.py`：`PathResolver`（root/db/scans/reports/images/logs、ensure_writable、legacy hint）
- `resilientdisk/gui.py`：纯逻辑 `default_image_path/default_report_dir/validate_image_path/validate_data_dir/
  job_argv_for` + Tk `_WizardApp`（数据目录输入框/选择/新建/开始/恢复）
- `resilientdisk/cli.py`：`main()`、源盘数据目录护栏 `_source_volume_letter_for_command`、facade 转发
- `resilientdisk/cli_commands.py`：`cmd_scan/cmd_check/...`（P3 再拆/抽 RunSpec）
- `resilientdisk/cli_support.py`：共享 helper + 可变状态（`_LAST_SCAN_ID/_LAST_REPORT_DIR/...`）
- `resilientdisk/config_merge.py`：V1.3.4 effective config 纯函数（P2 在其上扩展配置合并/校验）
- `resilientdisk/presets.py`：5 档官方预设（P2 保持唯一权威）
- `tests/golden/effective_config_v134.json`：冻结 26 场景（不要改）
- `tests/test_v141_gui_data_dir.py`：V1.4.1 新增 10 项测试（后续不要回退）
- `docs/RELEASE_NOTES_V1.4.1.md`：当前发布说明；`docs/RELEASE_NOTES_V1.4.0.md` 历史说明

---

## 6. 待用户在新会话确认的问题（P2 设计前置）

1. 配置文件格式优先 **TOML** 还是 **JSON**？（TOML 需要确认最低 Python 3.11 / exe 3.12，Py3.10 兼容策略；
   JSON 无依赖但注释/可读性弱；不引 PyYAML。）
2. 可外置白名单首批包含哪些参数？是否先最小白名单（如 block_size/timeout/slow_ms/cooldown/retries/
   rescan 相关）再逐步扩展？
3. 是否允许配置自定义预设（`custom_presets` / `extends`）以及是否需要 `--preset KEY` CLI 覆盖？
4. 布尔参数反向覆盖是否本轮就做（如 `--open/--no-open`）？
5. 是否先做可选 `verify 1` 对 28G 镜像的完整性确认，再进入 P2 代码改动？
