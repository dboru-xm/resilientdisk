# ResilientDisk 会话交接：V1.4.0 最小变动改造 + 真机实测计划

> 更新时间：2026-12-17（Asia/Shanghai）
> 代码基线：`v1.3.4` = 提交 `f40c607`（328 项测试）；**V1.4.0 已实施并打包**：
> task 1 `624bbbd`（PathResolver / 统一数据根目录）、task 2 `5f9bba3`（CLI 结构最小拆分），
> 全量 **350 项通过**、golden 逐字段不变；tag/发布提交见 `git log` / `PROGRESS.md` 零补五。
> 本文件记录已实施的 V1.4.0 范围与下一步计划（**V1.4.0 未跑真实设备，真机实测由用户执行**）。
> 用户决定：**V1.4.0 先只做最小变动改造，重新打包后由用户去做真机实测；拿到测试数据与实际问题后，
> 再逐步调整下一步计划。** 前面讨论过但本期不执行的设计，全部放在第 3 节“下一步计划（未执行讨论）”。

---

## 0. 一页结论

- **V1.4.0 的性质**：MINOR、向后兼容；V1.3.x 的命令、参数、DB（旧文件仍可读）、报告字段、
  scan 健康判定/逃逸/熔断/4K 逻辑都不变。V1.4.0 不宣称真机通过，真机结果由用户实测后回填。
- **V1.4.0 实际只做两件最小变动**（详见第 1 节与 `PROGRESS.md` 零补五；均不改 `scan.py` 状态机）：
  1. **CLI 结构最小拆分**：入口/薄壳 + 兼容 façade + 参数解析/命令表拆分，纯机械、零行为变化；
  2. **可携带数据根目录**：用户可指定目录，未指定默认 **exe 同目录**；DB/计划/报告/镜像/日志统一在
     根目录下；不再依赖 `%LOCALAPPDATA%` 可写（PE/只读环境友好）。
- **不进入 V1.4.0、留待下一步计划**：参数外置/配置文件格式（YAML 非必须）、`ParameterSpec` 目录、
  `ModeSpec/StageSpec` 函数组合流水线、领域级 CLI 细拆、GUI 目录选择器、旧 AppData DB 自动迁移、
  完整 YAML 等（见第 3 节）。
- V1.3.4 baseline：328 项；**V1.4.0：350 项通过**（328 + 新增 22：`test_v140_paths.py` 14 +
  `test_v140_cli_split.py` 8）；golden `tests/golden/effective_config_v134.json`
  （5 档预设 × 26 场景，逐字段冻结）**逐字段不变、文件未修改**（0 mismatch）。
  CLI 冒烟/check 复验护栏继续全绿。
- 旧真机证据目录（只读，严禁覆盖/移动）：
  `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`（check #9 现场）等；
  V1.3.3 check 修复仍待真机 H: 复测（V1.3.4 也未改其行为）。

---

## 1. V1.4.0 执行范围（最小变动，已按此实施）

> 原则：先小步、可回滚、以现有 328 项测试/golden 为门禁；**不把讨论过的完整重构一次性塞进 V1.4.0**。
> 下面 1.1 + 1.2 是建议的最小范围；若用户希望再缩小，优先保留 1.2（真机/PE 可携带目录是最直接痛点）。

### 1.1 CLI 结构最小拆分（纯机械，零行为变化）

- 目标不是行数，而是职责清晰、可维护、可单测；保留 `cli.py` 作为**兼容 façade**。
- 建议文件拆分（最小版）：
  - `resilientdisk/cli.py`：入口 `main()` + 兼容重导出（旧测试/GUI 直接引用的 `cli.*` 名字必须继续可用：
    `build_parser`、`cmd_*`、`_scan_config`、`_check_config`、`_try_auto_reset`、`_wait_for_device`、
    `_run_engine_interruptible`、`_device_lost_prompt`、`_open_path`、`_log_scan_start`、
    `_LAST_SCAN_ID`、`_LAST_REPORT_DIR` 等）；
  - `resilientdisk/cli_parser.py`：全部 argparse 定义；
  - `resilientdisk/cli_dispatch.py`：显式命令注册表，**必须覆盖实际全部 17 个**：
    `devices, volumes, bind, scan, check, resume, surgical, verify, scans, info, files, cluster,
    compare, report, visualize, doctor, wizard`；无参数入口仍走 `cmd_gui()`，不在子命令表；
  - `resilientdisk/cli_commands.py`（可先一个文件收纳命令实现，领域细拆放下一步计划）；
  - `resilientdisk/cli_wizard.py`：原文本向导逻辑；
  - `resilientdisk/cli_support.py`：共享 helper（输出/进度/防呆/reset 等）。
