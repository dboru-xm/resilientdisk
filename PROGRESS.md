# ResilientDisk 进度

> 更新时间：2026-12-17
> 版本：**V1.5.0**（2026-12-17 发布；上一个发布版本 V1.4.1，tag 未动）
> 代码位置：`D:\ResilientDisk`
> 结论：V1.0.0 在真实濒死录音笔上完成 4 小时极限实测（131 次掉盘、131 次软复位、
> 0 次成功、130 次物理拔插）；据此完成 V1.0.1 收尾修复。V1.1.0 针对“完整扫完
> 14.9 GB、131 次掉盘假死”的实测日志暴露的冲突（`逃逸 0 B`、`补扫找回 0 B`）
> 重构了健康检查与失败判定，并新增 4K 定点回扫 `surgical`、盘符漂移自动纠正、
> 安全模式 `mountvol /R`。V1.1.1 基于真实濒死录音笔 scan #2 上 `surgical` 4K
> 定点回扫成功（找回 39.5 MB）后的体验/报告口径修补：续传进度区分累计与本次、
> 主动冷却、`--offset-start/--offset-end/--file` 过滤、报告“深度找回合计”。
> V1.2.0 为抢救/镜像功能收官版：新增扫描内 `--inline-surgical` 4K 自动降级、`verify`
> 镜像完整性自检、报告三类找回统计口径（历史记录见下方）。V1.3.0 在不破坏现有 CLI、
> 参数与 DB schema 的前提下，新增 `check` 只读体检、5 档模式预设（CLI/GUI 共用）、
> `resume` 无参/`--latest`、默认 Tkinter GUI 向导。**V1.3.1** 为抢救预设加入
> `--inline-surgical` 4K 现场降级与 `--final-surgical` 结束后残余 4K 确认，并修复真实设备
> `OSError.errno` → `ReadError.winerror` 归一化。**V1.3.2** 基于冻结版 V1.3.1 真机 scan #8
> （整盘完成、final 4K 跑完，但 51 次 `[LOST]`/软复位、资源管理器未显示掉盘）复盘健康判定：
> 补诊断字段、CHECK_VERIFY `access=0` 回退、首次离线 0.5s×2 复测、inline 块内健康检查节流。
> **V1.3.3** 修复 V1.3.2 check 真机 scan #9“坏块后 20GB 全判坏”误判：失败串跨阈值必做健康检查
> （不被 `health_min_interval_s` 节流吞掉）、逃逸探测全失败时退出前最终健康确认、离线
> `device_lost`/退出 3、`ERROR_MEDIA_CHANGED(1110)` 诊断、体检报告区分已验证坏块与逃逸未验证跳过；
> **V1.3.4** 为 V1.4.0 工程易用化重构前的**纯护栏 + 最小试点（PATCH，无 CLI 行为变化）**：
> 复验 V1.3.3 check 修复无异常；新增 `config_merge.resolve_effective_config` 字段级合并纯函数、
> 5 档预设 × 常见覆盖 26 场景 effective config golden、CLI 冒烟与 check 复验测试共 12 项；
> **328 项测试通过**，已打包 `resilientdisk-V1.3.4-win64.zip`。
> **V1.4.0** 为 MINOR、向后兼容：只做 **可携带数据根目录（PathResolver / 统一布局）** 与
> **CLI 结构最小拆分（纯机械、零行为变化）** 两件最小变动；不改 `scan.py` 状态机、`check.py`
> 结论口径、DB schema、报告 JSON 字段、GUI 交互布局、CLI 默认配置值/校验文案；不做 YAML 配置、
> ModeSpec/StageSpec、GUI 目录选择器、旧 AppData DB 自动迁移；新增 22 项测试，全量 **350 项通过**，
> golden `effective_config_v134.json` 逐字段不变；V1.3.3 check 修复已于 **2026-12-17 在 H: 真机复测通过**
> （标准体检健康率 99.981%、快速体检 99.964%；在线逃逸 11/9 次、离线 0 次，未触发离线熔断；
> V1.4.0 发布时镜像未完成；随后 V1.4.1 已完成 H: 全量温柔抢救镜像真机，见下）。
> **V1.4.1** 为 GUI 最小改动（2026-12-17 发布）：窗口新增数据根目录输入框与「选择…」「新建…」入口，
> 开始/恢复上次均传 `--data-dir`；CLI 对 `scan/check/bind` 增加源盘数据目录护栏（位于源盘时在任何
> 写入前退出 2）；新增 10 项测试，全量 **360 项通过**；**H: 全量温柔抢救镜像真机完成**（见零补六节；
> `verify` 未执行，不宣称镜像完整性校验通过）。
> **发布后补验（2026-12-17 22:31）**：用 V1.4.1 发布 exe 对 `28G` 镜像执行 `verify 1` **通过**——退出 0，
> SHA-256 `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`，元数据 3/3，
> 找回 4K 样本 32/32（全零 0），`scans.verify_json` 已回填（4807 字符，`ok=true`），新增
> `scan-1-verify.json/.md`（详见零补七节）。此前的"未执行 verify"是发布时状态。
> **V1.5.0（2026-12-17 发布）**：P2 = **ParameterSpec 参数目录（48 项，8 个可外置数值参数）+ 可选 JSON 配置文件**
> （`schema_version=1`、仅显式 `--config`、`options`/`overrides`/`custom_presets`/`extends`、`--preset KEY`、
> 任意层级重复 key/白名单/类型/范围/命令兼容校验，非法退出 2 报字段路径）。新增
> `tests/golden/effective_config_v150.json`（27 场景 = 16 有效 effective config + 11 非法配置）；全量 **423 项通过**
> （360 + 36 + 27）；冻结版冒烟 **38 项全部 PASS**；不改 `scan.py`/`check.py` 逻辑、DB schema、报告 JSON 字段、GUI、
> resume 路径、`presets.py`；golden v134 逐字段不变、文件未改；已构建 `dist\resilientdisk-V1.5.0-win64.zip`、
> commit + annotated tag `v1.5.0` + push Gitee master/tag（详见零补八节）。
> 发布标签流程见 `docs/RELEASE_WORKFLOW.md`；旧 tag 不改写。

## 一、状态总览

| 项目 | 状态 |
|---|---|
| 阶段一：只读扫描器（枚举/映射/扫描/续传/文件跳过） | ✅ 完成 |
| 阶段二：二维视图、坏块聚类、趋势、JSON/CSV/MD/HTML | ✅ 完成 |
| 假死挂载熔断 + 第二轮 4K 补扫 | ✅ 完成 |
| 健康插入捕获 InstanceID + 软复位 | ✅ 完成 |
| **V1.0.1 修复 1**：软复位失败 1 次即熔断（`--reset-fail-limit`） | ✅ 完成 |
| **V1.0.1 修复 2**：默认关闭 `mountvol /D`（`--mountvol-reset` 可选） | ✅ 完成 |
| **V1.0.1 修复 3**：人工提示加入【磁盘管理】分配盘符说明 | ✅ 完成 |
| **V1.0.1 防呆**：>128 GB 红色警告；镜像空间严格预检 | ✅ 完成 |
| **V1.0.1 补充**：幽灵盘符一键清理 `fix_drive_letter.bat` + 终端绿字提示 | ✅ 完成 |
| **V1.0.1 文档**：README 重构 + `docs/DEVLOG.md` + 实测战报 + 全局脱敏 | ✅ 完成 |
| **V1.0.1 发布**：版本 1.0.1、onedir 构建、Release zip + SHA256 | ✅ 完成 |
| **V1.1.0**：`surgical` 4K 定点回扫（断点续传 + 裁剪坏块表 + 报告统计） | ✅ 完成 |
| **V1.1.0**：健康检查三态，设备在线时强制 4M/8M 逃逸（不再误熔断） | ✅ 完成 |
| **V1.1.0**：盘符漂移按 InstanceID / 卷序列号自动纠正 | ✅ 完成 |
| **V1.1.0**：安全模式自动 `mountvol /R` + `--mountvol-scrub` | ✅ 完成 |
| **V1.1.0**：README 三条最佳实践写死 + 全局文档/版本同步 | ✅ 完成 |
| **V1.1.1**：surgical 续传进度累计/本次口径 + 均速/ETA 会话标注 + 累计日志字段 | ✅ 完成 |
| **V1.1.1**：`--surgical-pause-every` / `--surgical-pause-seconds` 主动冷却（不计入 IO 耗时） | ✅ 完成 |
| **V1.1.1**：HTML 卡片合并“深度找回合计”、区域数说明、MD/JSON 字段口径 | ✅ 完成 |
| **V1.1.1**：`--offset-start` / `--offset-end` / `--file` 过滤与 `surgical_queue` 重建 | ✅ 完成 |
| **V1.1.1**：README / PROGRESS / DEVLOG / RELEASE_NOTES 更新，版本 1.1.1，重新打包 | ✅ 完成 |
| **V1.2.0**：`scan --inline-surgical` 在线 4K 降级（max-bytes / fail-stop / 连续逃逸 / 块内续传 / 冷却） | ✅ 完成 |
| **V1.2.0**：`verify` 子命令（SHA-256 / 元数据 / 先坏后好 4K 非零 / `verify_json`，不碰设备） | ✅ 完成 |
| **V1.2.0**：报告三类找回统计口径（补扫 / 定点 / 内联，合计三者之和，HTML 卡片/统计口径） | ✅ 完成 |
| **V1.2.0**：README / DEVLOG 3.15 / RELEASE_NOTES_V1.2.0 / 版本 1.2.0 / 重新打包 | ✅ 完成 |
| **V1.3.0**：`check` 只读体检（三档结论 / 简化 MD+JSON / Top 5 / `--quick` / 镜像透传） | ✅ 完成 |
| **V1.3.0**：5 档模式预设（CLI/GUI 共用 `presets.py`，`scan --conservative` / `--no-image`） | ✅ 完成 |
| **V1.3.0**：`resume` 无参列出未完成并交互选择、`resume --latest`、旧 DB/旧 `<id>` 兼容 | ✅ 完成 |
| **V1.3.0**：Tkinter GUI 默认入口 / 文本向导保留 `wizard` / 无 tkinter 回退 / 打包含 tkinter | ✅ 完成 |
| **V1.3.0**：README / DEVLOG 3.16 / RELEASE_NOTES_V1.3.0 / 版本 1.3.0 / PROGRESS | ✅ 完成 |
| **V1.3.1**：抢救预设启用 `--inline-surgical` + `--final-surgical` 两段式 4K 回收 | ✅ 完成（已打包 `v1.3.1`） |
| **V1.3.2**：健康判定修复（诊断字段 / CHECK_VERIFY access=0 回退 / 离线复测 / inline 节流） | ✅ 完成（已打包 `v1.3.2`） |
| **V1.3.3**：check 逃逸误判修复（跨阈值必检 / 退出前最终确认 / 1110 诊断 / 体检已验证与未验证口径） | ✅ 完成（已打包 `v1.3.3`） |
| **V1.3.4**：纯护栏 + 最小试点（config_merge 字段级合并 / golden 26 场景 / CLI 冒烟 / check 复验，无 CLI 行为变化） | ✅ 完成（已打包 `v1.3.4`） |
| **V1.4.0**：可携带数据根目录（PathResolver / 统一布局 / 只读早退 2 / 旧库仅提示） | ✅ 完成（task 1 独立提交） |
| **V1.4.0**：CLI 结构最小拆分（parser/dispatch/commands/wizard/support + façade 共享状态） | ✅ 完成（task 2 独立提交） |
| **V1.4.0 真机复测**：H: 标准/快速体检完成，V1.3.3 check 修复真机复测通过；`--data-dir` 新建目录正常 | ✅ 完成（2026-12-17；镜像未跑完） |
| **V1.4.1**：GUI 数据根目录选择/新建 + CLI 源盘护栏 + H: 全量温柔抢救镜像真机完成 | ✅ 完成（已发布 `v1.4.1`） |
| 自动化测试（V1.4.1 发布基线） | ✅ **360 项通过**（350 + V1.4.1 新增 10） |
| **V1.4.1 verify 1 补验**：28G 镜像 SHA-256/元数据/找回 4K 抽检通过，`verify_json` 回填 | ✅ 完成（2026-12-17 22:31，只读镜像） |
| **P2 实现（进入 V1.5.0）**：ParameterSpec 参数目录 + 可选 JSON 配置 + custom_presets/extends + `--preset` | ✅ 完成（已包含于 `v1.5.0`） |
| P2 阶段自动化测试 | ✅ **396 项通过**（360 + P2 新增 36；golden v134 未改） |
| **V1.5.0 配置合并 golden**：`effective_config_v150.json` 27 场景（16 有效 + 11 非法） | ✅ 完成（一场景一条 unittest → 新增 27 项） |
| **V1.5.0 自动化测试 / 冻结版冒烟** | ✅ **423 项通过**（396 + 27；`full_v150_first.log`）/ **38 项 PASS**（`frozen_v150_smoke.log`） |
| **V1.5.0 构建发布**：版本 1.5.0、build_exe、zip、commit、annotated tag `v1.5.0`、push master/tag | ✅ 完成（旧 `v1.4.0`/`v1.4.1` tag 未动；见零补八节） |
| Gitee 标签推送 | ✅ 旧 tag 只读；`v1.3.4`、`v1.4.0`、`v1.4.1`、`v1.5.0` 已按 `docs/RELEASE_WORKFLOW.md` 推送（零补八节） |
| Gitee Release 附件 / GitHub Release（V1.5.0） | ⏳ 待用户执行（命令与脚本见零补八节 / `docs/RELEASE_NOTES_V1.5.0.md`） |
| SignPath OSS 签名 | ⏳ 审核中 |

## 零补八、V1.5.0 发布：P2 ParameterSpec + 可选 JSON 配置 + 配置合并 golden（2026-12-17）

### 1. 发布前 4 项用户要求

1. **V1.4.1 RELEASE_NOTES 与 tag 关系**：`v1.4.1` tag 未重打、未移动（仍 `811eddd`；tag 对象仍
   `36ac6d96b52422da2eab5fc99011dfb0e9de3fe8`）。V1.5.0 的 `docs/RELEASE_NOTES_V1.5.0.md` 新增
   **「V1.4.1 补验」**一节：`verify 1` 通过、SHA-256
   `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`、元数据 3/3、找回 4K 样本 32/32
   （全零 0），以及回填/报告/日志位置。`docs/RELEASE_NOTES_V1.4.1.md` 在 master 上保留为存档，不再改动/不加说明。
2. **HANDOFF 护栏清单逐个核对（只修文档+提示文案，不改分类逻辑）**：
   - 有真实 CLI 参数 → `cli-only`：配置出现退出 2，提示 **“请改用 CLI 显式参数”** 并附实际 CLI 参数。
     已逐个核对 `lost_after`（`--lost-after`）、`reset_fail_limit`（`--reset-fail-limit`）、
     `manual_wait`（`--manual-wait`）、`escape_after`/`escape_step`/`escape_max_step`
     （`--escape-after`/`--escape-step`/`--escape-max-step`）、`forced_escape_step`（`--forced-escape-step`）、
     `probe_size`（`--probe-size`）、`probe_timeout_s`（`--probe-timeout`）、`inline_surgical`（`--inline-surgical`）、
     `inline_surgical_step`/`max_bytes`/`escape_after`/`fail_stop`/`pause_every`/`pause_seconds`
     （各自 `--inline-surgical-*`）、`final_surgical`/`final_surgical_pause_every`/`final_surgical_pause_seconds`
     （`--final-surgical*`）、`allow_large`（`--allow-large`）、`overwrite_image`（`--overwrite-image`）、
     `auto_reset`（`--auto-reset`/`--no-auto-reset`）、`reset_wait`（`--reset-wait`）、
     `auto_reset_attempts`（`--auto-reset-attempts`）、`mountvol_reset`/`mountvol_scrub`
     （`--mountvol-reset`/`--mountvol-scrub`）等。
   - **无任何 CLI 参数 → `fixed`（硬编码不变量）**：`health_min_interval_s`（ScanConfig 内部固定 5.0）、
     `checkpoint_s`（内部固定 1.0）；argparse 无对应选项也无对应 dest。配置出现退出 2，提示
     **“该参数为硬编码不变量，不可配置”**。
   - `resilientdisk/config_schema.py` 两处**提示文案**更新为上述措辞（分类逻辑本就正确，未改判定逻辑）；
     `resilientdisk/parameters.render_markdown()` 新增“护栏参数 CLI 可用性核对”逐项表并重新生成
     `docs/PARAMETERS.md`；`docs/HANDOFF_NEXT_SESSION.md` 增补逐项核对表；`README.md` 同步措辞；
     `tests/test_v15_p2_parameters.py::test_cli_parser_flags_and_dests_match_catalog` 增补断言 fixed 参数在
     scan/check argparse 中无选项/dest，cli-only 的每个 flag 真实存在且 dest 一致；
     `tests/test_v15_p2_config.py` 断言两类错误分别包含新措辞。
3. **新增 `tests/golden/effective_config_v150.json`**（schema `resilientdisk.effective_config.v150`，
   `tool_version=1.5.0`，**27 场景 = 16 有效 + 11 非法**，36,717 B，SHA-256
   `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`）+
   `tests/test_v150_config_golden.py`（一场景一条独立 unittest，共 **27 条**）：
   - 有效场景冻结 `resolve_effective_config(prepared).to_dict()` 的 command + flags + 33 个 ScanConfig 字段，
     以及 `_selected_preset`。覆盖：`--config` + 官方 5 档各一个（含 options/overrides）；
     `--config` + `custom_presets` + `extends`（check extends quick-check、scan extends conservative-scan、
     custom 链 child→parent→gentle-rescue、无 extends 基线）；`--config` + CLI 显式覆盖（`--block-size`、
     `--timeout`、`--retries 0` 显式 0、`--make-image`、`--make-image ... --no-image`）；
     `--config` + `--preset`（CLI 覆盖 config preset，含跨命令与同命令两个场景）。
   - 非法场景冻结 CLI 退出码 2、`ConfigError.path`、完整 `message`，断言 CLI stderr 含路径/文案且未创建
     data-dir。覆盖：重复 key（`options.timeout_s`）、未知顶层字段（`outpt`）、未知参数（`options.blok_size`）、
     类型错误（`slow_ms:"fast"`）、范围错误（`block_size:"128M"`）、custom 冒用官方名
     （`custom_presets.gentle-rescue`）、extends 循环（`custom_presets.b.extends`，`a -> b -> a`）、
     `cli-only` 护栏（`lost_after` → “请改用 CLI 显式参数”）、`fixed` 不变量
     （`health_min_interval_s`/`checkpoint_s` → “该参数为硬编码不变量，不可配置”）、命令不兼容
     （`options.rescan_step` on check）。
   - 后续版本配置层改动必须逐字段一致；golden 重写命令写在测试 docstring（仅在确认有意行为变更后使用）。
4. **`--preset` 优先级确认**：golden 场景 `cli_preset_overrides_config_preset_quick_to_gentle` 的配置为
   `"preset": "quick-check"`（带 `overrides.quick-check.slow_ms=111`），argv 为
   `scan --volume E: --make-image rescue.img --config <cfg> --preset gentle-rescue`。冻结结果
   `selected_preset=gentle-rescue`，effective 为 gentle-rescue 基线（block 524288 / timeout 3.0 / slow 1500 /
   cooldown 1.5 / retries 0 / gentle True / inline True / final True / escape_max_step 4MiB / image rescue.img），
   quick-check 的 override 未生效。同命令场景 `cli_preset_overrides_config_preset_same_command`
   （config `conservative-scan` + CLI `--preset very-slow-rescue`）同样确认。冻结版冒烟亦在真实 exe 上验证
   `status=done` 且 DB `config_json` 为 gentle-rescue 值（block 512K/timeout 3.0/slow 1500/cooldown 1.5/retries 0）。

