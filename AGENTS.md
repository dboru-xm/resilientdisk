# ResilientDisk 项目规则（给后续会话）

## 一句话定位

面向 Windows 11 的**只读**磁盘-文件关系分析与温柔抢救工具：对“能识别但拷贝掉盘”的
U 盘 / SD 卡 / 录音笔 / 移动硬盘做健康扫描、掉盘续传、软复位、文件级跳过标注，
并在有限时间内基于文件系统元数据做坏块→文件归属分析。

当前版本 **V1.5.0**（2026-12-17 发布，tag `v1.5.0`）：P2 = ParameterSpec 参数目录 + 可选 JSON 配置 +
`custom_presets`/`extends` + `--preset`。上一个发布版本 V1.4.1（tag `v1.4.1` → `811eddd`）未动。
旧项目 `DiskScope/` 是历史代码，**不要在新项目里引用或回改**。

## 硬规则

- **绝不写源设备**：所有设备句柄只请求 `GENERIC_READ`；没有写盘修复/重映射逻辑。
  额外允许的“写”操作只有：写镜像文件、写报告/日志、`pnputil` / Hub 端口 / SetupAPI
  的设备复位、以及可选的 `mountvol <盘符>: /D` 删除**挂载点**（V1.0.1 默认关闭，
  需 `--mountvol-reset`；V1.0.0 曾默认开启，实测只会让盘符消失）。
  V1.1.0 起 `mountvol /R`（只清失效挂载点）仅在安全模式自动执行，或 `--mountvol-scrub` 显式开启。
- **CLI 全保留，GUI 只是新增入口**：V1.3.0 起无参数默认 Tkinter GUI 向导（纯逻辑层
  `gui.py` 顶层不导入 tkinter，可单测）；原文本向导保留为 `wizard`，无 tkinter 自动回退；
  可视化仍是自包含 HTML（Canvas）。GUI 最终调用原 CLI 参数，不复制扫描逻辑。
- **修改底层 IO 时不要动 `fs/` 解析逻辑**；反之亦然，分开验证。
- **精确 vs 推断必须分开**：坏块/文件区间来自实际读取与当前元数据；
  删除残留、覆盖次数、时间线属于未实现的后续阶段，不能伪装成结论。
- 数据与报告只存本地，不联网、不常驻、不开机自启。
- 测试：`cd ResilientDisk; python -m unittest discover -s tests -t tests -v`（V1.5.0 共 **423** 项 = 360 + P2 36 +
  V1.5 配置合并 golden 27；v134 golden 未改、新增 v150 golden 27 场景）。
- **SQLite 行是 `sqlite3.Row`，只有 `row["key"]` 下标，没有 `.get()`**；
  需要 `.get()` 语义时必须用 `store.row_dict()` / `store.row_get()`。
- 改动后同步 `PROGRESS.md`；发布前跑全量测试并重新构建 onedir。
- **版本标签与发布流程见 `docs/RELEASE_WORKFLOW.md`**：每个交付出去的包 = 一个新 annotated tag，
  推送 `master` 与该 tag；已推远端 tag 只读（不改指向/不删除/不重命名/不 force-push）。
  未交付的本地提交可 squash/amend；想“合并小版本”只放在 Gitee Release 说明/展示层，底层 tag 全部保留。

## 技术形态

