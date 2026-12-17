# ResilientDisk V1.4.0

> MINOR，向后兼容：**只做可携带数据根目录（PathResolver / 统一布局）+ CLI 结构最小拆分（纯机械）**
> 旧命令、旧参数、旧 DB、旧报告兼容 · effective config golden 逐字段不变 ·
> V1.3.3 check 修复仍**待真机复测**（本版未宣称真机通过）

---

## 定位

V1.4.0 是 MINOR、向后兼容的最小变动版本，**只做两件事**：

1. **可携带数据根目录**：所有持久数据统一在可指定的 `<data_root>` 下；
2. **CLI 结构最小拆分**：入口/兼容 façade + 参数解析/显式命令表/命令实现/原文本向导/共享 helper。

**明确不做 / 不变**：

- 不改 `scan.py` 健康判定 / 逃逸 / 熔断 / 4K 状态机；不改 `check.py` 结论口径；
- 不改 DB schema；不改报告 JSON 字段（路径字段值除外）；不改 GUI 交互布局；
- 不改 CLI 默认配置值 / 校验文案；
- 不包含 YAML 配置、ModeSpec/StageSpec 流水线、GUI 目录选择器、旧 AppData DB 自动迁移
  （全部留待后续版本；见 `docs/HANDOFF_NEXT_SESSION.md` 第 3 节）；
- 不改 `fs/` 解析逻辑、不写入源设备（设备句柄仍只请求 `GENERIC_READ`）。

## 一、任务 1（先做）：可携带数据根目录（`resilientdisk/paths.py`）

统一布局（拷贝整个根目录 = 完整证据）：

```text
<data_root>/
  resilientdisk.db
  scans/<scan_id>/plan.jsonl
  ResilientDisk_Reports/
  ResilientDisk_Images/
  logs/
```

### 根目录选择规则

优先级：**CLI `--data-dir PATH` > 现有 `RESILIENTDISK_DATA` 环境变量 > 默认**。

- **冻结 exe 默认**：`Path(sys.executable).resolve().parent`（exe 同目录）；
- **源码运行默认**：当前工作目录 **CWD**（不使用 `sys.executable`，那是 python.exe）。
  - 旧行为：DB 在 `%LOCALAPPDATA%\ResilientDisk`，报告/镜像/日志在 CWD（或 exe 目录），是混合布局；
  - V1.4.0 起源码运行的 DB/计划/报告/镜像/日志**统一在 CWD**（可用下列参数覆盖）。

### 兼容覆盖（旧语义保留）

- `--db PATH`：仍可显式覆盖 DB 文件；其父目录沿用原语义作为 `data_dir` / `scans` 目录；
- `--output-dir` / `--out`：仍只覆盖单次报告目录；
- `RESILIENTDISK_LOG_DIR`：仍只覆盖日志目录；
- 旧 DB（V1.3.x schema）原样可读；旧报告继续可读。

### 只读 / 无写权限根目录

- 在做任何扫描/写入前**尽早检测**（根目录及关键子目录真实写入探针），失败**退出码 2**，
  提示“**请用 `--data-dir` 指定可写目录**”；**不静默回退 `%LOCALAPPDATA%`**。
- `--version` / `--help` 不写文件、不要求可写目录。
- `logs/` 也在 `<data_root>` 下（`RESILIENTDISK_LOG_DIR` 可单独覆盖）；日志目录若落在正在抢救的
  源盘上则本次不写日志并警告。
- 继续遵守“不把报告/镜像写回源卷”的检查。

### GUI 默认路径（不改交互布局）

- GUI 逻辑层默认镜像：`<data_root>/ResilientDisk_Images/rescue_<时间戳>.img`；
- 默认报告目录：`<data_root>/ResilientDisk_Reports/...`（由 CLI 的同一 `PathResolver` 生成）；
- 与 CLI 共用同一个 `PathResolver`：冻结版根目录 = exe 同目录，源码运行 = CWD；
  `RESILIENTDISK_DATA` 可覆盖；不再固定写回 CWD。

### 旧 `%LOCALAPPDATA%\ResilientDisk` DB

- **不会自动成为默认，也不会自动读取/合并/迁移**；
- 新位置无 DB 且旧 AppData DB 存在时打印**一次**明确提示（`doctor` 也显示），说明可用
  `--data-dir` / `RESILIENTDISK_DATA` / `--db` 显式指向旧目录（或手动复制到新根目录）；
- 使用 `--db` 显式覆盖时不做旧 AppData 提示。

### 新增测试