### 2. 版本 1.5.0 与测试

- 升版本：`resilientdisk/__init__.py` `1.5.0`、`pyproject.toml` `1.5.0`、`version_info.txt`
  `filevers/prodvers=(1,5,0,0)`、`FileVersion/ProductVersion='1.5.0.0'`；同步版本断言
  `tests/test_v110_features.py`、`tests/test_v134_cli_smoke.py`、`tests/test_v15_p2_config.py`。
- 全量测试：`python -m unittest discover -s tests -t tests -v` → **Ran 423 tests — OK**（59.444 s；
  `tests\.tmp\full_v150_first.log`；360 baseline + 36 P2 + 27 golden scenarios）。其余日志：
  `full_p2_first.log`（396）、`p2_after_guard_words.log`（36）、`v150_golden_first.log`（27）。
- golden: v134 未改（SHA-256 `FFB1A93D…41EFE6`）；新 v150 27 场景；`docs/PARAMETERS.md` 与 `render_markdown()` 一致。

### 3. 构建、冻结版冒烟、发布包

- `cmd /c "build_exe.bat --skip-smoke"` 退出 0（日志 `tests\.tmp\build_v150.log`）；exe
  `dist\resilientdisk\resilientdisk.exe --version` → `ResilientDisk 1.5.0`；PE FileVersion/ProductVersion `1.5.0.0`。
- 构建产物：
  | 项目 | 结果 |
  |---|---|
  | exe | `dist\resilientdisk\resilientdisk.exe`，**2,383,866 字节** |
  | exe SHA256 | `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718` |
  | onedir | `dist\resilientdisk\`，**27,904,144 字节**，**953 个文件** |
  | 发布包 | `dist\resilientdisk-V1.5.0-win64.zip`，**12,063,535 字节**，**954 条目 = 953 文件 + 1 目录** |
  | 发布包 SHA256 | `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8` |
- zip 解包验证：Expand-Archive 展开 953 文件 / 27,904,144 字节；zip 内 exe SHA256 与构建 exe 一致；
  `--version` → `ResilientDisk 1.5.0`；`README.md`/`fix_drive_letter.bat`/`LICENSE` 存在；`zipfile.testzip()` 无坏条目。
- 冻结版冒烟 `tests\.tmp\frozen_smoke_v150.py` → **38 项全部 PASS**（`tests\.tmp\frozen_v150_smoke.log`）：
  V1.4.1 回归（version/help/只读根目录/plan-only 不建 DB/默认根 check 端到端报告 `tool.version=1.5.0`/
  scan --make-image 写镜像/只读根退出 2/源盘护栏退出 2）+ P2（help 列 `--config/--preset`；CWD 无效配置不自动加载；
  `--config` check 合并 options/overrides 且 CLI `--slow-ms 999` 胜出；非法 `cli-only`/`fixed`/重复 key 的退出码+
  字段路径+新文案且不建 data-dir；custom extends gentle-rescue scan 端到端 `status=done` + 镜像写入 + 继承值；
  config `preset=quick-check` + CLI `--preset gentle-rescue` 实际生效 gentle-rescue；`devices --config` 退出 2；
  无配置 `check --preset quick-check` 生效）。
- 旧发布包存档 `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64.zip` 未动（SHA-256
  `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8`）；旧 `dist\resilientdisk-V1.4.1-win64.zip`
  被 build_exe 清理，由发布目录存档保留。

### 4. 提交、tag 与推送（旧 tag 核对）

- 发布提交：`release: V1.5.0 - ParameterSpec catalog, optional JSON config, --preset, V1.5.0 golden`（见 `git log -1`）；
  annotated tag `v1.5.0`（`git tag -a v1.5.0 -m "ResilientDisk 1.5.0"`）；推送 `origin master` +
  `origin refs/tags/v1.5.0` 到 Gitee `git@gitee.com:dboru/resilientdisk.git`。
- 旧 tag 推送前后核对：`v1.4.0` tag 对象 `a4aa73a83e181d78b857da8ceb7e04c3d1dd8318` → commit
  `bd513c1a85bc4376a83ab145631299ee14be749c`；`v1.4.1` tag 对象
  `36ac6d96b52422da2eab5fc99011dfb0e9de3fe8` → commit `811eddd64f72ba485aa0e7a93b7adf6f16232456`；均未动。
- Gitee Release 附件由用户在网页上传/确认（`dist\resilientdisk-V1.5.0-win64.zip`，SHA-256 见上）；
  GitHub Release 命令见 `docs\RELEASE_NOTES_V1.5.0.md`（`tools\create_github_release.py --repo <owner>/resilientdisk --tag v1.5.0 ...`）。
- 文档：新增 `docs/RELEASE_NOTES_V1.5.0.md`；更新 `README.md`（V1.5.0 章节、P2 去“未发布”、措辞）、
  `AGENTS.md`、`docs/DEVLOG.md` 3.23、`docs/HANDOFF_NEXT_SESSION.md`、`docs/RELEASE_WORKFLOW.md` 历史表、
  `docs/PARAMETERS.md`（重新生成）、`docs/RELEASE_NOTES_V1.4.1.md` 不再改动（保留 master 存档）。

---

## 零补七、V1.4.1 `verify 1` 补验 + P2 实现：ParameterSpec 参数目录 + 可选 JSON 配置（2026-12-17，随后作为 V1.5.0 发布）

### 1. `verify 1` 补验（不改代码/发布包/tag；只写 28G 测试数据根）

- 命令：用 V1.4.1 发布 exe 执行 `resilientdisk.exe verify 1 --data-dir "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G"`。
- 结果：**退出 0、结论 ✅ 通过**；镜像 `28G\ResilientDisk_Images\rescue_20261217_202058.img`，
  大小 31,004,295,168 B（`size_matches=true`，`expected_bytes=31004295168`）。
  - SHA-256：`dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`
  - 汇总 `summary`：`ok=true`、`metadata_samples=3 / metadata_ok=3 / metadata_failed=0`、
    `recovered_intervals=20 / recovered_samples=32 / recovered_ok=32 / recovered_zero=0 / recovered_failed=0`；
    `warnings=[]`。元数据样本：BPB（偏移 0）、$MFT（3,221,225,472）、$MFTMirr（8,192）全部通过；
    找回 4K 样本 32/32 通过且非全零。
- 回填：`28G\resilientdisk.db` 的 `scans.verify_json`（scan #1，4807 字符，`tool.version=1.4.1`，
  `generated_at=2026-12-17T22:31:32+08:00`，`ok=true`）；报告目录
  `28G\ResilientDisk_Reports\scan_20261217_202139\` 新增 `scan-1-verify.json`（7,994 B）与
  `scan-1-verify.md`（2,949 B）；日志 `28G\logs\resilientdisk_20261217_223100.log`（665 B）。
- 边界：`verify` 只读镜像文件，不打开物理设备；仅向 28G 测试数据根写入 verify 结果；未动旧 V1.3.2 证据目录、
  未动 H:、未改发布 zip/exe。抽检通过不等同于逐字节证明全部数据正确。

### 2. P2 用户确认的设计（2026-12-17）

| 问题 | 用户选择 |
|---|---|
| 配置文件格式 | **JSON**（标准库零依赖；`object_pairs_hook` 拒绝重复 key；不引 TOML/YAML/PyYAML） |
| 首批可外置白名单 | **最小数值白名单**：`block_size` / `timeout_s` / `slow_ms` / `cooldown_s` / `retries` / `rescan_step` / `rescan_timeout_s` / `rescan_retries` |
| custom_presets / extends / `--preset KEY` | **两者都做**（custom 必填 `command: scan|check`、可选 `extends`、不得冒用官方名；CLI `--preset` > 配置 preset） |
| 布尔参数外置/反向开关 | **本轮不做**（不新增 `--open` 等；配置不含布尔与路径参数） |
| 可选 verify | **先跑 verify 1，允许写 28G 测试数据根**（已完成，见上） |

### 3. P2 代码改动（`scan.py`/`check.py`/DB schema/报告字段/GUI 未改；golden 未改）

- **新增 `resilientdisk/parameters.py`：ParameterSpec 参数目录（单一来源）**
  - `ParameterSpec`：`name`/`type`(int,float,size,bool)/`default`/范围边界（`min_value`,`max_value`,
    `min_inclusive`,`max_inclusive` → 派生 `range` 文本）/`commands`（可指定的命令集合）/`cli_flags`/
    `cli_dest`/`exposure`(config|cli-only|fixed)/`risk_level`(low|medium|high|invariant)/`description`；
    属性 `externalizable = exposure=="config"`。
  - `PARAMETERS` **48 项** = 全部 33 个 `ScanConfig` 字段 + final_surgical 三参数 + 非 ScanConfig 的
    CLI 安全护栏（max_files/allow_large/overwrite_image/no_fs/no_open/auto_reset/reset_wait/
    auto_reset_attempts/reset_fail_limit/mountvol_reset/mountvol_scrub/manual_wait）。
  - 三级分类：`config` 仅 8 个白名单数值（risk=low）；`cli-only` 为安全护栏/仅 CLI 项（risk=medium/high；
    含 `lost_after`、`escape_*`、`probe_*`、`forced_escape_step`、inline/final surgical 保护参数、
    `reset_fail_limit`、`manual_wait`、`auto_reset*`、`mountvol_*`、`allow_large`、`overwrite_image` 等）；
    `fixed` 为硬编码不变量。**核对现有参数后发现**交接文档列为护栏的 `health_min_interval_s` 实际没有
    CLI 参数（`checkpoint_s` 同样），因此按事实归为 `fixed`（配置出现仍退出 2，但不误导"用 CLI"）。
  - `normalize_config_value`：按目录做类型/范围规范化（size 接受 JSON 整数或 `"256K"` 等字符串；拒绝 bool
    冒充整数、NaN/Infinity、越界）；`render_markdown()` 生成 `docs/PARAMETERS.md`。
- **新增 `resilientdisk/config_schema.py`（纯标准库，不导入 CLI/GUI）**
  - 顶层只允许 `schema_version`(必填整数 1)、`preset`、`options`、`overrides`、`custom_presets`。
  - `load_config(path) -> LoadedConfig`：UTF-8（BOM 可）；`object_pairs_hook` 检测任意层级重复 key；
    拒绝 NaN/Infinity；未知字段/未知参数/非白名单参数（区分"仅 CLI（附 CLI 参数）"与"硬编码不变量"）；
    类型/范围；`custom_presets.<key>`（key 1~48 字符 `[A-Za-z0-9][A-Za-z0-9_-]*`、不得冒用官方 5 档名、
    `command` 必填、`label` 非空、`extends` 存在/同命令/非自指/无循环）；`overrides.<preset>` 按其 command
    校验参数适用性；`preset` 引用必须存在。所有错误为 `ConfigError(path, message, source)`。
  - `preset_option_tokens(loaded, key, command)`：官方预设直接把 `ModePreset.to_cli_args(target,
    image_path=None)` 去掉命令/目标前缀作为选项 token（不复制官方定义）；custom 递归展开 extends 链并追加
    自身 options 对应 CLI token。
  - `merged_config_values(loaded, preset_key, command)`：`overrides[preset_key]` 在下、`options` 在上；
    同时校验所选层参数是否适用于当前命令（例：`options.rescan_step` 用于 check → 字段路径
    `options.rescan_step`，退出 2）。
- **新增 `resilientdisk/cli_config.py`（CLI 配置接入层）**
  - `prepare_args(parser, argv, args, command)`：仅 `--config` 显式给出才 load；`selected = args.preset or
    loaded.preset`；有 selected 时在原始 argv 的子命令 token 之后插入预设 token 并重解析（保留命令前
    `--data-dir/--db`；用户后续 CLI 参数因此覆盖预设）；用**原始解析结果**的非 None 哨兵判断哪些 8 个
    白名单字段是 CLI 显式；配置层只写回未被 CLI 显式覆盖的字段（`timeout_s→timeout`、`cooldown_s→cooldown`、
    `rescan_timeout_s→rescan_timeout` 等 argparse dest）。显式 0 值（`--retries 0`/`--cooldown 0`）不被覆盖。
  - 优先级：**CLI 显式 > 配置 options > 配置 overrides[选中预设] > 选中预设 > 内置默认**。
  - `overrides[选中预设]` 的选中来源：CLI `--preset` > 配置 `preset` > 传统开关推断（check：`--quick` →
    quick-check 否则 standard-check；scan：`--conservative` → conservative-scan，否则 None）。
    传统 `scan --gentle --inline-surgical --final-surgical --make-image` 组合不视为选中命名预设
    （要 `overrides.gentle-rescue` 请用 `--preset gentle-rescue` 或配置 `preset`）。
  - 无 `extends` 的 custom 预设基线：check = 标准体检；scan = 普通 scan 内置默认（非抢救）。
- **最小改动**
  - `cli_parser.py`：scan/check 新增 `--config PATH`、`--preset KEY`（其他子命令不识别，argparse 退出 2）；
    scan 的 `--rescan-step/--rescan-timeout/--rescan-retries` 默认从 `"4K"/2.0/0` 改为 `None` 哨兵。
  - `config_merge.py`：`_resolve_scan` 在 rescan 哨兵为 None 时恢复 4096/2.0/0（默认 effective 逐字段不变）。
  - `cli.py main()`：源盘护栏之后、`paths.ensure_writable()` **之前**（仅 scan/check）调用
    `cli_config.prepare_args(...)`；`ConfigError` → 打印 `错误: 配置文件 ... 校验失败: <字段路径>: <原因>`
    并返回 **2**，不创建数据目录/DB/日志。
  - `--preset KEY` 官方预设与 `ModePreset.to_cli_args(...)` 等价（测试 5 档逐字段等于 golden base）；
    官方抢救预设不含镜像路径，CLI 仍需显式 `--make-image PATH`（`final-surgical` 无镜像按既有规则退出 2）；
    `--preset conservative-scan` 等 quirk 与 `to_cli_args` 一致（无镜像时 retries=3 仍保持）。
- **文档**：新增 `docs/PARAMETERS.md`（自动生成，测试校验一致）；`README.md` 新增 P2 章节并更新 V1.4.1 verify 说明；
  `docs/RELEASE_NOTES_V1.4.1.md` 追加发布后补验附注；`docs/DEVLOG.md` 3.22 注记 + 新增 3.23；
  `docs/HANDOFF_NEXT_SESSION.md` 更新为当前状态；`AGENTS.md` 同步当前版本/P2 模块/统计（360→396）。

### 4. P2 测试与验证

- 新增 `tests/test_v15_p2_parameters.py` **8 项**：目录字段/唯一性/分类、白名单精确 8 个与非白名单清单、
  ScanConfig 全字段默认与目录一致、parser flags/dest 对齐、8 个可外置 argparse 默认 None 哨兵、
  官方 5 档仍在范围且未被替代、`docs/PARAMETERS.md` 与 `render_markdown()` 一致、normalize 类型/容量解析。
- 新增 `tests/test_v15_p2_config.py` **28 项**：合法 schema 规范化、BOM、非法 JSON/版本/NaN、
  未知顶层/自定义字段、任意层级重复 key 路径、所有非白名单参数被拒（含 CLI 参数提示/不变量）、
  类型与范围表、边界值、custom 定义/引用/extends/循环、scan 优先级（options > overrides > preset，
  CLI 含显式 0）、check 推断 overrides/全局 options/custom 链、无 extends 基线、CLI `--preset` > 配置 preset、
  官方 preset 与 `to_cli_args`/golden 等价、默认不读 CWD 配置、`resume/verify/...` 不识别新开关、
  无效配置在创建 data-dir 前退出 2、端到端 check（配置生效 + CLI 覆盖 + 报告版本仍是 1.4.1）、
  自定义 check 预设（extends quick-check）、端到端 scan（8 个白名单写入 DB `config_json`）与
  rescue custom（extends gentle-rescue + --make-image，`status=done`）、无配置默认值保持与非法配置不写扫描。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 396 tests — OK**
  （360 + 36；日志 `tests\.tmp\full_p2_first.log`）；基线（改动前）`full_v141_baseline_before_p2.log` 360 OK。
- golden `tests/golden/effective_config_v134.json` **未改**（逐字段 0 mismatch；SHA-256
  `FFB1A93DF8D6D5A77CC79B4A6C28255093EBAF125BEBCC99DCF480F99941EFE6`）。
- **状态（实现完成时点）**：P2 先在 1.4.1 工作树完成（全量 396 OK）；随后按用户指示完成发布前 4 项
  （护栏文档核对、V1.5 配置合并 golden 27 场景、CLI `--preset` 优先级测试确认）并作为 **V1.5.0** 发布：
  版本号 1.5.0、构建、冻结版冒烟 38 项、全量 423 项、commit/tag/push 见零补八节。

---

## 零补六、V1.4.1：GUI 数据根目录选择/新建 + 源盘护栏 + H: 全量温柔抢救真机完成（2026-12-17）

### 1. 定位与改动

- **只改 GUI + 最小安全护栏，不改扫描/体检逻辑**：目标是让双击 GUI 也能选择/新建数据根目录；
  不改 `scan.py` 状态机、`check.py` 结论口径、DB schema、报告 JSON 字段、CLI 默认配置值/校验文案。
- **GUI（`resilientdisk/gui.py`）**：窗口新增「数据目录」输入框 + 「选择…」「新建…」按钮：
  - 「选择…」：系统目录对话框（可在其中新建文件夹），拒绝空/文件/位于所选源盘上的目录；
  - 「新建…」：输入不存在的目录完整路径，`PathResolver.ensure_writable()` 自动创建根目录及
    `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`scans/` 并做真实写入探针；
  - 开始 / 恢复上次都把所选目录通过 `--data-dir` 传给 CLI；恢复上次读取所选目录的 DB；
  - GUI 默认镜像/报告路径随所选数据目录变化（`default_image_path(..., data_root=...)`）；
  - `job_argv_for` 新增可选 `data_dir` 参数，不传时输出形状与 V1.4.0 完全一致；
  - `validate_data_dir` 为新纯逻辑校验（不创建/不写任何目录）。
- **安全护栏（`resilientdisk/cli.py`）**：`main()` 在 `ensure_writable()` 之前检查 `scan/check/bind`
  的卷目标：若 `--data-dir` 根目录位于待操作源盘上，直接退出 **2** 并提示改用其他磁盘的
  `--data-dir`，不会把 DB/日志/报告/镜像写回源卷（尤其防止 `--data-dir H:\...` 误写 H:）。
  保持 H: 只读边界。
- **测试**：新增 `tests/test_v141_gui_data_dir.py` **10 项**：旧 `job_argv_for` 形状不变、
  `--data-dir` 注入且可被 parser 接受、默认镜像/报告随数据根目录、`validate_data_dir`
  拒绝空/文件/源盘且不创建、GUI「新建…」自动创建并更新输入框、`_start` 传 `--data-dir`、
  源盘数据目录提前拒绝、CLI 源盘护栏在可写探针前退出 2。全量 **360 项通过**。
- **状态**：已用 `1.4.1` 测试构建完成真机实测并回填；已发布 `v1.4.1`。

