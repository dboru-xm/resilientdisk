# ResilientDisk 进度

> 更新时间：2026-12-11
> 版本：**V1.0.0**
> 代码位置：`D:\DeepSeek Harness工作区\ResilientDisk`
> 结论：V1.0 封板。旧项目 `DiskScope/` 已迁移并改名；V1.0 修复了目标机日志暴露的
> 4 个问题，完成 onedir 打包与 SmartScreen 降误报优化，171 项测试通过。

## 一、状态总览

| 项目 | 状态 |
|---|---|
| 阶段一：只读扫描器（枚举/映射/扫描/续传/文件跳过） | ✅ 完成 |
| 阶段二：二维视图、坏块聚类、趋势、JSON/CSV/MD/HTML | ✅ 完成 |
| 假死挂载熔断 + 第二轮 4K 补扫 | ✅ 完成 |
| 健康插入捕获 InstanceID + pnputil 软复位 | ✅ 完成 |
| 复位后 0.5s 轮询探测（`--reset-wait` 15s） | ✅ 完成 |
| 结构化运行日志 `logs/resilientdisk_*.log` | ✅ 完成 |
| **V1.0 修复 1**：ACCESS_DENIED 时 `mountvol /D` + 5s 快速降级 | ✅ 完成 |
| **V1.0 修复 2**：冷却时间不计入耗时/吞吐；gentle 慢块阈值 1500ms | ✅ 完成 |
| **V1.0 修复 3**：人工拔插 10 分钟超时（`--manual-wait`） | ✅ 完成 |
| **V1.0 修复 4**：exFAT 长文件名按字符数截断 | ✅ 完成 |
| V1.0 迁移：`DiskScope/` → `ResilientDisk/` + 全局改名 | ✅ 完成 |
| onedir 打包 + `--noupx` + PE 版本资源 | ✅ 完成（`dist\resilientdisk\resilientdisk.exe`） |
| SmartScreen 说明 + SignPath OSS 占位工作流 | ✅ 完成（签名待审核） |
| 自动化测试 | ✅ **171 项通过** |
| 本地 Git 初始化 / commit | ⏳ 见第七节（本机无 git 可执行文件） |

## 二、目标机日志（`resilientdisk_20261210_023224.log`）暴露的问题

现场：aigo R3366 FAT32 录音笔（E:，16 GB），极限温柔模式 + 镜像；
扫描到约 779 MB 时掉盘，随后 4 次软复位全部在 15 秒内报
`ERROR_ACCESS_DENIED(5)`，最终 `slow_bytes=880 MB / healthy=1.6 MB`、
`speed≈0`，整盘几乎全被标成慢块。

### 修复 1：pnputil 探测死循环 → mountvol + 5 秒快速降级

日志证据：`pnputil` 返回 0 且输出“已成功重启设备”，但探测 31 次全是
`winerror=5 ERROR_ACCESS_DENIED`，每次都要耗满 15 秒，4 次共白等约 60 秒。

实现（`resilientdisk/reset.py`）：

- 新增 `mountvol_dismount(drive)`：执行 `mountvol <盘符>: /D`，只删除旧挂载点，
  **不写设备数据**；仅卷目标可用，需要管理员；
- `soft_reset()` 的轮询回调里统计连续 `ERROR_ACCESS_DENIED`：
  达到 2 次即执行一次 `mountvol`，记录 `[RESET_MOUNTVOL]`；
- mountvol 之后只再给 **5 秒**（`_MOUNTVOL_GRACE_S`），仍不可访问立即返回失败，
  由 CLI 降级人工拔插，不再等满 `--reset-wait`；
- `wait_until_ready()` 支持 `on_poll` 返回 `False` 提前结束；
- `[RESET_FAIL]` 会写明 `mountvol` 是否成功、最后 WinError 与探测方式。

### 修复 2：冷却时间污染统计 → 单独记账并从耗时/吞吐扣除

问题：`--gentle` 的 1.5s 冷却被算进整轮 `elapsed_s`，平均速度被拖低；
同时普通模式 300ms 的慢块阈值对濒死设备过于激进（该日志中 477ms 的读取是设备
真实慢速，不是冷却），导致 `slow_bytes` 淹没统计。

