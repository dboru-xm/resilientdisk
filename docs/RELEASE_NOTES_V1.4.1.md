# ResilientDisk V1.4.1

> PATCH/维护版本：**GUI 新增数据根目录选择/新建入口 + 源盘只读护栏**
> H: 全量温柔抢救镜像真机完成（2026-12-17）· 测试 **360** 项通过 · golden 未改
> 旧命令、旧参数、旧 DB、旧报告、V1.4.0 数据根目录 / CLI 结构兼容

---

## 定位

V1.4.0 明确没有做 GUI 目录选择器，用户双击 `resilientdisk.exe` 进入 GUI 后无法选择/新建数据根目录，
只能用 CLI 的 `--data-dir` / `RESILIENTDISK_DATA`。V1.4.1 只做**最小 GUI 改动**和配套的**源盘只读安全护栏**：

- **不改** `scan.py` 健康判定 / 逃逸 / 熔断 / 4K 状态机；不改 `check.py` 结论口径；
- **不改** DB schema、报告 JSON 字段、CLI 默认配置值 / 校验文案；
- 继续遵守 H:（源设备）只读边界：扫描只请求 `GENERIC_READ`，不写源设备；写入功能验证只在干净的测试盘/数据目录做。

## 一、GUI 改动（`resilientdisk/gui.py`）

窗口新增「数据目录」一行：

- **输入框**：默认 `PathResolver.from_environment().root`
  （冻结 exe 默认 = exe 同目录；源码运行 = CWD；`RESILIENTDISK_DATA` 可覆盖），可直接编辑；
- **「选择…」**：打开系统目录对话框（`askdirectory(mustexist=True)`，Windows 对话框自带新建文件夹），
  选中后校验：不能为空、不能是普通文件、不能位于所选源盘；
- **「新建…」**：输入一个尚不存在的目录完整路径，程序调用
  `PathResolver.ensure_writable()` 自动创建根目录及 `logs/`、`ResilientDisk_Reports/`、
  `ResilientDisk_Images/`、`scans/`，并做真实写入探针；不可写/位于源盘时弹窗报错且不创建；
- **开始 / 恢复上次**：都把所选数据目录通过 `--data-dir` 传给 CLI；「恢复上次」用
  `Store(paths.db_path)` 读取所选数据目录的 DB；恢复目标若是同盘卷目标（源盘）也拒绝；
- **默认镜像路径**：数据目录变化时，若镜像路径仍是自动默认值，则同步为
  `<新 data_root>\ResilientDisk_Images\rescue_<原时间戳>.img`；手工改过的路径不动；
- 纯逻辑层新增 `validate_data_dir`；`job_argv_for(..., data_dir=...)` 为可选参数，
  不传时输出与 V1.4.0 完全一致；`default_image_path`/`default_report_dir` 支持 `data_root=`。

## 二、源盘只读护栏（`resilientdisk/cli.py`）

- `main()` 对 `scan / check / bind` 的卷目标，在 `paths.ensure_writable()` **之前**取目标盘符
  （`_source_volume_letter_for_command`）；若 `--data-dir` 的根目录位于待操作源盘上（例如 H:），
  直接打印错误并返回 **2**，不创建目录/DB/日志。
- 这样既修复了 GUI 选择源盘的误操作风险，也堵住了 V1.4.0 中 `--data-dir H:\...` 可能先在
  `ensure_writable()` 阶段把目录/日志写到源盘 H: 的缺口。

## 三、H: 全量温柔抢救镜像真机实测（2026-12-17）