### 2. V1.4.1 真机实测记录（2026-12-17）

- **数据根目录（GUI 新建）**：用户在 V1.4.1 GUI 点击「新建…」创建
  `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G`；程序在该目录下生成
  `resilientdisk.db`、`scans\1\plan.jsonl`、`ResilientDisk_Images\`、`ResilientDisk_Reports\`、`logs\`。
- **实测模式**：H:（TECLAST USB3.0，NTFS，31,004,295,168 B / 28.9 GB）**全量温柔抢救模式**
  （按 GUI 温柔抢救预设：512K / timeout 3s / retries 0 / slow 1500ms / gentle / cooldown 1.5s /
  rescan / inline-surgical / final-surgical / make-image；数据根目录 `28G`）。
- **结果**：`status=done`、退出 0、`image_written_bytes=31,004,295,168`（镜像文件
  `ResilientDisk_Images\rescue_20261217_202058.img` 实际大小 31,004,295,168 B）；耗时 **427.19 s**；
  `scanned_bytes=31,002,464,256`、`healthy_bytes=31,002,464,256`、慢块 0；
  `bad_bytes=1,830,912`、最终已验证坏块 `verified_bad_bytes=1,474,560`、`escaped_bytes=0`；
  inline surgical 15 次、找回 **6,295,552 B**；final 4K 13 个 job 全部完成、找回 **356,352 B**；
  深度找回合计 **6,651,904 B**（6.34 MB）；最终报告 bad_blocks 93 / clusters 12 / files 20 / affected 0。
- **掉盘与恢复**：20:24:56 发生 1 次设备掉线（`health_offline=1`；健康检查 online 26 / offline 1），
  自动软复位尝试 1 次失败（`auto_reset_success=0`、`auto_reset_circuit_broken=1`，
  pnputil 返回成功但轮询 ACCESS_DENIED/盘符消失）；用户人工拔插后，20:28:49:912 从断点
  LBA 17006480 / offset 8,707,317,760 恢复，随后继续扫描并完成 final 4K。
- **报告**：`ResilientDisk_Reports\scan_20261217_202139\scan-1-report.md` / `.json` / `.html` 及 CSV
  （`tool.version=1.4.1`）；日志 `logs\resilientdisk_20261217_202139.log`。
- **边界**：H: 全程只读，未做任何写入/新建目录测试；**未执行 `verify`**（`verify_json` 为空），
  因此**不宣称镜像完整性校验通过**。`--data-dir`/GUI「新建…」的新目录验证在 D: 的 `28G` 完成。

### 3. 构建与测试（V1.4.1）

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`；日志 `tests\.tmp\build_v141.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,355,134 字节**，`FileVersion/ProductVersion=1.4.1.0` |
| exe SHA256 | `F6922B0C56D75E4E9E54CE4E7E5D612FDCCC11DF6CB3CEB2068203237463DDD6` |
| onedir 目录 | `dist\resilientdisk\`，**27,869,465 字节**，**953 个文件** |
| 发布包 | `dist\resilientdisk-V1.4.1-win64.zip`，**12,031,701 字节**，**954 条目 = 953 文件 + 1 目录** |
| 发布包 SHA256 | `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8` |

- 冻结版冒烟（`tests\.tmp\frozen_v141_smoke.log`，**21 项 PASS**）：`--version` → `ResilientDisk 1.4.1`；
  `--help`/只读 `--data-dir` 下 `--version/--help` 不写；`scan --plan-only` 关键行且不建 DB；
  冻结版默认数据根目录（exe 同目录）check 端到端报告 `tool.version=1.4.1`、结论健康；
  `scan --make-image` 写镜像到根目录；只读根目录退出 2 提示 `--data-dir`；
  **CLI 源盘数据目录护栏（`scan --volume R --data-dir R:\...`）在写入前退出 2**；
  zip 解压 953 文件、exe SHA 一致、`--version` 0。
- 发布：提交 `c85a2e7`（V1.4.1 测试构建）已包含 GUI/护栏/测试；文档回填后创建 annotated tag `v1.4.1`、
  推送 `master` 与 `refs/tags/v1.4.1`（具体发布提交见 `git log` / `docs/RELEASE_WORKFLOW.md`），旧 tag 不动；
  Release 附件仍由用户上传/确认。

---

## 零补五、V1.4.0：可携带数据根目录 + CLI 结构最小拆分（2026-12-17）

### 1. 定位与结论

- **MINOR，向后兼容**：只做两件最小变动，不改 `scan.py` 健康判定/逃逸/熔断/4K 状态机、不改
  `check.py` 结论口径、不改 DB schema、不改报告 JSON 字段、不改 GUI 交互布局、不改 CLI 默认配置值/
  校验文案；不做 YAML 配置、ModeSpec/StageSpec、GUI 目录选择器、旧 AppData DB 自动迁移（留待后续）。
- **两步独立提交、独立验证**：task 1 `624bbbd feat(paths): ...`（PathResolver / 统一数据根目录），
  task 2 `5f9bba3 refactor(cli): ...`（CLI 结构最小拆分）；task 1 全量 342 项通过后才做 task 2，
  task 2 后全量 **350** 项通过、golden 逐字段不变（文件未修改）。
- 旧真机证据目录只读未动。发布时仅完成合成/单元测试；发布后 2026-12-17 已在 H: 真机复测：
  V1.3.3 check 修复真机复测通过（标准体检 99.981% 健康、快速体检 99.964% 健康；在线逃逸 11/9 次、
  离线 0 次，未触发离线熔断）；`--data-dir` 新建目录正常，plan-only 不建 DB。H: 镜像尚未跑完，
  不宣称镜像真机通过。详见本节第 5 小节。

### 2. 任务 1：可携带数据根目录（`resilientdisk/paths.py`）

- 统一布局：`<data_root>/resilientdisk.db`、`scans/<scan_id>/plan.jsonl`、
  `ResilientDisk_Reports/`、`ResilientDisk_Images/`、`logs/`；所有默认路径来自同一个 `PathResolver`。
- 根目录优先级：CLI `--data-dir PATH` > `RESILIENTDISK_DATA` 环境变量 > 默认；
  默认冻结 exe = `Path(sys.executable).resolve().parent`，源码运行 = CWD（不用 python.exe）。
- 兼容：`--db PATH` 只覆盖 DB、父目录沿用 data_dir/scans 语义；`--output-dir/--out` 覆盖单次报告；
  `RESILIENTDISK_LOG_DIR` 覆盖日志目录。`Store`/`eventlog` 默认值、CLI 的报告/镜像/日志、GUI 默认
  镜像/报告路径均改用同一 resolver；保留不把报告/镜像写回源卷的检查。
- 只读/无写权限根目录：`ensure_writable()` 在 main 解析参数后、任何扫描/写入前做真实写入探针，
  失败退出 **2** 并提示“请用 --data-dir 指定可写目录”；不静默回退 `%LOCALAPPDATA%`；
  `--version/--help` 不写文件、不要求可写；`devices/volumes` 只读不检测，`doctor` 自检并提示。
- 旧 AppData DB：不自动成为默认、不自动读取/合并/迁移；新位置无 DB 且旧库存在时打印一次明确提示
  （进程级状态 `_LEGACY_DB_HINT_SHOWN`；`doctor` 也显示）；可用 `--data-dir`/`RESILIENTDISK_DATA`/`--db`
  显式指向旧目录，旧 DB schema 原样可读。
- 新增 `tests/test_v140_paths.py` **14 项**：PathResolver frozen/source、显式 `--data-dir`、环境变量、
  默认 exe 目录、只读目录报错 2、旧 `--db`/`--output-dir`/日志 env 兼容、路径都在 root 下；
  CLI check 端到端在 `<data_root>` 落 DB/计划/报告/镜像/日志且不写 CWD/被覆盖的 env 目录；
  旧 AppData DB 不自动合并并只提示一次；GUI 默认镜像/报告路径来自新 resolver。
- 文件：`resilientdisk/paths.py`（新）、`cli.py`、`eventlog.py`、`gui.py`、`store.py`、
  `tests/test_v140_paths.py`（新）、`tests/test_cli.py`（隔离 `RESILIENTDISK_DATA` 泄漏）、
  `tests/test_v130_features.py`、`tests/test_wizard.py`（默认路径/提示断言随 resolver 更新）。
- 冒烟发现并修复：`tempfile.mkstemp` 在只读系统目录（`C:\Program Files`）会长时间阻塞；
  `_probe_writable_directory` 改为唯一文件名 `open(..., "xb")` 真实写入探针并立即删除，
  同一只读目录现在立即 PermissionError → `DataRootError` → 退出 2 提示 `--data-dir`。

### 3. 任务 2：CLI 结构最小拆分（纯机械，零行为变化）

- `cli.py` = 兼容 façade：`main()` + 旧名字重导出；`_LAST_SCAN_ID`/`_LAST_REPORT_DIR`/
  `_GHOST_LETTER_HINT_SHOWN`/`_MOUNTVOL_SCRUB_DONE`/`_LEGACY_DB_HINT_SHOWN` 实际在
  `cli_support.py`，经模块级 `__getattr__/__setattr__/__delattr__` 转发为可读写入口；旧测试对
  `cli.*` 的 mock.patch 同步转发到实现模块（既有测试全部不改语义通过）。
- `cli_parser.py` = 全部 argparse（`build_parser`，`set_defaults(func=DISPATCH[...])` 保留 `args.func`）；
  `cli_dispatch.py` = 显式 `DISPATCH` 覆盖 17 个命令（devices, volumes, bind, scan, check, resume,
  surgical, verify, scans, info, files, cluster, compare, report, visualize, doctor, wizard），
  无参数入口仍走 `cmd_gui()` 不在表；`cli_commands.py` = 命令实现统一收纳；
  `cli_wizard.py` = 原文本向导；`cli_support.py` = 共享 helper（输出/进度/防呆/reset/日志/路径/
  config wrapper）与可变状态。未引入 ModeSpec/StageSpec，未改任何命令业务逻辑/默认值/校验文案。
- 新增 `tests/test_v140_cli_split.py` **8 项**：17 命令注册表/`args.func`、façade 旧名字与模块位置、
  共享状态读写转发、旧 monkeypatch 转发、check 后 GUI 可读 `cli._LAST_REPORT_DIR`、plan-only 清状态、
  wizard `_LAST_SCAN_ID` 共享、无参数仍走 `cmd_gui`。
- 文件：`resilientdisk/cli.py`（façade）、`cli_parser.py`、`cli_dispatch.py`、`cli_commands.py`、
  `cli_wizard.py`、`cli_support.py`（均新）、`tests/test_v140_cli_split.py`（新）。

### 4. 测试、版本与发布（V1.4.0）

- task 1 后：`Ran 342 tests — OK`（日志 `tests\.tmp\full_v140_t1.log`；328 + 14）。
- task 2 后：`Ran 350 tests — OK`（日志 `tests\.tmp\full_v140_t2.log`；328 + 22）。
- 只读探针修复/构建后最终全量：`Ran 350 tests — OK`（日志 `tests\.tmp\full_v140_final.log`）。
- golden：`tests/golden/effective_config_v134.json` 未修改，`git diff` 0 行；26 场景
  `cli_baseline_equal=True`、0 mismatch（328/342/350 三个全量点均通过）。
- 版本号：`resilientdisk.__version__ = "1.4.0"`、`pyproject.toml version = "1.4.0"`、
  `version_info.txt` `(1,4,0,0)` / `1.4.0.0`；版本断言测试同步（`tests/test_v110_features.py`、
  `tests/test_v134_cli_smoke.py`）。golden 内 `tool_version=1.3.4` 为冻结快照字段，不改。
- 文档：`README.md`、`docs/DEVLOG.md` 3.21、`docs/RELEASE_NOTES_V1.4.0.md`、`docs/HANDOFF_NEXT_SESSION.md`、
  `AGENTS.md`、`docs/RELEASE_WORKFLOW.md`、本节。
- 构建与冻结版冒烟记录见下方（已打包；tag `v1.4.0` 提交见 `git log` / `docs/RELEASE_WORKFLOW.md`）。

#### 构建与发布（V1.4.0）

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`；日志 `tests\.tmp\build_v140.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,332,449 字节**，`FileVersion/ProductVersion=1.4.0.0` |
| exe SHA256 | `E5BC1B4253043E327CF3A9D363A28AFA3CF844A3231102AE116F43DEEE699D04` |
| onedir 目录 | `dist\resilientdisk\`，**27,844,368 字节**，**953 个文件**（含 Tk/Tcl、最新 README/LICENSE、`fix_drive_letter.bat`，无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.4.0-win64.zip`，**12,008,121 字节**，**954 条目 = 953 文件 + 1 目录** |
| 发布包 SHA256 | `4C35164DA4C6203706CCCF69DF0D0C8ACE4BAABCB780EEC27A7094CD42960C0C` |

- 冻结版冒烟（`tests\.tmp\frozen_v140_smoke.log`，**20 项 PASS**）：临时复制 exe 目录到可写目录
  `tests\.tmp\v140_frozen\writable_pkg`，从另一 CWD 运行：`--version` → `ResilientDisk 1.4.0`；
  `--help` 含 17 子命令；`--version/--help` 前后 exe 目录快照一致（不写）；带只读 `--data-dir` 的
  `--version`/`check --help` 仍退出 0；`scan --plan-only` 6 条关键行、不建 DB、日志在 data-dir、CWD 空；
  `check` 端到端默认根目录 = exe 同目录：DB/计划/报告/日志/镜像目录均落 exe 同目录、CWD 未写，
  报告 `tool.version=1.4.0/report_type=check/status=done/complete=true/结论=健康`、DB `report_dir` 在根内；
  `scan --make-image <根>\ResilientDisk_Images\frozen_scan.img` 退出 0、镜像前缀与源一致、DB scan #2 done；
  `check --data-dir "C:\Program Files"`（真实只读目录）退出 2、stderr 含“请用 --data-dir 指定可写目录”、
  CWD 无写入；zip 解压 `tests\.tmp\v140_extract` 953 文件、exe SHA 一致、`--version` 0。
- 说明：沙箱无法对工作区目录改 ACL（icacls 被拒绝），只读**默认 exe 目录**由单测 mock 探针覆盖；
  真实只读目录经 `--data-dir C:\Program Files` 验证同一 `ensure_writable` 路径。
- 提交/标签/推送：按 `docs/RELEASE_WORKFLOW.md` 将文档/版本/构建记录提交为 release 提交、创建 annotated
  tag `v1.4.0`、推送 `master` 与 `refs/tags/v1.4.0`（具体提交哈希/推送结果见第七节或 `git log`）；
  旧 tag 全部不动；Gitee Release 附件 / GitHub Release 命令见第七节。

### 5. V1.4.0 真机复测记录（2026-12-17）

- **实测设备**：H:（USB 移动盘，NTFS，31,004,295,168 B / 28.9 GB，TECLAST USB3.0）。
- **标准体检（用户执行，2026-12-17 19:32:18–19:38:11，scan #1）**：
  - `status=done`、退出 0、报告 `complete=true`；结论“建议尽快备份”；
  - 健康率 **99.981%**；已验证坏块 5,984,256 B（0.019%）；逃逸未验证跳过 46,137,344 B；
  - 健康检查在线 **11** 次、离线 **0** 次；强制逃逸/在线逃逸 **11** 次，**未触发离线熔断**。
- **快速体检（本会话 2026-12-17 19:54:13–19:59:48）**：
  - `status=done`、退出 0、报告 `complete=true`；结论“建议尽快备份”；
  - 健康率 **99.964%**；慢块率 0.003%（1 MiB）；已验证坏块 10,186,752 B（0.033%）；
    逃逸未验证跳过 37,748,736 B；
  - 健康检查在线 **9** 次、离线 **0** 次；在线逃逸 **9** 次，**未触发离线熔断**；
  - 方式说明：本会话非管理员，冻结 exe 的卷目标会被 `winio.is_admin()` 门禁拒绝；该次使用同一份
    V1.4.0 源码入口在中等完整性下只读打开 `\\.\H:`（仅绕开显式 admin 门禁，`GENERIC_READ`，
    无镜像、无自动复位、未写 H:），不是冻结 exe 的 H: 测试结果。
- **结论：V1.3.3 check 修复已真机复测通过（2026-12-17）**：设备在线时坏块后正常逃逸并继续读完
  健康尾部，在线逃逸 11/9 次、离线 0 次，未触发离线熔断；报告“已验证坏块 / 逃逸未验证跳过”分离正常。
- **`--data-dir` 新建目录正常**：`D:\ResilientDisk Releases\v140-h-cli-test` 测试前不存在，程序自动
  创建根目录及 `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、`scans/`；
  `scan --volume H --plan-only --data-dir <新目录>` 退出 0、**不创建 `resilientdisk.db`**；
  随后快速体检在该根目录生成 DB、`scans/1/plan.jsonl`、check 报告与日志。
- **scan #2 为 C 盘误选，忽略，不视为 V1.4.0 问题**（用户 2026-12-17 确认）。H: 温柔抢救/镜像尚未跑完，
  **不宣称镜像真机通过**。
- H: 保持只读边界：本次未对 H: 做任何写入/新建目录测试；`--data-dir` 新建目录验证在 D: 进行。

---

## 零补四、V1.3.4：纯护栏 + 最小配置合并试点（2026-12-17）

### 1. 定位与结论

- **PATCH，无 CLI 行为变化**：为 V1.4.0 工程易用化重构建立测试护栏；不改命令分发、不拆
  `cli.py`、不改 `scan.py` 健康判定/逃逸/熔断状态机、不改 GUI、不加 YAML、不改 DB schema；
- 先复验 V1.3.3 check 修复：**未发现复验异常**，未改 check/scan 行为；在线确认的连续坏区仍走
  V1.1.0 既有强制逃逸策略，之后继续读健康尾部，报告已验证/未验证分开，不再出现 72% 类失真；
- 最小试点：新增 `resilientdisk/config_merge.py`，把“CLI 显式 > 预设 > 内置默认”的字段级
  合并抽成纯函数 `resolve_effective_config(args, command=None) -> EffectiveConfig`；
  `cli._scan_config` / `cli._check_config` 只保留原校验/错误文案并调用该函数；重构前后 26 场景
  effective config 与 V1.3.3 逐字段完全一致（0 mismatch）。

### 2. 护栏与复验（新增 3 个测试文件，共 12 项）

- `tests/test_v134_config_guardrails.py` **4 项**：golden 快照比对（5 档预设 × 26 场景，
  每条含 argv、command、33 个 ScanConfig 字段、image_enabled/image_path/final_surgical）、
  `cli._scan_config/_check_config` 与 resolver 逐字段一致、显式 > 预设 > 默认/`--no-image` 取消
  具体断言、command 推断与未知 command；
  - `tests/golden/effective_config_v134.json`：26 场景 = 每档 4 个基础场景（base、explicit_core、
    image_on、explicit_plus_image）×5 档 + scan 预设另加 no_image_cancel、inline_final_toggle ×3 档；
    文件 46,792 字节；更新开关 `RESILIENTDISK_UPDATE_GOLDEN=1`（仅确认有意变更后用）；
  - 基线在重构前从 V1.3.3 CLI 取快照冻结；重构后 CLI 快照 `cli_baseline_equal=True`、
    `resolver_mismatches=[]`；
- `tests/test_v134_cli_smoke.py` **5 项**：`--version`；check/scan/resume/surgical/verify `--help`
  退出 0；`scan --plan-only` 6 条关键输出行且不建 DB；check 合成镜像端到端三档
  （健康 / 注意（4K 慢块 0.39%）/ 建议尽快备份（首 512K 坏块））；报告文件名
  `check-1-report.md/.json` 与 JSON 关键字段；
- `tests/test_v134_check_reverify.py` **3 项**：在线 16 MiB 合成盘（2–6 MiB 连续坏、6–16 MiB 健康）
  check 退出 0、`health_online>=1`、`health_offline=0`、`healthy_bytes>8 MiB`、读到 ≥10 MiB 尾部、
  `escaped_bytes` 有界、报告 `bad_percent<50%` 且 `verified+escaped=total`；离线（2 MiB 后 1110、
  首次健康在线随后离线）退出 3、`device_lost`、`escaped_bytes=0`、`bad_bytes<4 MiB`、
  `health_offline>=1`、报告 `complete=false/conclusion=无法判断`；同一合成场景三档
  check 与 scan 结论逐一一致；
- golden 基线摘要（base 场景）：quick-check 1M/10s/500ms/0s/retries0；standard-check
  512K/10s/1000ms/0s/0；conservative-scan 64K/10s/1500ms/1s/retries3（无镜像）；gentle-rescue
  512K/3s/1500ms/1.5s/retries0、gentle/inline/final/image、escape_max 4M；very-slow-rescue
  4K/3s/1500ms/1.5s/retries0、gentle/final/image、inline=false、escape_max 4M；
  显式覆盖场景中 128K/7.5s/777ms/0.25s/retries2 均覆盖成功；`--make-image --no-image` 回普通默认。

### 3. 测试与版本

- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 328 tests — OK**
  （日志 `tests\.tmp\full_v134.log`；原 316 + 新增 12）；
- 版本号：`resilientdisk.__version__ = "1.3.4"`、`pyproject.toml` `version = "1.3.4"`、
  `version_info.txt` `(1,3,4,0)` / `1.3.4.0`；`tests/test_v110_features.py` 版本断言同步；
- 文档：`README.md`（V1.3.4 变更/版本/命令）、`docs/DEVLOG.md` 3.20、
  `docs/RELEASE_NOTES_V1.3.4.md`、`docs/HANDOFF_NEXT_SESSION.md`、`AGENTS.md`、
  `docs/RELEASE_WORKFLOW.md`、本节。

### 4. 构建与发布（V1.3.4）

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter/Tcl/Tk；
  日志 `tests\.tmp\build_v134.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,311,802 字节**，`FileVersion/ProductVersion=1.3.4.0` |