实现（`resilientdisk/scan.py`、`resilientdisk/cli.py`）：

- `ScanEngine` 新增 `_cooldown_total_s`，`_cooldown()` 精确累计冷却时间；
- 新增 `_io_elapsed()`：`elapsed_s` 仍是墙钟，新增 `io_elapsed_s = elapsed - cooldown_s`；
  `rate_bps` 与 ETA 只用 `io_elapsed_s`；checkpoint / 第二轮补扫同样处理；
- `_read_block()` 的 `duration_ms` 只覆盖 `read_at()`，并在代码注释中固定这一约束；
- `--gentle` / `--make-image` 若未显式 `--slow-ms`，默认慢块阈值 **1500ms**
  （普通模式仍是 300ms）；显式 `--slow-ms` 始终优先；
- `[SCAN]` 日志继续输出 `slow_ms`，`[END]` 输出 `cooldown_s`。

### 修复 3：挂机空等保护 → 人工拔插 10 分钟超时

问题：掉盘后 `input()` 永久阻塞，挂机时程序整夜卡住。

实现（`resilientdisk/cli.py`）：

- `_read_line_with_timeout()`：后台 daemon 线程读取一行，主线程带超时等待；
- `_device_lost_prompt()` 默认 `timeout_s=600`，超时打印提示、写
  `[TIMEOUT]` 日志并返回 False；
- `--manual-wait`（scan / resume，默认 600，0=永久等待）可调；
- 超时后沿用掉盘路径：引擎已保存断点 → 生成部分报告 → 退出码 3，提示 `resume`。

### 修复 4：exFAT 长文件名截断

根因：exFAT Stream Extension 的 `NameLength`（字节 3）单位是 **UTF-16 字符数**，
旧代码按“字节数 ÷ 2”截断，导致文件名最多保留一半（13~14 字符）。

实现（`resilientdisk/fs/fat.py`、`resilientdisk/synth.py`）：

- 先把所有 `0xC1` FileName 项的字节拼完整，再一次性 UTF-16 解码（避免跨条目代理对）；
- 按 `name_len`（字符数）截断，再按 NUL 截断；
- `synth.build_exfat_image()` 修正为规范写法：`NameLength` 写字符数，
  支持 >15 字符时拆成多个 FileName 项，`SecondaryCount` 正确；
- 合成镜像新增 31 字符文件名 `LONG_FILENAME_20260818_DEMO.TXT` 作为回归样本。

## 三、V1.0 迁移与改名

- 新目录：`D:\DeepSeek Harness工作区\ResilientDisk`；
- 包目录 `diskscope/` → `resilientdisk/`；入口 `run_diskscope.py` →
  `run_resilientdisk.py`；
- 全局替换 `diskscope`→`resilientdisk`、`DiskScope`→`ResilientDisk`、
  `DISKSCOPE_*` 环境变量→`RESILIENTDISK_*`；版本号从 0.4.3 → **1.0.0**；
- 已排除：`build/`、`build_broken*/`、`dist/`、`demo/`、`tests/.tmp/`、
  `__pycache__/`、`.venv*`、旧 `logs/`、`DiskScope_Reports/`、`DiskScope_Images/`；
- `vendor/` 仅作为本地构建依赖复制（`.gitignore` 已排除，不提交）。

## 四、验证

- 新增 `tests/test_v1_fixes.py`（15 项）：
  mountvol dry-run/权限/参数、ACCESS_DENIED 快速降级、mountvol 只执行一次、
  降级后成功、非 AD 不触发 mountvol、冷却记账、gentle 慢块阈值、
  人工等待超时/重试/退出、`--manual-wait` 解析；
- `tests/test_exfat.py` 新增长文件名回归；
- **171 项全部通过**：`python -m unittest discover -s tests -t tests -v`。

## 五、构建与 SmartScreen 优化

构建脚本 `build_exe.bat` 已改为：