- Python 3.10+，无第三方运行时依赖（标准库 + ctypes）。
- 分层：`winio`（Win32 只读句柄/IOCTL/重叠 IO）→ `readers`（BlockReader）→
  `fs`（NTFS/FAT32/exFAT/MBR/GPT）→ `scan`（计划/扫描/断点/冷却记账）→
  `store`（SQLite）→ `cluster`/`trend`/`report`/`viz` → `cli`；
  `surgical`（4K 定点回扫，复用 `Win32Reader`/健康检查链路；V1.1.1 增加主动冷却与
  偏移/文件过滤，进度区分累计/本次）、
  `verify`（V1.2.0 镜像完整性自检：只读镜像文件，不打开物理设备）、
  `scan` 的 inline surgical（V1.2.0，默认关闭，仅失败块临时降级 4K）、
  `remap`（盘符漂移按 InstanceID/卷序列号纠正）为 V1.1.0 新增模块；
  V1.3.0 新增 `presets`（CLI/GUI 共用 5 档预设）、`check`（只读体检/三档结论/简化 MD+JSON）、
  `gui`（Tkinter 默认向导 + 可单测逻辑层）；
  V1.3.4 新增 `config_merge`（effective config 字段级合并纯函数，最小试点）；
  `eventlog` 提供异步结构化日志（`logs/resilientdisk_*.log`），
  只记状态跃迁与关键异常。
  V1.4.0 新增 `paths.PathResolver`（统一可携带数据根目录）；`cli.py` 拆为兼容 façade +
  `cli_parser.py`（argparse）/`cli_dispatch.py`（17 命令 `DISPATCH`）/`cli_commands.py`/
  `cli_wizard.py`/`cli_support.py`（共享 helper 与可变状态）。
  V1.4.1 在 GUI 新增数据根目录输入框/「选择…」/「新建…」入口（仍通过 `--data-dir` 调 CLI），
  并在 CLI 入口对 `scan/check/bind` 检查数据根目录不能位于待操作源盘上（在 `ensure_writable` 之前退出 2）。
  V1.5.0（P2）新增 `parameters`（`ParameterSpec` 参数目录/配置 schema/文档唯一来源）、
  `config_schema`（可选 JSON 配置 `schema_version=1` 校验/预设展开/配置层，纯标准库不依赖 CLI）、
  `cli_config`（CLI 接入 `--config/--preset` 与优先级）；`docs/PARAMETERS.md` 由
  `parameters.render_markdown()` 生成（测试校验一致）。`--config` 默认不读任何文件；白名单只有 8 个数值参数
  （`block_size`/`timeout_s`/`slow_ms`/`cooldown_s`/`retries`/`rescan_step`/`rescan_timeout_s`/`rescan_retries`），
  安全护栏仅 CLI、写进配置退出 2 并报字段路径；优先级 CLI 显式 > 配置 `options` > 配置 `overrides[选中预设]`
  > 选中预设 > 内置默认；`custom_presets` 必填 `command`、可选 `extends`、不得冒用官方名。
- 数据目录（V1.4.0 起）：`<data_root>` 统一放 `resilientdisk.db`、`scans/<id>/plan.jsonl`、
  `ResilientDisk_Reports/`、`ResilientDisk_Images/`、`logs/`；优先级
  `--data-dir` > `RESILIENTDISK_DATA` > 默认（冻结 exe 同目录 / 源码运行 CWD）。
  `--db` 只覆盖 DB（父目录仍为 data_dir/scans），`--output-dir/--out` 只覆盖单次报告，
  `RESILIENTDISK_LOG_DIR` 只覆盖日志目录；只读根目录尽早退出 2 提示 `--data-dir`，不静默回退
  `%LOCALAPPDATA%`；旧 AppData DB 仅提示、不自动迁移/合并。
- 环境变量：`RESILIENTDISK_DATA`、`RESILIENTDISK_LOG_DIR`、`RESILIENTDISK_NO_OPEN`、
  `RESILIENTDISK_TEST_TMP`。
- 坐标：所有偏移为目标区域相对字节偏移，`LBA = offset / sector_size`。

## 关键流程

1. 选择目标 → 只读打开 → 探测文件系统 → 建立文件→LBA 映射。
2. 按“健康文件 → 空闲/元数据 → 高风险文件”生成计划；完全命中历史坏块的文件跳过。
3. 分块读取：超时/介质错误重试并冷却；掉线保存 `(区域, 偏移, 统计)` 后退出。
   V1.1.0 起连续失败达到阈值先强制健康检查：**盘符在 + LBA 0 可读 = 设备在线**，
   判定物理坏区并立刻 4MB/8MB 强制逃逸（区间入 Pass 2），**不熔断**；只有盘符消失
   或 CHECK_VERIFY 与 LBA 0 全部失败才熔断。
4. 掉盘后最多尝试 **1 次** `pnputil /restart-device`；失败即熔断（`--reset-fail-limit`，
   默认 1，0=不熔断），本次运行后续掉盘不再自动复位。复位后每 0.5s 轮询
   「CreateFile + IOCTL_STORAGE_CHECK_VERIFY」，默认最多 15s；连续
   `ERROR_ACCESS_DENIED(5)` 只再给 5s 就转人工。默认**不执行** `mountvol /D`
   （它会把盘符删掉，濒死设备只能靠拔插恢复）；需要时加 `--mountvol-reset`。
5. 人工拔插提示默认只等 **10 分钟**（`--manual-wait`，0=永久），超时保存断点并退出；
   提示里必须保留“拔插后没盘符 → 打开【磁盘管理】手动分配”的说明；软复位失败时还要
   绿色提示同目录的 `fix_drive_letter.bat`（`mountvol /R` + `diskpart automount scrub`）。