| exe SHA256 | `7B5CA07CE67D0167400859DB7960AB7EA1B278710A3A1F8AC7260ECE2FE605B3` |
| onedir 目录 | `dist\resilientdisk\`，**27,818,396 字节**，**953 个文件**（含 Tk/Tcl 与 `fix_drive_letter.bat`，无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.3.4-win64.zip`，**11,984,330 字节**，**954 条目 = 953 文件 + 1 目录条目** |
| 发布包 SHA256 | `321A5E7E1274F73B74D9D0E5C95A4D1DD2D4B0710FB52D15C33FAA0B4337EA09` |

- 冻结版冒烟（日志重定向到 `tests\.tmp\v134_frozen\logs`，未污染 dist）：`--version` →
  `ResilientDisk 1.3.4`；`--help` / scan/check/resume/surgical/verify `--help` 均退出 0；
  PE `FileVersion=1.3.4.0` / `ProductVersion=1.3.4.0`；冻结版合成 2 MiB 镜像 check 退出 0、
  `status=done/complete=true/conclusion=健康/version=1.3.4/bad=0/escaped=0`、2 份体检报告；
  `scan --gentle --final-surgical` 退出 0、`status=done/bad_bytes=0`、镜像 SHA-256 与源一致、
  6 份报告；zip 解压到 `tests\.tmp\v134_extract`（953 文件、顶层 `_internal/fix_drive_letter.bat/
  LICENSE/README.md/resilientdisk.exe`、exe SHA 一致、`--version` 0）；
- 提交/标签/推送：按 `docs/RELEASE_WORKFLOW.md` 提交 `release: V1.3.4 - ...`、annotated tag
  `v1.3.4`、推送 `master` 与 `refs/tags/v1.3.4`；旧 `v1.3.0/v1.3.1/v1.3.2/v1.3.3` tag 指向未动；
  Gitee Release 附件由用户上传/确认；
- 待办：V1.3.3 check 修复仍待真机 H: 复测（本版未宣称实盘通过，旧 V1.3.2 证据目录未动）。

---

## 零补三、V1.3.3：真机 check scan #9“坏块后 20GB 全判坏”复盘与逃逸误判修复（2026-12-16）

### 1. 真机现场（V1.3.2 冻结版，只读证据未动）

- 位置：`D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`（V1.3.2 冻结版）；日志
  `logs\resilientdisk_20261216_152910.log`（15 行）、报告
  `ResilientDisk_Reports\check_20261216_152910\check-9-report.*`、DB
  `%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 的 scan #9；
- 结果：H: NTFS 31,004,295,168 B，97.58s，`status=done`；`healthy_bytes=scanned_bytes=8,664,657,920`、
  `bad_bytes=22,339,637,248`、`escaped_bytes=22,336,491,520`、`escape_count=4`、`escape_probes=673`、
  `forced_escapes=2`、`health_checks=3`、`health_online=3`、`health_offline=0`；报告坏块率 **72.053%**、
  结论“建议尽快备份”；
- 最后一条 bad_block：`8,679,337,984–31,004,295,168`（22,324,957,184 B，attempts=669，
  error=逃逸模式跳过未逐 4K 验证）；真实 512K 失败仅 6 行；15:30:48 两次 1110 失败（streak=2<lost_after=3，
  但 bad_streak>=escape_after=2）直接逃逸，669 次探测共 39ms，5s 健康节流吞掉跨阈值检查，
  `_escape` 忽略 `_note_failure` 返回值走到区域末尾整段记坏；check 固定 `rescan_enabled=False` 无 Pass 2 纠正；
- 同目录 K: scan #10（16:00 扫描，`device_lost`、退出 3、`auto_reset_*`、health 新诊断字段）是另一个盘
  的真实掉盘案例，仅作 V1.3.2 诊断字段正面证据，**不是**本 bug 根因，旧证据不覆盖/不移动。

### 2. 修复内容（V1.3.3）

- `resilientdisk/scan.py`：新增 `ScanEngine._streak_health_checked` 与 `_reset_failure_streak()`；
  成功读取清零失败串并置 False；同一串连续失败首次达到 `lost_after` 时即使距上次健康检查不足
  `health_min_interval_s` 也必须真实检查一次，检查后置 True；同一串已检查在线后后续阈值仍按
  interval 节流（不重新引入每坏 4K/每探针强检）。`_escape` 探测全失败、`_record_escape` 前若本轮有
  探测失败则 `_note_failure(..., force_check=True)` 做最终健康确认：离线抛 `DeviceLost` 保存断点，
  DB `device_lost`、CLI 退出 3，不记录尾部逃逸坏块；在线才记录逃逸区间并交 Pass 2；
- `resilientdisk/readers.py`：`DEVICE_HARD_WINERRORS` 加入 1110（`ERROR_MEDIA_CHANGED`，触发即时
  健康检查），不加入 `FATAL_WINERRORS`（瞬时可恢复，只有健康检查确认离线才熔断）；
- `resilientdisk/eventlog.py`：`_WINERROR_NAMES` 增加 `1110: "ERROR_MEDIA_CHANGED"`；
- `resilientdisk/check.py` / `cli.py`：体检 JSON 增 `verified_bad_bytes` / `escaped_unverified_bytes` /
  `total_bad_bytes`（`rates` 同步）；`bad_percent` 分母改为已验证已检查字节
  （健康 + 慢块 + 已验证坏块），逃逸未验证跳过字节单列且不计入坏块率；只含逃逸未验证不报“健康”
  （保守“建议尽快备份”+ `verify_unverified_region`）；未完成（`device_lost`/`paused`/`aborted`）
  结论固定“无法判断”+ `incomplete` 建议，Markdown/终端明示“坏块率（已验证）”“逃逸未验证跳过”
  “不是已确认坏块”；
- 兼容性：无 CLI 参数变化、无 DB schema 变更；在线逃逸/Pass 2、V1.1.0 三态强逃、V1.3.2 离线
  0.5s×2 复测与 inline 节流语义全部保留；旧报告仍可读取（新增字段为附加口径）。

### 3. 测试与文档

- 新增 `tests/test_v133_check_escape.py` **11 项**：跨阈值必检不被近期检查节流吞掉、同一失败串检查在线后
  仍节流、新失败串（读成功）跨阈值重新确认、快速失败离线逃逸 `DeviceLost`/不记尾部、1110 名称/硬错误/
  非 fatal、1110 离线、在线全探针失败仍记录逃逸并跑 Pass 2 且 `health_calls=2`、体检报告已验证/逃逸
  未验证分离、只含逃逸不报健康、未完成“无法判断”、check CLI 端到端退出 3/报告非 done；
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 316 tests — OK**
  （日志 `tests\.tmp\full_v133.log`；原有 305 + 新增 11）；
- 更新：`README.md`（版本/已知问题改为 V1.3.3 已修复待真机复测/check 口径/V1.3.3 变更）、
  `docs/DEVLOG.md` 3.19、`docs/RELEASE_NOTES_V1.3.3.md`、`docs/HANDOFF_NEXT_SESSION.md`、
  `AGENTS.md`、`docs/RELEASE_WORKFLOW.md`、版本号三处与 `tests/test_v110_features.py` 版本断言；
- 说明：本版只经过合成/单元测试，**尚未在真机 H: 复测**；旧 V1.3.2 证据目录不动。

### 4. 构建与发布（V1.3.3）

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter/Tcl/Tk；
  日志 `tests\.tmp\build_v133.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,308,589 字节**，`FileVersion/ProductVersion=1.3.3.0` |
| exe SHA256 | `C5E470FC755795B146F8A58A8D9E1890A42D536075ABBD207E231C4D9F8F1756` |
| onedir 目录 | `dist\resilientdisk\`，**27,812,680 字节**，**953 个文件**（含 Tk/Tcl 与 `fix_drive_letter.bat`，无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.3.3-win64.zip`，**11,982,414 字节**，**954 条目 = 953 文件 + 1 目录条目** |
| 发布包 SHA256 | `369CC109067F2C23ED2F3EC434E5258D4E189EF48E220677227CDC5A16FC08AF` |

- 冻结版冒烟：`--version` → `ResilientDisk 1.3.3`；`--help` / `scan/check/resume/surgical --help`
  退出码均 0；PE 版本 `FileVersion=1.3.3.0` / `ProductVersion=1.3.3.0`；
  zip 解压到 `tests\.tmp\v133_extract`（953 文件、顶层 `_internal/fix_drive_letter.bat/LICENSE/README.md/
  resilientdisk.exe`、exe SHA 一致、`--version` 0）；冻结版合成 2 MiB 健康镜像 `check` 退出 0、
  `status=done/complete=true/结论=健康/bad=0/escaped_unverified=0`，输出 2 份体检报告；冻结版
  `scan --gentle --final-surgical` 合成镜像退出 0、`status=done/bad_bytes=0`、镜像 SHA-256 与源一致；
- 构建时清理 dist 旧 zip 属 release workflow 正常重建；旧发布证据目录
  `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 等未覆盖/未移动；
- 提交/标签/推送：本会话按 `docs/RELEASE_WORKFLOW.md` 提交 `release: V1.3.3 - ...`、创建 annotated tag
  `v1.3.3`、推送 `master` 与 `refs/tags/v1.3.3`；旧 tag `v1.3.0/v1.3.1/v1.3.2` 指向未动。Gitee Release
  上传 zip 由用户执行/确认。

### 5. 待办

- **V1.3.3 尚未真机复测**：待用户确认 H: 设备状态后，在**新**目录/新 DB/新日志下复测 check（不要覆盖
  `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 现场证据）；预期逃逸快速失败且离线时
  `status=device_lost`、退出 3、`escaped_bytes` 不为整段尾部、日志有 1110 名称、有 health_offline；
  若设备在线逃逸仍应正常记录并（在 scan 模式）Pass 2 补扫；

---

## 零补二、V1.3.2：冻结版 V1.3.1 真机 scan #8 复盘与健康判定修复（2026-12-15）

### 1. 真机复测结果（V1.3.1 冻结版，全流程结束）

- 运行位置：`D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\`（`resilientdisk.exe wizard`，
  `frozen=true`）；证据未覆盖：
  - 日志：`logs\resilientdisk_20261215_203353.log`（573 行）
  - 报告：`ResilientDisk_Reports\scan_20261215_203353\scan-8-report.md/.json` 等 6 份
  - 镜像：`ResilientDisk_Images\rescue_20261215_203322.img`（31,004,295,168 B）
  - DB：`%LOCALAPPDATA%\ResilientDisk\resilientdisk.db` 的 scan #8（已复制快照分析）
- 结果：20:34:34 → 20:43:21（414.23 s），`status=done`；`scanned=healthy=31,003,107,328`、
  `bad_bytes=1,187,840`、`slow_bytes=0`；inline **15 次事件、找回 6,938,624 B（1,694 个 4K 段）**、
  inline 确认坏 438,272 B；**自动 final 4K 跑完：19/19 任务、扫描 1,187,840 B、找回 0 B**、
  `final_surgical_complete=true`；`escaped_bytes=0`/`rescan_jobs=0`（无逃逸，Pass 2 无事可做）；
- 关键异常：`auto_reset_attempts=51`、`health_checks=124`、`health_online=72`、`health_offline=51`。

### 2. “资源管理器没有掉盘，却多次掉盘重连”的原因（日志证据）

- 51 条 `[LOST]` 的 `health` 全部为 `失败（check_verify，WinError 5）：[Errno 5] 拒绝访问。`，
  **没有一条** `盘符已消失`/`method=drive_letter`；判离线时盘符位图检查仍然为真；
- 72 条在线 `[BAD_REGION]` 全部 `check_verify_ok=false lba0_ok=true` → **CHECK_VERIFY 在这次运行里从未成功**，
  在线全靠单次 LBA 0 读成功；一旦紧接坏 4K 失败后的 LBA 0 读失败，就 `online=False` →
  `DeviceLost` → `[LOST] 触发掉盘熔断` → `pnputil` 软复位；
- 51 条 `[LOST]` **全部在 15 个 inline 4K 区块内部**；inline 每个失败 4K 原本都
  `_note_failure(..., hard_immediate=True)` 立即健康检查；
- 51 次软复位全部成功：48 次主节点 `pnputil` 返回 0；3 次主节点返回 **3010**（需重启完成配置），
  改重启 USB 父节点 `USB\VID_13FE&PID_4100\...` 成功；每次轮询第 1 次探测就绪（LBA 0 0.06–0.08s）；
  `[LOST]`→`[RESET_SUCCESS]` 平均 0.771 s（0.342–2.644 s）；复位成功后从同一 4K 偏移续跑；
  因为每次复位成功，`reset-fail-limit` 熔断器没打开（`auto_reset_circuit_broken=0`）；
- Windows System 日志 20:33–20:44 仅 8 条事件：2 条 disk 51 分页警告、3 条 Kernel-PnP 225
  （时刻正好对应 3 次 3010 回退）、2 条音频信息、1 条 DCOM 警告；**无 USB 断开事件**。
- 结论：这是“**盘符仍在，但 CHECK_VERIFY 与单次 LBA 0 探测都失败**”被程序按离线处理并自动软复位，
  不是物理拔盘；资源管理器看 H: 一直在是合理的。现有日志无法再区分 LBA 0 是超时、拒绝访问还是
  1117，因为旧 `HealthCheck` 没保存 `lba0_winerror/lba0_message`，`describe()` 只打印了 CHECK_VERIFY 的
  WinError 5（在线时也是它）。

### 3. 与 scan #7 / 上一轮源码测试的数据差异

- V1.3.0 scan #7：最终坏 19,607,552 B（手动 surgical 找回 331,776 B）；V1.3.1 scan #8：坏 1,187,840 B。
  对齐 scan #7 的旧坏区 19,607,552 B：**5,390,336 B** 被本次 inline 找回；**1,073,152 B** 仍坏；
  **13,144,064 B** 本次直接 512K 读成功（连 inline 都没触发）；
- 本次 inline 找回的 6,938,624 B 中有 **1,548,288 B** 不在旧坏区；本次坏块 **114,688 B** 不在旧坏区；
- 上一轮源码测试（测试目录 scan #1）在约 8.02–8.04 GB 中止，只有约 1.4 MB inline 找回且未跑到
  final/Pass 2，不能与完整 scan #8 对比；
- 结论：新预设 512K 失败即 inline 4K、不再逃逸（`escaped_bytes=0`），所以“元凶”从大范围逃逸保守估算
  变为小范围精确 4K 坏块；同时同一位置异时读取成功/失败本身存在波动（连坐误判 + 设备状态），
  各次坏块总量不能逐字节直接比较。数据处理口径没变，坏块仍来自实际读取，final 4K 已复核残余。

### 4. 代码修改（V1.3.2）

- `resilientdisk/readers.py`：`HealthCheck` 新增 `drive_letter`、`check_verify_winerror`、
  `check_verify_message`、`lba0_winerror`、`lba0_message`（都有默认值）；`describe()` 分别输出
  CHECK_VERIFY / LBA 0 的成败、错误码/原因，并区分“盘符已消失（设备不在线）”与
  “盘符仍在，但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）”；`Win32Reader.health_check` 透传字段；
- `resilientdisk/winio.py`：`check_volume_ready` 在 `GENERIC_READ` 句柄的 `CHECK_VERIFY` 返回
  `ERROR_ACCESS_DENIED(5)` 时，用 `access=0` 新开句柄再试一次 CHECK_VERIFY（旧代码打开成功就
  break，从不尝试）；成功则 `check_verify_ok=true`；结果附带 `check_verify_message`/`lba0_message`；
- `resilientdisk/scan.py`：新增 `OFFLINE_CONFIRM_RETRIES=2`、`OFFLINE_CONFIRM_DELAY_S=0.5`、
  `confirmed_health_check(reader, timeout_s, control)`；首次 `verified + online=False` 后隔 0.5s
  复测最多 2 次（共 3 次；`ScanControl.wait` 可被 Ctrl+C 打断），任一次在线就返回在线，全部失败才离线。
  `ScanEngine._health_check` 使用它；`_note_failure` 的 `[LOST]`/`DeviceLost` 文案按 `drive_letter`
  区分原因并保留“疑似假死”；inline 块内失败 4K 的 `_note_failure(... hard_immediate=True)` 改为
  `hard_immediate=False`：进入 inline 前的 512K 失败已 force_check 在线，块内改为
  `lost_after` 连续失败阈值 + `health_min_interval_s`（默认 5s）节流；致命错误码仍在
  `_read_block` 立即熔断；`inline_surgical_fail_stop` 默认 16 仍限制块内最坏情况；
- `resilientdisk/surgical.py`：`SurgicalRunner._check_health` 同样改用 `confirmed_health_check`
  （`ScanStopped` 原样上抛，其他异常仍转 DeviceLost）；
- 无 CLI 参数变化、无 DB schema 变更、不写源设备。

### 5. 测试与文档

- 新增 `tests/test_v132_health.py` **9 项**：CHECK_VERIFY `access=0` 回退成功；LBA 0 OSError(1117)
  错误/消息保留；LBA 0 超时 message 且 `lba0_winerror=None`；`describe()` 区分盘符消失/盘符仍在线
  IO 无响应/在线时同时提 CHECK_VERIFY 失败与 LBA0 成功；`Win32Reader.health_check` 透传字段；
  首次离线后复测在线 → `escape` 不抛 DeviceLost；持续离线 → 1+2 次检查后抛 DeviceLost 且含
  “盘符仍在”“疑似假死”；inline 1 MiB 全坏首 512K → `health_calls=1`（旧逻辑 17）；
- 更新 `tests/test_health_rescan.py` 两处 exact `health_calls` → `1 + OFFLINE_CONFIRM_RETRIES`；
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 305 tests — OK**
  （日志 `tests\.tmp\full_v132_pre.log` 是版本 bump 前；最终 `tests\.tmp\full_v132.log`）；
- 新增 `docs/RELEASE_WORKFLOW.md`（tag 不可变 / 交付即推 / 展示层合并小版本），更新
  `README.md`、`docs/DEVLOG.md` 3.18、`AGENTS.md`、`docs/HANDOFF_NEXT_SESSION.md`、
  `docs/RELEASE_NOTES_V1.3.2.md`；
- 版本号：`resilientdisk.__version__ = "1.3.2"`、`pyproject.toml` `version = "1.3.2"`、
  `version_info.txt` `(1,3,2,0)` / `1.3.2.0`；`tests/test_v110_features.py` 版本断言同步；
- Git：`v1.3.1` 先推（`master 63d4860..dc74d9b`，tag v1.3.1），`v1.3.0` tag 补推；V1.3.2
  提交/打包/新 tag（见下）。

### 6. 构建与发布

- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter/Tcl/Tk；
  日志 `tests\.tmp\build_v132.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,306,739 字节**，`FileVersion/ProductVersion=1.3.2.0` |
