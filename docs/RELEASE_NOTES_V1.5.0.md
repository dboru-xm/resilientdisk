# ResilientDisk V1.5.0

> 发布日期：2026-12-17（Asia/Shanghai）
> 版本：**1.5.0**（MINOR，向后兼容；上一个发布版本 V1.4.1）
> 主题：**P2 = ParameterSpec 参数目录 + 可选 JSON 配置文件 + `custom_presets`/`extends` + `--preset`**
> 发布提交/tag：见 `git log -1`、`git ls-remote --tags origin`（annotated tag `v1.5.0`；旧 `v1.4.0`/`v1.4.1` tag 未动）

## 定位

- **MINOR、向后兼容**：新增受控参数目录与显式启用的外置配置；不传 `--config`/`--preset` 时行为与 V1.4.1 完全一致
  （不读取任何配置文件，不读 CWD、不读环境变量；默认 effective config、CLI 默认值/校验文案、报告/DB schema 均不变）。
- **不改扫描行为**：`scan.py`、`check.py`、`store.py`（DB schema）、报告 JSON 字段、GUI、resume 路径、`presets.py` 未改；
  golden `tests/golden/effective_config_v134.json` 逐字段不变（文件未改，SHA-256
  `FFB1A93DF8D6D5A77CC79B4A6C28255093EBAF125BEBCC99DCF480F99941EFE6`）。
- **包含 V1.4.1 的发布后 `verify 1` 补验记录**（见下一节）；v1.4.1 tag 未重打，仍指向 `811eddd`。

## V1.4.1 补验

用 **V1.4.1 发布 exe**（`ResilientDisk 1.4.1`）对 V1.4.1 真机实测的 28G 测试数据根执行
`resilientdisk.exe verify 1 --data-dir "...\resilientdisk-V1.4.1-win64\28G"`（2026-12-17 22:31，
只读镜像文件、不打开物理设备）：

- 退出码 **0**，结论 **✅ 通过**；镜像 `28G\ResilientDisk_Images\rescue_20261217_202058.img`，
  大小 31,004,295,168 B（`size_matches=true`）。
- **SHA-256**：`dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`
- 元数据抽检 **3 / 3** 通过（BPB、$MFT、$MFTMirr；失败 0）。
- 找回 4K 样本 **32 / 32** 通过（来自 20 个找回区间；全零 0、失败 0、warnings 空）。
- 回填：`28G\resilientdisk.db` 的 `scans.verify_json`（scan #1，4807 字符，`ok=true`，
  `tool.version=1.4.1`，`generated_at=2026-12-17T22:31:32+08:00`）；新增报告
  `28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-verify.json`（7,994 B）与 `scan-1-verify.md`（2,949 B）；
  日志 `28G\logs\resilientdisk_20261217_223100.log`（665 B）。
- 边界：只写 28G 测试数据根；未动旧 V1.3.2 证据目录、未动 H:、未改 V1.4.1 发布 zip/exe 与 tag。
  抽检通过不等同于逐字节证明全部数据正确。

## 一、ParameterSpec 参数目录（单一来源）

- 新增 `resilientdisk/parameters.py`：`ParameterSpec`（frozen dataclass）含 `name`、`type`（int/float/size/bool）、
  `default`、范围边界（`min_value`/`max_value`/`min_inclusive`/`max_inclusive`，派生 `range` 文本）、
  `commands`、`cli_flags`、`cli_dest`、`exposure`（config/cli-only/fixed）、`risk_level`、`description`；
  `externalizable = exposure == "config"`。
- `PARAMETERS` **48 项** = 全部 33 个 `ScanConfig` 字段 + final_surgical 三参数 + 非 ScanConfig 的 CLI 护栏/调优项
  （max_files、allow_large、overwrite_image、no_fs、no_open、auto_reset、reset_wait、auto_reset_attempts、
  reset_fail_limit、mountvol_reset、mountvol_scrub、manual_wait 等）。测试校验每个 `ScanConfig` 字段都在目录中且默认值相同。
