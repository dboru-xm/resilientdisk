# ResilientDisk 参数目录（ParameterSpec，自动生成）

> 本文件由 `resilientdisk/parameters.py` 的 `render_markdown()` 生成；请勿手工修改。参数目录是 JSON 配置 schema、白名单校验与本文档的唯一来源。

## 可外置白名单（配置文件里只能写这 8 个参数）

| 参数名（配置/ScanConfig 规范名） | 类型 | 默认值 | 范围 | 适用命令 | CLI 参数 | 风险级别 | 说明 |
|---|---|---|---|---|---|---|---|
| `block_size` | size | 1048576 | ≥ 1 B 且 ≤ 64 MB | check / scan | --block-size | 低（可外置调优） | 读取块大小；scan 默认 1M（--make-image 默认 512K），check 标准 512K / 快速 1M |
| `timeout_s` | float | 30.0 | > 0 | check / scan | --timeout | 低（可外置调优） | 单次读取超时秒数；scan 默认 30（--make-image 默认 3），check 默认 10 |
| `retries` | int | 3 | ≥ 0 | check / scan | --retries | 低（可外置调优） | 失败重试次数；scan 默认 3（--make-image 默认 0），check 默认 0 |
| `slow_ms` | int | 300 | ≥ 1 | check / scan | --slow-ms | 低（可外置调优） | 慢块阈值毫秒；scan 普通 300 / --gentle 或 --make-image 1500；check 标准 1000 / 快速 500 |
| `cooldown_s` | float | 0.0 | ≥ 0 | check / scan | --cooldown | 低（可外置调优） | 失败/逃逸跳跃后的强制冷却秒数；scan 默认 0（--gentle/--make-image 默认 1.5），check 默认 0 |
| `rescan_step` | size | 4096 | ≥ 512 B | scan | --rescan-step | 低（可外置调优） | 第二轮回头补扫步长（默认 4K；仅 scan） |
| `rescan_timeout_s` | float | 2.0 | > 0 | scan | --rescan-timeout | 低（可外置调优） | 第二轮回头补扫单次读取超时秒数（默认 2.0；仅 scan） |
| `rescan_retries` | int | 0 | ≥ 0 | scan | --rescan-retries | 低（可外置调优） | 第二轮回头补扫重试次数（默认 0；仅 scan） |

## 完整参数目录（可外置白名单 + 仅 CLI 护栏 + 硬编码不变量）

