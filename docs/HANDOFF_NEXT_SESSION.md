# ResilientDisk 会话交接：V1.5.0 已发布（P2 ParameterSpec + 可选 JSON 配置）；下一步 P3 ModeSpec/StageSpec

> 更新时间：2026-12-17（Asia/Shanghai）
> 当前版本：**V1.5.0**（已打包、全量测试、冻结版冒烟、回填文档、commit、annotated tag `v1.5.0` 并推送 Gitee）
> 上一个发布版本：**V1.4.1**（tag `v1.4.1` → `811eddd`；tag 对象 `36ac6d96…`，**未重打/未移动**）；
> `v1.4.0`（tag 对象 `a4aa73a8…` → `bd513c1a…`）同样未动。旧 tag 全部保留、不可改写/删除/force-push。
> 本轮完成：先补跑 V1.4.1 `verify 1` 通过；再实现 P2；再完成发布前 4 项（V1.4.1 补验写入 V1.5.0 发布说明、
> 护栏逐个核对、V1.5 配置合并 golden 27 场景、`--preset` 优先级确认）并发布 V1.5.0。
> 全量 **423 项测试通过**（360 baseline + 36 P2 + 27 新 golden 场景）；冻结版冒烟 **38 项全部 PASS**；
> golden `effective_config_v134.json` 逐字段不变（文件未改）。
>
> 本文件是给下一次新会话的交接：先读本文件 + `AGENTS.md` + `docs/PARAMETERS.md` + `docs/RELEASE_NOTES_V1.5.0.md`；
> 不要重复本轮已完成项；不要覆盖/移走任何旧真机证据目录；H: 实测盘只读；28G 的 verify 结果已回填、同样只读。

---

## 0. 一页结论

- **V1.5.0 已发布**：版本三处 `1.5.0`（`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`）；
  release 提交见 `git log -1`，annotated tag `v1.5.0` 已推送 `origin master` + `origin refs/tags/v1.5.0`
  （Gitee `git@gitee.com:dboru/resilientdisk.git`）。Gitee Release 附件上传由用户网页执行
  （`dist\resilientdisk-V1.5.0-win64.zip`，SHA-256 见下）。
- **V1.5.0 内容 = P2**：`ParameterSpec` 参数目录（48 项）+ 可选 JSON 配置文件（默认不加载）+
  `custom_presets`/`extends` + `--preset KEY`。不改 `scan.py`/`check.py`/DB schema/报告字段/GUI/resume/`presets.py`。
- **V1.4.1 `verify 1` 补验已通过**（2026-12-17 22:31，用 V1.4.1 发布 exe）：SHA-256
  `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`、元数据 3/3、找回 4K 样本 32/32（全零 0）；
  `scans.verify_json` 已回填。V1.5.0 的 `docs/RELEASE_NOTES_V1.5.0.md` 有「V1.4.1 补验」一节；
  `docs/RELEASE_NOTES_V1.4.1.md` 在 master 上保留为存档，不改、不加额外说明。
- **golden**：v134 未改（26 场景）；新增 `tests/golden/effective_config_v150.json`（**27 场景 = 16 有效 + 11 非法**，
  SHA-256 `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`），一场景一条 unittest。
- **发布产物**：`dist\resilientdisk-V1.5.0-win64.zip`，12,063,535 B，954 条目（953 文件 + 1 目录），SHA-256
  `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8`；exe SHA-256
  `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718`，`FileVersion/ProductVersion=1.5.0.0`。
- **下一步**：开始 **P3 ModeSpec/StageSpec**（见 §5）；P2 可选项（路径/布尔外置等）留 P4。

---

## 1. 发布记录

### 1.1 V1.5.0 发布产物（2026-12-17）