- 现状事实（不要重复踩坑）：
  - 当前 `main()` 已经是 `parser.parse_args → args.func(args)`，**没有 if/elif 分发链**；
    argparse `set_defaults(func=cmd_xxx)` 绑定；若改显式 `DISPATCH`，保留 `args.func` 兼容或同步处理
    现有测试断言（`test_wizard` 等断言 `parsed.func`）。
  - `cli.py` 目前也承载 17 个命令实现和大量被测试/gui 直接引用的内部符号、可变全局
    （`_LAST_SCAN_ID`、`_LAST_REPORT_DIR`、`_GHOST_LETTER_HINT_SHOWN`、`_MOUNTVOL_SCRUB_DONE` 等）；
    GUI 通过 `from . import cli` 调 `cli.main()` 并读 `cli._LAST_REPORT_DIR`。迁移后要保留状态入口/共享状态，
    不能只做静态名重导出。
- **不在本最小版做**：参数解析表驱动之外不引入 `ModeSpec/StageSpec` 流水线；不改 `cmd_scan`/`cmd_check`
  业务逻辑；不拆领域模块（`cli_commands.py` 先收纳）；不改 GUI 交互/布局；不改任何命令默认值/校验文案/
  报告 JSON 字段。
- 验收：现有 328 项全绿（尤其 `test_v134_config_guardrails.py`、
  `test_v134_cli_smoke.py`、`test_v134_check_reverify.py`）；`--version`、各子命令 `--help`、
  `scan --plan-only` 关键行、check 端到端行为一致；新增 import/冒烟测试验证 façade 旧名字与 GUI 状态入口。

### 1.2 可携带数据根目录（统一 `PathResolver` / 布局）

- 当前分散现状：DB+计划默认 `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db`（`Store.data_dir=db 父目录`，
  计划在 `data_dir/scans/<id>/plan.jsonl`）；报告默认 `Path.cwd()/ResilientDisk_Reports`；
  GUI 镜像默认 `ResilientDisk_Images`（相对 CWD）；日志冻结版默认 exe 目录/源码运行当前目录，
  回退 `%LOCALAPPDATA%`。PE/无 AppData 可写会报错，且拷贝/迁移不完整。
- 推荐统一布局（用户指定一个根目录；未指定默认 **exe 同目录**）：

```text
<data_root>/
  resilientdisk.db
  scans/<scan_id>/plan.jsonl
  ResilientDisk_Reports/
  ResilientDisk_Images/
  logs/
```

- 规则建议：
  - 根目录选择优先级：CLI `--data-dir PATH` > 现有 `RESILIENTDISK_DATA` 环境变量 > 默认；
    旧 `--db PATH` 仍可显式覆盖 DB 文件（其父目录沿用原语义作为 plans/data_dir），
    `--output-dir/--out` 仍可覆盖单次报告目录；`RESILIENTDISK_LOG_DIR` 兼容保留为日志覆盖；
  - **冻结 exe** 默认根目录 = `Path(sys.executable).resolve().parent`；**源码运行**不能用
    `sys.executable`（那是 python.exe），默认用当前工作目录（或明确源码根目录，需在实现时定并测试）；
  - 只读/无写权限根目录：在做任何扫描/写入前**尽早检测并以退出码 2 报错**，提示“请用 `--data-dir`
    指定可写目录”；**不要静默回退 `%LOCALAPPDATA%`**；`--version/--help` 不写文件、不要求可写目录；
  - `logs/` 也放进根目录，拷贝整个根目录 = 完整证据（DB/计划/报告/镜像/日志）；
  - 所有默认路径必须来自同一个 `PathResolver`，GUI 默认图片/报告路径与 CLI 共用（GUI 不改交互；
    默认路径显示随新 root 变化，Release Notes 要明示）；继续遵守“不把报告/镜像写回源卷”的检查；
  - 老用户兼容：旧 `%LOCALAPPDATA%\ResilientDisk` DB 不会自动成为默认；可用 `--db`/`RESILIENTDISK_DATA`/
    `--data-dir` 指向旧目录；建议默认新位置找不到 DB 且旧 AppData DB 存在时打印一次明确提示
    （或 `doctor` 提示复制/迁移），**不做静默自动合并**；旧 DB schema 原样可读；
  - 明确不在本最小版：YAML/config 文件中的路径配置、GUI 目录选择器、自动迁移实现（写下一步计划）。