`tests/test_v140_paths.py` **14 项**：PathResolver frozen / source 默认、显式 `--data-dir`、
环境变量、默认 exe 目录、优先级、只读目录报错 2、`--version/--help` 不写、
`--db`/`--output-dir`/日志 env 兼容、路径都在 root 下；CLI check 端到端在 `<data_root>` 落
DB/计划/报告/镜像/日志且不污染 CWD/被覆盖的 env 目录；旧 AppData DB 不自动合并且提示一次；
GUI 默认镜像/报告路径来自新 resolver。

## 二、任务 2（后做）：CLI 结构最小拆分（纯机械，零行为变化）

| 文件 | 职责 |
|---|---|
| `resilientdisk/cli.py` | 兼容 façade：入口 `main()` + 旧名字重导出 + 共享状态转发 |
| `resilientdisk/cli_parser.py` | 全部 argparse 定义（`build_parser()`；仅新增 `--data-dir`） |
| `resilientdisk/cli_dispatch.py` | 显式 `DISPATCH` 命令注册表（17 个子命令） |
| `resilientdisk/cli_commands.py` | 命令实现先统一收纳（领域细拆留待后续） |
| `resilientdisk/cli_wizard.py` | 原文本交互向导逻辑 |
| `resilientdisk/cli_support.py` | 共享 helper（输出/进度/防呆/reset/日志/路径）+ 可变全局状态 |

- **17 个子命令全覆盖**：`devices, volumes, bind, scan, check, resume, surgical, verify, scans, info,
  files, cluster, compare, report, visualize, doctor, wizard`。无参数入口仍走 `cmd_gui()`，不在子命令表。
- **旧名字重导出**：`build_parser`、`cmd_*`、`_scan_config`、`_check_config`、`_try_auto_reset`、
  `_wait_for_device`、`_run_engine_interruptible`、`_device_lost_prompt`、`_open_path`、`_log_scan_start`
  等继续可从 `cli.*` 访问。
- **可变全局共享状态**：`_LAST_SCAN_ID`、`_LAST_REPORT_DIR`、`_GHOST_LETTER_HINT_SHOWN`、
  `_MOUNTVOL_SCRUB_DONE`、`_LEGACY_DB_HINT_SHOWN` 实际在 `cli_support.py`，`cli.*` 通过模块级
  `__getattr__/__setattr__/__delattr__` 提供可读写入口；GUI 仍 `from . import cli` 调用 `cli.main()` 并读
  `cli._LAST_REPORT_DIR`。旧测试对 `cli.*` 的 mock.patch 也会转发到实现模块。
- **`args.func` 兼容**：`cli_parser` 用 `set_defaults(func=DISPATCH[...])`，`parsed.func` 仍是同一命令函数。
- **不改**：`cmd_scan` / `cmd_check` 业务逻辑、命令默认值、校验文案、GUI 交互/布局、报告 JSON 字段；
  未引入 ModeSpec/StageSpec 流水线。
- **golden 门禁**：`tests/golden/effective_config_v134.json` 逐字段不变（`git diff` 0 行，0 mismatch）；
  若出现 mismatch 必须回退修复，不能更新 golden。本版未更新 golden。
- **新增测试**：`tests/test_v140_cli_split.py` **8 项**：17 命令注册表 / `args.func`、façade 旧名字与
  实现模块位置、共享状态读写转发、旧 monkeypatch 转发、check 后 GUI 可读 `cli._LAST_REPORT_DIR`、
  plan-only 清空状态、wizard `_LAST_SCAN_ID` 共享、无参数仍走 `cmd_gui`。

## 三、测试与门禁结果

| 门禁 | 结果 |
|---|---|
| task 1 后全量 | **Ran 342 tests — OK**（328 + 14；日志 `tests\.tmp\full_v140_t1.log`） |
| task 2 后全量 | **Ran 350 tests — OK**（328 + 22；日志 `tests\.tmp\full_v140_t2.log`） |
| 构建后最终全量（含只读探针修复） | **Ran 350 tests — OK**（日志 `tests\.tmp\full_v140_final.log`） |
| golden `effective_config_v134.json` | **逐字段不变，0 mismatch，文件未修改**（5 档 × 26 场景） |
| 旧测试 | 原 328 项全部保留并通过（`test_v134_config_guardrails.py`、`test_v134_cli_smoke.py`、
  `test_v134_check_reverify.py` 等） |
| 独立提交 | task 1 `624bbbd feat(paths): ...`；task 2 `5f9bba3 refactor(cli): ...`（分别验证，可只回退 task 2） |