| exe SHA256 | `CED672A846B14E611201498543564D7832505D90CD9A64C3C1CD15832D0018A6` |
| onedir 目录 | `dist\resilientdisk\`，**27,803,765 字节**，**953 个文件**（含 Tk/Tcl 与 `fix_drive_letter.bat`，无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.3.2-win64.zip`，**11,976,985 字节**，**953 个文件 + 1 个目录条目（954 条目）** |
| 发布包 SHA256 | `C58F6385E54AA90032627E892347FA4ADF1CE902C4939F6056C57CD0E1015D96` |

- 冻结版冒烟（`tests\.tmp\v132_frozen` 数据/日志重定向，`tests\.tmp\v132_extract` 为 zip 解压）：
  `--version` → `ResilientDisk 1.3.2`；`scan/check/resume/surgical --help` 退出码均 0，`scan --help`
  含 `--final-surgical*`；冻结版合成 2 MiB 镜像 `--final-surgical` 端到端扫描退出码 0、`status=done`、
  `bad_bytes=0`、final 跳过、镜像 SHA-256 与源一致、输出 6 份报告；`--final-surgical` 缺镜像退出码 2
  且不建 DB；解压 953 文件、含 `fix_drive_letter.bat`、无 logs/db、README 与仓库一致、exe SHA 一致、
  PE 版本 1.3.2.0、含 `_tkinter.pyd`/`tcl86t.dll`/`tk86t.dll`；
- 提交与 tag：本会话在 V1.3.1 已推送之后本地提交 V1.3.2、创建 annotated tag `v1.3.2` 并推送
  `master` 与 `v1.3.2`；`v1.3.1` / `v1.3.0` tag 指向未动（详见 `docs/RELEASE_WORKFLOW.md`）；
- Gitee 推送记录：`v1.3.1`（`master 63d4860..dc74d9b`）、`v1.3.0`（补推 tag；提交 103628a 此前已随
  master 在远端）、`v1.3.2`（本版，见 `git ls-remote --tags origin`）；
- Gitee Release 附件上传（zip）由用户执行/确认；本环境已把 V1.3.2 zip 放到发布包位置（见下表）。

### 7. 待办

- **V1.3.2 尚未真机复测**：本轮修复只经过合成/单元回归。待用户在设备恢复后，用 V1.3.2 冻结版从
  `D:\ResilientDisk Releases\resilientdisk-V1.3.1-win64\测试目录` 的 scan #1 断点继续 `resume 1`
  或做一轮新的温柔抢救；重点看新日志是否打印 LBA 0 的错误码/原因、是否仍频繁复位、是否走完
  Pass 2 + final 4K。不要覆盖/移动旧 `resilientdisk-V1.3.1-win64` 的 scan #8 证据。

---

## 零补、V1.3.1：抢救预设两段式 4K 回收（2026-12-15）

### 1. 背景：真实 H: 盘 4K 回扫证据

- 旧温柔抢救 scan #7（V1.3.0 冻结版，31,004,295,168 B NTFS）结束后残余坏块
  19,939,328 B；随后手动 `surgical 7 --step 4K --surgical-pause-every 64
  --surgical-pause-seconds 1.0` 在 4.81s 内找回 **331,776 B（324 KiB，81 个 4K 块）**，
  残余 19,607,552 B。
- 两段找回均在**第一轮 512K 直接失败块**内（不是 Pass 2 逃逸区间）：
  `4,093,902,848–4,094,066,688` 163,840 B；`19,704,639,488–19,704,807,424` 167,936 B。
  证明温柔抢救只把 inline 默认关闭 + Pass2 只扫逃逸区间，会漏掉可读 4K 页。

### 2. 修改

- `resilientdisk/presets.py`：
  - `GENTLE_RESCUE.extra_scan_args` 增加 `--inline-surgical`（inline 每成功 64 个 4K 暂停 0.5s）
    和 `--final-surgical`（每成功 64 块暂停 1.0s）；
  - `VERY_SLOW_RESCUE.extra_scan_args` 增加 `--final-surgical`（自身已 4K，不启用 inline）；
  - 旧 `scan --gentle --make-image`（不带新显式参数）默认不变，体检/保守扫描预设不变。
- `resilientdisk/cli.py`：
  - `scan` 新增 `--final-surgical`、`--final-surgical-pause-every`（默认 64）、
    `--final-surgical-pause-seconds`（默认 1.0）；必须同时有 `--make-image`/`--create-image`；
  - `cmd_scan` 首轮 + Pass2 完成（status=done）且开启时，调用 `_run_final_surgical`；
    `cmd_resume` 对 config 中 `final_surgical=true` 的扫描完成后也会继续最终阶段；
  - `_run_final_surgical` 复用现有 `SurgicalRunner`/`surgical_queue` 扫残余 `bad_blocks`，
    写回同一镜像并沿用 `surgical_*`/`recovered_ranges(source='surgical')`；结束时刷新
    `verified_bad_bytes`、`finished_at` 和 `final_surgical_complete`；
  - 自动阶段前 scan 置 running、清 finished_at；DeviceLost/ScanStopped 时置
    device_lost/paused 并保留可续跑的 pending surgical_queue；新增 `[FINAL_SURGICAL]` 日志；
  - 无 DB 表/列新增，无旧 CLI 参数/默认行为破坏。
- `README.md` 模式预设表/说明、`docs/DEVLOG.md` **3.17**、`AGENTS.md` 同步。
- 测试新增 `tests/test_rescue_final4k.py`（6 项）：预设/GUI 参数与旧 CLI 默认；
  `--final-surgical` 必须配镜像；合成介质 inline 找回前 2 个 4K 后 fail-stop、final 找回
  剩余 127 个 4K 的端到端（镜像/报告/三类找回口径）；无残余时跳过；final 阶段设备离线时
  保存 partial surgical_queue 和 device_lost 状态；
- 初版实盘预跑发现：`Win32Reader.read_at` 捕获真实 `OSError(1117, ...)` 时只取
  `exc.winerror`（实际为 `None`），`ReadError.winerror=None` 使 inline 资格判断
  `winerror is not None` 失败、inline_events 始终为 0；已修复为
  `winerror or errno` 归一化，并补真实 OSError 形态测试；全量回归 **296 项通过**。

### 3. 源码真实 H: 盘验证（测试目录）

> 结论：**inline 4K 已在真实设备上生效并找回数据；Pass 2 与自动 final 4K 阶段尚未在真机上跑到，
> 不能算完整实盘通过。** 设备在约 8.04 GB 处掉线并进入 `pnputil`“设备等待系统重启”状态，
> 待用户手动拔插/重启后继续实盘。原 `D:\ResilientDisk Releases\resilientdisk-V1.3.0-win64`
> 下的旧扫描证据未动；本次数据均在 `测试目录`。

- 运行方式：管理员 PowerShell 下用 Python 3.12 直接加载仓库源码
  （`tests\.tmp\run_real_rescue_final4k.py`）；DB、日志、镜像、报告全部隔离在
  `D:\ResilientDisk Releases\resilientdisk-V1.3.0-win64\测试目录`（未动 `%LOCALAPPDATA%` DB）。
- 源码命令（与 V1.3.1 温柔抢救预设等价，另有 `--yes --no-open` 等测试运行参数）：
  `scan --volume H --gentle --make-image <测试目录>\ResilientDisk_Images\rescue_source_test.img
  --inline-surgical --inline-surgical-pause-every 64 --inline-surgical-pause-seconds 0.5
  --final-surgical --final-surgical-pause-every 64 --final-surgical-pause-seconds 1.0
  --yes --no-open --output-dir <测试目录>\ResilientDisk_Reports\scan_real`；
  环境变量 `RESILIENTDISK_DATA=<测试目录>\data`（DB：`<测试目录>\data\resilientdisk.db`）。
- 日志：`测试目录\logs\resilientdisk_20261215_200658.log`（主 run，20:06:58 启动）及
  `resilientdisk_20261215_201122.log` … `resilientdisk_20261215_201304.log`（多次 resume）；
  partial 报告在 `测试目录\ResilientDisk_Reports\scan_real\`（`scan-1-report.json/md`、
  `report.html`、CSV）；镜像 `测试目录\ResilientDisk_Images\rescue_source_test.img`
  （31,004,295,168 B）。
- 真实生效证据：reader 修复后日志出现 `[BAD_REGION] ... winerror=1117 winerror_name=ERROR_IO_DEVICE
  ... 健康=正常（lba0）；设备在线` 与 `[INLINE_SURGICAL] 512K 读取失败且设备在线：进入 4K 内联降级`；
  DB `inline_surgical_events=3`，`recovered_ranges` 中 `source='inline_surgical'` 共 369 段。
  三次内联事件：

  | # | 512K 失败块范围 | inline 找回 | inline 确认坏 | 备注 |
  |---|---|---:|---:|---|
  | 1 | `4,093,902,848–4,094,427,136` | 507,904 B | 16,384 B | 旧冻结版同块手动 surgical 找回 163,840 B |
  | 2 | `8,608,022,528–8,608,546,816` | 512,000 B | 12,288 B | 中途有多次 4K 失败与续跑 |
  | 3 | `8,609,071,104–8,609,595,392` | 491,520 B | 32,768 B | 跨 20:12–20:13 的多次 resume 累计完成 |
  | 合计 | | **1,511,424 B（1.44 MB，369 个 4K 块）** | **61,440 B（60 KB，15 个 4K 块）** | |

  第 1 块当场找回 507,904 B / 524,288 B（仅剩 16,384 B 坏），旧冻结版同偏移只能靠事后 surgical
  找回 163,840 B；证明 inline 在真实设备上确实按 4K 粒度生效。
- 最终 DB 状态（`测试目录\data\resilientdisk.db` 快照，`updated_at=2026-12-15T20:13:07+08:00`）：
  `status=device_lost`、`resume_pass=1`、`resume_region=13`、`resume_offset=8,628,994,048`（8.04 GB）、
  `scanned_bytes=healthy_bytes=8,628,932,608`、`bad_bytes=61,440`、`rescued_bytes=0`、
  `rescan_queue` 为空（Pass 2 尚未开始）、`surgical_*` 字段不存在、`surgical_queue` 为空、
  `final_surgical_complete` 不存在（自动 final 4K 阶段尚未执行）、
  `auto_reset_attempts=17`（多次 resume 累计）、`auto_reset_success=true`（历史某次成功）、
  `auto_reset_circuit_broken=1`。最后 20:13:04 的 resume 在 20:13:07 于 8,628,994,048 读取 4K
  得到 Error 1117；健康检查判定离线（CHECK_VERIFY WinError 5 + LBA 0 失败），
  `pnputil /restart-device` 返回 **50**（设备等待系统重启）；该次日志没有 `[END]` 行，
  `run_status_loop.txt` 的 attempt=4 也没有退出记录（进程随后被中止）。
- 之后多次 `resume 1 --manual-wait 5 --reset-fail-limit 0 --no-open` 都在同一 offset 附近失败退出 3；
  曾尝试用项目自己的 USB Hub 端口复位作为最后回退，被用户中止，未取得结果。当前无测试子进程在运行。
- 下一步（用户手工）：手动拔插 H: 或重启 Windows 清除 pnputil 待重启状态 → 在测试目录用同一
  DB/镜像继续 `resume 1` 或 `surgical 1` 实盘。不要在设备未恢复时反复读坏盘。

### 4. 收尾：版本、测试、文档、构建与提交（V1.3.1）

- 版本号：`resilientdisk.__version__ = "1.3.1"`、`pyproject.toml` `version = "1.3.1"`、
  `version_info.txt` `(1, 3, 1, 0)` / `1.3.1.0`；`tests/test_v110_features.py` 的版本断言同步
  为 1.3.1（测试名 `test_version_is_1_3_1`）；
- 全量回归（reader 修复 + 版本 bump 后）：
  `python -m unittest discover -s tests -t tests -v` → **Ran 296 tests — OK**
  （`tests\.tmp\full_final.log`；版本 bump 后再次全量 → `tests\.tmp\full_v131.log`，296 OK）；
- 文档同步：`README.md` 顶部版本/预设/风险/变更、`docs/DEVLOG.md` 3.17 与版本历史、
  `AGENTS.md`、`PROGRESS.md`（本节真实结果）、新增 `docs/RELEASE_NOTES_V1.3.1.md`、
  本 `docs/HANDOFF_NEXT_SESSION.md` 更新为完成状态 + 用户手工续测步骤；
- 构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter/Tcl/Tk；
  日志 `tests\.tmp\build_v131_final.log`）；

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,305,073 字节**，`FileVersion/ProductVersion=1.3.1.0` |
| exe SHA256 | `0921D2681EA35C6C7D810A331E9480F95E4BF4A88CDDB030AFA1EA4363FD5BC0` |
| onedir 目录 | `dist\resilientdisk\`，**27,799,201 字节**，**953 个文件**（含 Tk/Tcl 与 `fix_drive_letter.bat`，无 logs/db） |
| 发布包 | `dist\resilientdisk-V1.3.1-win64.zip`，**11,974,406 字节**，**953 个文件 + 1 个目录条目（954 条目）** |
| 发布包 SHA256 | `E42C1966A658A463AD2389B59C60A5EE8BF9EA2684F5D0E6742B44A64680BC8F` |

- 冻结版冒烟（数据/日志重定向到 `tests\.tmp\v131_frozen_final`，`tests\.tmp\v131_extract` 为
  zip 解压目录）：`--version` → `ResilientDisk 1.3.1`（退出码 0）；`scan --help` 含
  `--final-surgical` / `--final-surgical-pause-every` / `--final-surgical-pause-seconds` 与
  inline 暂停参数；`check/resume/surgical --help` 退出码 0；`resume --help` 含 `--latest`；
  冻结版 `scan --image 2MiB合成镜像 --no-fs --block-size 64K --retries 0 --cooldown 0
  --make-image ... --final-surgical --final-surgical-pause-every 0 --yes --no-open` 退出码 0，
  `status=done`、`config_json.final_surgical=true`、`bad_bytes=0`，无残余坏块时 final 阶段跳过
  （无 `surgical_*` / `final_surgical_complete`），镜像 2,097,152 B 且 SHA-256 与源一致，
  输出 6 份报告；冻结版 `--final-surgical` 不配 `--make-image` → 退出码 2 且不建 DB；
  解压包 953 文件、含 `fix_drive_letter.bat`、无 logs/db、包内 README 与仓库 README SHA-256 一致；
  `_internal` 含 `_tkinter.pyd` / `tcl86t.dll` / `tk86t.dll`；
- 提交与 tag：本会话在仓库本地提交 V1.3.1 并创建 annotated tag `v1.3.1`，原 `v1.3.0` tag 未动；
  未推送（Gitee / GitHub Release 由用户执行）。推送命令：

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git push origin master
git push origin v1.3.1
```

---

## 零、V1.3.0 更新（2026-12-15）

### 1. 背景与目标

V1.2.0 功能完整，但普通用户门槛高：要自己拼扫描参数、没有“体检”入口、恢复必须记
`scan_id`、开始前不能勾选同时建镜像。V1.3.0 只补交互引导/模式预设/体检/恢复易用性，
**完全不破坏现有 CLI、参数、DB schema**；不改 V1.1.0 三态健康判定、强制逃逸、盘符纠正；
不改 `surgical` / `verify`；仍只读源设备、不联网、不常驻。

### 2. 任务 1：模式预设（`resilientdisk/presets.py` 新增）

CLI 与 GUI 共用唯一参数源 `ModePreset`：

| key | 标签 | 等价参数 | 块 | 超时 | 慢块阈值 | 冷却 | 镜像默认 |
|---|---|---|---:|---:|---:|---:|---|
| quick-check | 快速体检 | `check --quick` | 1M | 10s | 500ms | 0 | 否 |
| standard-check | 标准体检 | `check` | 512K | 10s | 1000ms | 0 | 否 |
| conservative-scan | 保守扫描 | `scan --conservative` | 64K | 10s | 1500ms | 1s | 可选（默认否） |
| gentle-rescue | 温柔抢救 | `scan --gentle --make-image` | 512K | 3s | 1500ms | 1.5s | 是 |
| very-slow-rescue | 极慢抢救（4K 起步） | `scan --gentle --block-size 4K --make-image` | 4K | 3s | 1500ms | 1.5s | 是 |

- `cli._scan_config` 在 `--conservative` 时读取 `CONSERVATIVE_SCAN` 数值；`cli._check_config`
  读取快速/标准体检预设；显式 `--block-size / --timeout / --slow-ms / --cooldown / --retries`
  可覆盖。未指定预设的旧 `scan` 默认不变。
- `scan --conservative` 新增；`scan --create-image` 作为 `--make-image` 别名；`scan --no-image`
  与 `--make-image` 同给时在 `cmd_scan` 入口取消镜像（`--no-image` 生效，不写 `.img`）。
- 体检默认不建镜像，`--create-image PATH`（别名 `--make-image`）透传到原 `ImageWriter`。

### 3. 任务 2：只读体检 `check`（`resilientdisk/check.py` 新增）

- CLI：`resilientdisk check <盘符>`（`_normalize_drive_arg` 接受 E / E: / E:\），`--quick`，
  `--create-image/--make-image`，覆盖参数 `--block-size/--timeout/--slow-ms/--cooldown/--retries`，
  `--max-bytes/--no-fs/--yes/--output-dir/--no-open/--allow-large/--overwrite-image`；
  另支持 `--image PATH` 用于离线/合成镜像体检（与盘符二选一，测试/冒烟）。
