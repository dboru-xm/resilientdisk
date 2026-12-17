# ResilientDisk 版本标签与发布流程

> 生效日期：2026-12-15。适用于本仓库所有后续版本（自 `v1.3.2` 起执行）。
> 一句话：**每个交付出去的包 = 一个独立、不可变、立刻推送的 annotated tag；想“合并小版本”只在 Release 说明/展示层合并，不改写已推送的 tag。**

## 1. 核心规则

1. **已推送到远端的版本 tag 视为只读**：不改指向（不 `git tag -f`）、不删除、不重命名、不 force-push 覆盖。
   理由：tag 是那个版本 exe / zip 对应的唯一源码快照；zip 的 SHA256、报告、日志、问题复盘都靠它对应。
2. **每个交付的包都打新 tag 并立即推送**：`v1.3.2`、`v1.3.3`…… 一个版本号只对应一个源码快照。不要复用旧版本号。
3. **还没交付的本地试验可以合并**：未打 tag / 未交付的本地提交可以 squash、amend；一旦 tag 已经推到 Gitee，
   就不再做历史改写，后续修复走新的 patch tag。
4. **“合并小版本”只在展示层做**：Gitee 的 Release / 发行说明可以只在重要节点发一篇，把若干小版本的变化汇总；
   或把中间的 tag 标为 pre-release。**底层 tag 全部保留**，源码永远可按版本找到。
5. 标签用 annotated tag：`git tag -a vX.Y.Z -m "ResilientDisk X.Y.Z"`。
6. 版本号三处必须同步：`resilientdisk/__init__.py`、`pyproject.toml`、`version_info.txt`（PE 资源 `X.Y.Z.0`），
   并同步版本断言测试（`tests/test_v110_features.py::TestVersion`）。
7. 发布 zip 不提交到 Git（`dist/` 不进版本库）；把它作为 Gitee Release 附件上传，同时在 `PROGRESS.md` / Release Notes
   记录大小与 SHA256。本地 `D:\ResilientDisk Releases\` 保留每个已发布 zip/解压目录。
8. Git 历史不改写：`master` 正常快进推送；不强制推送远端分支。

## 2. 每个版本的标准流程

```powershell
cd "D:\DeepSeek Harness工作区\ResilientDisk"

# 1) 改代码 / 补测试 / 同步文档与版本号
git status --short
python -m unittest discover -s tests -t tests -v *> tests\.tmp\full_vX.log
Select-String tests\.tmp\full_vX.log -Pattern '^Ran |^OK|^FAILED'

# 2) 构建 + 冻结版冒烟（--version / help / 合成镜像）
cmd /c "build_exe.bat --skip-smoke"
.\dist\resilientdisk\resilientdisk.exe --version
# 资产在 dist\resilientdisk\，用 Compress-Archive 生成 dist\resilientdisk-VX.Y.Z-win64.zip
# 记录 zip 与 exe 的 SHA256，更新 PROGRESS.md / docs\RELEASE_NOTES_VX.Y.Z.md

# 3) 提交 → 打 annotated tag → 立即推送
git add -A
git commit -m "release: VX.Y.Z - <摘要>"
git tag -a vX.Y.Z -m "ResilientDisk X.Y.Z"
git push origin master
git push origin refs/tags/vX.Y.Z

# 4) 验证远端引用已存在
git ls-remote --heads --tags origin
```

- 只有在全量测试通过、重新打包完成、docs 与 SHA256 回填之后才打 tag / 推送。
- 推送后由用户在 Gitee 创建对应 Release 并上传 zip；之后再有问题就是**新版本**，不回改旧 tag。
- 如果发现 tag 遗漏推送（例如本地有、远端没有），单独 `git push origin refs/tags/vX.Y.Z` 补齐，不改其指向。
- 如果推送失败：先检查远端；**不要**为了重推而删除/重建已存在的远端 tag；不要 force push。

## 3. 历史记录（不可变）

| tag | 提交 | 状态 | 说明 |
|---|---|---|---|
| `v1.0.0` | `cf32ed5` | 已推送 | 最初版本 |
| `v1.0.1` | `d111d52` | 已推送 | 软复位熔断 / 幽灵盘符修复 |
| `v1.2.0` | `63d4860` | 已推送 | inline surgical / verify / 三类找回 |
| `v1.3.0` | `103628a` | 已补推（2026-12-15） | check / 5 档预设 / resume latest / Tk GUI |
| `v1.3.1` | `dc74d9b` | 已推送（2026-12-15） | 两段式 4K 回收 + WinError 归一化 |
| `v1.3.2` | 643b683（tag 对象 `3854c51`） | 已推送（2026-12-16） | 健康检查诊断、access=0 CHECK_VERIFY 回退、离线复测、inline 节流 |
| `v1.3.3` | 0a4e63b（tag 对象 `622b50c`） | 已推送（2026-12-16） | check 逃逸节流误判修复、跨阈值必检、退出前最终健康确认、1110 诊断、体检报告已验证/未验证口径 |
| `v1.3.4` | 见 `git log -1` / `git ls-remote --tags origin` | 已推送（2026-12-17） | 纯护栏 + 最小试点（config_merge、golden 26 场景、CLI 冒烟、check 复验；无 CLI 行为变化） |
| `v1.4.0` | 见 `git log -1` / `git ls-remote --tags origin` | 本版发布 | 可携带数据根目录（PathResolver）+ CLI 结构最小拆分；仅新增此 tag，旧 tag 不动 |
| `v1.4.1` | 见 `git log -1` / `git ls-remote --tags origin` | 本版发布 | GUI 数据根目录选择/新建 + 源盘护栏；H: 全量温柔抢救镜像真机完成（verify 未执行）；仅新增此 tag，旧 tag 不动 |
| `v1.5.0` | 见 `git log -1` / `git ls-remote --tags origin` | 本版发布 | P2：ParameterSpec 参数目录 + 可选 JSON 配置 + custom_presets/extends + `--preset`；V1.5 配置合并 golden 27 场景；含 V1.4.1 verify 1 补验记录；仅新增此 tag，旧 tag 不动 |

> 注：`docs/HANDOFF_NEXT_SESSION.md`、`PROGRESS.md` 仅记录交接与进度；标签的权威指向以 `git ls-remote --tags origin` 为准。

## 4. 版本号约定

- `v1.3.x` 为 V1.3.0 发布线的补丁版本（修 bug、补诊断、补保护逻辑，不破坏 CLI/DB 兼容）；
- 新功能或行为大改升 minor；破坏兼容需更大的版本号并在 Release Notes 明确；
- 版本号不复用、不回退；`__version__` 与 tag 去掉前缀 `v` 后一致。
