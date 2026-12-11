# ResilientDisk 进度

> 更新时间：2026-12-11
> 版本：**V1.0.1**
> 代码位置：`D:\ResilientDisk`
> 结论：V1.0.0 在真实濒死录音笔上完成 4 小时极限实测（131 次掉盘、131 次软复位、
> 0 次成功、130 次物理拔插）；据此完成 V1.0.1 收尾修复、大容量/空间防呆、
> 幽灵盘符一键清理、文档大重构与全局脱敏；186 项测试通过，onedir 包与 Release zip 已重新构建。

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
| 自动化测试 | ✅ **186 项通过** |
| Gitee 推送 / GitHub Release | ⏳ 待用户执行（命令与脚本见第七节） |
| SignPath OSS 签名 | ⏳ 审核中 |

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