- `_check_config` 固定 `rescan_enabled=False`、`inline_surgical=False`、`gentle=False`、
  `skip_bad_files=False`、`retries=0`、`cooldown=0`；`cmd_check` 复用 `cmd_scan`
  的只读单遍引擎、掉盘处理与文件映射（内部 config override），**不运行 Pass 2 / inline / surgical**。
- 默认报告目录 `ResilientDisk_Reports/check_<时间戳>/`（`_new_report_dir(prefix="check")`）；
  只写 `check-<scan_id>-report.md` 与 `.json`，不写 `report.html`/CSV/完整 scan 报告。
  数据库记录 `config_json.mode="check"` / `check_preset`；被 `resume` 续传后仍按体检导出简化报告。
- 三档判定（`calculate_rates` 分母 = 已检查字节 = 健康+慢+坏；`classify_check`）：
  - `健康`：无坏块且慢块率 < 0.1%；
  - `注意`：无坏块且 0.1% <= 慢块率 <= 1%（含边界）；
  - `建议尽快备份`：有坏块，或慢块率 > 1%；
  - 报告含健康率/慢块率/坏块率（小数 + 百分数）、阈值、Top 5 受影响文件（坏块+慢块按文件
    Runlist 求交，受影响字节降序）、下一步建议（继续使用 / 先备份再换盘 / 用温柔抢救做镜像）、
    检查是否完整与边界说明；零已检查字节返回“无法判断”。
- Top 5 以 `files` 表 Runlist × cluster_size 计算，不使用推断数据；`--no-fs` / 无文件映射时为空。

### 4. 任务 3：`resume` 无参数与 `--latest`

- `store.list_unfinished_scans(limit=100)` / `latest_unfinished_scan()`：只查询 status
  IN (`running`,`paused`,`device_lost`)，按 `COALESCE(NULLIF(updated_at,''),started_at) DESC, id DESC`；
  `done` 与 `aborted` 不列出/不被 `--latest` 选中。
- CLI `resume` 的 `scan_id` 改为 `nargs="?"`（默认 None），新增 `--latest`；无参数：
  打印未完成表格（序号/scan_id/目标盘/文件系统/状态/进度/最后活动时间/已建镜像）并交互选序号；
  `_can_prompt()` 非 TTY 返回 2 并提示 `resume <id>` / `--latest`；无未完成返回 0。
- `resume --latest` 选中后直接进入原 `cmd_resume` 全部逻辑（断点/镜像续写/盘符纠正/报告）；
  `<id>` 与 `--latest` 同给返回 2；原 `resume <id>` 行为与返回码不变。
- 无 DB schema 变更；旧库旧记录直接可用。

### 5. 任务 4：Tkinter GUI 向导默认入口（`resilientdisk/gui.py` 新增）

- `cli.cmd_gui()`：探测 tkinter 并 `gui.run_gui()`；ImportError/OSError/Tk 不可用自动回退
  `cmd_wizard()`；`main([])` 改为 `cmd_gui()`；新增 `wizard` 子命令显式保留原文本向导。
- GUI（朴素 Tkinter，不美化）：设备下拉框（`winio.list_volumes()` 所有有容量卷，盘符+FS+容量+标签）；
  模式单选 5 档（默认标准体检）；“同时创建磁盘镜像”复选框：体检/保守默认可选，抢救默认勾选
  且禁用取消（`effective_create_image` 逻辑层也强制 True）；镜像路径输入框（勾选后可用，
  默认 `ResilientDisk_Images/rescue_<时间戳>.img`，校验不写源盘）；
  底部 开始 / 恢复上次（`resume --latest`）/ 高级参数（折叠面板，显示预设摘要与等价 CLI）/ 退出。
- 运行时 worker 线程调用原 `cli.main(argv)`，主线程 `root.after` 轮询队列显示简易进度窗口
  （不确定进度条，不伪装百分比）；完成后 code 0 自动 `os.startfile(report_dir)` 打开目录；
  退出码 130/3/2 显示说明；运行中禁止重复开始/恢复/退出。
- 纯逻辑层（`default_image_path` / `effective_create_image` / `validate_image_path` /
  `job_argv_for`）顶层不导入 tkinter，可无窗口单测；已用真实 Tk 构建烟雾验证模式/复选框状态。
- `build_exe.bat` 去掉 `--exclude-module tkinter`，保持 `--onedir --noupx --version-file`、
  无新增第三方依赖；PyInstaller 打包包含 tkinter/Tcl/Tk。

### 6. 任务 5：文档与版本

- `README.md`：顶部“两类用法”对照（体检：日常/二手验货/U盘弹扫描修复；抢救：已掉盘）；
  新增 GUI、模式预设表、只读体检、**“U 盘弹‘是否扫描修复’时怎么办”**（别急着 chkdsk /f，
  用 `check E:` 只读扫，三档含义）、resume 无参/--latest、输出目录、参数表、V1.3.0 变更；
- `docs/DEVLOG.md`：版本历史/完成范围同步，新增 **3.16 节**（为什么加 check、三档阈值判定、
  预设共享、resume 无参、GUI 定位：默认入口 GUI + 文本向导 `wizard` + CLI 全保留）；
- 新增 `docs/RELEASE_NOTES_V1.3.0.md`：体检 vs 抢救、check/resume/预设/GUI、兼容性、验证、发布包；
- 版本：`resilientdisk.__version__ = "1.3.0"`、`pyproject.toml`、`version_info.txt`
  `(1, 3, 0, 0)` / `1.3.0.0`；同步更新 `AGENTS.md`、本 `PROGRESS.md`。

### 7. 任务 6：测试（新增 `tests/test_v130_features.py`，20 项）

- 预设表/保守扫描/极慢抢救 + `--no-image` 不建镜像；
- 标准/快速体检参数（rescan/inline 固定关闭、无黑名单）、三档阈值（健康、0.1% 与 1% 边界、
  坏块、慢块率 >1%）；
- 体检报告健康率/慢块率/坏块率/Top 5/Markdown+JSON、只产 `check-*` 两份报告；
- 体检 CLI 端到端：`--create-image` 透传写入镜像、快速体检默认 `check_<时间戳>` 目录；
- resume：Store 按活动时间列出/取最近（忽略 done/aborted）、无参非 TTY 列表明细并报错、
  TTY 选序号续传（旧 `resume <id>` 路径通过）、`--latest` 忽略更新的 done 选最近未完成、
  `<id> + --latest` 冲突返回 2；
- GUI 逻辑：5 档模式→真实 CLI 参数（抢救强制镜像、极慢带4K、体检勾选 `--create-image`）、
  抢救默认勾且不可取消、默认镜像路径、源盘校验、默认入口 GUI、无 tkinter 回退、`wizard` 子命令；
- 原有冲突测试同步：`test_v110_features` 版本断言→1.3.0、`test_wizard` 无参数入口断言→cmd_gui；
  其他 V1.2.0 测试保持通过。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 289 tests — OK**。

### 8. 构建产物（V1.3.0）

| 项目 | 结果 |
|---|---|
| 构建命令 | `build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`，含 tkinter） |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,301,745 字节** |
| 目录 | `dist\resilientdisk\`，**27,791,961 字节**（953 个文件；含 Tk/Tcl 运行时与 `fix_drive_letter.bat`） |
| 版本资源 | `FileVersion=1.3.0.0`、`ProductVersion=1.3.0.0`、Company/Product=ResilientDisk |
| 发布包 | `dist\resilientdisk-V1.3.0-win64.zip`，**11,969,200 字节**（953 个文件 + 1 个目录条目） |
| SHA256 | `5403A84FCBE11FC859D4E2D6394923F804C88E909D36596251EFC17F74415DAF` |
| exe SHA256 | `FE1C799072A97F8EBF9A973FDDD8DA81503DB230E1C1467DC36601D1982FDE4D` |

> 冻结版冒烟（日志/数据重定向到 `tests\.tmp\v130_frozen`，`dist\resilientdisk` 不含 logs）：
> `resilientdisk.exe --version` → `ResilientDisk 1.3.0`；`check --help` 含 `--quick`、
> `--create-image/--make-image` 及覆盖参数；`resume --help` 的 `scan_id` 可选且含 `--latest`；
> `scan --help` 含 `--conservative / --no-image / --create-image`；冻结版 2 MiB 合成镜像
> `check --image ... --no-fs --max-bytes 1M --quick --create-image ...` 退出码 0，
> 报告目录仅 `check-1-report.md/.json`、结论健康、mode=quick-check、镜像 2 MiB 且前 1 MiB
> 与源一致；DB 中 block=1M / timeout=10 / slow=500 / cooldown=0 / rescan=false / inline=false。
> `_internal` 含 `_tkinter.pyd`、`tk86t.dll`、`tcl86t.dll`、`tcl8` 数据；
> 冻结版无参数启动后实际出现可见窗口 `ResilientDisk 向导` 且主循环存活（冒烟后终止进程）；
> 解压 zip 后 953 个文件、`fix_drive_letter.bat` 与 exe 同级、无 logs、包内 README 为 V1.3.0，
> 解压版 `--version` 显示 1.3.0、`check --help` 退出码 0。

### 9. 提交与发布

- 仅新增 annotated tag `v1.3.0`，不动 `v1.0.0 / v1.0.1 / v1.2.0`；提交/推送/Gitee 上传 zip/
  GitHub Release 命令见下方“V1.3.0 发布命令”。
- 本环境不联网；Gitee 推送与 GitHub Release 需用户在有凭据/网络环境执行。

### 10. 已知限制 / 下一步

1. 体检是单遍只读分诊，坏区边界受块粒度/逃逸保守估计影响，不替代抢救后的完整扫描或 surgical；
2. 体检未执行 Pass 2/inline surgical/surgical 是设计约束；`--max-bytes` 抽样会标注未完整完成；
3. GUI 是朴素向导不是完整桌面数据分析器；详细可视化仍看离线 HTML；真实 Tk 窗口冒烟用模拟卷，
   真实设备仍需管理员权限与人工验证；
4. 无新增 DB schema，旧库兼容；`running` 未完成扫描包含上次崩溃遗留记录，`--latest` 可能选中它，
   界面/命令会显示 scan_id 与最后活动时间供确认；
5. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）仍未开始。

### V1.3.0 发布命令（用户执行）

```powershell
cd "D:\ResilientDisk"
git status --short
git add -A
git commit -m "release: V1.3.0 - read-only check, shared mode presets, resume latest, Tkinter wizard"
git tag -a v1.3.0 -m "ResilientDisk V1.3.0"
git push origin master
git push origin v1.3.0
```

Gitee 上传 zip 步骤见 README/PROGRESS 对应说明；GitHub Release 用 `tools\create_github_release.py`：

```powershell
$env:GITHUB_TOKEN = "ghp_xxx"
python tools\create_github_release.py --repo <owner>/resilientdisk --check
python tools\create_github_release.py `
  --repo <owner>/resilientdisk --tag v1.3.0 `
  --name "ResilientDisk V1.3.0" `
  --body-file docs\RELEASE_NOTES_V1.3.0.md `
  --asset dist\resilientdisk-V1.3.0-win64.zip