6. 重新插拔后 `resume`，从断点继续，不重复已完成部分；盘符漂移（E: → F:）时
   按绑定里的 InstanceID / 卷序列号自动纠正（唯一命中才接受），并写回 `scans.target`。
7. 扫描结束后可运行 `surgical <id>` 对坏块做 4K 定点回扫（写回 `.img`、裁剪坏块表、
   断点续传，统计 `surgical_recovered_bytes`）。V1.1.1 起进度百分比/`累计` 为累计口径，
   `本次`、均速、ETA 按本次会话；`--surgical-pause-every N --surgical-pause-seconds S`
   主动冷却（不计入 `surgical_io_elapsed_s`）；`--offset-start/--offset-end/--file`
   只重扫命中坏块并重建 `surgical_queue`（`filter_key`），之后再跑不带过滤命令继续。
8. V1.2.0：`scan --inline-surgical`（默认关）在 512K 失败且三态健康检查确认在线时，
   仅对当前块临时降级 `--inline-surgical-step`（默认 4K）；max-bytes/fail-stop/
   连续 N 块逃逸保护；处理完当前块立刻回到原 block_size；块内 4K 掉盘断点续传；
   冷却计入 `inline_surgical_cooldown_s`，不计入 `io_elapsed_s`。
9. V1.2.0：`verify <id>` 只读镜像文件：SHA-256、元数据锚点抽检、先判坏后找回 4K
   非零抽检，结果写 `scans.verify_json`；`--image/--output/--sample-count`。
10. V1.3.0：`check <盘符>`（`--quick` / `--create-image PATH` 别名 `--make-image`）只读单遍，
    固定不跑 Pass 2 / inline surgical / surgical、不用历史黑名单；报告写
    `ResilientDisk_Reports/check_<时间戳>/` 的简化 Markdown + JSON（健康率/慢块率/坏块率、
    三档结论、Top 5 受影响文件、下一步建议）。三档：无坏块且慢块率<0.1%＝健康；
    无坏块且 0.1%~1%＝注意；有坏块或慢块率>1%＝建议尽快备份。
11. V1.3.0：`resume` 无参数列出 `paused/device_lost/running` 未完成扫描并交互选序号，
    非 TTY 返回 2 并提示用 `resume <id>`/`--latest`；`resume --latest` 按最后活动时间
    （updated_at，同时间 id）选最近未完成（忽略 done/aborted）；旧 `resume <id>` 不变。
12. V1.3.0：模式预设 5 档见 README/DEVLOG 3.16；`scan --conservative`（64K/10s/1500ms/1s）
    默认不建镜像；`scan --no-image` 与 `--make-image` 同给时取消镜像。抢救 GUI 默认勾选镜像
    且不可取消。CLI/DB schema 不改；不改 V1.1.0 三态/强逃/纠正，不改 surgical/verify。
13. V1.3.1：`GENTLE_RESCUE` 预设新增 `--inline-surgical`（每64个4K成功暂停0.5s）
    与 `--final-surgical`；`VERY_SLOW_RESCUE` 新增 `--final-surgical`。旧 `scan --gentle
    --make-image` 默认不变。`--final-surgical` 必须同用镜像；扫描+Pass2完成后对残余
    `bad_blocks` 自动调用 `SurgicalRunner` 4K 确认，继续写回同一镜像并沿用 `surgical_*`
    统计；结束后刷新 `verified_bad_bytes`/finished_at。中途掉盘/中断保留扫描
    `device_lost`/`paused` 与 surgical_queue 断点，`resume <id>` 或 `surgical <id>` 可续；
    无 DB schema 变更，新增 `[FINAL_SURGICAL]` 日志。另修复 `Win32Reader`：真实
    `OSError(1117, ...)` 的错误码在 `.errno` 而 `.winerror=None`，现归一化传入
    `ReadError.winerror`，否则 inline 的 `winerror is not None` 资格判断会在真实设备失效。
    真实 H: 盘验证只到 inline（3 次事件、找回 1,511,424 B），约 8.04 GB 掉线后
    Pass 2 / final 4K 未在真机跑到；不能宣称完整实盘通过。DEVLOG 3.17，测试 **296**，已打包 v1.3.1。