说明：`tests/golden/effective_config_v134.json` 内冻结的 `tool_version` 仍为快照生成时的 `1.3.4`
（该字段属于历史快照内容，按要求不改）；当前版本断言/报告 `tool.version` 已更新为 `1.4.0`。

## 四、版本、构建与发布

- 版本：`1.4.0`（MINOR）；`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`
  `(1,4,0,0)` / `1.4.0.0` 同步；版本断言测试同步；
- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `--version-file version_info.txt`，PE 元信息）；
- 发布包：`dist/resilientdisk-V1.4.0-win64.zip`；
- 冻结版冒烟：`--version` 显示 `ResilientDisk 1.4.0`；`--help`；`scan --plan-only` 关键行；
  check 端到端；新数据根目录路径行为（可写目录默认落 DB/报告/镜像/日志；只读目录退出 2 提示
  `--data-dir`；`--version/--help` 不写文件）。

### 构建产物记录

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,332,449 字节**，`FileVersion/ProductVersion=1.4.0.0` |
| exe SHA256 | `E5BC1B4253043E327CF3A9D363A28AFA3CF844A3231102AE116F43DEEE699D04` |
| onedir 目录 | `dist\resilientdisk\`，**27,844,368 字节**，**953 个文件**（含 Tk/Tcl、最新 README/LICENSE、`fix_drive_letter.bat`；无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.4.0-win64.zip`，**12,008,121 字节**，**954 条目 = 953 文件 + 1 目录条目** |
| 发布包 SHA256 | `4C35164DA4C6203706CCCF69DF0D0C8ACE4BAABCB780EEC27A7094CD42960C0C` |

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`；日志 `tests\.tmp\build_v140.log`）；
- 冻结版冒烟（日志 `tests\.tmp\frozen_v140_smoke.log`，**20 项全部 PASS**）：把 `dist\resilientdisk`
  复制到临时可写目录 `tests\.tmp\v140_frozen\writable_pkg`，从另一 CWD 运行：
  - `--version` → `ResilientDisk 1.4.0`；`--help` 含全部 17 个子命令；两者前后 exe 目录快照一致（不写文件）；
    带只读 `--data-dir C:\Program Files` 的 `--version` / `check --help` 仍退出 0 不写；
  - `scan --plan-only`（`--data-dir` 指向新临时根目录）退出 0、6 条关键输出行齐全、
    不创建 `resilientdisk.db`、日志落在 `<data_dir>/logs`、CWD 保持空；
  - `check` 端到端（不传 `--data-dir/--db/--output-dir`，CWD 在别处）：退出 0，
    DB/计划/报告/日志/`ResilientDisk_Images` 均落在 **exe 同目录**（默认根目录），CWD 未写任何文件；
    报告 `tool.version=1.4.0`、`report_type=check`、`status=done`、`complete=true`、结论“健康”；
    DB 的 `config.report_dir` 也在 exe 同目录；
  - `scan --make-image <exe 同目录>\ResilientDisk_Images\frozen_scan.img` 端到端退出 0，
    镜像写到根目录镜像目录、内容前缀与源一致；DB scan #2 `status=done`；
  - 只读根目录：`check ... --data-dir "C:\Program Files"`（真实不可写系统目录）**退出 2**，
    stderr 包含“请用 --data-dir 指定可写目录”，CWD 无写入；未静默回退 `%LOCALAPPDATA%`；
  - zip 解压到 `tests\.tmp\v140_extract`：954 条目（953 文件 + 1 目录）、953 文件、
    解压后 exe SHA 与 dist 一致、`--version` 输出 `ResilientDisk 1.4.0`。
- 说明：环境沙箱无法对工作区目录改 ACL（`icacls` 被拒绝），所以“只读默认 exe 目录”由单元测试
  mock 写入探针覆盖；“真实只读目录”用不可写的 `C:\Program Files` 经 `--data-dir` 验证同一
  `ensure_writable` 路径（修复了 `tempfile.mkstemp` 在受保护目录阻塞的问题，改用唯一文件名
  `open('xb')` 真实写入探针）。

## 五、兼容性与真机状态

- 旧命令、旧参数、旧 DB、旧报告兼容；CLI 默认配置值/校验文案不变（仅新增 `--data-dir` 与
  路径相关帮助文本）；
- DB schema 无变更；报告 JSON 字段无变更（路径值随根目录变化）；
- V1.3.3 check 修复真机状态不变：仍**待真机 H: 复测**；V1.4.0 未跑真实设备，不宣称真机通过；
- 旧真机证据目录（`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 等）只读未动。