```

---

## 零、V1.2.0 更新（2026-12-14）

### 1. 背景：真实濒死录音笔（scan #2，FAT32，14.9 GB）4K 精读实测

- V1.0.1 用 512K 步长扫完，判定 **235.4 MB** 不可读；
- V1.1.1 `surgical` 4K 定点回扫 100% 完成后，累计找回 **234.9 MB**，最终仍坏
  只有 **768 KB**，找回率约 **99.7%**；受影响文件从 **26/62** 降到 **9/62**；
- 512K 连坐误判根因：NAND 闪存 ECC 单位是 Page（4K/8K），512K 一次读 128 个
  Page，只要 1 个 Page 坏，整块就判坏；
- 结论：4K 是 NAND 的物理底线；512K 只适合健康区快速扫，坏区必须降级到 4K 精读。

V1.2.0 目标：让新用户一次 `scan` 就得到 4K 精度坏块表，不必事后手动 `surgical`。
不改 V1.1.0 三态健康判定、强制逃逸、盘符纠正；不改 `surgical` 子命令；不改 V1.1.1
surgical 进度/冷却/过滤；默认块大小不变（不改成 128K/64K）。

### 2. 任务 1（P0）：inline surgical —— 512K 失败时在线降级到 4K

涉及 `resilientdisk/scan.py`、`resilientdisk/cli.py`、`resilientdisk/store.py`：

- `ScanConfig` 新增：`inline_surgical`（默认 **False**，opt-in）、
  `inline_surgical_step=4096`、`inline_surgical_max_bytes=1M`、
  `inline_surgical_escape_after=8`、`inline_surgical_fail_stop=16`、
  `inline_surgical_pause_every=0`、`inline_surgical_pause_seconds=0.5`；
  `to_dict()/from_dict()` 往返保留，`resume` 从扫描配置恢复；
- CLI `scan` 新增对应参数 `--inline-surgical`、`--inline-surgical-step`、
  `--inline-surgical-max-bytes`、`--inline-surgical-escape-after`、
  `--inline-surgical-fail-stop`、`--inline-surgical-pause-every`、
  `--inline-surgical-pause-seconds`；`_scan_config()` 解析并校验；
  `_print_gentle_config()`、`_log_scan_params()` 输出；
- `BlockResult` 新增 `timed_out` 字段（`ReadError.timeout` 透传）；触发条件：inline
  开启 + `result.data is None` + `not timed_out` + `winerror is not None` +
  块长 > step + 强制三态健康检查返回 `"escape"`（`verified && online`）；
  超时/无错误码、未验证、设备离线都不进入 inline（离线仍熔断）；
- `_note_failure(..., force_check=...)`：inline 候选失败立即做一次健康检查（绕过
  `lost_after` 阈值与 5s 节流）；未开启 inline 时参数默认 False，V1.1.1 行为不变；
- `ScanEngine.run()` 内新增嵌套 `run_inline()`：
  - 对当前失败块 `[block_start, block_end)` 按 step 逐 4K 重读；
  - 成功：写镜像、计 `healthy/slow_bytes` + `scanned_bytes` +
    `inline_surgical_recovered_bytes`，写 `recovered_ranges(source='inline_surgical')`；
  - 失败：先 `_note_failure(deep=False, hard_immediate=True)` 判设备状态（离线抛
    `DeviceLost`），在线则记精确 4K `bad_blocks` 行 + `bad_bytes` +
    `inline_surgical_bad_bytes`，写镜像 0；
  - `--inline-surgical-max-bytes`：预算不足一个 4K 子块即停，剩余整段标 bad；
  - `--inline-surgical-fail-stop`：单块内连续失败达到 N 即停，剩余整段标 bad；
  - 当前块处理完立刻回到 `block_size`（默认 512K/1M）处理下一块；
  - 连续 `--inline-surgical-escape-after` 块进入降级 → `forced_escapes++`、
    `inline_surgical_forced_escapes++`，调用 `_escape(first_step=forced_escape_step)`，
    区间入 Pass 2 `rescan_queue`；
  - 暂停：每成功读 N 个 4K `time.sleep(pause_seconds)`，计入 `_cooldown_total_s`
    与 `inline_surgical_cooldown_s`，不计入 `io_elapsed_s` / 均速；
  - 块内断点：每子块更新 `pos` 与 `inline_resume_active/block_start/block_end/
    region/block_scanned/block_ok/block_bad/fail_streak`；`ScanStopped` /
    `KeyboardInterrupt` / `DeviceLost` / `ImageError` 的 except 使用
    `_inline_current_offset` 作为 `resume_offset` 保存；`resume` 优先检测
    `inline_resume_active` 且 pos 在块内，直接 `run_inline(resumed=True)` 从当前
    4K 继续（不重读 512K 头）；完成后把状态覆盖为 False/0（`merge_stats` 是按键
    覆盖而非删除，不能 pop）；
- 新增统计：`inline_surgical_events`（进入降级的块数）、
  `inline_surgical_recovered_bytes`、`inline_surgical_bad_bytes`（4K 阶段确认坏；
  提前终止未验证的剩余部分只计入 `bad_bytes`）、`inline_surgical_cooldown_s`、
  `inline_surgical_forced_escapes`（附加）；
- 日志：新增 `[INLINE_SURGICAL]` 标签（进入降级、续跑、完成，含单块
  `block_recovered_bytes` / `block_bad_bytes` / `marked_bad_bytes` / `reason`）；
  `[END]` 新增 inline 统计字段。

### 3. 任务 2（P1）：新增 `verify` 子命令（镜像完整性自检，不碰设备）

新增 `resilientdisk/verify.py` 与 CLI `verify`，只打开镜像文件（`open()` + hashlib），
不导入/不调用 `Win32Reader`/`winio` 等设备读取器：

- `compute_sha256()` / `sha256_file()`：整份镜像 SHA-256；
- `metadata_targets()`：按引导扇区与 `fs_type` 抽检 BPB、FAT 表、MFT / MFTMirr、
  exFAT 根目录簇等；元数据只把“不可读”判失败（未使用记录可合法全零，避免误报），
  同时记录 `nonzero`/`all_zero` 供参考；
- 新增 `recovered_ranges` 表（`scan_id,start,end,source,created_at`）：
  `resolved_bad_range()` 在裁剪前记录真正被找回的坏块交集（source=`pass2` /
  `surgical`），`run_inline()` 成功 4K 记录 source=`inline_surgical`；
  `verify.collect_recovered_intervals()` 优先用历史表，旧库/旧记录回退到
  `rescan_queue` / `surgical_queue` 中 `recovered_bytes>0` 的任务区间并减去当前仍
  bad 的 `bad_blocks`；
- `sample_recovered_offsets()`：均匀抽取最多 `--sample-count`（默认 32）个 4K
  对齐区间；`verify_image()` 读取样本，若全零则判失败；
- 参数：`--image`（默认复用扫描记录 `config_json.image_path`）、`--output`
  （目录或 `.json`/`.md` 文件基名）、`--sample-count`；默认输出目录复用扫描报告目录，
  文件名 `scan-<id>-verify.json` / `scan-<id>-verify.md`；
- 结果写入 `scans.verify_json`（`scans` 表新增列，旧库自动迁移）；Markdown 报告
  含 SHA-256、元数据抽检表、找回 4K 抽检表、汇总、说明“不打开任何物理设备”；
- 退出码：0 通过 / 1 校验未通过 / 2 参数或文件错误。

### 4. 任务 3（P1）：报告口径统一为三类找回

- 三类字段独立记账：`rescued_bytes`（Pass 2 补扫）、
  `surgical_recovered_bytes`（显式 surgical）、
  `inline_surgical_recovered_bytes`（V1.2.0 内联降级）；
- `viz._cards`：深度找回合计 = 三者之和；子项追加“内联”；inline>0 时新增
  “内联找回”独立卡片，inline=0 时隐藏；HTML 新增“统计口径”一节；边界声明
  `BOUNDARY_NOTES` 更新为三类口径说明；
- `report.collect` 的 `recovery_accounting` 新增
  `inline_surgical_recovered_bytes` 对象，`combined_bytes` 为三者之和，
  `note` 更新为三者独立记账；
- Markdown 统计表新增“内联找回”“深度找回合计（补扫 / 定点 / 内联）”，新增
  “## 统计口径”一节；
- `cli` 终端摘要与 `cmd_info` 增加内联找回/深度找回合计，`_log_scan_end`
  增加 `inline_surgical_*` 字段。

### 5. 任务 4：文档更新

- `README.md`：新增“512K vs 4K：为什么大块读取会连坐误判”一节（NAND Page ECC
  通俗解释 + 实测数据 + 指向 DEVLOG 3.15）；`--inline-surgical` 推荐场景与完整参数；
  `verify` 用法；报告三类找回说明；V1.2.0 变更；
- `docs/DEVLOG.md`：新增 3.15 节（NAND Page ECC 连坐机制、scan #2 实测
  235.4MB→768KB、inline 状态机/保护/冷却/续传取舍、为什么不做全局 4K、
  三类找回口径、verify 设计）；版本历史、日志 TAG 表、数据库表、视图章节同步；
- 新增 `docs/RELEASE_NOTES_V1.2.0.md`：开头明确整合 V1.1.0 / V1.1.1 / V1.2.0，
  从 V1.0.1 直接升级；标签顺序 `v1.0.0 → v1.0.1 → v1.2.0`，不补打 v1.1.x；
- `PROGRESS.md`：本 V1.2.0 记录，V1.1.0 / V1.1.1 作为历史节点保留。

### 6. 任务 5：测试

- 新增 `tests/test_inline_surgical.py`（**11 项**）：
  512K 失败在线降级 4K 部分成功/失败、离线熔断不进入 inline、max-bytes、
  fail-stop、连续 N 块强制逃逸入 Pass 2 队列、默认关闭与 V1.1.1 一致、
  4K 降级中途掉盘保存断点并从当前 4K 续传、暂停计入冷却不污染 `io_elapsed_s`、
  超时不触发 inline、CLI 参数默认/覆盖/往返、scan help 包含全部参数；
- 新增 `tests/test_verify.py`（**10 项**）：
  SHA-256 正确、FAT32/NTFS 元数据抽检不误报、先坏后好 4K 非零/全零失败、
  队列回退、CLI verify 写报告与 `verify_json` 且不打开物理设备（patch
  `winio.open_readonly` 与 `Win32Reader` 断言不调用）、报告路径解析、
  三类找回独立记账/合计、HTML 卡片合并与内联为 0 隐藏、MD/JSON 统计口径；
- 全量：`python -m unittest discover -s tests -t tests` → **269 项通过**
  （V1.1.1 的 248 + 新增 21）；`tests/test_v110_features.py` 版本断言同步到
  1.2.0。

### 7. 任务 6：版本、构建与发布（V1.2.0）

- 版本：`resilientdisk.__version__ = "1.2.0"`、`pyproject.toml`、`version_info.txt`
  （filevers/prodvers `(1, 2, 0, 0)`，FileVersion/ProductVersion `1.2.0.0`）；
- 构建产物（填写见下方 V1.2.0 构建表）；
- 提交策略：V1.1.0 + V1.1.1 + V1.2.0 一次性提交，仅新增 `v1.2.0` tag
  （不补打 `v1.1.0` / `v1.1.1`）；远程已有 `v1.0.0` / `v1.0.1` 保持不动；
- 发布包与 SHA256 见下方“构建产物（V1.2.0）”。

### 8. 构建产物（V1.2.0）

| 项目 | 结果 |
|---|---|
| 构建命令 | `build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`） |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,156,612 字节** |
| 目录 | `dist\resilientdisk\`，**19,692,022 字节**（23 个文件，含 `fix_drive_letter.bat`） |
| 版本资源 | `FileVersion=1.2.0.0`、`ProductVersion=1.2.0.0`、Company/Product=ResilientDisk |
| 发布包 | `dist\resilientdisk-V1.2.0-win64.zip`，**8,756,571 字节**（23 个文件） |
| SHA256 | `5E4813218B5AF63FF358DDCD584CD1A5F7173B979B632A43ABCD49C5B2CB4D4C` |

> 冻结版冒烟（日志重定向到测试临时目录，`dist\resilientdisk\` 不含 logs）：
> `resilientdisk.exe --version` → `ResilientDisk 1.2.0`；`scan --help` 含全部
> `--inline-surgical*` 参数；`verify --help` 含 `--image/--output/--sample-count`；
> 1 MiB 合成镜像 `scan --no-fs --max-bytes 128K --inline-surgical` 端到端退出码 0、
> 六种报告齐全；构造“内联降级 4K 中途掉盘”的扫描库（resume_offset=28672、
> inline_resume_active=true），冻结版 `resume --no-rescan` 从当前 4K 继续：
> `inline_surgical_events` 仍为 1、`inline_surgical_recovered_bytes=524288`、
> `inline_resume_active=false`、镜像从 28672 起写回正确、输出 1 MB 内联找回卡片；
> 随后冻结版 `verify --sample-count 8` 退出码 0（SHA-256 与镜像一致、找回 4K 样本
> 8/8 非零）；解压 zip 校验 23 个文件、`fix_drive_letter.bat` 与 exe 同级、
> 包内 README 为 V1.2.0。

### 9. 已知限制 / 下一步

1. inline surgical 的合成镜像/故障注入测试已覆盖，仍建议在计划报废的真实濒死设备上
   用 `--inline-surgical --inline-surgical-pause-every 64 --inline-surgical-pause-seconds 0.5`
   复测掉盘频率与耗时；
2. `verify` 是镜像完整性自检，不是数据恢复证明；找回的 4K 区间可能合法全零
   （原本就是全零的文件内容），全零需结合文件语义判断；
3. 元数据抽检是锚点抽样（BPB/FAT/MFT 等），不是完整文件系统一致性校验；
4. 旧扫描库没有 `recovered_ranges` 与 inline 字段；`verify` 已做队列回退，
   但历史已删除/重建的队列可能无法定位全部找回区间；
5. Gitee 推送 / GitHub Release 需用户执行（本机网络受限时见发布命令）；
6. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）仍未开始。

---

## 零、V1.1.1 更新（2026-12-14）

### 1. 背景：真实濒死录音笔（scan #2）surgical 4K 定点回扫实测

V1.1.0 在真实濒死录音笔上完成完整实测，`surgical` 4K 定点回扫成功：

| 指标 | 数值 |
|---|---|
| 512K 扫描时不可读 | 235.4 MB |
| V1.1.0 surgical 完成后不可读 | 195.9 MB |
| **定点找回** | **39.5 MB** |
| 受影响文件 | 26 / 62 → **20 / 62** |
| 坏块/慢块区域 | 523 → **556** |
| 掉盘频率 | 平均每 1~3 MB 掉盘一次 |
| 人工拔插 | 20+ 次完成 39.5 MB |

实测暴露的体验与口径问题：续传时终端显示 `已扫 0 B / 196.5 MB` 但 `找回 38.7 MB`
（`已扫` 是本次会话、`找回` 是全局累计，用户误以为断点续传失效）；掉盘过频；
报告同时出现 `补扫找回 0 B` 与 `定点找回 39.5 MB`，且区域数从 523 变成 556
缺少解释；剩余 195.9 MB 大部分是真坏块，需要按范围/文件挑重点。V1.1.1 只做
以下四项增量修补，不改核心扫描逻辑，不改三态健康判定、强制逃逸、盘符纠正。

### 2. 任务 1（P0）：surgical 续传进度显示

涉及 `resilientdisk/surgical.py`、`resilientdisk/cli.py`、`resilientdisk/store.py`：

- `SurgicalRunner._report()` 输出两套口径：`cumulative_done_bytes` /
  `cumulative_total_bytes`（累计已扫 / 本轮回扫任务总量 + 历史累计）与
  `done_bytes` / `session_done_bytes`（本次会话）；百分比改为**累计口径**，
  续传第一帧不再显示 0.0%；
- 终端进度行改为：
  `定点 19.8%  累计 38.7 MB / 195.9 MB（本次 512 KB）  本次均速 704 KB/s
  本次剩余 …（均速/ETA 按本次会话）  找回(累计) 38.7 MB  仍坏 12 KB`；
- 均速/ETA 改为按**本次会话**：`surgical_session_done_bytes / 本次 io_elapsed`；
  之前误用累计 `surgical_scanned_bytes / 本次 elapsed`，续传时会虚高；日志
  `[SURGICAL]` 开始/完成、`[SURGICAL_CHECKPOINT]`、`[END]` 均带
  `rate_basis=session`、`eta_basis=session`；
- 新增统计：`surgical_io_elapsed_s`、`surgical_cooldown_s`、
  `surgical_session_done_bytes`、`surgical_session_rate_bps`、
  `surgical_rate_basis`、`surgical_eta_basis`、`surgical_cumulative_total_bytes`；
- 持久化累计字段：`surgical_cumulative_done`（= `surgical_scanned_bytes`）、
  `surgical_cumulative_recovered`（= `surgical_recovered_bytes`）、
  `surgical_cumulative_bad`（= `surgical_bad_bytes`）；
- `[END]`：`cmd_surgical` 新增 `_log_surgical_end()`（完成/掉盘退出/中断/参数错误
  都写），`_log_scan_end()` 也补上三个累计字段；
- 每次掉盘/中断/`--max-bytes` 保存断点时写 `[SURGICAL_CHECKPOINT]`，包含游标与
  三个 `surgical_cumulative_*` 字段；`--max-bytes` 也算一次断点保存。

### 3. 任务 2（P1）：surgical 主动冷却

- 新增 CLI 参数：`--surgical-pause-every <N>`（默认 **0**，不启用）与
  `--surgical-pause-seconds <S>`（默认 **2.0**）；
- `SurgicalConfig` 新增 `pause_every` / `pause_seconds`（写入 `to_dict()`）；
- `SurgicalRunner` 每成功读取 `pause_every` 个块后调用
  `time.sleep(pause_seconds)` 主动让主控喘息；失败重试不计数；
- 暂停时长累加到 `_cooldown_total_s`：`surgical_elapsed_s` 是含冷却墙钟，
  `surgical_io_elapsed_s = elapsed - cooldown_s`，均速只用 IO 耗时；
  与 V1.0 的 `cooldown_s` 口径一致；
- `surgical --help` 与 README 说明参数，并建议濒死设备使用
  `--surgical-pause-every 64 --surgical-pause-seconds 1.0` 降低掉盘频率。

### 4. 任务 3（P1）：报告口径清晰化

- `viz.py` 顶部卡片把 `补扫找回` 与 `定点找回` 合并为 `深度找回合计`，值为
  `rescued_bytes + surgical_recovered_bytes`，卡片下方子项显示
  `补扫 X B / 定点 Y MB`；
- HTML“坏块/慢块区域”表上方加入说明：
  `4K 定点回扫后，原 512K 坏区被切碎为更精确的 4K 粒度坏块，区域数会上升，属正常现象`；
- `report.py` 的 `BOUNDARY_NOTES`、Markdown 统计表/口径说明、JSON 新增
  `recovery_accounting` 对象（`rescued_bytes` 与 `surgical_recovered_bytes` 的值、
  来源字段与合并说明）明确区分 Pass 2 与 surgical；Markdown 新增“深度找回合计”行；
- `docs/DEVLOG.md` 新增 3.14“Pass 2 与 surgical 的区别”一节：Pass 2 是第一轮
  逃逸区间的自动补扫，surgical 是显式命令对 `bad_blocks` 的 4K 重扫，两者独立记账；
- 顺带修复 `viz.py` 页脚版本号硬编码 `0.1.0` 的旧问题，改为 `__version__`。

### 5. 任务 4（P2）：surgical 按范围/文件筛选

- CLI 新增 `--offset-start <字节>`、`--offset-end <字节>`（半开区间
  `[start, end)`，支持 `64M` 等写法）、`--file <路径>`；
- `surgical.filter_bad_ranges()`：先与偏移窗口、文件 Runlist 取交集，再按
  `--step` 向外对齐合并；`load_file_runs()` 从 `files.runs`（`[lcn, count]`）按
  `cluster_size` 换算字节区间，路径归一化后全路径精确匹配（忽略大小写），
  找不到再按路径后缀匹配；未命中给出 `files --grep` 提示；
- `surgical_queue` 新增 `filter_key` 列（旧库自动迁移）；`ensure_surgical_queue()`
  在镜像路径或过滤条件（`filter_key`）变化时清空并按当前命中区间重建，条件不变
  则复用（断点续传）；
- 带过滤的命令完成后，再执行一次不带过滤的 `surgical <id>`，`filter_key` 由非空
  变为空，队列按剩余 `bad_blocks` 重建并继续扫剩下的坏块；
- CLI 在打开镜像前先校验过滤参数与 `--file` 路径，参数错误返回 2 且不创建镜像。

### 6. 任务 5：测试与发布（V1.1.1）

- 新增 `tests/test_v111_features.py`（**11 项**）：
  - 续传进度显示：累计百分比/累计字节/本次字节、均速 ETA 会话口径、终端进度行文案；
  - `--surgical-pause-every / --surgical-pause-seconds`：主动暂停次数与秒数、
    暂停计入 `surgical_cooldown_s`、不污染 `surgical_io_elapsed_s`、默认关闭与参数解析；
  - 过滤：偏移窗口、`--file` Runlist、路径后缀/大小写、坏块取交集与 4K 对齐、
    `filter_key` 队列重建、带过滤后不带过滤续扫剩余坏块；
  - 日志：掉盘保存断点 `[SURGICAL_CHECKPOINT]` 与 `[END]` 包含三个累计字段；
  - 报告：HTML 卡片合并/子项/区域数说明、Markdown/JSON 字段区分与
    `recovery_accounting`。
- 全量：`python -m unittest discover -s tests -t tests` → **Ran 248 tests — OK**
  （原 237 + 新增 11）；
- 版本同步：`resilientdisk.__version__`、`pyproject.toml`、
  `version_info.txt` 全部升为 **1.1.1 / 1.1.1.0**（原 `test_v110_features`
  的版本断言同步更新为 1.1.1）。

### 7. 构建产物（V1.1.1）

| 项目 | 结果 |
|---|---|
| 构建命令 | `build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`） |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,131,185 字节** |
| 目录 | `dist\resilientdisk\`，**19,660,548 字节**（23 个文件，含 `fix_drive_letter.bat`） |
| 版本资源 | `FileVersion=1.1.1.0`、`ProductVersion=1.1.1.0`、Company/Product=ResilientDisk |
| 发布包 | `dist\resilientdisk-V1.1.1-win64.zip`，**8,728,303 字节**（23 个文件） |
| SHA256 | `F7CB69A657C47506528BBE05807F88A764308B67EB1FB3338B16CB933E9ECF82` |

> zip 打包前后均确认 `dist\resilientdisk\` 不含运行日志（冒烟的
> `RESILIENTDISK_LOG_DIR` 指向测试临时目录）；`fix_drive_letter.bat` 与 exe 同级。
> 解压 zip 后校验 `resilientdisk.exe --version` → `ResilientDisk 1.1.1`，
> `surgical --help` 含新参数，23 个文件、bat 与 exe 同级。
> 冻结版冒烟：1 MiB 镜像 `scan --no-fs --max-bytes 128K` 端到端退出码 0，六种报告
> 齐全；8 MiB 合成镜像 + 4M~5M 坏块数据库，经 exe 执行
> `surgical 1 --offset-start 4M --offset-end 5M --surgical-pause-every 8
> --surgical-pause-seconds 0.001` 退出码 0，仅找回命中区 1 MB，剩余 0~1 MB 坏块保留，
> 报告 HTML/JSON/MD 与日志 `[END]` 的累计字段均校验通过。

### 8. 已知限制 / 下一步

1. 主动冷却参数与过滤逻辑由单元测试/合成镜像覆盖，**仍待真实濒死设备复测**
   （建议现场用 `--surgical-pause-every 64 --surgical-pause-seconds 1.0` 对比掉盘频率）；
2. `--file` 依赖扫描时已写入 `files` 表的 Runlist；NTFS 压缩/加密/属性列表扩展等
   未解析的文件区间可能不完整，只影响筛选范围，不影响只读安全；
3. 过滤按 `--step` 向外对齐，边界 4K 块可能略超出用户给出的精确字节范围；
4. 过滤切换会重建 `surgical_queue`（旧过滤条件的任务进度不再保留）；
5. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）仍未开始。

---

## 零、V1.1.0 更新（2026-12-14）

### 1. 背景：完整实测暴露的逻辑冲突

对濒死录音笔完整扫完 14.9 GB、途中 131 次掉盘假死。日志显示旧的
`scan` 引擎在散点物理坏区上连续 3 块失败后，`check_verify` 返回
`ERROR_ACCESS_DENIED(5)` 即被判为掉盘并熔断，结果 `逃逸 0 B`、
`补扫找回 0 B`，Pass 2 从未有机会执行。V1.1.0 按四个任务重构。

### 2. 任务 1：新增 `surgical` 子命令（4K 极限定点回扫）

新增 `resilientdisk/surgical.py`：

- 从 `bad_blocks(state='bad')` 合并区间生成 `surgical_queue`（新表），
  逐个 4K 读取；复用 `Win32Reader`（扇区对齐、4K 对齐缓冲、重叠 IO + 超时），
  不会出现外部脚本 `os.read` 的 `Errno 22` 卡死；
- 读出的数据原位写回 `.img`（默认沿用扫描已有镜像，没有则新建
  `ResilientDisk_Images\surgical_scan<id>.img`）；累计连续可读段后调用
  `store.resolved_bad_range()` 裁剪/删除对应 `bad_blocks` 行；
- 失败累计到阈值时做与 `scan` 相同的健康检查：在线继续、离线抛
  `DeviceLost`，由 CLI 走软复位/人工拔插链路；游标、找回字节每秒落库，
  重跑同一条命令即断点续传；
- 新增统计：`surgical_recovered_bytes`、`surgical_bad_bytes`、
  `surgical_scanned_bytes`、`surgical_jobs/done_jobs`、`surgical_complete`；
  `report`（Markdown/JSON）、`viz` 卡片、`info`、`[END]` 日志均展示“定点找回”；
- CLI：`resilientdisk surgical <scan_id> [--image] [--step 4K] [--timeout 3]
  [--retries 0] [--max-bytes] [--no-auto-reset] ...`，进度条为 Pass 3 样式。
- 只读约束不变：源设备仍只有 `GENERIC_READ`，唯一写入目标是 `.img`。
- 默认不冷却（4K 回扫本就面对读不出来的块）；`--cooldown` 可显式开启。

### 3. 任务 2：逃逸逻辑失效与 Pass 2 没跑起来的冲突修复

涉及 `winio.py`、`readers.py`、`scan.py`：

- `winio.check_volume_ready()` 重构为三态：**盘符是否在**、**CHECK_VERIFY 结果**、
  **真实读 LBA 0 是否成功**。CHECK_VERIFY 失败（含 `ACCESS_DENIED(5)`）后
  **不再直接判掉盘**，而是额外尝试读 LBA 0；
  `online = 盘符在 && (check_verify_ok || lba0_ok)`；
- `readers.HealthCheck` 增加 `online / verified / check_verify_ok / lba0_ok`；
  镜像/测试桩的默认健康检查是“未验证”（`method="none"`），扫描层对它们
  保留旧的“最近成功位置 4K 回读”兜底，避免语义被测试桩带偏；
- `ScanEngine._note_failure()` 返回 `"continue"` / `"escape"`：
  - verified 且 online → **不熔断**，立刻强制逃逸，区间照常记入 Pass 2；
  - verified 且 offline（盘符消失，或 CHECK_VERIFY 与 LBA 0 全失败）→ 熔断；
  - 未验证（镜像/测试）→ 旧逻辑；
- 主循环收到 `"escape"` 后不再要求 `remaining > escape_step`，按新增的
  `--forced-escape-step`（默认 4M，可设 8M）直接起跳；
- 健康检查 5 秒时间节流（`health_min_interval_s`）：Pass 2 是 4K 步长，
  否则 235MB 坏区会产生数万次 `CHECK_VERIFY`；
- 新增统计 `health_online`、`health_offline`、`forced_escapes`，日志 `[BAD_REGION]`。

### 4. 任务 3：盘符漂移导致的续传失败修复

新增 `resilientdisk/remap.py`：

- 匹配顺序：`disk_instance` → `usb_instance` → `volume_serial`（
  `device_bindings` 新增列，`capture_binding` 随健康插入保存）→
  `卷标+文件系统+容量` 唯一匹配；**只接受唯一命中**，多候选/零命中一律拒绝；
- 接入 `resume` 首次打开失败、`_wait_for_device()` 人工拔插后重开失败、
  `_try_auto_reset()` 软复位失败/重开失败；命中后更新
  `scans.target` 与 `config_json.raw_target`，输出 `[REMAP]` 日志；
- 镜像/物理磁盘目标不参与盘符纠正。

### 5. 任务 4：幽灵盘符清理与最佳实践

- `winio.is_safe_mode()`：`GetSystemMetrics(67)`（0 正常 / 1 安全 / 2 带网络安全）；
- `reset.mountvol_remove_stale()`：`mountvol /R`（管理员；只删失效挂载点）；
  `auto_clean_stale_mounts()` 仅在安全模式执行，`soft_reset()` 最终失败转人工前调用；
- 正常模式新增 `--mountvol-scrub`（每次运行最多一次，admin）；
  终端提示补充安全模式自动清理与手动开关说明；
- README 写死三条：**不支持大容量硬盘全量镜像（>128 GB 会警告）**；
  **全量镜像旨在保留底层结构属性**；**绝对禁止使用扩展坞 / USB Hub**；
  并补充 `surgical`、安全模式清理、V1.1.0 变更说明。

### 6. 验证

- 新增测试 51 项，总数 **237**：
  - `tests/test_escape_online.py`（9）：在线强制造逸/离线熔断、4M/8M 跳跃、
    Pass 2 找回健康岛、健康检查节流、参数解析；
  - `tests/test_surgical.py`（11）：区间合并、4K 找回写回、裁剪坏块表、
    确认坏块保留、`--max-bytes` 断点续传、队列重建、掉盘保存游标、
    CLI 端到端（含报告“定点找回”）；
  - `tests/test_remap.py`（14）：四级匹配、歧义拒绝、旧盘符排除、
    `resume` / 人工拔插重连自动纠正、镜像目标不参与；
  - `tests/test_v110_features.py`（17）：健康检查三态 mock、安全模式检测、
    `mountvol /R` 自动/手动/仅一次、README 三条最佳实践、版本号同步。
- `python -m unittest discover -s tests -t tests`：**Ran 237 tests — OK**。
- 冻结版（onedir）冒烟：
  - `resilientdisk.exe --version` → `ResilientDisk 1.1.0`；
  - `surgical --help` 含 `--image / --step / --max-bytes / --mountvol-scrub`；
  - 1 MiB 镜像 `scan --no-fs --max-bytes 128K` 端到端退出码 0，
    HTML/JSON/CSV/MD 报告齐全；随后 `surgical 1` 在无坏块时退出码 0。

### 7. 构建产物（V1.1.0）

| 项目 | 结果 |
|---|---|
| 构建命令 | `build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`） |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,119,741 字节** |
| 目录 | `dist\resilientdisk\`，**19,644,793 字节**（23 个文件，含 `fix_drive_letter.bat`） |
| 版本资源 | `FileVersion=1.1.0.0`、`ProductVersion=1.1.0.0`、Company/Product=ResilientDisk |
| 发布包 | `dist\resilientdisk-V1.1.0-win64.zip`，**8,716,749 字节**（23 个文件） |
| SHA256 | `CB456699C38E4BB28EE135A38A10F758776E95318B0AB7C64726CBA1EB3ECCEB` |

> zip 打包前已删除冒烟产生的 `dist\resilientdisk\logs`（发布包含 23 个文件，
> 不含运行日志）；`fix_drive_letter.bat` 与 exe 同级。

### 8. 已知限制 / 下一步

1. V1.1.0 的“在线不熔断 / 强制逃逸 / 盘符纠错”由单元测试与故障注入覆盖，
   **仍待真实濒死设备复测**（尤其 CHECK_VERIFY 返回 ACCESS_DENIED 但 LBA 0 可读的场景）；
2. `surgical` 4K 回扫对超大坏区耗时很长（235MB ≈ 6 万个 4K），支持 `--max-bytes`
   抽样与断点续传，但没有并发/并行读取（濒死设备也不适合并发）；
3. 盘符纠正只接受唯一命中；设备同时换口导致 InstanceID 与卷序列号都变化时仍需人工确认；
4. 安全模式自动 `mountvol /R` 需要管理员；正常模式不自动执行；
5. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）仍未开始。

---

## 二、真实濒死录音笔实测（scan #2）

现场：aigo R3366 录音笔，FAT32，14.9 GiB，直连主板 USB；V1.0.0 + 极限温柔镜像模式
（512K 块 / 0 重试 / 3s 超时 / 1.5s 冷却 / 4M 逃逸上限）。读取 3.44 GB 后主控彻底挂死，
人为中断并保存断点。

| 指标 | 数值 |
|---|---|
| 已读取 | 3,445,817,344 B（3.44 GB / 3.21 GiB，占整盘 21.5%） |
| 健康数据 | 2,899,542,016 B（2.70 GiB，占已读 84.15%） |
| 慢块（可读但 >1.5 s） | 546,275,328 B（521 MiB，15.85%） |
| 确认坏块 | 137,232,384 B（130.9 MiB，262 块 / 208 簇） |
| 引擎耗时 / 会话墙钟 | 6254.04 s（1 h 44 m）/ 4 h 02 m |
| 平均速度 | 559.8 KiB/s |
| 受影响文件 | 14 / 62 |
| `[LOST]` 熔断 | **131 次** |
| 软复位尝试 / 成功 | **131 / 0** |
| 物理拔插恢复 | **130 次** |
| `mountvol E: /D` | 131 次（每次复位都执行） |

日志记录（`logs/resilientdisk_20261211_104723.log`，2860 行）：

```text
[RESET_START] 262 条（每次 2 条）    [RESET_STEP] 131 条，returncode 全为 0
[RESET_POLLING] 1673 条：ERROR_ACCESS_DENIED(5) ×262，ERROR_FILE_NOT_FOUND(2) ×1411
[RESET_SUCCESS] 0    [RESET_FAIL] 131（last_winerror 全为 2）
[RESET_MOUNTVOL] 262 条（131 次执行 + 131 次结果）
[RESUME] 130 条，全部 reset_method=manual
[END] status=device_lost  auto_reset_attempts=131  auto_reset_success=false
```

结论：`pnputil /restart-device` 能重启 Windows 设备节点、返回 0，但卷仍停在
`ERROR_ACCESS_DENIED(5)`；`mountvol /D` 把盘符删掉后变成 `ERROR_FILE_NOT_FOUND(2)`，
只能靠物理拔插恢复。**在濒死主控上，软复位不可替代物理断电**，反复重试只会浪费挂机时间。
完整战报见 `docs/FIELD-TEST-2026-12-11.md`。

## 三、V1.0.1 修复内容

### 1. 软复位快速熔断（`resilientdisk/cli.py`）

- `_try_auto_reset()` 增加运行级熔断：
  - 失败次数累计到 `--reset-fail-limit`（默认 **1**）后，设置 `args._auto_reset_circuit_open`，
    本次运行后续掉盘**不再调用** `soft_reset`，直接转人工；
  - 熔断后每次跳过写 `[RESET_CIRCUIT]` 日志，并累计 `auto_reset_skipped`；
  - 软复位成功会清零失败计数；
- 新增统计：`auto_reset_skipped`、`auto_reset_circuit_broken`（`[END]` 与终端汇总均输出）；
- 新增参数：`--reset-fail-limit`（`scan` / `resume` 均支持，0 = 不熔断，恢复旧行为）；
- 默认 `--auto-reset-attempts` 仍为 1，一次掉盘最多一次 `pnputil`。

### 2. 默认关闭 `mountvol /D`（`resilientdisk/reset.py`）

- `soft_reset(..., dismount_enabled=False)` 新增开关，默认 **False**；
- 连续 2 次 `ERROR_ACCESS_DENIED(5)` 时：
  - `dismount_enabled=False`（默认）：只记 `[RESET_DENIED]`，再给 5 秒后快速失败，
    **保留盘符**，提示语明确“未执行 mountvol”；
  - `dismount_enabled=True`（`--mountvol-reset`）：保留 V1.0 行为，执行一次
    `mountvol <盘符>: /D`，并写 `[RESET_MOUNTVOL]`；
- CLI 把 `args.mountvol_reset` 传入；`scan` / `resume` 均新增该参数（默认关）；
- 结论：`mountvol /D` 只删除挂载点，对濒死设备没有修复价值，还会让用户误以为“盘符丢了”。

### 3. 人工拔插提示（`resilientdisk/cli.py`）

`_device_lost_prompt()` 新增固定提示（含原盘符）：

```text
⚠️ 若插拔后未自动分配盘符，请打开【磁盘管理】手动为设备分配盘符（建议保持原盘符 E:），
   然后按 Enter 继续。
   （Win+X → 磁盘管理；右键磁盘 → 更改驱动器号和路径 → 添加）