14. V1.3.2（实测 scan #8 后的健康判定修复）：`HealthCheck` 新增 `drive_letter` /
    `check_verify_winerror` / `check_verify_message` / `lba0_winerror` / `lba0_message`，
    `describe()` 区分“盘符已消失”与“盘符仍在但 CHECK_VERIFY 与 LBA 0 均失败（设备 IO 无响应）”
    并打印两次探测的各自错误；`winio.check_volume_ready` 在 `GENERIC_READ` 句柄的 CHECK_VERIFY
    返回 `ERROR_ACCESS_DENIED(5)` 时，改用 `access=0` 的句柄再试一次（不再打开成功就 break）；
    `scan.confirmed_health_check` 在首次 verified-offline 后隔 `OFFLINE_CONFIRM_DELAY_S=0.5s`
    复测最多 `OFFLINE_CONFIRM_RETRIES=2` 次（可被 Ctrl+C 打断），全部失败才判离线；
    ScanEngine 与 SurgicalRunner 共用它；inline 块内坏 4K 不再 `hard_immediate=True` 每次强检，
    改为 `lost_after` 连续失败阈值 + `health_min_interval_s` 节流。无 DB schema 变更；
    新增 `tests/test_v132_health.py` 9 项，全量 **305** 项通过。DEVLOG 3.18。
15. V1.3.3（修复 check H: scan #9“坏块后 20GB 全判坏”误判）：`_note_failure` 增加失败串状态
    `_streak_health_checked`：新的连续失败串第一次达到 `lost_after` 时必须真实健康检查（不被
    `health_min_interval_s` 节流吞掉）；同一串已检查在线后，后续阈值仍按 interval 节流；读成功用
    `_reset_failure_streak()` 清零。`_escape` 探测全失败、记录区间前再 `force_check=True` 做一次
    最终健康确认（离线抛 `DeviceLost`，DB `device_lost`、退出 3，不记尾部坏块），在线仍记录逃逸区间
    并交 Pass 2。`eventlog` 增 `1110: ERROR_MEDIA_CHANGED`；`DEVICE_HARD_WINERRORS` 加入 1110
    触发即时健康检查，但不加入 `FATAL_WINERRORS`。check 报告 JSON/MD 区分 `verified_bad_bytes`
    （已验证坏块）与 `escaped_unverified_bytes`（逃逸未验证跳过，不计入坏块率），只含逃逸未验证时
    不报健康，未完成结论固定“无法判断”。无 CLI 参数/DB schema 变更；新增
    `tests/test_v133_check_escape.py` 11 项，全量 **316** 项通过。DEVLOG 3.19。
16. V1.3.4（纯护栏 + 最小试点，无 CLI 行为变化）：新增 `resilientdisk/config_merge.py`，
    把“CLI 显式 > 预设 > 内置默认”的字段级合并抽成 `resolve_effective_config(args, command=None)`
    → `EffectiveConfig(command, config, image_enabled, image_path, final_surgical)`；
    `cli._scan_config` / `_check_config` 只保留校验并调用它。新增 golden
    `tests/golden/effective_config_v134.json`：5 档预设 × 常见覆盖 **26 场景**（每档 base/
    explicit_core/image_on/explicit_plus_image；scan 另加 no_image_cancel/inline_final_toggle），
    每条含 argv + 33 个 ScanConfig 字段 + image/final 有效开关。新增 3 个测试文件共 **12 项**：
    `test_v134_config_guardrails.py` 4、`test_v134_cli_smoke.py` 5、
    `test_v134_check_reverify.py` 3；复验 V1.3.3 check 在线继续/离线熔断/三档与 scan 一致，
    未发现异常，未改 check/scan 行为。全量 **328** 项通过。DEVLOG 3.20。
17. V1.4.0（MINOR，向后兼容，只做两件最小变动）：① 可携带数据根目录（`resilientdisk/paths.py`
    的 `PathResolver`）：所有持久数据统一在 `<data_root>`，优先级 `--data-dir` >
    `RESILIENTDISK_DATA` > 默认（冻结 exe 同目录 / 源码运行 CWD）；`--db`（父目录作为
    data_dir/scans）、`--output-dir/--out`、`RESILIENTDISK_LOG_DIR` 兼容；只读根目录在任何
    扫描/写入前退出 2 提示 `请用 --data-dir 指定可写目录`，不静默回退；`--version/--help` 不写；
    GUI 默认镜像/报告路径共用 resolver；旧 AppData DB 不自动迁移/合并、仅打印一次提示（doctor
    也提示）。② CLI 结构最小拆分：`cli.py` 兼容 façade（旧名字重导出 + `_LAST_SCAN_ID`/
    `_LAST_REPORT_DIR`/`_GHOST_LETTER_HINT_SHOWN`/`_MOUNTVOL_SCRUB_DONE` 等共享状态经
    `cli_support.py` 转发，旧 monkeypatch 也转发到实现模块），拆出 `cli_parser.py`、
    `cli_dispatch.py`（17 命令显式 `DISPATCH`，无参数仍走 `cmd_gui`）、`cli_commands.py`、
    `cli_wizard.py`、`cli_support.py`；`args.func` 兼容。不改 `scan.py` 状态机、`check.py` 口径、
    DB schema、报告 JSON 字段、GUI 交互布局、CLI 默认配置值/校验文案。golden
    `effective_config_v134.json` 逐字段不变（0 mismatch，文件未改）；新增
    `test_v140_paths.py` 14 项 + `test_v140_cli_split.py` 8 项，全量 **350** 项通过。DEVLOG 3.21。
