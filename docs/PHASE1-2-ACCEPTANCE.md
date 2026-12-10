# 阶段一 / 阶段二 验收对照

对应《ResilientDisk 项目说明文档》第 10 节路线图。状态：✅ 已实现并有自动化测试；⚠️ 已实现但需真实设备复测；⛔ 不在本次范围。

## 阶段一：可用的只读扫描器

| 要求 | 实现 | 验证 |
|---|---|---|
| 枚举 `\\.\PhysicalDriveX`，获取容量/扇区/总线 | `winio.list_physical_disks()` → `resilientdisk devices` | ⚠️ 需要管理员权限；非管理员时给出提示（实机输出已验证提示路径） |
| 强制只读打开 | `winio.open_readonly()` 仅 `GENERIC_READ`；无写入 API | 代码路径审查；`tests/test_winio.py` 用真实 Win32 只读句柄 + 重叠 IO 读取文件验证读路径 |
| 真实扇区对齐（修复 Errno 87） | `winio.get_sector_size()` 兼容 24/32 字节 `DISK_GEOMETRY`；`Win32Reader.read_at()` 整扇区读取后切片；4K 对齐缓冲区 | `tests/test_winio.py` 布局解析、对齐边界、4K 切片；真实 G: 卷 0/1G/5G/100G 只读验证 |
| 管理员权限检测与提示 | `winio.is_admin()`；`scan` 前检查 | `tests/test_cli.py::test_06_devices_without_admin` |
| NTFS 文件→LBA 映射 | `fs/ntfs.py`：引导扇区、MFT、Runlist、$Bitmap、路径解析 | `tests/test_ntfs.py`（合成卷，含碎片文件、子目录、删除记录） |
| FAT32/exFAT 基础映射 | `fs/fat.py`：FAT 链、目录项、LFN、NoFatChain | `tests/test_fat.py`、`tests/test_exfat.py` |
| 未知文件系统降级为扇区模式 | `fs.build_file_map()` 返回空映射 + warnings | `tests/test_ntfs.py::test_unknown_signature` |
| 可调块大小/限速/超时/重试/慢块阈值 | `ScanConfig` + `resilientdisk scan` 参数 | `tests/test_scan.py`（坏块、慢块） |
| 记录健康/缓慢/不可读区域 | `bad_blocks` 表；状态 `bad`/`slow` | `tests/test_scan.py` |
| 捕获 IO 异常、设备消失、句柄失效 | `ReadError.fatal`（55/1167/1617）；`DeviceLost` | `tests/test_scan.py::test_device_lost_and_resume` |
| 保存进度，重新插拔后从断点继续 | `scans.resume_region/resume_offset` + `plan.jsonl`；`resilientdisk resume` | 同上：掉线后偏移 131072，续传后完成且无重复块 |
| 坏块/黑名单文件跳过 | `build_plan()`：完全覆盖即跳过 | `tests/test_scan.py::test_skip_and_risky` |
| 部分重叠文件标记高风险并后置 | `build_plan()` 优先级：文件 → 空闲 → 高风险 | 同上（断言首段为 file、末段为 risk） |
| 一维条带图 + 悬浮详情 | `viz.py` Canvas 条带；缩放/平移/悬停 | HTML 生成测试 + `tools/js_smoke.js` 执行渲染 |

## 阶段二：关系可视化与趋势

| 要求 | 实现 | 验证 |
|---|---|---|
| 二维文件-块关系视图 | `viz.py` 逐文件 Runlist 行 + 坏块竖带 | `tests/test_store_report.py::test_viz_html` |
| 缩放、过滤、选中高亮 | 滚轮/拖动缩放平移；点击文件行高亮并在详情栏显示 | `tools/js_smoke.js`（渲染无异常，产生绘制调用） |
| 坏块空间聚类 | `cluster.cluster_blocks(gap)` | `tests/test_cluster_trend.py` |
| 区域边界/大小/涉及文件 | `BadCluster` + `IntervalIndex` 关联 | 同上 `test_attach_files` |
| 多次扫描对比 | `trend.compare_clusters()`；`resilientdisk compare` | `tests/test_cluster_trend.py` |
| 稳定/扩大/新增相邻区域标记 | 状态：stable/grown/shrunk/shifted/new/gone | 同上 |
| 报告导出 JSON/CSV | `report.export_all()`；坏块/聚类/文件三张 CSV | `tests/test_store_report.py::test_exports` |
| Markdown 摘要（附加） | `export_markdown()` | 同上 |
| 断点/未完成扫描的可视化 | 用 `resume_region/offset` 推导已扫描与待扫描区间 | `tests/test_store_report.py::test_coverage_and_pending` |

## 端到端验证

```powershell
python -m unittest discover -s tests -t tests -v      # 99 项
python tools/demo.py                                  # 合成镜像 + 两轮扫描
node tools/js_smoke.js demo/report-scan1.html         # HTML 渲染冒烟
python tools/preview_png.py 1 --db demo/demo.db --out docs/preview.png
```

`tools/demo.py` 的两轮扫描会产生：第一轮 1 个坏块 + 1 个慢块；第二轮坏块扩大并新增一处。
`demo/trend.txt` 应显示「扩大 / 新增」对应的区域。

## 未覆盖（明确不在本次范围）

- USN 日志 / $LogFile 时间线；
- MFT 删除残留簇链与覆盖分析；
- 恢复可信度评分；
- 三维时间视图；
- Qt 桌面 GUI；
- 真实不稳定设备上的“掉盘”复测（已有真实 exFAT 卷只读读取与 16 MB 抽样扫描，但未制造掉盘）。
