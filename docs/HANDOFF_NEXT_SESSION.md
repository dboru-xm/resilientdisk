# ResilientDisk 会话交接：V1.3.4 纯护栏 + 最小配置合并试点（无 CLI 行为变化）

> 更新时间：2026-12-17 18:30（Asia/Shanghai）
> 仓库：`D:\DeepSeek Harness工作区\ResilientDisk`
> 上一版：`v1.3.3`（check 逃逸误判修复，已推 Gitee）；本版：`v1.3.4`（annotated tag，
> 提交见 `git log -1` / `git ls-remote --tags origin`）。
> 本轮目标（已完成）：V1.3.3 check 修复复验、V1.4.0 测试护栏、effective config 字段级合并最小试点。
> **V1.3.3 check 修复仍待真机 H: 复测**；本版未跑真实设备，不宣称实盘通过。

---

## 0. 一页结论

- **V1.3.4 定位：PATCH，纯护栏 + 最小试点，无 CLI 行为变化。**
  - 不改命令分发、不拆 `cli.py`、不改 `scan.py` 健康判定/逃逸/熔断状态机、不改 GUI、
    不加 YAML（留 V1.4.0）、不改 DB schema。
- **先复验 V1.3.3 check 修复：未发现异常，未改 check/scan 代码。**
  - 在线连续坏块：合成 16 MiB 盘 2–6 MiB 坏、6–16 MiB 健康；check 默认参数 `status=done`、
    `health_online>=1`、`health_offline=0`、`healthy_bytes>8 MiB`、读取含 ≥10 MiB 健康尾部；
    `escaped_bytes` 有界；报告 `verified_bad_bytes+escaped_unverified_bytes=total_bad_bytes`，
    `bad_percent<50%`（该场景约 7.7%），结论“建议尽快备份”，不再 72% 类失真；
    说明：在线连续坏区仍走 V1.1.0 既有“强制逃逸（保守跳过）后继续读健康尾部”，不是逐块读坏区；
  - 离线：24 MiB 盘 2 MiB 后读 1110、首次健康在线随后持续离线；退出 3、DB `device_lost`、
    `escaped_bytes=0`、`bad_bytes<4 MiB`、`health_offline>=1`、`health_checks>=2`；
    报告 `complete=false`、`conclusion=无法判断`、`escaped_unverified_bytes=0`，MD 标未完整完成；
  - 三档一致：健康 / 注意（4K 慢块 0.39%）/ 建议尽快备份（单 4K 坏块）同一合成场景下
    check 报告结论与 classify_check(scan stats) 逐一相等。
- **最小试点：新增 `resilientdisk/config_merge.py`**
  - `EffectiveConfig(command, config: ScanConfig, image_enabled, image_path, final_surgical)`；
    `to_dict()` 输出 `{"command", "flags":{image_enabled,image_path,final_surgical}, "config": ScanConfig.to_dict()}`；
  - `resolve_effective_config(args, command=None)`（`command` 可为 `"scan"`/`"check"`，省略时按
    argparse Namespace 是否含 check 专属 `quick` 推断）；另有
    `resolve_scan_effective_config` / `resolve_check_effective_config`；
  - 纯数据合并，不解析 argv、不访问文件/设备/DB、不导入 cli/gui；保留 V1.0–V1.3 全部缺省联动；
  - `cli._scan_config` / `cli._check_config` 仅保留原校验与错误文案并调用该函数；
- **golden 快照：`tests/golden/effective_config_v134.json`（46,792 字节）**
  - 5 档预设 × 常见覆盖 **26 场景**：每档 base / explicit_core / image_on / explicit_plus_image
    （5×4=20）；scan 预设另加 no_image_cancel / inline_final_toggle（3×2=6）；
  - 每条含 argv、command、**33 个 ScanConfig 字段**、3 个 flags；
  - 基线在重构前由 V1.3.3 CLI 生成冻结，重构后逐字段复比 26/26 一致（0 mismatch，
    `cli_baseline_equal=True`）；后续 V1.4.0 重构必须逐字段一致；只有确认有意行为变更后才设
    `RESILIENTDISK_UPDATE_GOLDEN=1` 更新并复核 diff；
- **新增测试 12 项**：`test_v134_config_guardrails.py` 4、`test_v134_cli_smoke.py` 5、
  `test_v134_check_reverify.py` 3；全量 **328 项通过**（原 316 + 12；`tests\.tmp\full_v134.log`）；
- **版本 1.3.4**：`__version__` / `pyproject.toml` / `version_info.txt` `(1,3,4,0)` /
  `1.3.4.0` 与版本断言测试同步；
- **构建/冒烟**：`build_exe.bat --skip-smoke`（日志 `tests\.tmp\build_v134.log`）；
  exe **2,311,802 字节** SHA256
  `7B5CA07CE67D0167400859DB7960AB7EA1B278710A3A1F8AC7260ECE2FE605B3`；
  onedir **27,818,396 字节 / 953 文件**；zip `dist\resilientdisk-V1.3.4-win64.zip`
  **11,984,330 字节 / 954 条目 = 953 文件 + 1 目录**，SHA256
  `321A5E7E1274F73B74D9D0E5C95A4D1DD2D4B0710FB52D15C33FAA0B4337EA09`；
  冻结版 `--version`→`ResilientDisk 1.3.4`、help 退出 0、PE 1.3.4.0；合成 2 MiB check 健康 /
  `scan --gentle --final-surgical` 正常；zip 解压 953 文件、exe SHA 一致；未污染 dist（无 logs/db）；