18. V1.4.1（2026-12-17 发布）：GUI 新增「数据目录」输入框与「选择…」「新建…」
    按钮（系统目录对话框可新建文件夹；「新建…」输入不存在的路径后自动创建并检查可写）；`job_argv_for`
    新增可选 `data_dir`（旧调用形状不变），开始/恢复上次均传 `--data-dir`，「恢复上次」读取所选目录的 DB；
    默认镜像/报告路径随所选数据目录变化；`validate_data_dir` 拒绝空/文件/源盘目录且不创建目录。
    CLI `main()` 对 `scan/check/bind` 增加源盘数据目录护栏：`--data-dir` 在待操作源盘上时在任何写入前
    退出 2。新增 `tests/test_v141_gui_data_dir.py` **10 项**，全量 **360** 项通过；不改 scan/check 逻辑、
    DB schema、报告 JSON 字段、CLI 默认配置值/校验文案。H: 真机实测：用户用 V1.4.1 GUI「新建…」创建
    数据目录 `D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G`，对 H:（NTFS 28.9 GB）完成
    **全量温柔抢救镜像**：`status=done`、耗时 427.19 s、镜像写入 31,004,295,168 B、inline 4K 找回
    6,295,552 B、final 4K 找回 356,352 B、最终坏块 1,474,560 B、深度找回合计 6,651,904 B；
    1 次掉盘（`health_offline=1`）后软复位失败熔断 1 次，人工拔插后 20:28:49 从断点恢复并完成扫描与
    final 4K；**未执行 `verify`，不宣称镜像完整性校验通过**。全量 **360** 项通过，golden 未改；
    已创建并推送 tag `v1.4.1`（详见 `PROGRESS.md` 零补六 / `docs/RELEASE_NOTES_V1.4.1.md`）。
    **发布后补验（2026-12-17 22:31）**：用 V1.4.1 发布 exe 对 28G 镜像执行 `verify 1` 通过——退出 0，
    SHA-256 `dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`，元数据 3/3、
    找回 4K 样本 32/32（全零 0），`verify_json` 已回填（4807 字符，`ok=true`）。只读镜像，不打开物理设备。
19. P2 / V1.5.0（2026-12-17 发布；用户确认：JSON / 最小数值白名单 / custom_presets+extends+`--preset` /
    本轮不做布尔反向开关 / 先跑 verify）：新增 `resilientdisk/parameters.py`（`ParameterSpec` 48 项 =
    33 个 ScanConfig 字段 + final_surgical 三参数 + 非 ScanConfig CLI 护栏；exposure = `config` 8 项白名单 /
    `cli-only` 安全护栏 / `fixed` 硬编码不变量——核对后 `health_min_interval_s`/`checkpoint_s` 无 CLI 参数归 fixed；
    `normalize_config_value`、`render_markdown` → `docs/PARAMETERS.md`）。新增 `resilientdisk/config_schema.py`
    （`load_config` 校验 UTF-8/BOM、任意层级重复 key、顶层字段、`schema_version==1`、白名单/类型/范围/命令兼容、
    custom key/冒用官方名/extends 引用同命令/非自指/无循环、overrides 引用与适用性、preset 引用；
    `preset_option_tokens` 官方预设直接取 `presets.ModePreset.to_cli_args(...)` 前缀后的选项 token、custom 递归
    extends 链 + 自身 options；`merged_config_values` overrides 在下 options 在上；`default_selected_preset`）。
    新增 `resilientdisk/cli_config.py`（`prepare_args`：仅显式 `--config` 才 load；`selected = args.preset or
    loaded.preset`；在原始 argv 子命令 token 之后插入预设 token 重解析；用原始 args 的 None 哨兵保护 8 个白名单字段的
    CLI 显式——显式 0 也算显式；配置层写回未被显式覆盖的字段）。`cli_parser` 仅 scan/check 新增 `--config`/`--preset`，
    scan 的 rescan 三参数默认改 None 哨兵，`config_merge._resolve_scan` 在 None 时恢复 4096/2.0/0；`cli.main` 在
    源盘护栏之后、`ensure_writable()` 之前调用 prepare_args，`ConfigError` 打印字段路径并返回 **2**（不创建 data-dir）。
    `--preset KEY` 对 5 档官方预设的 effective 与 `to_cli_args`/golden base 逐字段一致（抢救预设仍需显式
    `--make-image PATH`）；`overrides` 只按最终选中 key 精确匹配（check `--quick`→quick-check 否则 standard-check；
    scan `--conservative`→conservative-scan 否则 None；legacy `scan --gentle ...` 组合不算选中预设）。
    不改 `scan.py`/`check.py`/DB schema/报告字段/GUI/resume；golden v134 逐字段不变、文件未改
    （SHA-256 `FFB1A93DF8D6D5A77CC79B4A6C28255093EBAF125BEBCC99DCF480F99941EFE6`）；新增
    `tests/test_v15_p2_parameters.py` 8 项 + `tests/test_v15_p2_config.py` 28 项，P2 阶段全量 **396** 项通过
    （`tests\.tmp\full_p2_first.log`）；DEVLOG 3.23 / PROGRESS 零补七。