用户使用 **V1.4.1 测试构建**，在 GUI 点击「新建…」创建数据根目录
`D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G`，随后对 H: 执行**全量温柔抢救模式**
（GUI 温柔抢救预设：512K / timeout 3s / retries 0 / slow 1500ms / gentle / cooldown 1.5s /
rescan / inline-surgical / final-surgical / make-image）。数据根目录下程序生成
`resilientdisk.db`、`scans\1\plan.jsonl`、`ResilientDisk_Images\`、`ResilientDisk_Reports\`、`logs\`。

### 结果摘要

| 项目 | 结果 |
|---|---|
| 目标 | `\\.\H:`，TECLAST USB3.0，NTFS，31,004,295,168 B（28.9 GB） |
| 状态 | `done`，退出 0 |
| 耗时 | 427.19 s（`io_elapsed_s=412.61`，cooldown 14.58 s） |
| 计划读取 | 31,004,295,168 B |
| 实际读取 / 健康 | 31,002,464,256 B（慢块 0 B） |
| 镜像 | `ResilientDisk_Images\rescue_20261217_202058.img`，实际大小 **31,004,295,168 B**；`image_written_bytes=31,004,295,168` |
| inline 4K 找回 | **6,295,552 B**（15 次事件；inline bad 421,888 B） |
| final 4K 找回 | **356,352 B**（13 个 job 全部完成；final bad / verified bad **1,474,560 B**） |
| 深度找回合计 | **6,651,904 B**（6.34 MB；Pass 2 0 B + 定点 356,352 B + 内联 6,295,552 B） |
| 最终坏块 / 聚类 | 93 个 bad blocks / 12 个 clusters / 共 1,474,560 B；慢块 0 |
| 文件 | 映射 20 个，受影响 0 个 |
| 报告 | `ResilientDisk_Reports\scan_20261217_202139\scan-1-report.md/.json/.html` 及 CSV；`tool.version=1.4.1` |
| 日志 | `logs\resilientdisk_20261217_202139.log` |

### 掉盘 / 人工拔插恢复

- 扫描过程中 20:24:56 发生 **1 次设备掉线**：`health_offline=1`（健康检查 online 26 / offline 1），
  `ERROR_MEDIA_CHANGED(1110)` 后健康检查确认“盘符仍在但 CHECK_VERIFY 与 LBA 0 均失败”。
- 自动软复位尝试 **1 次失败**：`auto_reset_attempts=1`、`auto_reset_success=0`、
  `auto_reset_circuit_broken=1`；pnputil 返回成功但轮询先 ACCESS_DENIED 后盘符消失，降级人工拔插。
- 用户手动拔插后，20:28:49:912 人工恢复并从断点 **LBA 17006480 / offset 8,707,317,760** 继续；
  后续扫描与 final 4K 均完成，最终 `status=done`。

### 边界说明

- H: 全程只读：**未对 H: 做任何写入或新建目录测试**；`--data-dir` / GUI「新建…」的新目录创建验证是在
  D: 的 `28G` 上完成的。
- **未执行 `verify` 子命令**（DB `verify_json` 为空），因此本版**不宣称镜像完整性（SHA-256/元数据抽检）
  校验通过**；镜像文件大小/写入字节与目标一致，完成的是扫描 + inline/final 4K 回收链路。
- 本版没有改动 `scan.py`/`check.py` 的状态机；本轮掉盘、复位失败熔断、人工拔插恢复与 final 4K 均是
  V1.3.x 既有语义在 V1.4.1 上的真机表现。

## 四、测试与门禁

- 新增 `tests/test_v141_gui_data_dir.py` **10 项**（纯逻辑 + 假 app 实例，不创建 Tk 窗口；另做真实 Tk
  初始化冒烟）：旧 `job_argv_for` 形状不变、`--data-dir` 注入且 parser 接受、默认镜像/报告随根目录、
  `validate_data_dir` 拒绝空/文件/源盘且不创建、GUI「新建…」自动创建并更新输入框、`_start` 传
  `--data-dir`、源盘数据目录提前拒绝、CLI 源盘护栏在可写探针前退出 2。
- 全量：`python -m unittest discover -s tests -t tests -v` → **Ran 360 tests — OK**
  （350 + 10；日志 `tests\.tmp\full_v141_first.log`）。
- golden `tests/golden/effective_config_v134.json` **未修改**（逐字段不变，0 mismatch）。
- 测试构建提交：`c85a2e7 feat(gui): V1.4.1 test build - data root picker/new folder and source-drive guard`；
  发布提交/tag 见 `git log` / `docs/RELEASE_WORKFLOW.md`。

## 五、构建产物

构建：`build_exe.bat --skip-smoke`（onedir + `--noupx` + `--version-file version_info.txt`；
日志 `tests\.tmp\build_v141.log`）。

| 项目 | 结果 |
|---|---|
| exe | `dist\resilientdisk\resilientdisk.exe`，**2,355,134 字节**，`FileVersion/ProductVersion=1.4.1.0` |
| exe SHA256 | `F6922B0C56D75E4E9E54CE4E7E5D612FDCCC11DF6CB3CEB2068203237463DDD6` |
| onedir 目录 | `dist\resilientdisk\`，**27,869,465 字节**，**953 个文件** |
| 发布包 | `dist\resilientdisk-V1.4.1-win64.zip`，**12,031,701 字节**，**954 条目 = 953 文件 + 1 目录** |
| 发布包 SHA256 | `7524B2757B84B1EA230E17BFE9370A4C173FE0801428D1B81F8EC3AA8E1AEAC8` |

冻结版冒烟（`tests\.tmp\frozen_v141_smoke.log`，**21 项全部 PASS**）：`--version` → `ResilientDisk 1.4.1`；
`--help`、只读 `--data-dir` 下 `--version/--help` 不写；`scan --plan-only` 关键行且不建 DB；默认根目录
exe 同目录的 check 端到端 `tool.version=1.4.1`、结论健康；`scan --make-image` 写镜像到根目录；只读根目录
退出 2 提示 `--data-dir`；**CLI 源盘数据目录护栏 `scan --volume R --data-dir R:\...` 在写入前退出 2**；
zip 解压 953 文件、exe SHA 一致、`--version` 0。

## 六、兼容性

- 旧 17 个命令、旧参数、旧 DB（schema 无变更）、旧报告（字段无变更）兼容；
- `job_argv_for` 不传 `data_dir` 时输出与 V1.4.0 相同；GUI 默认行为仍是 exe 同目录 / 源码 CWD / env；
- 旧 AppData DB 不自动迁移/合并；未改 CLI 默认配置值与校验文案；
- 仍未包含（留待后续版本）：YAML/TOML/JSON 配置文件、ParameterSpec、ModeSpec/StageSpec 流水线、
  GUI 自定义预设、旧 AppData DB 自动迁移等。

## 发布后补验：`verify 1` 通过（2026-12-17 22:31，不改动发布包/旧 tag）

- 发布说明上方"未执行 `verify`"是**发布时**的历史状态；发布后已用 **V1.4.1 发布 exe**（`ResilientDisk 1.4.1`）
  对同一测试数据根目录执行：
  `resilientdisk.exe verify 1 --data-dir "D:\ResilientDisk Releases\resilientdisk-V1.4.1-win64\28G"`。
- 结果：退出码 **0**，结论 **✅ 通过**；读取镜像 `28G\ResilientDisk_Images\rescue_20261217_202058.img`
  （31,004,295,168 B，`size_matches=true`）。
  - **SHA-256**：`dbb63ee67507b0b57667567efea26a638c4b6d931175828a0c26600ae1a10f29`
  - **元数据抽检**：3 / 3 通过（BPB、$MFT、$MFTMirr）；失败 0
  - **"先判坏后找回"4K 样本**：32 / 32 通过（来自 20 个找回区间；全零 0、失败 0、warnings 空）
- 回填：`28G\resilientdisk.db` 的 `scans.verify_json`（scan #1，`ok=true`，`tool.version=1.4.1`，
  `generated_at=2026-12-17T22:31:32+08:00`，4807 字符）；同目录报告新增
  `28G\ResilientDisk_Reports\scan_20261217_202139\scan-1-verify.json`（7,994 B）与 `scan-1-verify.md`（2,949 B）；
  日志 `28G\logs\resilientdisk_20261217_223100.log`。
- 边界：`verify` 只读镜像文件，不打开物理设备；该命令向 28G **测试数据根目录**写入了 `verify_json`/报告/日志，
  未改动旧 V1.3.2 证据目录，也未改动发布 zip/exe 或 tag。`verify` 抽检通过不等于逐字节证明全部数据正确。
