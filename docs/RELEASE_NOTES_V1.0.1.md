# ResilientDisk V1.0.1

**真实濒死录音笔实测后的收尾修复版。**

V1.0.0 在一支 aigo R3366 录音笔（FAT32，14.9 GiB）上完成了一次 4 小时 02 分的极限挂机实测：
读取 3.44 GB 后设备彻底挂死，`[LOST]` 熔断 **131 次**、软复位 **131 次 / 0 次成功**，
最终靠 **130 次物理拔插** 才把数据一点点抢出来。完整复盘见仓库
`docs/FIELD-TEST-2026-12-11.md`。

基于这次实测，V1.0.1 做了 5 处修复/防呆：

## 修复

- **软复位失败 1 次即熔断**：新增 `--reset-fail-limit`（默认 1），
  第一次软复位失败后本次运行不再自动复位，后续掉盘直接转人工拔插；
  统计新增 `auto_reset_skipped` / `auto_reset_circuit_broken`。
- **默认关闭 `mountvol /D`**：它只会删除挂载点、把“假死”变成“盘符消失”
  （探测从 `ACCESS_DENIED(5)` 变为 `FILE_NOT_FOUND(2)`），对濒死设备没有收益。
  需要时用 `--mountvol-reset` 显式开启。
- **人工拔插提示加入【磁盘管理】说明**：拔插后没有自动分配盘符时，
  明确告诉用户去“磁盘管理 → 更改驱动器号和路径”手动分配，再按 Enter。

## 防呆

- **大容量目标警告**：目标容量 >128 GB 时红色提示“全量镜像可能耗时极长且撑满目标盘”，
  交互式询问 Y/N；非交互环境默认拒绝，`--allow-large` 放行。
- **镜像空间严格预检**：目标剩余空间 < 镜像大小 + 64 MiB 直接拒绝，不再创建半截镜像。

## 文档

- `README.md` 重构为面向用户的指南：明确定位（小容量、易假死的移动存储：
  TF 卡 / 录音笔 / 运动相机）、全量镜像的原始数据价值（时间戳 + 底层文件系统结构）、
  以及“直连主板后置 USB、禁用扩展坞/Hub”的最佳实践。
- 开发日志、底层 API 踩坑、软复位原理移入 `docs/DEVLOG.md`。
- 全部 Markdown 文档完成绝对路径/本地信息脱敏。
- README 术语按 Gitee 内容安全要求做中性化处理：设备类型、分析目的与安全声明均改用
  中性表述，避免机器误判。

## 新增：幽灵盘符一键修复

极端情况下（设备反复假死、盘符被强制卸载后），Windows 可能保留失效的挂载点/自动挂载缓存：
设备管理器能看到、磁盘管理能看到，但“此电脑”始终没有盘符。

发布包内新增 **`fix_drive_letter.bat`**（与 `resilientdisk.exe` 同级）：

- 自动检查管理员权限，非管理员会提示“右键 → 以管理员身份运行”；
- 执行 `mountvol /R` 清理失效卷挂载点；
- 执行 `diskpart` 的 `automount disable → automount scrub → automount enable` 清理自动挂载缓存；
- 完成后提示拔下重插，仍无盘符则引导去设备管理器“显示隐藏的设备”卸载灰色项。

软复位彻底失败、降级人工拔插时，终端也会用绿色提示引导用户运行该脚本。
脚本只清挂载点/缓存，不格式化、不写源设备数据。

## 质量

- 自动化测试：**186 项全部通过**（V1.0.0 的 171 + 新增 15）；
- 构建：`dist\resilientdisk\`（onedir，`--noupx`，PE `FileVersion=1.0.1.0`）；
- 发布包：`resilientdisk-V1.0.1-win64.zip`（含 `fix_drive_letter.bat`）；
- SHA256：`0A20640612436B34DB14B684CA6D0817DF349DF0454FB076463C585BE98983F8`。

## 使用

```powershell
# 解压后（管理员 PowerShell）
.\resilientdisk.exe doctor
.\resilientdisk.exe scan --volume G --plan-only
.\resilientdisk.exe scan --volume G --make-image D:\rescue\G.img
.\resilientdisk.exe resume 1
```

> 仅支持 Windows 10/11；只读访问源设备；未签名，SmartScreen 提示时选择
> “更多信息 → 仍要运行”。请使用可牺牲的故障设备进行测试。