| 参数名 | 类型 | 默认值 | 范围 | 适用命令 | CLI 参数 | 可外置 | 风险级别 | 说明 |
|---|---|---|---|---|---|---|---|---|
| `block_size` | size | 1048576 | ≥ 1 B 且 ≤ 64 MB | check / scan | --block-size | 是（config 白名单） | 低（可外置调优） | 读取块大小；scan 默认 1M（--make-image 默认 512K），check 标准 512K / 快速 1M |
| `rate_bps` | size | 0 | ≥ 0 B | scan | --rate | 否（仅 CLI 显式） | 中（仅 CLI） | 限速字节/秒（--rate 接受 8M 形式；0 不限速）；仅 scan |
| `timeout_s` | float | 30.0 | > 0 | check / scan | --timeout | 是（config 白名单） | 低（可外置调优） | 单次读取超时秒数；scan 默认 30（--make-image 默认 3），check 默认 10 |
| `retries` | int | 3 | ≥ 0 | check / scan | --retries | 是（config 白名单） | 低（可外置调优） | 失败重试次数；scan 默认 3（--make-image 默认 0），check 默认 0 |
| `retry_delay_s` | float | 1.0 | ≥ 0 | scan | --retry-delay | 否（仅 CLI 显式） | 中（仅 CLI） | 重试冷却秒数（仅 scan，默认 1.0） |
| `slow_ms` | int | 300 | ≥ 1 | check / scan | --slow-ms | 是（config 白名单） | 低（可外置调优） | 慢块阈值毫秒；scan 普通 300 / --gentle 或 --make-image 1500；check 标准 1000 / 快速 500 |
| `skip_free` | bool | False | 无额外限制 | scan | --skip-free | 否（仅 CLI 显式） | 中（仅 CLI） | 不扫描无文件归属区域（仅 scan） |
| `skip_bad_files` | bool | True | 无额外限制 | scan | --no-skip-bad-files | 否（仅 CLI 显式） | 中（仅 CLI） | 跳过历史坏块命中的文件（--no-skip-bad-files 关闭；仅 scan） |
| `max_bytes` | size | 0 | ≥ 0 B | check / scan | --max-bytes | 否（仅 CLI 显式） | 中（仅 CLI） | 本次最多读取/检查字节数（0 = 不限；抽样用） |
| `start_offset` | size | 0 | ≥ 0 B | scan | --start | 否（仅 CLI 显式） | 中（仅 CLI） | 扫描起始偏移（仅 scan） |
| `end_offset` | size | 0 | ≥ 0 B | scan | --end | 否（仅 CLI 显式） | 中（仅 CLI） | 扫描结束偏移（0 = 到结尾；仅 scan） |
| `checkpoint_s` | float | 1.0 | ≥ 0 | - | （无 CLI 参数） | 否（硬编码不变量） | 不变量（硬编码） | 断点检查间隔（硬编码不变量） |
| `escape_after` | int | 2 | ≥ 1 | scan | --escape-after | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 连续 N 块失败后进入逃逸（默认 2；安全护栏，仅 CLI） |
| `escape_step` | size | 1048576 | ≥ 1 B 且 ≤ 256 MB | scan | --escape-step | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 逃逸初始跳跃步长（默认 1M，指数增长；安全护栏，仅 CLI） |
| `escape_max_step` | size | 33554432 | ≥ 1 B | scan | --escape-max-step | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 逃逸最大步长（默认 32M；须 >= escape_step；--make-image 默认 4M；仅 CLI） |
| `probe_size` | size | 4096 | ≥ 512 B | scan | --probe-size | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 逃逸/健康试探块大小（默认 4K；仅 CLI） |
| `forced_escape_step` | size | 4194304 | ≥ 4 KB | scan | --forced-escape-step | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 确认设备在线后强制逃逸的起始跳跃步长（默认 4M；仅 CLI） |
| `lost_after` | int | 3 | ≥ 1 | scan | --lost-after | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 连续 N 次失败后强制健康检查（默认 3；安全护栏，仅 CLI） |
| `probe_timeout_s` | float | 5.0 | > 0 | scan | --probe-timeout | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 健康/逃逸试探超时上限（默认 5s；仅 CLI） |
| `health_min_interval_s` | float | 5.0 | ≥ 0 | - | （无 CLI 参数） | 否（硬编码不变量） | 不变量（硬编码） | 两次健康检查最小间隔（硬编码不变量，当前无 CLI 参数） |
| `gentle` | bool | False | 无额外限制 | scan | --gentle / --no-gentle | 否（仅 CLI 显式） | 中（仅 CLI） | 极限温柔模式（--gentle / --no-gentle；仅 CLI） |
| `cooldown_s` | float | 0.0 | ≥ 0 | check / scan | --cooldown | 是（config 白名单） | 低（可外置调优） | 失败/逃逸跳跃后的强制冷却秒数；scan 默认 0（--gentle/--make-image 默认 1.5），check 默认 0 |
| `rescan_enabled` | bool | True | 无额外限制 | scan | --no-rescan | 否（仅 CLI 显式） | 中（仅 CLI） | 第二轮回头补扫开关（--no-rescan 关闭；仅 scan） |
| `rescan_step` | size | 4096 | ≥ 512 B | scan | --rescan-step | 是（config 白名单） | 低（可外置调优） | 第二轮回头补扫步长（默认 4K；仅 scan） |
| `rescan_timeout_s` | float | 2.0 | > 0 | scan | --rescan-timeout | 是（config 白名单） | 低（可外置调优） | 第二轮回头补扫单次读取超时秒数（默认 2.0；仅 scan） |
| `rescan_retries` | int | 0 | ≥ 0 | scan | --rescan-retries | 是（config 白名单） | 低（可外置调优） | 第二轮回头补扫重试次数（默认 0；仅 scan） |
| `inline_surgical` | bool | False | 无额外限制 | scan | --inline-surgical | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 块内失败时临时降级 4K 重读（仅 scan；保护参数均仅 CLI） |
| `inline_surgical_step` | size | 4096 | ≥ 512 B | scan | --inline-surgical-step | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 内联 4K 降级步长（默认 4K；仅 CLI） |
| `inline_surgical_max_bytes` | size | 1048576 | ≥ 0 B | scan | --inline-surgical-max-bytes | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 单个块最多内联降级扫描的字节数（默认 1M；仅 CLI） |
| `inline_surgical_escape_after` | int | 8 | ≥ 0 | scan | --inline-surgical-escape-after | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 连续 N 块内联降级后强制逃逸（默认 8；仅 CLI） |
| `inline_surgical_fail_stop` | int | 16 | ≥ 0 | scan | --inline-surgical-fail-stop | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 块内连续 N 个 4K 失败提前终止降级（默认 16；仅 CLI） |
| `inline_surgical_pause_every` | int | 0 | ≥ 0 | scan | --inline-surgical-pause-every | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 内联降级每成功 N 个 4K 主动暂停（默认 0 = 不启用；仅 CLI） |
| `inline_surgical_pause_seconds` | float | 0.5 | ≥ 0 | scan | --inline-surgical-pause-seconds | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 内联降级主动暂停秒数（默认 0.5；仅 CLI） |
| `final_surgical` | bool | False | 无额外限制 | scan | --final-surgical | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 扫描/Pass 2 后对残余坏块做 4K 确认回扫（需同时建镜像；仅 CLI） |
| `final_surgical_pause_every` | int | 64 | ≥ 0 | scan | --final-surgical-pause-every | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 最终 4K 确认每成功 N 块暂停（默认 64；仅 CLI） |
| `final_surgical_pause_seconds` | float | 1.0 | ≥ 0 | scan | --final-surgical-pause-seconds | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 最终 4K 确认主动暂停秒数（默认 1.0；仅 CLI） |
| `max_files` | int | 300000 | ≥ 1 | scan | --max-files | 否（仅 CLI 显式） | 中（仅 CLI） | 文件映射上限（默认 30 万；仅 scan） |
| `allow_large` | bool | False | 无额外限制 | check / scan | --allow-large | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 目标 >128GB 时不再询问确认（安全护栏，仅 CLI；不可外置） |
| `overwrite_image` | bool | False | 无额外限制 | check / scan | --overwrite-image | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 允许覆盖已存在且非空的镜像（安全护栏，仅 CLI） |
| `no_fs` | bool | False | 无额外限制 | check / scan | --no-fs | 否（仅 CLI 显式） | 中（仅 CLI） | 跳过文件系统解析，纯扇区扫描/体检（仅 CLI） |
| `no_open` | bool | False | 无额外限制 | check / scan | --no-open | 否（仅 CLI 显式） | 中（仅 CLI） | 完成后不自动打开报告文件夹（仅 CLI；布尔反向覆盖未纳入本轮 P2） |
| `auto_reset` | bool | True | 无额外限制 | scan | --auto-reset / --no-auto-reset | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 掉盘后自动尝试 USB 软复位（默认开启；仅 CLI） |
| `reset_wait` | float | 15.0 | ≥ 0 | scan | --reset-wait | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 软复位后等待重新枚举的超时秒数（默认 15；兼容别名 --auto-reset-wait 仍是独立 argparse 属性；仅 CLI） |
| `auto_reset_attempts` | int | 1 | ≥ 0 | scan | --auto-reset-attempts | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 软复位尝试次数（默认 1；仅 CLI） |
| `reset_fail_limit` | int | 1 | ≥ 0 | scan | --reset-fail-limit | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 软复位连续失败 N 次熔断（默认 1；0 = 不熔断；安全护栏，仅 CLI） |
| `mountvol_reset` | bool | False | 无额外限制 | scan | --mountvol-reset | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | ACCESS_DENIED 连续时移除盘符挂载点（默认关闭；仅 CLI） |
| `mountvol_scrub` | bool | False | 无额外限制 | scan | --mountvol-scrub | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 掉盘降级人工前执行 mountvol /R（仅 CLI） |
| `manual_wait` | float | 600.0 | ≥ 0 | scan | --manual-wait | 否（仅 CLI 显式） | 高（安全护栏，仅 CLI） | 人工拔插提示最长等待秒数（默认 600；0 = 永久；仅 CLI） |