- **三级分类**：
  - `config`（8 个，risk=low）：可外置白名单，只允许
    `block_size`、`timeout_s`、`slow_ms`、`cooldown_s`、`retries`、`rescan_step`、`rescan_timeout_s`、`rescan_retries`；
  - `cli-only`：有真实 CLI 参数的安全护栏/仅 CLI 项；写入配置任何位置 → 退出 **2**，报字段路径并提示
    **“请改用 CLI 显式参数”**（附实际 CLI 参数，如 `--lost-after`）；
  - `fixed`：**没有 CLI 参数**的硬编码不变量（`health_min_interval_s`、`checkpoint_s`）；写入配置 → 退出 **2**，
    提示 **“该参数为硬编码不变量，不可配置”**。
- **护栏逐个核对现有 argparse（不止照抄旧清单）**：
  - 有 CLI 参数 → `cli-only`：`lost_after`（`--lost-after`）、`reset_fail_limit`（`--reset-fail-limit`）、
    `manual_wait`（`--manual-wait`）、`escape_after`/`escape_step`/`escape_max_step`
    （`--escape-after`/`--escape-step`/`--escape-max-step`）、`forced_escape_step`（`--forced-escape-step`）、
    `probe_size`（`--probe-size`）、`probe_timeout_s`（`--probe-timeout`）、`inline_surgical`（`--inline-surgical`）、
    `inline_surgical_step`/`inline_surgical_max_bytes`/`inline_surgical_escape_after`/`inline_surgical_fail_stop`/
    `inline_surgical_pause_every`/`inline_surgical_pause_seconds`（各自 `--inline-surgical-*`）、`final_surgical`
    及 `final_surgical_pause_every`/`final_surgical_pause_seconds`（`--final-surgical*`）、`allow_large`（`--allow-large`）、
    `overwrite_image`（`--overwrite-image`）、`auto_reset`（`--auto-reset`/`--no-auto-reset`）、`reset_wait`
    （`--reset-wait`）、`auto_reset_attempts`（`--auto-reset-attempts`）、`mountvol_reset`/`mountvol_scrub`
    （`--mountvol-reset`/`--mountvol-scrub`）等；
  - 无 CLI 参数 → `fixed`：**`health_min_interval_s`**（ScanConfig 内部固定 5.0）、**`checkpoint_s`**（内部固定 1.0）
    —— argparse 中没有对应选项也没有对应 dest，因此不误导“用 CLI”，归硬编码不变量。
- 自动生成 `docs/PARAMETERS.md`（`parameters.render_markdown()`；测试逐字符校验一致）：含白名单表、完整参数目录、
  “护栏参数 CLI 可用性核对”逐项表、JSON 结构/优先级/示例。

## 二、可选 JSON 配置文件（默认不加载）

### 启用方式与作用域

- 仅在 `scan` / `check` 子命令上新增 `--config PATH`（JSON，`schema_version: 1`）与 `--preset KEY`；
  其他命令（verify/resume/surgical/...）不识别，argparse 退出 2。`resume` 不读配置，沿用 DB 中保存的 config。
- **只有显式 `--config PATH` 才读取**；不传时不读任何文件（不自动读 CWD、不读环境变量）。`--config` 自身相对路径按 CWD 解析。
- 非法配置在创建 data-dir/DB/日志之前退出 **2**，stderr 形如
  `错误: 配置文件 <path> 校验失败: <字段路径>: <原因>`（例：`options.timeout_s: ...`、`custom_presets.a.extends: ...`）。

### JSON 结构（`schema_version = 1`）

```json
{
  "schema_version": 1,
  "preset": "gentle-rescue",
  "options": { "cooldown_s": 2.0 },
  "overrides": { "gentle-rescue": { "timeout_s": 4.0 } },
  "custom_presets": {
    "my-slow-scan": {
      "label": "我的慢速扫描",
      "command": "scan",
      "extends": "gentle-rescue",
      "options": { "block_size": "256K", "retries": 1 }
    }
  }
}
```