20. V1.5.0 发布前 4 项 + 最终发布（2026-12-17，已发布 tag `v1.5.0`）：
    - **V1.4.1 补验**：`v1.4.1` tag 未重打/未移动（仍 `811eddd`）；`docs/RELEASE_NOTES_V1.5.0.md` 有「V1.4.1 补验」节
      （verify 1 通过、SHA-256 `dbb63ee6…a10f29`、元数据 3/3、找回 4K 32/32）；master 上
      `docs/RELEASE_NOTES_V1.4.1.md` 保留存档不再改。
    - **护栏逐个核对（只修文档+提示文案，不改分类逻辑）**：有真实 CLI 参数的护栏 → `cli-only`，配置出现退出 2 并提示
      **“请改用 CLI 显式参数”**（附实际 flag）；无 CLI 参数的 `health_min_interval_s`、`checkpoint_s` → `fixed`，
      退出 2 并提示 **“该参数为硬编码不变量，不可配置”**。`render_markdown()` 新增“护栏参数 CLI 可用性核对”表 →
      `docs/PARAMETERS.md` 重新生成；`docs/HANDOFF_NEXT_SESSION.md` 补逐项表；README 同步；测试断言两类文案及
      fixed 在 argparse 中无选项/无 dest。
    - **新增 V1.5 配置合并 golden**：`tests/golden/effective_config_v150.json`（schema
      `resilientdisk.effective_config.v150`，tool_version 1.5.0，**27 场景 = 16 有效 + 11 非法**，SHA-256
      `6C084E58A4368DEB0ABB9A1C5C5A9439DD2B2F9D142EF36D4506BC4ADC5E58BA`）+
      `tests/test_v150_config_golden.py`（一场景一条 unittest，共 27 条）：官方 5 档、custom/extends（含链与无 extends
      基线）、CLI 显式 `--block-size`/`--timeout`/`--retries 0`/`--make-image`/`--no-image`、`--preset` CLI > 配置
      preset（含 `preset=quick-check` + CLI `--preset gentle-rescue` → selected gentle-rescue 且 gentle 基线全生效）、
      重复 key/未知字段/类型/范围/custom 冒用官方名/extends 循环/护栏两类文案/命令不兼容（退出 2 + path + message，
      不建 data-dir）。有效场景冻结 command+flags+33 个 ScanConfig 字段+`_selected_preset`。
    - **版本/构建**：`__init__.py`/`pyproject.toml`/`version_info.txt` = 1.5.0（`(1,5,0,0)` / `1.5.0.0`），版本断言同步；
      `build_exe.bat --skip-smoke` 成功；exe 2,383,866 B / SHA256
      `DE11885EEA62113B39765032DDC91DD16F4362A04D6E7E923EFAA4A41A2EB718`；onedir 27,904,144 B / 953 文件；
      `dist\resilientdisk-V1.5.0-win64.zip` 12,063,535 B / 954 条目（953 文件 + 1 目录）/ SHA256
      `1E2944A088284189ECEC6EA0BE0410CF7AB3691324E93E63DBC84DECB4886CF8`；zip 展开后 exe SHA 一致、`--version 1.5.0`。
    - **测试/冒烟**：全量 **Ran 423 tests — OK**（`tests\.tmp\full_v150_first.log`）；冻结版冒烟
      `tests\.tmp\frozen_smoke_v150.py` **38 项全部 PASS**（`tests\.tmp\frozen_v150_smoke.log`）。
    - **发布**：升版本 → commit `release: V1.5.0 - ParameterSpec catalog, optional JSON config, --preset, V1.5.0 golden`
      → annotated tag `v1.5.0` → 推送 `origin master` / `origin refs/tags/v1.5.0`；`v1.4.0`（commit `bd513c1a…`）与
      `v1.4.1`（commit `811eddd6…`）tag 对象/指向未动；Gitee Release 附件由用户网页上传。