- 验收测试建议：
  - `PathResolver` 单测：frozen/source、显式 `--data-dir`、环境变量、默认 exe 目录、只读目录报错 2、
    旧 `--db`/`--output-dir`/日志 env 兼容、路径都在 root 下；
  - 临时把 exe 复制到可写/模拟只读目录做冒烟（`--version/--help` 不写，正常 check/scan 在可写目录
    落 DB/报告/镜像/日志；只读目录报错提示 `--data-dir`）；
  - check/scan 现有三档/复验/golden 全绿；报告/JSON 字段不变（路径字段除外）。

---

## 2. 约束 / 验收门槛（V1.4.0）

- 先读 `AGENTS.md`（当前版本 V1.4.0、350 项、标签流程）；硬规则：绝不写源设备、只读源盘；不改
  `fs/` 解析逻辑；精确 vs 推断分开；`PROGRESS.md` 同步；发布按 `docs/RELEASE_WORKFLOW.md`；
- **不改**：`scan.py` 健康判定/逃逸/熔断/4K 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、
  GUI 交互布局；本版不改 CLI 默认配置值/校验文案；
- 版本号：1.4.0（MINOR）；重打包 onedir+zip；冻结版冒烟（至少 `--version/--help`、check 端到端、
  scan --plan-only、新数据根目录路径行为）；保留旧 tag 指向不动；推 master + annotated tag `v1.4.0`；
- 旧真机证据目录只读；用户真机复测使用**新目录/新 DB/新日志**，回填 `PROGRESS.md`/`README.md` 后再
  更新真机状态；V1.3.3 check 修复在真机复测前仍写“待真机复测”。

---

## 3. 下一步计划（未执行讨论，留待拿到真机数据后再定）

以下都是本轮讨论过、但**明确不进入 V1.4.0 最小变动**的设计；后续版本（V1.4.x/V1.5）按真机结果取舍。

### 3.1 参数外置 / 配置文件（YAML **不是必须**）

- 先建代码内 `ParameterSpec` 参数目录：名称/类型/默认/范围/适用命令/CLI 参数/是否可外置/风险级别；
  CLI、配置 schema、文档共用，避免 `presets.py` 与 YAML 双份维护。
- 三档：
  1. 硬编码不变量（模式能力/安全边界）；
  2. 仅 CLI 显式可改的安全护栏：`lost_after`、`health_min_interval_s`、`reset_fail_limit`、
     `manual_wait`、`escape_*`、`probe_*`、`inline_surgical` 保护参数（max_bytes/fail_stop/step/
     escape_after/pause_*）、`allow_large` 等；配置文件出现就退出 2 并提示用 CLI；
  3. 可外置白名单：`block_size/timeout_s/slow_ms/cooldown_s/retries/rescan_step/rescan_timeout_s`、
     `reports_dir/image_dir/auto_open`、`create_image/inline_surgical/final_surgical` 等。
- 预设权威：坚持方案 A（`presets.py` 官方 5 档唯一权威；文件只做 `overrides` + `custom_presets`；
  custom 不得冒用官方名，建议必填 `command: scan|check`、可选 `extends`；官方定义不写第二份）。
- 格式：YAML 不做必须项、不引 PyYAML 除非明确决定；推荐 TOML（Python3.11+ `tomllib`；exe 3.12）
  或 JSON（保 Python3.10 无依赖）；带 `schema_version`，白名单/重复 key/类型/范围/命令兼容都校验，
  非法退出 2 报字段路径；配置相对路径相对配置文件目录解析。