- 顶层只允许 `schema_version`（必填整数 1）、`preset`、`options`、`overrides`、`custom_presets`；未知字段报错。
- 配置键是 ScanConfig 规范名（`timeout_s`、`cooldown_s`、`rescan_timeout_s` 等）；容量类（`block_size`/`rescan_step`）
  接受 JSON 整数（字节）或 `"256K"` 字符串。`options`/`overrides.<preset>`/`custom_presets.<key>.options` 任何位置
  都只能写 8 个白名单参数。
- `custom_presets.<key>`：key `^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$`；不得冒用官方 5 档名；`command` 必填 `scan|check`；
  `label` 可选非空字符串（缺省=key）；`extends` 可选（官方预设或本文件另一 custom，须同命令、不能自指/循环）；
  `options` 可选（白名单内）。省略 `extends` 时：check 以标准体检为基线，scan 以普通 scan 内置默认（非抢救）为基线。
- `overrides.<preset>` 的 key 必须为官方预设名或本文件 custom 名，参数按该预设的 command 校验适用性。
- 严格校验：UTF-8（BOM 可）；**任意层级重复 key 拒绝**（`object_pairs_hook`）；NaN/Infinity 拒绝；类型/范围
  （`block_size` 1 B~64M、`rescan_step` ≥512、`timeout_s`/`rescan_timeout_s` >0、`slow_ms` >0、
  `cooldown_s`/`retries`/`rescan_retries` ≥0）；命令兼容（`rescan_*` 仅 scan；`options.rescan_step` 用于 check 报
  `options.rescan_step: ...`）。

### 优先级（高 → 低）

1. **CLI 显式**（含显式 0，例如 `--retries 0`/`--cooldown 0`；配置不会覆盖它）；
2. **配置 `options`**（全局层，须对当前命令适用）；
3. **配置 `overrides[选中预设]`**（按预设定向层，只按最终选中的 key 精确匹配）；
4. **选中预设**：官方 5 档（`presets.py` 为唯一权威）或 custom 预设（`extends` 链 + 自身 `options`）；
5. **内置默认**（与 V1.4.1 完全一致）。

- `overrides` 的选中来源：CLI `--preset` > 配置 `preset` > 传统开关推断（check：`--quick`→quick-check 否则
  standard-check；scan：`--conservative`→conservative-scan，否则 None）。普通 `scan` 的临时
  `--gentle/--inline-surgical/--final-surgical/--make-image` 组合不视为选中命名预设。
- **`--preset KEY`**：官方预设等价于把 `ModePreset.to_cli_args()`（不含镜像路径）的选项 token 放在用户参数之前；
  custom 递归展开 `extends` 链并追加自身 `options` 的 CLI token。抢救预设仍需要显式 `--make-image PATH`
  （`final-surgical` 无镜像按既有规则退出 2）。**CLI `--preset` 严格优先于配置 `preset`**——例如配置写
  `"preset": "quick-check"`、CLI 加 `--preset gentle-rescue`，最终选中并生效的是 **gentle-rescue**（该场景已进
  golden：`cli_preset_overrides_config_preset_quick_to_gentle`，`selected_preset=gentle-rescue`，字段为
  gentle-rescue 基线：512K / timeout 3.0 / slow 1500ms / cooldown 1.5s / retries 0 / gentle / inline / final）。
- 实现要点：`cli_parser.py` 的 8 个可外置字段 argparse 默认均为 `None` 哨兵（scan 的 rescan 三参数从
  `"4K"/2.0/0` 改为 None，`config_merge._resolve_scan` 在 None 时恢复 4096/2.0/0，默认行为不变）；
  `cli_config.prepare_args` 用原始解析结果的不是 None 判断 CLI 显式，再写回配置层未覆盖字段。

## 三、测试与门禁