## 统计口径

- `elapsed_s` 是墙钟时间（含冷却）；`io_elapsed_s` 扣除了引擎主动冷却；
  吞吐 `rate_bps` 只用 `io_elapsed_s` 计算。
- 慢块判定：普通模式 `slow_ms=300`；`--gentle`/`--make-image` 默认 `slow_ms=1500`
  （濒死设备 512K 读 0.5s 属正常），可用 `--slow-ms` 显式覆盖。
- 连续坏块在日志里只记一条 `[BAD_BLOCK]` 区间；慢块只进 SQLite/报告，不逐块写日志。
- V1.1.0 统计：`health_online/health_offline`、`forced_escapes`、`surgical_*`；
  健康检查有 5 秒时间节流（`health_min_interval_s`）。
- V1.1.1 surgical 统计：`surgical_io_elapsed_s` 已扣除失败冷却与主动暂停
  （`surgical_cooldown_s`）；`surgical_session_rate_bps` 只按本次会话计算；
  `surgical_cumulative_done/recovered/bad` 为累计口径，掉盘断点与 `[END]` 日志均记录；
  `rescued_bytes`（Pass 2 补扫）与 `surgical_recovered_bytes`（显式 surgical）独立记账。
- V1.2.0 三类找回：`rescued_bytes`（Pass 2）、`surgical_recovered_bytes`（显式
  surgical）、`inline_surgical_recovered_bytes`（inline 4K 降级）；三者独立记账，
  “深度找回合计”= 三者之和。新增 `inline_surgical_events/bad_bytes/cooldown_s`、
  `recovered_ranges` 表（verify 抽检用）与 `scans.verify_json`。

## 常用命令

```powershell
cd "D:\ResilientDisk"
python -m resilientdisk                 # 无参数：V1.3.0 默认 Tkinter GUI 向导（无 tkinter 回退文本）
python -m resilientdisk wizard          # 原文本交互向导
python -m resilientdisk check E:        # V1.3.0 只读标准体检（--quick 快速；--create-image PATH 同时建镜像）
python -m resilientdisk doctor
python -m resilientdisk bind --volume G # 健康插入时捕获 InstanceID
python -m resilientdisk scan --volume G --plan-only
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img --reset-wait 15
python -m resilientdisk visualize 1
python -m resilientdisk surgical 1         # 4K 定点回扫坏块
python -m resilientdisk surgical 1 --surgical-pause-every 64 --surgical-pause-seconds 1.0
python -m resilientdisk surgical 1 --offset-start 64M --offset-end 128M
python -m resilientdisk surgical 1 --file "\DCIM\100.MOV"
python -m resilientdisk scan --volume G --make-image D:\rescue\G.img --inline-surgical
python -m resilientdisk scan --volume G --gentle --make-image D:\rescue\G.img --inline-surgical --final-surgical
python -m resilientdisk verify 1
python -m resilientdisk resume --latest   # 续传最近未完成（或 resume 无参交互选择）
python -m unittest discover -s tests -t tests -v
.\build_exe.bat                          # onedir + --noupx + version_info.txt（V1.5.0 含 tkinter）
```

## 已知问题

- 真实濒死设备上软复位成功率极低：V1.0.0 实测 131 次软复位 / 0 次成功、
  130 次靠物理拔插恢复（见 `docs/FIELD-TEST-2026-12-11.md`）。V1.0.1 已改为失败即熔断。
- 软复位后 Windows 可能重新分配盘符；V1.1.0 会按 InstanceID / 卷序列号自动纠正，
  但只接受唯一命中；找不到或出现歧义时仍需人工在磁盘管理确认。