- 优先级：`CLI 显式 > YAML options > YAML overrides > 选中预设 > 内置默认`；`--config` 默认不加载任何文件
  （不自动读 CWD/当前目录），`--config PATH` 才读（只对 scan/check；resume 续沿用 DB config）；
  建议新增可选 `--preset KEY`（CLI > 配置）；需把 argparse 配置字段默认改哨兵以便检测显式值；
  布尔项要反向显式覆盖（如 `--open/--no-open`、`--no-inline-surgical`）需另行拍板；
  `allow_large` 不应出现在允许示例中（此前示例矛盾，已记为待纠正）。

### 3.2 表结构 + 函数组合执行（ModeSpec / StageSpec）

- 在命令表之上增加声明式 `ModeSpec/StageSpec`：`scan` 可 rescan/inline/final/镜像；`check` 固定单遍、
  禁止 rescan/inline/final；`build_execution_plan(effective, mode_spec, paths)` 组合阶段函数；
  把 `cmd_check` 伪拼 scan argv + `_check_mode/_config_override` 私有属性改为显式 `RunSpec/ExecutionContext`；
- 表硬编码在代码，不开放给配置/YAML 定义阶段；只收敛 if 到能力表，不做插件系统/动态导入；
- 依赖方向：`cli → cli_parser/cli_dispatch → cli_commands → 核心模块`，`config_merge/config_schema`
  不依赖 CLI；避免循环导入。

### 3.3 其他后续项

- CLI 领域级细拆与 `cli_support`/共享状态模块化（`cli_commands.py` 再按 scan/check、inspect、device 等拆分）；
- GUI 数据目录选择器、自定义预设 GUI 展示（V1.4.0 明确不做，GUI 仅共用默认路径 resolver）；
- 旧 AppData DB 自动迁移/一键导入（V1.4.0 只提示，不静默合并）；
- 完整 YAML 支持（若以后确需锚点/多文档/复杂 YAML，再评估 PyYAML 依赖与打包变更）；
- 根据真机数据决定是否需要调整默认 timeout/retry/逃逸策略、报告字段等——**先测再定，不提前改**。

---

## 4. 真机复测计划（用户执行，下一会话回填）

1. 按 `docs/RELEASE_WORKFLOW.md` 完成 V1.4.0 构建/zip/冻结版冒烟后，用户在新目录用新 V1.4.0 包测试；
   **不要覆盖/移动** `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 等旧证据；
2. 重点记录：
   - PE/无 AppData 环境：默认数据根目录是否在 exe 同目录、是否可写；不可写时是否清晰退出 2 并提示
     `--data-dir`；`logs/`、DB、`scans/` 计划、报告、镜像是否都在根目录；
   - `--data-dir` 指定任意目录/目录名后，整盘信息是否可整体拷贝；旧 `--db`/`RESILIENTDISK_DATA`/
     `--output-dir` 是否仍兼容；旧 AppData DB 是否存在提示（不静默合并）；
   - CLI 行为与 V1.3.4 一致：所有旧命令/参数、`--version`/help、`scan --plan-only` 关键行、check 三档、
     check 在线/离线/逃逸、报告文件名与 JSON 字段；
   - 真实设备扫描数据/日志/报告/DB（新数据根目录）与遇到的问题，回填 `PROGRESS.md`/`README.md`/
     `docs/DEVLOG.md` 后，再决定 3.x 中哪些进入下一版本。
3. 若真机出现异常，先记录现场并定位是否由 V1.4.0 最小改造引入；不要在未确认前扩大改动范围。

---

## 5. 快速核对命令（只读）

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -4
git status --short
python -m unittest discover -s tests -t tests -v
Select-String tests\.tmp\full_v140_t2.log -Pattern '^Ran |^OK$|^FAILED'
python -c "import json; d=json.load(open(r'tests\golden\effective_config_v134.json',encoding='utf-8')); print(d['scenario_count'], len(d['entries'][0]['effective']['config']))"
.\dist\resilientdisk\resilientdisk.exe --version
Get-FileHash dist\resilientdisk-V1.4.0-win64.zip -Algorithm SHA256
# 旧真机证据（只读，勿覆盖/移动）：
Test-Path "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\logs\resilientdisk_20261216_152910.log"
```