- 基线（P2 前）全量：**360** 项通过；P2 实现后：**396** 项（360 + `test_v15_p2_parameters.py` 8 +
  `test_v15_p2_config.py` 28）；本版新增配置合并 golden 测试后：**Ran 423 tests — OK**
  （日志 `tests\.tmp\full_v150_first.log`，59.444 s；P2 阶段日志 `tests\.tmp\full_p2_first.log`）。
- **新增 `tests/golden/effective_config_v150.json`**（schema `resilientdisk.effective_config.v150`，
  `tool_version=1.5.0`，**27 个场景** = 16 个有效 effective config + 11 个非法配置；
  文件 SHA-256 `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`）与
  `tests/test_v150_config_golden.py`（**一场景一条独立 unittest**，新增 27 条）。覆盖：
  - `--config` + 官方 5 档预设各一个（quick-check/standard-check/conservative-scan/gentle-rescue/very-slow-rescue，
    含 options/overrides）；
  - `--config` + `custom_presets` + `extends`（check extends quick-check、scan extends conservative-scan、
    custom 链 child→parent→gentle-rescue、无 extends 基线）；
  - `--config` + CLI 显式覆盖：`--block-size`、`--timeout`、`--retries 0`（显式 0）、`--make-image`、
    `--make-image ... --no-image`；
  - `--config` + `--preset`（CLI 覆盖配置 preset；含需求指定的 **配置 `preset: quick-check` + CLI `--preset gentle-rescue`**
    跨命令场景与 scan 内同命令场景）；
  - 非法配置：重复 key、未知顶层字段、未知参数、类型错误、范围错误、custom 与官方同名、extends 循环、
    `cli-only` 护栏（`lost_after` → “请改用 CLI 显式参数”）、`fixed` 不变量（`health_min_interval_s`/`checkpoint_s`
    → “该参数为硬编码不变量，不可配置”）、命令不兼容（`options.rescan_step` on check）。
  - 有效场景冻结 `EffectiveConfig.to_dict()`（command + flags + 33 个 ScanConfig 字段）与 `_selected_preset`；
    非法场景冻结退出码 2、`ConfigError` 字段路径、错误文案，并断言不创建 data-dir。
- 既有 P2 测试（36 项）保留并更新断言：两类护栏文案；`fixed` 参数在 scan/check argparse 中无选项/无 dest；
  文档生成一致性。

### 冻结版冒烟（V1.5.0 exe）

`python -X utf8 tests\.tmp\frozen_smoke_v150.py` → **38 / 38 项全部 PASS**（日志 `tests\.tmp\frozen_v150_smoke.log`）：

- `--version` → `ResilientDisk 1.5.0`；只读 `--data-dir` 下 `--version/--help` 仍退出 0 且不写；
  `scan/check --help` 列出 `--config PATH` / `--preset KEY`；
- V1.4.1 回归：`scan --plan-only` 关键行且不建 DB/不写 CWD；冻结版默认根目录（exe 同目录）check 端到端报告
  `tool.version=1.5.0`、结论健康、DB/日志/报告/目录正确；`scan --make-image` 写镜像；只读根目录退出 2 提示 `--data-dir`；
  CLI 源盘数据目录护栏退出 2；
- V1.5.0 P2：CWD 放无效 `resilientdisk.json` 时**不自动加载**、默认 check 值不变；`--config` check 合并
  options/overrides 且 CLI `--slow-ms 999` 胜出；非法 `cli-only` 护栏退出 2 + `options.lost_after` +
  “请改用 CLI 显式参数”且不建 data-dir；非法 `fixed` 不变量退出 2 + “该参数为硬编码不变量，不可配置”；
  重复 key 退出 2 + `options.timeout_s` + “重复的键”；`--config` custom extends gentle-rescue scan 端到端
  `status=done`、镜像写入、64K/6s/1500ms/1.5s/0 与 gentle/inline/final 生效；配置 `preset=quick-check` +
  CLI `--preset gentle-rescue` 实际生效 gentle-rescue；`devices --config` 退出 2；`check --preset quick-check` 无配置生效。

