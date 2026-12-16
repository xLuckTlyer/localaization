# S6 发布维护（Release & Maintenance）

> 一句话：有真实 candidate/release 目标时，按发布门禁把测试包转成候选/正式发布；游戏更新后只处理差异，不重跑全量。

> 适用条件：发布门禁、候选记录、校验码和目录登记只对真实 candidate/release 项目生效；本地私人粗稿/无发布目标项目跳过发布动作，但「游戏更新后只处理差异」的维护规则始终适用。

## 这一阶段做什么

- 发生了什么：S5 验收通过的包（如有）进入发布流程；游戏本体更新时进入维护循环。
- 影响什么：门禁证据决定能不能发布；差异更新决定维护成本。
- 现在做什么：真实发布项目走补丁与说明 → 校验码 → 用户确认发布；所有项目在游戏更新后走差异流程。本地私人项目跳过发布步骤。

## 输入与输出

输入：

- S5 验收证据（及需要发布时的测试包）。
- 发布材料：包体、`PATCH_INFO.txt`、目录行、公告草稿。

输出：

- 候选包（`candidate-N`）或正式发布（`release`）：zip + `.sha256`（仅真实发布目标）。
- 门禁记录（`../RELEASE_GATE_CONTRACT.md` 规定的最小字段，放所属项目目录内 `<项目名>/package_docs/`；`03_Release_Packages/` 只存在于 main 工位、只放共享件）。
- `catalog.csv` 更新；发布消息含包名与校验码（仅真实发布目标）。

## 使用者介入点

- 确认是否发布/candidate（仅真实发布目标）：candidate 需门禁证据齐备并由用户/维护者接受候选状态；release 必须用户/维护者接受。本地私人项目无此项。

## 标准步骤（checklist）

发布步骤（仅真实 candidate/release 目标；本地私人项目跳过第 1-5 步，直接看「游戏更新后只处理差异」）：

1. 门禁：按 `../RELEASE_GATE_CONTRACT.md` 填写候选记录；candidate 标准 = `PATCH_INFO.txt` 在 zip 根 + `Test-ReleasePackage.ps1` 无错误 + SHA256 存在 + 已知警告已写明 + 差异包有 pristine 基线证明 + 用户/维护者接受候选状态。
2. 包体与说明：按 `../../../03_Release_Packages/README.md` 的包形状与命名（overlay 包、无外层文件夹壳、只装本地化所需文件）。命名示例：`<GameSlug>_zh-Hans_patch_<YYYY-MM-DD>_<candidate-N|release|test>.zip`。
3. 校验：用 `New-ReleasePackage.ps1` 生成并核对 `.sha256`。
4. 登记：更新 `catalog.csv`；发布消息包含包名与校验码。
5. 发布后维护：反馈、已知问题、hotfix 计划进入 `post_release/`。

## 游戏更新后只处理差异（硬规则）

游戏本体更新后，不重跑全量流程：

1. 重新盘点差异：对比新旧文本单元（文本单元 diff），列出新增/变更/删除。
2. 只翻译新增与变更部分；删除的按项目约定处理。
3. 重建：只重新构建受影响的包与文件。
4. 回归测试：只对差异覆盖的文本/界面做回归；差异包必须附 pristine 基线证明「应用差异可重建候选」。
5. 门禁与发布照常走本阶段标准步骤（仅真实 candidate/release 目标；本地私人项目跳过门禁与发布，只更新验证副本）。

经验上更新涉及的全量文本比例通常远小于 100%，差异流程能省掉绝大部分重复翻译与回归成本；该判断以实际 diff 结果为准。

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。本阶段条目：

- `Test-ReleasePackage.ps1`、`New-ReleasePackage.ps1`：包校验与生成。
- `Get-SteamStoreInfo.ps1`：Steam 商店元数据快照，填 `PATCH_INFO.txt` 参考。
- `Test-GitSafety.ps1`：发布相关分支/提交操作时。

## 相关专项文档

- `../RELEASE_GATE_CONTRACT.md`：唯一发布门禁合同。
- `../../../03_Release_Packages/README.md`：发布工作区布局、包形状、目录与模板。
- `../PROJECT_EXPERIENCE_RULES_ZH.md`：维护期经验（hotfix、更新差异）。

## 恢复与常见问题

- 门禁证据缺失：不发布，补齐证据再走。
- 更新后全量重跑：违反差异规则；回到「只处理差异」清单。
- 常见误区：把测试包当发布包；发布消息漏校验码；候选证据不落盘。