| 项目 | 结果 |
|---|---|
| 发布提交 | `release: V1.5.0 - ParameterSpec catalog, optional JSON config, --preset, V1.5.0 golden`（`git log -1`） |
| tag | annotated `v1.5.0`（`git tag -a v1.5.0 -m "ResilientDisk 1.5.0"`）→ 已推 Gitee；`git ls-remote --tags origin` 核验 |
| exe | `dist\resilientdisk\resilientdisk.exe`，2,383,866 字节，`FileVersion/ProductVersion=1.5.0.0`，`--version` → `ResilientDisk 1.5.0` |
| exe SHA256 | `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718` |
| onedir | `dist\resilientdisk\`，27,904,144 字节，953 个文件 |
| 发布包 | `dist\resilientdisk-V1.5.0-win64.zip`，12,063,535 字节，954 条目 = 953 文件 + 1 目录 |
| 发布包 SHA256 | `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8` |
| 构建日志/命令 | `tests\.tmp\build_v150.log`；`build_exe.bat --skip-smoke`（onedir + --noupx + version_info.txt） |
| zip 解包验证 | Expand-Archive 953 文件 / 27,904,144 字节；exe SHA 与构建一致；`--version` 1.5.0；README/LICENSE/fix_drive_letter.bat 在包内 |
| 冻结版冒烟 | `tests\.tmp\frozen_smoke_v150.py` → **38 / 38 PASS**（`tests\.tmp\frozen_v150_smoke.log`） |
| 全量测试 | **Ran 423 tests — OK**（`tests\.tmp\full_v150_first.log`，59.444 s） |

- 旧 `dist\resilientdisk-V1.4.1-win64.zip` 被 build_exe 清理（正常）；V1.4.1 发布包存档在
  `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64.zip`（SHA-256
  `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8`），未改；旧真机证据目录全部未动。
- Gitee Release 附件上传（用户网页操作）：仓库 `dboru/resilientdisk` → Releases → 新建发行版，tag `v1.5.0`，
  标题 `ResilientDisk V1.5.0`，正文粘贴 `docs/RELEASE_NOTES_V1.5.0.md`，附件 `dist\resilientdisk-V1.5.0-win64.zip`。
- GitHub Release（若有镜像仓库/Token）：`tools\create_github_release.py --repo <owner>/resilientdisk --tag v1.5.0
  --name "ResilientDisk V1.5.0" --body-file docs\RELEASE_NOTES_V1.5.0.md --asset dist\resilientdisk-V1.5.0-win64.zip`
  （Token 用 `$env:GITHUB_TOKEN` 注入，勿写文件）。

### 1.2 V1.4.1 发布状态（tag 未动）

- `v1.4.1` tag 指向 `811eddd`（release 提交；测试构建 `c85a2e7` 之后）；tag 对象仍
  `36ac6d96b52422da2eab5fc99011dfb0e9de3fe8`，commit 仍 `811eddd64f72ba485aa0e7a93b7adf6f16232456`。
- V1.4.1 真机：H: 全量温柔抢救镜像 `status=done`、镜像写入 31,004,295,168 B、inline 找回 6,295,552 B、
  final 4K 找回 356,352 B、最终坏块 1,474,560 B、1 次掉盘→软复位失败熔断→人工拔插后从断点恢复并完成。
  详见 `PROGRESS.md` 零补六 / `docs/RELEASE_NOTES_V1.4.1.md` / 本文件 §1.3。
- 注意：`docs/RELEASE_NOTES_V1.4.1.md` 的 master 版本含后来追加的 verify 补验附注，但 v1.4.1 tag 内的版本没有；
  该差异是历史事实，**不重打 tag**；补验记录写入 V1.5.0 发布说明的「V1.4.1 补验」一节（见 §1.3）。

### 1.3 V1.4.1 verify 1 补验（2026-12-17 22:31，只读镜像、不打开物理设备）

- 命令（在 `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64`）：`resilientdisk.exe verify 1 --data-dir .\28G`。
- **退出码 0、结论 ✅ 通过**；镜像 `28G\ResilientDisk_Images\rescue_20261217_202058.img`，
  `image_size=expected_bytes=31,004,295,168`、`size_matches=true`。
- **SHA-256**：`dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`
- `summary`：`ok=true`、`metadata_samples=3 / metadata_ok=3 / metadata_failed=0`、
  `recovered_intervals=20 / recovered_samples=32 / recovered_ok=32 / recovered_zero=0 / recovered_failed=0`；`warnings=[]`。
- 回填：`28G\resilientdisk.db` `scans.verify_json`（scan #1，4807 字符，`tool.version=1.4.1`，
  `generated_at=2026-12-17T22:31:32+08:00`，`ok=true`）；新增
  `28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-verify.json`（7,994 B）与 `scan-1-verify.md`（2,949 B）；
  日志 `28G\logs\resilientdisk_20261217_223100.log`（665 B）。
- 边界：仅向 28G 测试数据根写入 verify 结果；未动旧 V1.3.2 证据目录、未动 H:、未改发布 zip/exe/tag；
  抽检通过不等同于逐字节证明全部数据正确。**28G 现在也是 verify 证据目录，视为只读，不再覆盖。**

---

## 2. P2 / V1.5.0 设计与实现（已发布）

### 2.1 用户确认项

| 问题 | 选择 |
|---|---|
| 配置文件格式 | **JSON**（标准库零依赖；`object_pairs_hook` 拒绝重复 key；不引 TOML/YAML/PyYAML） |
| 首批可外置白名单 | **最小数值白名单**：`block_size` / `timeout_s` / `slow_ms` / `cooldown_s` / `retries` / `rescan_step` / `rescan_timeout_s` / `rescan_retries` |
| custom_presets / extends / `--preset KEY` | **两者都做**（custom 必填 `command: scan|check`、可选 `extends`、不得冒用官方名；CLI `--preset` > 配置 preset） |
| 布尔参数外置/反向开关 | **本轮不做**（不新增 `--open` 等；配置不含布尔与路径参数） |
| 可选 verify | 先跑 verify 1，允许写 28G 测试数据根（已完成，见 §1.3） |

### 2.2 JSON schema（`schema_version: 1`）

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

- 顶层只允许 `schema_version`（必填整数 1）、`preset`、`options`、`overrides`、`custom_presets`；未知字段退出 2。
- 配置键是 **ScanConfig 规范名**（如 `timeout_s`、`cooldown_s`、`rescan_timeout_s`），不是 CLI 的 `--timeout`。
  容量类（`block_size` / `rescan_step`）接受 JSON 整数（字节）或 `"256K"` 字符串。
- 配置文件里**任何位置**（`options`、`overrides.<preset>`、`custom_presets.<key>.options`）都只能写 8 个白名单参数。
  非白名单参数：
  - `cli-only`（**有实际 CLI 参数**的安全护栏/仅 CLI 项）→ 配置中出现退出 **2**，
    提示“**请改用 CLI 显式参数**”并附实际 CLI 参数（如 `--lost-after`、`--allow-large`）；
  - `fixed`（**没有任何 CLI 参数**的硬编码不变量）→ 配置中出现退出 **2**，
    提示“**该参数为硬编码不变量，不可配置**”。

#### 护栏参数逐个核对（2026-12-17 复核 `cli_parser.build_parser()` 的 scan/check argparse）

| 参数（原 HANDOFF 清单） | 实际 CLI 参数 | 分类 / 配置出现时 |
|---|---|---|
| `lost_after` | `--lost-after`（scan） | `cli-only` → 退出 2，“请改用 CLI 显式参数” |
| `reset_fail_limit` | `--reset-fail-limit`（scan） | `cli-only` → 同上 |
| `manual_wait` | `--manual-wait`（scan） | `cli-only` → 同上 |
| `escape_after` | `--escape-after`（scan） | `cli-only` → 同上 |
| `escape_step` | `--escape-step`（scan） | `cli-only` → 同上 |
| `escape_max_step` | `--escape-max-step`（scan） | `cli-only` → 同上 |
| `forced_escape_step` | `--forced-escape-step`（scan） | `cli-only` → 同上 |
| `probe_size` | `--probe-size`（scan） | `cli-only` → 同上 |
| `probe_timeout_s` | `--probe-timeout`（scan） | `cli-only` → 同上 |
| `inline_surgical`（开关） | `--inline-surgical`（scan） | `cli-only` → 同上 |
| `inline_surgical_step` | `--inline-surgical-step`（scan） | `cli-only` → 同上 |
| `inline_surgical_max_bytes` | `--inline-surgical-max-bytes`（scan） | `cli-only` → 同上 |
| `inline_surgical_escape_after` | `--inline-surgical-escape-after`（scan） | `cli-only` → 同上 |
| `inline_surgical_fail_stop` | `--inline-surgical-fail-stop`（scan） | `cli-only` → 同上 |
| `inline_surgical_pause_every` | `--inline-surgical-pause-every`（scan） | `cli-only` → 同上 |
| `inline_surgical_pause_seconds` | `--inline-surgical-pause-seconds`（scan） | `cli-only` → 同上 |
| `final_surgical` | `--final-surgical`（scan） | `cli-only` → 同上 |
| `final_surgical_pause_every` | `--final-surgical-pause-every`（scan） | `cli-only` → 同上 |
| `final_surgical_pause_seconds` | `--final-surgical-pause-seconds`（scan） | `cli-only` → 同上 |
| `allow_large` | `--allow-large`（scan / check） | `cli-only` → 同上 |
| `overwrite_image` | `--overwrite-image`（scan / check） | `cli-only` → 同上 |
| `auto_reset` | `--auto-reset` / `--no-auto-reset`（scan） | `cli-only` → 同上 |
| `reset_wait` | `--reset-wait`（scan；兼容别名 `--auto-reset-wait` 是独立 argparse 属性） | `cli-only` → 同上 |
| `auto_reset_attempts` | `--auto-reset-attempts`（scan） | `cli-only` → 同上 |
| `mountvol_reset` / `mountvol_scrub` | `--mountvol-reset` / `--mountvol-scrub`（scan） | `cli-only` → 同上 |
| **`health_min_interval_s`** | **无**（argparse 无选项、无 dest；ScanConfig 内部固定 5.0） | **`fixed` → 退出 2，“该参数为硬编码不变量，不可配置”** |
| **`checkpoint_s`** | **无**（argparse 无选项、无 dest；ScanConfig 内部固定 1.0） | **`fixed` → 退出 2，“该参数为硬编码不变量，不可配置”** |

- 其余非白名单 CLI-only 调优项（`max_bytes`、`rate_bps`、`retry_delay_s`、`skip_free`、`skip_bad_files`、
  `start_offset`、`end_offset`、`gentle`、`rescan_enabled`、`max_files`、`no_fs`、`no_open` 等）也都有实际 CLI 参数，
  同属 `cli-only`；完整逐项清单/flag 见 `docs/PARAMETERS.md` 的“护栏参数 CLI 可用性核对”一节（由参数目录生成）。
- 守卫测试：`tests/test_v15_p2_parameters.py::test_cli_parser_flags_and_dests_match_catalog` 验证目录里每个
  `cli_flags` 真实存在且 `dest` 一致，并断言 `checkpoint_s`/`health_min_interval_s` 在 scan/check 解析器中无任何
  action dest/选项；`tests/test_v15_p2_config.py` 断言两类错误分别包含两条新措辞；v150 golden 的两个 fixed+
  cli-only 场景也冻结了对应 path/message。
- `custom_presets.<key>`：key `^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$`；不得与官方 5 档同名；`command` 必填
  `scan|check`；`label` 可选非空字符串（缺省=key）；`extends` 可选（官方或本文件另一 custom，须同命令、不能自指/循环）；
  `options` 可选（白名单内）。省略 `extends` 的基线：check = 标准体检；scan = 普通 scan 内置默认（非抢救）。
- `overrides.<preset>`：key 必须官方预设名或本文件 custom 名；参数按该预设的 command 校验适用性。
- 校验：UTF-8（BOM 可）；任意层级重复 key 拒绝；NaN/Infinity 拒绝；类型/范围（`block_size` 1 B~64M、
  `rescan_step` ≥512、`timeout_s`/`rescan_timeout_s` >0、`slow_ms` >0、`cooldown_s`/`retries`/`rescan_retries` ≥0）；
  命令兼容（`rescan_*` 仅 scan：`options.rescan_step` 用于 check 报 `options.rescan_step: ...`）。
- 所有错误为 `ConfigError(path, message, source)`；CLI 打印 `错误: 配置文件 <path> 校验失败: <字段路径>: <原因>`
  并返回 **2**；错误发生在 `paths.ensure_writable()` 之前，不创建 data-dir/DB/日志。
- 相对路径：本轮不开放路径参数，不涉及；`--config` 自身的相对路径按当前 CWD 解析。

### 2.3 优先级与预设选择

**CLI 显式 > 配置 `options`（全局层） > 配置 `overrides[选中预设]` > 选中预设 > 内置默认。**

- `--config PATH` 只在显式给出时加载；**默认不读任何文件**（不读 CWD、不读环境变量）；只对 `scan`/`check` 生效；
  其他命令不识别 `--config`/`--preset`（argparse 退出 2）；`resume` 沿用 DB 保存的 config。
- `selected`（用于 preset 展开及命中 `overrides`）：CLI `--preset KEY` > 配置 `preset` > 传统开关推断：
  check：`--quick` → `quick-check`，否则 `standard-check`；scan：只有 `--conservative` → `conservative-scan`，否则 `None`。
- **已确认测试覆盖**：配置 `"preset": "quick-check"` + CLI `--preset gentle-rescue` →
  `selected_preset=gentle-rescue`，最终 effective 为 gentle-rescue 基线（block 524288 / timeout 3.0 / slow 1500 /
  cooldown 1.5 / retries 0 / gentle True / inline True / final True / escape_max_step 4MiB / image rescue.img）；
  quick-check 的 `overrides.slow_ms=111` **不生效**。golden 场景
  `cli_preset_overrides_config_preset_quick_to_gentle`；冻结版 exe 亦端到端验证 `status=done` + DB config_json。
  同命令场景 `cli_preset_overrides_config_preset_same_command`（配置 conservative-scan + CLI very-slow-rescue）也覆盖。
- 传统 `scan --gentle --inline-surgical --final-surgical --make-image` 组合**不**视为选中命名预设；
  要用 `overrides["gentle-rescue"]` 请加 `--preset gentle-rescue`（或配置 `preset`）。
  父预设的 `overrides[parent]` 不会隐式作用于子 custom 预设（只按最终选中的 key 精确匹配）。
- `--preset KEY` 官方预设等价于把 `ModePreset.to_cli_args(target, image_path=None)` 去掉命令/目标前缀的选项 token
  放到用户 argv 之前（不复制官方定义，`presets.py` 仍是唯一权威）；5 档官方预设逐字段等于 golden base；
  抢救预设**不自动带镜像路径**：`scan --volume E: --preset gentle-rescue` 仍需显式 `--make-image PATH`
  （`final-surgical` 无镜像按既有规则退出 2）；check 用 `--create-image/--make-image PATH`。
- custom 预设 = `extends` 链选项 token（递归）+ 自身 `options` 的 CLI token；后续同名选项覆盖前面。
- 官方 quirk 保持：如 `--preset conservative-scan` 无镜像时 retries=3（与 `scan --conservative`/`to_cli_args` 一致）。
- **CLI 显式检测**：8 个白名单字段 argparse 默认均为 `None` 哨兵（scan 的 `--rescan-step`/`--rescan-timeout`/
  `--rescan-retries` 本轮从 `"4K"/2.0/0` 改为 None；`config_merge._resolve_scan` 在 None 时恢复 4096/2.0/0）。
  显式 0（`--retries 0`/`--cooldown 0`）也算显式；配置写回最终 Namespace 的 argparse dest（`timeout_s→timeout`、
  `cooldown_s→cooldown`、`rescan_timeout_s→rescan_timeout` 等）。
- `options` 为全局层：只能包含对当前命令适用的参数；把 `options.rescan_step` 用于 `check` → 退出 2。
  `overrides.<check预设>.rescan_*` 在 load 阶段报错。

### 2.4 实现地图

- `resilientdisk/parameters.py`
  - `ParameterSpec`（frozen dataclass）：`name`、`type`(int/float/size/bool)、`default`、`min_value`、`max_value`、
    `min_inclusive`、`max_inclusive`、`commands`（用户可指定的命令集合；fixed 为空集）、`cli_flags`、`cli_dest`、
    `exposure`(config|cli-only|fixed)、`risk_level`(low|medium|high|invariant)、`description`；
    属性 `externalizable`、`range`、方法 `cli_hint()`。
  - `PARAMETERS` **48 项** = 全部 33 个 `ScanConfig` 字段 + final_surgical 三参数 + 非 ScanConfig CLI 护栏
    （max_files/allow_large/overwrite_image/no_fs/no_open/auto_reset/reset_wait/auto_reset_attempts/
    reset_fail_limit/mountvol_reset/mountvol_scrub/manual_wait）。`PARAMETERS_BY_NAME`、`CONFIG_PARAMETER_NAMES`
    （8 个，元组）、`EXTERNALIZABLE_PARAMETERS`、`normalize_config_value(spec, value)`、`render_markdown()`。
  - `docs/PARAMETERS.md` 由 `render_markdown()` 生成；测试逐字符校验（改目录后重新生成：
    `python -c "from pathlib import Path; from resilientdisk import parameters; Path('docs/PARAMETERS.md').write_text(parameters.render_markdown()+'\n', encoding='utf-8', newline='\n')"`）。
- `resilientdisk/config_schema.py`（纯标准库，不导入 CLI/GUI）：`ConfigError`、`CustomPreset`、`LoadedConfig`、
  `load_config`、`preset_option_tokens`、`merged_config_values`、`default_selected_preset`。
- `resilientdisk/cli_config.py`：`prepare_args(parser, argv, args, command)`（load → selected → 插入预设 token 到
  子命令 token 之后重解析 → 用原始 args 的 None 哨兵保护 CLI 显式 → 写回配置层未被显式覆盖字段；
  Namespace 仅内存附加 `_loaded_config`/`_selected_preset`/`_config_applied`）。
- `resilientdisk/cli_parser.py`：scan/check 新增 `--config PATH`、`--preset KEY`；scan rescan 三参数默认 None 哨兵。
- `resilientdisk/config_merge.py`：`_resolve_scan` rescan 字段 None 时恢复 4096/2.0/0（`_optional_float/_optional_int`）。
- `resilientdisk/cli.py`：`main()` 在源盘护栏之后、`ensure_writable()` 之前调用 `cli_config.prepare_args`；`ConfigError`
  打印 `错误: {exc}` 并返回 **2**。依赖方向：`cli → cli_config/cli_parser/cli_dispatch → cli_commands/cli_support →
  config_merge/config_schema/parameters → 核心`；后三者不导入 CLI。

---

## 3. 测试与 golden

- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 423 tests — OK**
  （`tests\.tmp\full_v150_first.log`，59.444 s）= 360 baseline + 36 P2 + **27 V1.5 golden 场景**。
- **`tests/golden/effective_config_v150.json`**：schema `resilientdisk.effective_config.v150`，`tool_version=1.5.0`，
  **27 场景 = 16 有效 + 11 非法**，36,717 B，SHA-256 `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`。
  - 有效场景冻结 `resolve_effective_config(prepared).to_dict()`（command + flags + 33 个 ScanConfig 字段）+
    `selected_preset`。覆盖：`--config` + 官方 5 档各一个（含 options/overrides）；
    `--config` + `custom_presets` + `extends`（check extends quick-check、scan extends conservative-scan、
    custom 链 child→parent→gentle-rescue、无 extends 基线）；`--config` + CLI 显式覆盖（`--block-size`、`--timeout`、
    `--retries 0`、`--make-image`、`--make-image ... --no-image`）；`--config` + `--preset`（跨命令 quick-check→
    gentle-rescue、同命令 conservative-scan→very-slow-rescue）。
  - 非法场景冻结 CLI 退出码 2、`ConfigError.path`、完整 `message`，断言 stderr 含路径/文案且未创建 data-dir。覆盖：
    重复 key（`options.timeout_s`）、未知顶层字段（`outpt`）、未知参数（`options.blok_size`）、类型错误
    （`slow_ms:"fast"`）、范围错误（`block_size:"128M"`）、custom 冒用官方名（`custom_presets.gentle-rescue`）、
    extends 循环（`custom_presets.b.extends`，`a -> b -> a`）、cli-only 护栏（`lost_after` → “请改用 CLI 显式参数”）、
    fixed 不变量（`health_min_interval_s`/`checkpoint_s` → “该参数为硬编码不变量，不可配置”）、命令不兼容
    （`options.rescan_step` on check）。
- `tests/test_v150_config_golden.py`：**一场景一条独立 unittest**（动态生成 27 个 `test_XX_<case>`）；唯一重写入口
  `write_golden()` 写在 docstring（仅确认有意行为变更后使用）；正常测试不写 golden。
- `tests/test_v15_p2_parameters.py` 8 项：目录字段/唯一性/分类、白名单精确 8 个、ScanConfig 全字段默认、
  parser flags/dest 对齐（含 fixed 无选项/dest 断言）、None 哨兵、官方 5 档仍一致、`docs/PARAMETERS.md` 一致、
  normalize 类型/容量解析。
- `tests/test_v15_p2_config.py` 28 项：合法/非法 schema、BOM、重复 key、全部非白名单参数被拒+新文案、类型/范围表、
  边界值、custom 定义/引用/extends/循环、scan/check 优先级（含显式 0）、官方 preset 等价 `to_cli_args`/golden、
  默认不读 CWD 配置、其他命令不识别新开关、无效配置退出 2 不建 data-dir、端到端 check/scan、custom rescue scan。
- golden `tests/golden/effective_config_v134.json` **未改、逐字段不变**（SHA-256
  `FFB1A93DF8D6D5A77CC79B4A6C28255093EBAF125BEBCC99DCF480F99941EFE6`）。
- 冻结版冒烟 `tests\.tmp\frozen_smoke_v150.py`：**38 项 PASS**（`frozen_v150_smoke.log`）：V1.4.1 回归 +
  `scan/check --help` 列 `--config/--preset`；CWD 无效配置不自动加载；`--config` check 合并 options/overrides +
  CLI `--slow-ms 999` 胜出 + 报告 `tool.version=1.5.0`；非法 cli-only/fixed/重复 key 退出 2+字段路径+新文案+
  不建 data-dir；custom extends gentle-rescue scan 端到端 `status=done`+镜像写入+继承值；配置 `preset=quick-check` +
  CLI `--preset gentle-rescue` 实际 gentle 生效；`devices --config` argparse 退出 2；无配置 `check --preset quick-check` 生效。

---

## 4. 约束 / 硬规则

- 先读 `AGENTS.md`、`PROGRESS.md` 零补八/零补七、`docs/RELEASE_NOTES_V1.5.0.md`；旧 tag 不改写。
- **绝不写源设备**：设备句柄只 `GENERIC_READ`；H: 只读；写入验证只用废弃测试盘/新 D: 数据目录。
- 不改 `scan.py` 健康判定/逃逸/熔断/4K 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、
  已发布 CLI 默认值/校验文案（除新的可选配置层按已确认设计）。
- golden v134 逐字段不变；**v150 golden 是配置层契约**：后续版本配置层改动必须逐字段一致；出现 mismatch 回退修复，
  不更新 golden（除非用户明确确认有意行为变更并记录原因）。
- P2 红线：配置只能写 8 个白名单数值参数；有 CLI 参数的护栏只能 CLI（配置退出 2 + “请改用 CLI 显式参数”）；
  无 CLI 参数的 `health_min_interval_s`/`checkpoint_s` 为硬编码不变量（配置退出 2 + “该参数为硬编码不变量，不可配置”）；
  custom 不得冒用官方名；`--config` 默认不加载；非法配置退出 2 报字段路径；不引 YAML/TOML/PyYAML。
- 版本发布流程 `docs/RELEASE_WORKFLOW.md`：每个交付包新 annotated tag、立即推 master/tag；旧 tag 只读；
  旧真机证据目录只读；28G 的 verify 结果已回填，同样只读。
- `dist\` 不提交到 Git；发布包附件由用户上传 Gitee Release。V1.5.0 Gitee 附件上传与 GitHub Release 可能尚未执行。

---

## 5. 下一步：P3 ModeSpec / StageSpec（尚未开始）

- 目标：表结构 + 声明式 `ModeSpec/StageSpec`：`scan` 可 rescan/inline/final/镜像；`check` 固定单遍、禁止 rescan/inline/final；
  `build_execution_plan(effective, mode_spec, paths)` 组合阶段函数。
- 把 `cmd_check` 伪拼 scan argv / `_check_mode`/`_config_override` 私有属性改为显式 `RunSpec/ExecutionContext`。
- 阶段表硬编码在代码，不开放给配置文件/YAML；不做插件/动态导入。
- 必须保持 golden（v134 26 场景 + v150 27 场景）/CLI/报告/check 结论完全一致；不改 `scan.py` 健康判定/逃逸/熔断/4K 状态机。
- 注意 P2 接入点：`cli.main` 在 handler 前调用 `cli_config.prepare_args(parser, argv, args, command)`（只 scan/check；
  ConfigError → 退出 2）；check 的合并后 args 交给 `cmd_check` → `_check_config(args)` → `cmd_scan(scan_args)` 带
  `_config_override`/`_check_mode`/`_check_quick`。P3 重构时把这些并入显式 RunSpec，但保持 P2 优先级/路径/错误文案/
  golden 逐字段一致，并保留 `--config/--preset` 只在 scan/check。
- P4 候选（按优先级再定）：`cli_commands.py` 领域细拆；GUI 自定义预设展示/编辑；旧 AppData DB 迁移辅助；
  P2 扩展（路径/镜像路径外置并按配置目录解析、布尔反向开关 `--open/--no-open`、`overrides` 对 legacy 预设标志组合推断、
  自定义 check 预设报告展示名）；完整 YAML 仅确有需求时评估。

---

## 6. 快速核对命令（只读）

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -4                 # 最新为 release: V1.5.0
git status --short                   # 应为干净（除 gitignored tests/.tmp、dist）
git tag -n1 --list 'v1.4.*' 'v1.5.*'
git ls-remote --tags origin          # 需要网络/沙箱外权限；v1.4.0 bd513c1a / v1.4.1 811eddd / v1.5.0 新 commit
python -m unittest discover -s tests -t tests -v   # 期望 Ran 423 tests — OK
Select-String tests\.tmp\full_v150_first.log -Pattern '^Ran |^OK$|^FAILED'
python -c "from resilientdisk import __version__; print(__version__)"   # 1.5.0
.\dist\resilientdisk\resilientdisk.exe --version                       # ResilientDisk 1.5.0
(Get-FileHash dist\resilientdisk-V1.5.0-win64.zip -Algorithm SHA256).Hash
# 1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8
Get-FileHash tests\golden\effective_config_v134.json -Algorithm SHA256   # FFB1A93D…41EFE6（未变）
Get-FileHash tests\golden\effective_config_v150.json -Algorithm SHA256   # 6C084E58…E58BA
# verify 补验证据（只读）：
Test-Path "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-verify.json"
```

---

## 7. 待用户确认的问题

1. 是否开始 **P3 ModeSpec/StageSpec**？范围按 §5（不改扫描行为、阶段表硬编码、check 固定单遍）。
2. P2 可选项（下一轮是否扩展路径/布尔白名单、GUI custom 预设编辑）优先级。
3. Gitee Release 附件是否已由用户上传；GitHub Release 是否配置镜像仓库/Token 需执行（脚本命令见 §1.1 / RELEASE_NOTES）。