## 四、构建产物

构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `--version-file version_info.txt`；
日志 `tests\.tmp\build_v150.log`）。

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,383,866 字节**，`FileVersion/ProductVersion=1.5.0.0` |
| exe SHA256 | `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718` |
| onedir 目录 | `dist\resilientdisk\`，**27,904,144 字节**，**953 个文件** |
| 发布包 | `dist\resilientdisk-V1.5.0-win64.zip`，**12,063,535 字节**，**954 条目 = 953 文件 + 1 目录** |
| 发布包 SHA256 | `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8` |

zip 解包验证：展开 953 文件 / 27,904,144 字节；zip 内 exe SHA-256 与构建 exe 一致，`--version` → `ResilientDisk 1.5.0`；
`README.md`、`fix_drive_letter.bat`、`LICENSE` 均在包内。

> 旧 `dist\resilientdisk-V1.4.1-win64.zip` 已被重新构建时清理；V1.4.1 发布包存档仍在
> `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64.zip`（SHA-256
> `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8`，未改）。

## 五、版本、提交与发布

- 版本 1.4.1 → **1.5.0** 三处同步：`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`
  （`filevers/prodvers=(1,5,0,0)`、`FileVersion/ProductVersion=1.5.0.0`）；版本断言测试同步。
- 发布提交：`release: V1.5.0 - ParameterSpec catalog, optional JSON config, --preset, V1.5.0 golden`
  （具体 SHA 见 `git log -1`）；annotated tag `v1.5.0`（`git tag -a v1.5.0 -m "ResilientDisk 1.5.0"`）→ 推送
  `origin master` 与 `origin refs/tags/v1.5.0`。
- 旧 tag 核对（推送后仍为）：`v1.4.0` tag 对象 `a4aa73a8…` → commit `bd513c1a…`；`v1.4.1` tag 对象
  `36ac6d96…` → commit `811eddd6…`；未重打、未改写、未删除。
- Gitee Release 附件上传（用户网页操作）：仓库 `dboru/resilientdisk` → Releases → 新建发行版，选择 tag `v1.5.0`，
  标题 `ResilientDisk V1.5.0`，正文粘贴本文件，上传附件 `dist\resilientdisk-V1.5.0-win64.zip`（SHA-256 见上表），发布。
- GitHub Release（如配置了镜像仓库与 Token）：

```powershell
$env:GITHUB_TOKEN = "ghp_xxx"   # Contents: Read and write
python tools\create_github_release.py --repo <owner>/resilientdisk --check
python tools\create_github_release.py `
  --repo <owner>/resilientdisk --tag v1.5.0 `
  --name "ResilientDisk V1.5.0" `
  --body-file docs\RELEASE_NOTES_V1.5.0.md `
  --asset dist\resilientdisk-V1.5.0-win64.zip
```

## 兼容性与已知边界

- 旧 17 命令、旧参数、旧 DB、旧报告继续兼容；不传 `--config/--preset` 时默认行为不变；`resume` 沿用 DB config。
- 配置文件里只有 8 个白名单数值参数可外置；布尔反向开关（`--open` 等）与路径参数本轮未开放。
- `overrides` 只按最终选中的预设 key 精确匹配；父预设的 overrides 不隐式继承给自定义子预设；
  legacy `scan --gentle --inline-surgical --final-surgical --make-image` 组合不视为选中命名预设
  （要 `overrides["gentle-rescue"]` 请加 `--preset gentle-rescue` 或配置 `preset`）。
- 自定义 check 预设的报告/DB 仍记录底层官方预设 key（如 quick-check）；`--preset`/custom 预设展示名留待后续。
- 未改 `scan.py`/`check.py` 状态机；H: 真机未重跑；本轮真机相关新证据仅为 V1.4.1 的 `verify 1` 补验。