| 项 | V0.4.x | V1.0 |
|---|---|---|
| 打包模式 | `--onefile`（自解压到 `%TEMP%`） | **`--onedir`**（无自解压） |
| UPX | 未显式禁用 | **`--noupx`** |
| PE 版本资源 | 无 | **`version_info.txt`**（CompanyName/ProductName/FileDescription/FileVersion/LegalCopyright） |
| 产物 | `dist\diskscope.exe` | `dist\resilientdisk\resilientdisk.exe`（整目录分发） |

构建结果（2026-12-11）：

- 产物：`dist\resilientdisk\resilientdisk.exe`，**2,078,889 字节**；
- 整目录：**19,614,239 字节**（含 Python 运行时与依赖）；
- SHA256：`7765355618F0D27B4DE140B63B6E7DBB0221E54C591EE90DDC742A0A6E864D69`；
- `--version` → `ResilientDisk 1.0.0`；
- PE 元信息核对：`CompanyName=ResilientDisk`、`ProductName=ResilientDisk`、
  `FileDescription=Read-only disk imaging tool for failing drives`、
  `FileVersion=1.0.0.0`、`LegalCopyright=Copyright (c) 2026 ... MIT License.`；
- 冻结版冒烟：`scan --image ...` 退出码 0；日志写入 exe 同目录 `logs\`，
  `version=1.0.0 frozen=true`，正常扫描仍只有 4 行。

Defender（本机 `MpCmdRun.exe -Scan -ScanType 3`，非管理员）：

| 目标 | 结果 |
|---|---|
| 旧 onefile `DiskScope\dist\diskscope.exe`（v0.4.3） | `found no threats` |
| 新 onedir 目录 `dist\resilientdisk\`（v1.0.0） | `found no threats` |

本机两种构建都未被 Defender 标记；onedir/无 UPX/版本资源主要降低**其他机器**上的
启发式与 SmartScreen 误报概率，无法在本地完全复现 SmartScreen 云端判定。

## 六、签名准备（零成本路径）

- README 新增 `About SmartScreen Warning`，明确“未签名、未知发布者”的提示与
  “More info → Run anyway”操作；
- 新增 `.github/workflows/release-signing.yml`：SignPath OSS 占位工作流，
  `if: false` 禁用，注释说明启用前置条件；
- **`[PENDING] SignPath OSS application — requires public repo URL, MIT license,
  and CI-built artifact. Submit after Gitee repo goes live.`**
- 注意：SignPath 的官方 GitHub Action 需要 GitHub Actions；若主仓库继续放 Gitee，
  需在 GitHub 建只读镜像并在镜像上跑签名工作流，或改用 `.gitee/workflows` + 自托管
  runner。占位文件按 GitHub Action 形式编写，审核通过后再决定镜像方案。
- 待仓库公开后：提交 SignPath OSS 申请 → 审核通过后删除 `if: false`、
  配置 `SIGNPATH_*` secrets、改为 tag 触发。

## 七、本地 Git

本机环境**没有安装 git**（`git`/`where git` 均不可用，常见安装路径也未找到），
因此无法在本会话内执行 `git init` / `commit`。仓库已按可提交状态整理：
`.gitignore` 覆盖 `logs/`、`ResilientDisk_Reports/`、`ResilientDisk_Images/`、
`dist/`、`build/`、`vendor/`、`tests/.tmp/`、`*.db`、`*.img`、`*.log`、`*.zip`。

在有 Git 的终端执行：

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"
git init
git remote add origin https://gitee.com/dboru/resilientdisk.git
git add .
git commit -m "feat: V1.0 release of ResilientDisk - a read-only gentle imaging tool"
git branch -M main
git push -u origin main
```

## 八、已知限制 / 下一步

1. 真实濒死设备上仍需复测 V1.0 的快速降级与 10 分钟超时；
2. 软复位受 Windows 物理限制，不保证成功；盘符可能被重分配；
3. 4Kn 设备、真实 USB 3.x/UASP 场景未实机验证；
4. 阶段三（覆盖分析、USN 时间线、可信度评分、三维视图）未开始；
5. SignPath OSS 审核与首次签名发布；
6. 后续可考虑：镜像压缩/分卷、GUI、更多文件系统。