- 已按 `docs/RELEASE_WORKFLOW.md` 提交、打 annotated tag `v1.3.4`、推送 `master` 与
  `refs/tags/v1.3.4`；旧 tag 指向未动；Gitee Release 页/附件由用户确认上传。

---

## 1. 本版改动索引

- 代码：
  - 新增 `resilientdisk/config_merge.py`（纯函数合并，最小试点）；
  - `resilientdisk/cli.py`：import `config_merge`；`_scan_config` / `_check_config` 的合并体替换为
    `config_merge.resolve_effective_config(..., command=...).config`，校验/错误文案未动；
  - 版本号：`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`；
  - **未改** `scan.py` / `check.py` / `readers.py` / `eventlog.py` / GUI / DB schema；
- 测试：
  - `tests/test_v134_config_guardrails.py`（4）：golden 比对与覆盖矩阵、CLI wrappers 与 resolver
    逐字段一致、显式覆盖/`--no-image` 默认具体断言、command 推断/未知 command；
  - `tests/test_v134_cli_smoke.py`（5）：`--version`、5 个子命令 `--help`、`scan --plan-only`
    6 条关键行且不建 DB、check 合成镜像三档（健康/注意/备份）、报告文件名与 JSON 关键字段；
  - `tests/test_v134_check_reverify.py`（3）：在线坏区后继续读健康尾部且不报 72% 类失真、
    离线熔断报告未完成、check 与 scan 三档结论一致；
  - `tests/golden/effective_config_v134.json`（26 entries，46,792 字节）；
  - `tests/test_v110_features.py::TestVersion` 版本断言 1.3.4；
- 文档：`README.md`、`docs/DEVLOG.md` 3.20、`PROGRESS.md` 零补四、
  `docs/RELEASE_NOTES_V1.3.4.md`、`AGENTS.md`、`docs/RELEASE_WORKFLOW.md`、本交接文件。

## 2. 快速核对命令

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git log --oneline -4
git status --short
python -m unittest discover -s tests -t tests -v
Select-String tests\.tmp\full_v134.log -Pattern '^Ran |^OK$|^FAILED'
python -c "import json; d=json.load(open(r'tests\golden\effective_config_v134.json',encoding='utf-8')); print(d['scenario_count'], len(d['entries'][0]['effective']['config']))"
.\dist\resilientdisk\resilientdisk.exe --version
Get-FileHash dist\resilientdisk-V1.3.4-win64.zip -Algorithm SHA256
# 旧真机证据（只读，勿覆盖/移动）：
Test-Path "D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\logs\resilientdisk_20261216_152910.log"
```

## 3. 下一会话方向（V1.4.0 工程易用化重构）

- V1.3.4 已把“CLI 显式 > 预设 > 内置默认”字段级合并抽到 `config_merge.resolve_effective_config`；
  V1.4.0 可在此之上做工程易用化重构（例如拆 `cli.py`、YAML 配置等），但：
  - 必须保持 26 场景 golden 逐字段一致，除非确认有意行为变更并同步更新 golden/文档；
  - 必须保持 CLI 行为冒烟（版本/help/plan-only 关键行/check 三档/报告文件名与 JSON 字段）；
  - 必须保持 check 复验护栏：在线继续、离线熔断、三档与 scan 一致；
- V1.3.3/V1.3.4 真机复测仍待用户确认设备状态后进行，使用新目录/新 DB/新日志/新报告，
  不要覆盖 `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\` 等旧证据；
  真机结果回填 `PROGRESS.md` / `README.md` 后再更新“待真机复测”状态；
- 旧 V1.3.2 真机 bug 现场（H: check #9 scan #9，22.3GB 未验证尾部）证据路径保持在
  `D:\ResilientDisk Releases\resilientdisk-V1.3.2-win64\`，详见 `docs/DEVLOG.md` 3.19 与
  `PROGRESS.md` 零补三；V1.3.3 修复见 DEVLOG 3.19，V1.3.4 复验/护栏见 DEVLOG 3.20。

## 4. 约束 / 项目规则

- 先读 `AGENTS.md`（当前版本 V1.3.4、测试 328、标签流程）；硬规则：绝不写源设备、只读源盘；
  修改底层 IO 不动 `fs/`；精确 vs 推断分开；`PROGRESS.md` 同步；发布按 `docs/RELEASE_WORKFLOW.md`；
- SQLite 行是 `sqlite3.Row`，只有下标，没有 `.get()`；
- V1.3.4 无行为变更：后续重构不要顺手改 CLI 默认值/校验文案/报告 JSON 字段；
- 不联网、不常驻、不开机自启；源设备仍只请求 `GENERIC_READ`（健康检查 IOCTL 优先 `GENERIC_READ`，
  被拒后才用 `access=0` 只读查询；LBA 0 用 `GENERIC_READ`）。