## 分类口径

- **可外置白名单 `config`**：可出现在 JSON 配置文件的 `options`、`overrides.<preset>`、`custom_presets.<key>.options` 中。
- **仅 CLI 显式 `cli-only`**：有实际 CLI 参数；写入配置文件（任何位置）都会校验失败、退出 2，并提示“请改用 CLI 显式参数”（附实际 CLI 参数）。
- **硬编码不变量 `fixed`**：没有任何 CLI 参数（也不能通过配置修改）；写入配置文件会校验失败、退出 2，并提示“该参数为硬编码不变量，不可配置”。
- `commands` 表示用户可以通过 CLI 或配置指定该参数的命令；`-` 表示不可设置。

## 护栏参数 CLI 可用性核对（逐个核对现有 argparse）

### 有 CLI 参数 → 仅 CLI 显式（配置出现退出 2，提示“请改用 CLI 显式参数”）

| 参数名 | 实际 CLI 参数 | 适用命令 | 风险级别 |
|---|---|---|---|
| `rate_bps` | --rate | scan | 中（仅 CLI） |
| `retry_delay_s` | --retry-delay | scan | 中（仅 CLI） |
| `skip_free` | --skip-free | scan | 中（仅 CLI） |
| `skip_bad_files` | --no-skip-bad-files | scan | 中（仅 CLI） |
| `max_bytes` | --max-bytes | check / scan | 中（仅 CLI） |
| `start_offset` | --start | scan | 中（仅 CLI） |
| `end_offset` | --end | scan | 中（仅 CLI） |
| `escape_after` | --escape-after | scan | 高（安全护栏，仅 CLI） |
| `escape_step` | --escape-step | scan | 高（安全护栏，仅 CLI） |
| `escape_max_step` | --escape-max-step | scan | 高（安全护栏，仅 CLI） |
| `probe_size` | --probe-size | scan | 高（安全护栏，仅 CLI） |
| `forced_escape_step` | --forced-escape-step | scan | 高（安全护栏，仅 CLI） |
| `lost_after` | --lost-after | scan | 高（安全护栏，仅 CLI） |
| `probe_timeout_s` | --probe-timeout | scan | 高（安全护栏，仅 CLI） |
| `gentle` | --gentle / --no-gentle | scan | 中（仅 CLI） |
| `rescan_enabled` | --no-rescan | scan | 中（仅 CLI） |
| `inline_surgical` | --inline-surgical | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_step` | --inline-surgical-step | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_max_bytes` | --inline-surgical-max-bytes | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_escape_after` | --inline-surgical-escape-after | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_fail_stop` | --inline-surgical-fail-stop | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_pause_every` | --inline-surgical-pause-every | scan | 高（安全护栏，仅 CLI） |
| `inline_surgical_pause_seconds` | --inline-surgical-pause-seconds | scan | 高（安全护栏，仅 CLI） |
| `final_surgical` | --final-surgical | scan | 高（安全护栏，仅 CLI） |
| `final_surgical_pause_every` | --final-surgical-pause-every | scan | 高（安全护栏，仅 CLI） |
| `final_surgical_pause_seconds` | --final-surgical-pause-seconds | scan | 高（安全护栏，仅 CLI） |
| `max_files` | --max-files | scan | 中（仅 CLI） |
| `allow_large` | --allow-large | check / scan | 高（安全护栏，仅 CLI） |
| `overwrite_image` | --overwrite-image | check / scan | 高（安全护栏，仅 CLI） |
| `no_fs` | --no-fs | check / scan | 中（仅 CLI） |
| `no_open` | --no-open | check / scan | 中（仅 CLI） |
| `auto_reset` | --auto-reset / --no-auto-reset | scan | 高（安全护栏，仅 CLI） |
| `reset_wait` | --reset-wait | scan | 高（安全护栏，仅 CLI） |
| `auto_reset_attempts` | --auto-reset-attempts | scan | 高（安全护栏，仅 CLI） |
| `reset_fail_limit` | --reset-fail-limit | scan | 高（安全护栏，仅 CLI） |
| `mountvol_reset` | --mountvol-reset | scan | 高（安全护栏，仅 CLI） |
| `mountvol_scrub` | --mountvol-scrub | scan | 高（安全护栏，仅 CLI） |
| `manual_wait` | --manual-wait | scan | 高（安全护栏，仅 CLI） |

### 无 CLI 参数 → 硬编码不变量（配置出现退出 2，提示“该参数为硬编码不变量，不可配置”）

| 参数名 | 实际 CLI 参数 | 适用命令 | 说明 |
|---|---|---|---|
| `checkpoint_s` | 无 | 不可设置 | 断点检查间隔（硬编码不变量） |
| `health_min_interval_s` | 无 | 不可设置 | 两次健康检查最小间隔（硬编码不变量，当前无 CLI 参数） |

> 核对结论：`lost_after`、`escape_*`、`probe_*`、`inline_surgical_*`、`final_surgical_*`、`reset_fail_limit`、`manual_wait`、`allow_large` 等均有真实 CLI 参数（`cli-only`）；`health_min_interval_s` 与 `checkpoint_s` 在 argparse 中没有任何 CLI 参数，只能归为硬编码不变量（`fixed`）。

## JSON 配置结构（schema_version = 1）

| 顶层字段 | 必填 | 含义 |
|---|---|---|
| `schema_version` | 是 | 只能是整数 `1`；其他值/缺失退出 2 |
| `preset` | 否 | 默认选中的预设名（官方 5 档或 `custom_presets` 中定义的名称）；CLI `--preset KEY` 优先 |
| `options` | 否 | 全局数值覆盖对象：对任何命令/预设生效，但**只能包含对当前命令适用的白名单参数**；是最高配置层 |
| `overrides` | 否 | 对象：预设名 → 数值覆盖对象；只在**选中该预设**时生效（低于 `options`） |
| `custom_presets` | 否 | 对象：自定义预设名 → 定义（`command` 必填，`extends`/`label`/`options` 可选，不得冒用官方名） |

### 优先级（高 → 低）

1. **CLI 显式**（例如 `--block-size 128K`；只对显式给出的字段生效）
2. **配置 `options`**（全局层）
3. **配置 `overrides[选中预设]`**（按预设定向层）
4. **选中预设**：官方 5 档（`presets.py` 为唯一权威）或 custom 预设（`extends` 链 + 自身 `options`）
5. **内置默认**（与 V1.4.1 完全一致）

- `--config PATH` **默认不加载任何文件**（不读 CWD、不读环境变量），仅显式传入才读取；只对 `scan` / `check` 生效。
- `resume` 不读取配置文件，沿用 DB 中保存的 config。
- `--preset KEY` 只对 `scan` / `check` 生效。官方预设等价于把 `ModePreset.to_cli_args()`（不含镜像路径）放到用户参数之前；抢救预设仍需要用户显式 `--make-image PATH`（`check` 用 `--create-image/--make-image PATH`），`final-surgical` 没有镜像时仍按既有规则退出 2。
- `overrides[选中预设]` 的"选中"来源：CLI `--preset` > 配置 `preset` > 传统开关推断（`check --quick` → quick-check，否则 standard-check；`scan --conservative` → conservative-scan）。普通 `scan` 的临时 `--gentle/--inline-surgical/...` 组合不视为选中命名预设。
- 配置文件里**任何位置**（`options`、`overrides.<preset>`、`custom_presets.<key>.options`）都只能写可外置白名单的 8 个数值参数；写入有 CLI 参数的护栏（`lost_after`、`allow_large`、`escape_*`、`probe_*`、inline/final surgical 保护参数、`reset_fail_limit`、`manual_wait` 等）→ 退出 2 并报字段路径，提示“请改用 CLI 显式参数”；写入无 CLI 参数的不变量（`health_min_interval_s`、`checkpoint_s`）→ 退出 2，提示“该参数为硬编码不变量，不可配置”。
- `custom_presets` 的 `extends` 省略时：`check` 以标准体检为基线，`scan` 以普通 scan 内置默认（非抢救）为基线；`extends` 可指向官方预设或另一个 custom 预设，必须同命令且不能形成循环。
- 相对路径：当前最小白名单全部是数值参数，不涉及路径；本轮的配置不开放路径/布尔参数。非法配置的报错形如 `options.timeout_s: ...`、`custom_presets.my.extends: ...`。
- 重复 JSON key（任意层级）一律拒绝：`object_pairs_hook` 检测后按字段路径退出 2。

## JSON 配置示例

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

用法：`resilientdisk scan --volume E: --make-image D:/rescue.img --config D:/resilientdisk.json [--preset my-slow-scan]`。