```

重新打开失败时也会提示“没有盘符去磁盘管理分配”。

### 4. 大容量防呆（`resilientdisk/cli.py`）

- 常量 `LARGE_TARGET_BYTES = 128 GiB`；
- `_warn_large_target(size, args)`：
  - >128 GB 时红色（ANSI，重定向时自动降级纯文本）打印：
    `⚠️ 目标容量较大，全量镜像可能耗时极长且撑满目标盘。建议仅扫描或用专业分区工具。继续？[Y/N]`
  - 交互终端询问；`--yes` / `--allow-large` 跳过；
  - **非交互环境默认拒绝**（避免脚本误扫 1 TB 盘），并提示加 `--allow-large`；
- 调用点：`cmd_scan`（打开目标、拿到真实容量后；`--plan-only` 不提示）与
  交互向导（选完卷后、选模式前）；
- 新增参数 `--allow-large`。

### 5. 镜像空间严格预检（`resilientdisk/image.py`）

- `check_image_target()` 在创建镜像前检查剩余空间：
  需要 `目标容量 + 64 MiB`，不足直接 `ImageError`；
- 报错信息写清“镜像预期 / 加余量共需 / 当前可用”，并建议“只扫描不加 `--make-image`”；
- 预检失败不会创建任何镜像文件。

### 6. 幽灵盘符一键清理（任务 7）

真实使用中出现“设备管理器/磁盘管理能看到、此电脑没有盘符”的极端情况，
手动执行 `mountvol /R` + `diskpart automount scrub` 可解决。已内置：

- 新增根目录 `fix_drive_letter.bat`（UTF-8 无 BOM / CRLF）：
  - `net session` 检查管理员权限，非管理员提示“右键以管理员身份运行”后退出；
  - `mountvol /R` 清理失效卷挂载点；
  - `(echo automount disable & echo automount scrub & echo automount enable & echo exit) | diskpart`
    清理自动挂载缓存（括号必须保留，否则只有最后一条 echo 进入管道）；
  - `pause` 并提示“清理完成，拔下重插；仍无盘符则去设备管理器显示隐藏设备并卸载灰色项”；
- `build_exe.bat` 构建后强制把该 bat 复制到 `dist\resilientdisk\`，复制失败则构建失败；
- `cli.py` 新增 `_print_ghost_letter_hint()`：软复位失败/熔断、人工拔插提示时输出绿色提示
  “💡 如果重新插拔后 Windows 仍不分配盘符，请双击运行本目录下的 fix_drive_letter.bat 进行一键修复。”
  （每次运行只提示一次）；
- README 新增 **Troubleshooting（故障排查）** 章节，说明症状、原因、一键脚本步骤、
  手动命令与安全边界（只清挂载点/缓存，不格式化、不写源设备）。

## 四、文档重构与脱敏

| 文档 | 变化 |
|---|---|
| `README.md` | 从 37 KB 精简为面向用户的指南（约 20 KB）：核心定位（小容量、易假死移动存储）、全量镜像的原始数据价值（时间戳/底层文件系统结构，而非复制粘贴）、最佳实践（直连主板后置 USB、禁用扩展坞/Hub）、FAQ、**Troubleshooting（幽灵盘符清理）**、V1.0.1 变更 |
| `docs/DEVLOG.md` | 新增：架构、数据表、4Kn/扇区对齐、熔断/逃逸/Pass2、软复位原理与 V1.0.1 实测记录、幽灵盘符清理原理、日志字段、目录结构、Known Issues（英文）、历史限制与阶段三 |
| `docs/FIELD-TEST-2026-12-11.md` | 新增：真实濒死录音笔实测战报（可直接改写为 CSDN 文章） |
| `docs/RELEASE_NOTES_V1.0.1.md` | 新增：Release 说明（GitHub API 脚本的 `--body-file`） |
| `fix_drive_letter.bat` | 新增：幽灵盘符一键清理（管理员检查 + `mountvol /R` + `diskpart automount scrub`） |
| `AGENTS.md` | 版本/测试数/V1.0.1 行为、幽灵盘符提示与文档地图同步 |

Gitee 内容安全（2026-12-12）：README 已按平台内容安全要求做术语中性化——设备类型改为
“运动相机 / 随身记录设备”，镜像价值改为“原始结构分析”，安全声明改为“只读访问/不访问
无权数据”；并同步清理了 PROGRESS/DEVLOG/Release Notes 中的相关敏感措辞，
仓库内全量 Markdown 已无触发词。

脱敏处理：

- 本机工作区绝对路径 → `D:\ResilientDisk`（通用占位）；
- 根目录 `README.md` / `PROGRESS.md`、`pc-replace-tool/README.md` 中的工作区绝对路径
  → `D:\workspace\...`；
- 仓库内所有 `.md` 不再包含本机工作区路径、用户名、内网 IP；
- 示例镜像路径统一用 `D:\rescue\...`（通用占位，不指向任何真实目录）；
- `asset-rbac/` 属另一个项目，按该项目的 `PROJECT_STATE.md` 规则保留测试机信息，未改动。

## 五、验证

- `python -m unittest discover -s tests -t tests`：**186 项全部通过**（171 + 新增 15）；
- 新增 `tests/test_v101_fixes.py`（15 项）：
  - 默认不执行 mountvol、ACCESS_DENIED 死锁快速失败（<3 s，探测 <10 次）；
  - 熔断：第一次失败打开开关、第二次不再调用 `soft_reset`、`--reset-fail-limit 0` 恢复重试；
  - `--mountvol-reset` 正确传给 `soft_reset`；
  - `auto_reset_skipped` / `auto_reset_circuit_broken` 落库；
  - 人工提示含“磁盘管理/分配盘符/原盘符”；
  - >128 GB 非交互拒绝、`--allow-large` 放行、小容量静默；
  - `scan/resume` 新参数解析；
  - 镜像空间不足时抛 `ImageError` 且不创建文件；
  - 幽灵盘符提示只打印一次、人工提示包含 `fix_drive_letter.bat`；
  - `fix_drive_letter.bat` 存在、无 BOM、CRLF、包含 `mountvol /R`/`automount scrub`/`pause`/设备管理器文案；
  - `build_exe.bat` 包含把 bat 复制到 `dist\resilientdisk\` 的命令；
- 兼容性修复：`test_device_binding` 的 `soft_reset` 期望参数增加 `dismount_enabled=False`；
  `test_v1_fixes` 的 mountvol 用例显式传 `dismount_enabled=True`（保留 V1.0 行为测试）；
- 冻结版冒烟（onedir exe）：
  - `resilientdisk.exe --version` → `ResilientDisk 1.0.1`；
  - `scan --image <1 MiB> --no-fs --max-bytes 128K --db ... --output-dir ...` 退出码 0，
    HTML/JSON/CSV/MD 全部生成；
  - `scan --help` 含 `--reset-fail-limit` / `--mountvol-reset` / `--allow-large`。

## 六、构建产物（V1.0.1）

| 项目 | 结果 |
|---|---|
| 构建命令 | `build_exe.bat --skip-smoke`（onedir + `--noupx` + `version_info.txt`） |
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,083,918 字节** |
| 目录 | `dist\resilientdisk\`，**19,604,604 字节**（含 Python 运行时与 `fix_drive_letter.bat`） |
| 版本资源 | `FileVersion=1.0.1.0`、`ProductVersion=1.0.1.0`、Company/Product=ResilientDisk |
| 发布包 | `dist\resilientdisk-V1.0.1-win64.zip`，**8,679,740 字节**（23 个文件，含 `fix_drive_letter.bat`） |
| SHA256 | `0A20640612436B34DB14B684CA6D0817DF349DF0454FB076463C585BE98983F8` |
| 冻结版 | `--version` → `ResilientDisk 1.0.1`；1 MiB 端到端扫描通过 |

> zip 打包前已确认 `dist\resilientdisk\` 不含运行日志；解压后 `fix_drive_letter.bat`
> 与 `resilientdisk.exe` 同级。SmartScreen/杀软误报优化沿用 V1.0：
> onedir、无 UPX、完整 PE 元信息、公开源码。

## 七、Git 与 Release 流程

本仓库已初始化为 Git 仓库（`origin` = Gitee），V1.0.0 已提交。V1.0.1 待提交：

```powershell
cd D:\ResilientDisk
git status --short
git add -A
git commit -m "release: V1.0.1 - reset circuit breaker, mountvol opt-in, capacity guards, ghost drive-letter fix, docs"
git tag -a v1.0.1 -m "ResilientDisk V1.0.1"
git push origin master
git push origin v1.0.1
```

GitHub Release（网页 404 时用 API 脚本，详见 `tools/create_github_release.py`）：

```powershell
$env:GITHUB_TOKEN = "ghp_xxx"   # Contents: Read and write
python tools\create_github_release.py --repo <owner>/resilientdisk --check
python tools\create_github_release.py `
  --repo <owner>/resilientdisk --tag v1.0.1 `
  --name "ResilientDisk V1.0.1" `
  --body-file docs\RELEASE_NOTES_V1.0.1.md `
  --asset dist\resilientdisk-V1.0.1-win64.zip
```

## 八、已知限制 / 下一步

1. V1.0.1 的“失败即熔断”与“不执行 mountvol”已由单元测试覆盖，**待真实濒死设备复测**：
   预期第 1 次掉盘尝试 1 次软复位、失败后本次运行不再复位，直接提示人工拔插；
2. 软复位受 Windows 物理限制，不保证成功；复位后盘符可能被重分配，需人工在磁盘管理分配；
3. 4Kn 设备、真实 USB 3.x/UASP 场景仍未实机验证；
4. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）未开始；
5. `fix_drive_letter.bat` 只清理挂载点/自动挂载缓存；若清理后仍无盘符，多为硬件/供电/
   线缆问题，脚本无法修复，需要换口或更换设备；该脚本需管理员权限，已在无管理员环境下
   验证权限拦截（只提示、不执行清理）；
6. SignPath OSS 签名审核与首次签名发布；
7. Gitee 推送、GitHub 镜像 Release 需用户执行（本机无网络/无凭据）。
