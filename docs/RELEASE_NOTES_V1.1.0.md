# ResilientDisk V1.1.0

> 4K 极限定点回扫 · 坏区不再误熔断 · 盘符漂移自动纠正

本次更新来自一支濒死录音笔的完整实测（扫完 14.9 GB、途中 131 次掉盘假死）。
旧版本在这类“散点式物理坏区”上会出现 `逃逸 0 B`、`补扫找回 0 B`：连续 3 块
失败后健康检查只看 `IOCTL_STORAGE_CHECK_VERIFY`，它返回
`ERROR_ACCESS_DENIED(5)` 就被判为掉盘并熔断，逃逸与 Pass 2 从未有机会执行。

## 新增

- **`surgical` 子命令（4K 极限定点回扫）**
  - 只重读数据库里仍标记为坏块的区间，4K 一步；
  - 读出的数据写回 `.img` 的对应偏移，并把 `bad_blocks` 中已确认可读的片段裁剪掉；
  - 内部复用 `Win32Reader`（扇区对齐、4K 对齐缓冲、重叠 IO + 超时），
    不会像外部 `os.read` 脚本那样遇到 `Errno 22` 卡死；
  - 掉盘时保存游标并走软复位/人工拔插链路；重新执行同一条命令即断点续传；
  - 报告/可视化新增“定点找回（4K 手术）”统计，与 Pass 2 的“补扫找回”分开。
  ```powershell
  .\resilientdisk.exe surgical 2
  .\resilientdisk.exe surgical 2 --image D:\rescue\G.img --step 4K --timeout 3
  ```
- **`--forced-escape-step`**（默认 4M，可设 8M）：健康检查确认设备在线后，
  立即按该步长强制逃逸，不再等待 `--escape-after`。
- **`--mountvol-scrub`**：正常模式下显式执行一次 `mountvol /R` 清理幽灵盘符
  （安全模式下软复位失败时会自动执行）。
- 新表 `surgical_queue`；`device_bindings` 新增卷序列号列（旧库自动迁移）。

## 修复

- **逃逸逻辑失效 / Pass 2 没跑起来**
  - 健康检查改为三态：盘符是否在、CHECK_VERIFY 是否通过、真实读取 LBA 0 是否成功；
  - **盘符在 + LBA 0 可读 = 设备在线** → 判定严重物理坏区，不熔断，
    立刻 4MB/8MB 逃逸，区间记入 Pass 2；
  - 只有盘符消失，或 CHECK_VERIFY 与 LBA 0 全部失败才熔断；
  - 健康检查 5 秒时间节流，避免 Pass 2 的 4K 步长反复打开卷。
- **盘符漂移导致续传失败**
  - 拔插后 Windows 把 E: 改成 F: 时，`resume` / 人工重连 / 软复位重连会按
    健康插入时捕获的 InstanceID、USB 父设备、卷序列号或
    “卷标+文件系统+容量”唯一匹配重新定位设备，自动切换到新盘符并写回数据库；
  - 多候选或零命中时拒绝猜测，交回人工确认。
- **幽灵盘符**
  - 安全模式下软复位失败、转人工拔插前自动执行 `mountvol /R`（仅管理员）；
  - 只删除已不存在卷的失效挂载点，不会动现存盘符。

## 文档

- README 明确写死三条最佳实践：
  1. **不支持大容量硬盘全量镜像（>128 GB 会红色警告并默认拒绝）**；
  2. **全量镜像旨在保留底层结构属性**（原始字节布局、文件系统元数据、时间戳、碎片、坏块位置）；
  3. **绝对禁止使用扩展坞 / USB Hub**，必须直连主板后置 USB 口。

## 验证

- 自动化测试：**237 项全部通过**（186 + 新增 51）；
- onedir 构建冒烟：`--version` → `ResilientDisk 1.1.0`；`surgical --help` 正常；
  1 MiB 镜像 `scan --no-fs --max-bytes 128K` 端到端退出码 0，报告齐全；
  `surgical 1` 在无坏块时正常退出。

## 发布包

- 文件：`resilientdisk-V1.1.0-win64.zip`（23 个文件，含 `fix_drive_letter.bat` 与 exe 同级）
- SHA256：`CB456699C38E4BB28EE135A38A10F758776E95318B0AB7C64726CBA1EB3ECCEB`
- exe 版本资源：`1.1.0.0`（Company / Product：ResilientDisk）

## 已知限制

- V1.1.0 的在线判定 / 强制逃逸 / 盘符纠正由单元测试与故障注入覆盖，仍需真实
  濒死设备复测（尤其 CHECK_VERIFY 返回 ACCESS_DENIED 但 LBA 0 可读的场景）；
- `surgical` 对超大坏区是逐 4K 顺序读取，耗时较长；可用 `--max-bytes` 抽样并断点续传；
- 盘符纠正只接受唯一命中；设备同时换口导致 InstanceID 与卷序列号都改变时仍需人工确认；
- 未签名发布，SmartScreen 可能提示“未知发布者”。