- 逃逸模式会把坏区边界外最多一个跳跃步长保守标记为坏块，第二轮 4K 补扫会修正。
- 4Kn 设备未实机验证；代码已覆盖对齐与两种几何布局。
- V1.3.3 已在 H: 真机复测通过（2026-12-17；标准体检 99.981% 健康 / 快速体检 99.964% 健康，在线逃逸
  11/9 次、离线 0 次）；V1.4.1 H: 全量温柔抢救镜像真机完成；发布时 `verify` 未执行，**发布后 2026-12-17 22:31
  已用 V1.4.1 发布 exe 补跑 `verify 1` 通过**（SHA-256 `dbb63ee6…a10f29`、元数据 3/3、找回 4K 32/32、全零 0，
  `verify_json` 已回填）；抽检通过不等于逐字节证明全部数据正确。
  V1.3.2 起 inline 块内失败 4K 不再每个都立即健康检查（改为连续失败阈值 + 5s 节流），首次判
  离线后有 0.5s 复测（最多 2 次）；但仍无法排除极端设备触发软复位。`pnputil` 返回 50/3010 时
  需要手动拔插或重启 Windows；不想承担可用旧命令 `scan --gentle --make-image PATH`
  （不带 `--inline-surgical --final-surgical`）。
- V1.3.4 的 golden 快照锁定现有 effective config；V1.4.0 拆分后仍逐字段一致
  （文件未修改；仅确认行为有意变更后才更新 golden 并记录原因）。
- 未签名发布：SmartScreen 可能提示“未知发布者”，签名工作流见
  `.github/workflows/release-signing.yml`（待 SignPath OSS 审核）。

## 文档地图

- `README.md`：面向用户的定位、两类用法、GUI/预设/check/resume、最佳实践、命令、FAQ、V1.3.4 及历史变更。
- `docs/DEVLOG.md`：架构、数据表、底层 API 踩坑、软复位原理、Known Issues、历史修复。
- `docs/FIELD-TEST-2026-12-11.md`：真实濒死录音笔实测战报（131 次软复位/0 成功）。
- `docs/PHASE1-2-ACCEPTANCE.md`：阶段一/二逐项验收对照（历史文档）。
- `PROGRESS.md`：V1.3.4 / V1.3.3 / V1.3.2 / V1.3.1 / V1.3.0 / V1.2.0 / V1.1.1 / V1.1.0 记录、验证、构建产物、待办（SignPath）。
- `docs/PARAMETERS.md`：P2 自动生成的参数目录（可外置白名单/仅 CLI 护栏/硬编码不变量、JSON schema/优先级示例）。
- `docs/RELEASE_WORKFLOW.md`：版本 tag 与发布流程（tag 不可变、交付即推、展示层合并小版本）。
- `docs/RELEASE_NOTES_V1.4.0.md`：V1.4.0 Release 说明（可携带数据根目录 + CLI 结构最小拆分）。
- `docs/RELEASE_NOTES_V1.4.1.md`：V1.4.1 Release 说明（GUI 数据根目录 + 源盘护栏 + H: 全量温柔抢救真机结果）。
- `docs/RELEASE_NOTES_V1.5.0.md`：V1.5.0 Release 说明（P2 ParameterSpec/JSON 配置/--preset、V1.5 配置合并 golden、V1.4.1 verify 补验）。
- `docs/RELEASE_NOTES_V1.3.4.md`：V1.3.4 Release 说明（纯护栏 + 最小配置合并试点、golden 快照、复验结果）。
- `docs/RELEASE_NOTES_V1.3.3.md`：V1.3.3 Release 说明（check 逃逸误判修复、测试、发布包）。
- `docs/RELEASE_NOTES_V1.3.2.md`：V1.3.2 Release 说明（健康判定修复、真实 scan #8 复盘、发布包）。
- `docs/RELEASE_NOTES_V1.3.1.md`：V1.3.1 Release 说明（两段式 4K 回收、真实设备验证范围、风险、发布包）。
- `docs/RELEASE_NOTES_V1.3.0.md`：V1.3.0 Release 说明（体检 vs 抢救、兼容性、验证、发布包）。
- `docs/RELEASE_NOTES_V1.2.0.md`：V1.2.0 Release 说明（整合 V1.1.0 / V1.1.1 / V1.2.0）。
- `docs/RELEASE_NOTES_V1.1.1.md`：V1.1.1 Release 说明。
- `docs/RELEASE_NOTES_V1.1.0.md`：V1.1.0 Release 说明。
- `version_info.txt`：PE 版本资源（打包时 `--version-file` 引入）。
