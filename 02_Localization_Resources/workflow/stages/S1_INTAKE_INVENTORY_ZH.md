# S1 接入盘点（Intake & Inventory）

> 一句话：新项目进来先摸清家底——什么引擎、文本在哪里、资源长什么样、上哪个平台协作——把入口文档立起来，后面五个阶段才有依据。

> 适用条件：所有新接入/接管项目，包括本地私人、无 ParaTranz、无发布目标的项目。协作平台可以写 `none/local-only`，不强制全六阶段（六阶段适用条件见 `../README.md`）。

## 这一阶段做什么

- 发生了什么：项目第一次接入时，先做「接入盘点清单」，再基于入口模板建立项目 README / run state。
- 影响什么：引擎类型决定 S2 提取路线（Ren'Py TL / Unity 本地化表 / 源码内嵌 / 漫画 OCR），文本位置决定 S4 写回方式，字体覆盖决定本作能否验收，属于定义性门槛：现字符集无 CJK 且无可用回退时，先落字体注入方案，再谈产能。
- 现在做什么：用户给出游戏目录与目标后，按下方清单逐项确认，把结论写进项目入口文档。

## 输入与输出

输入：

- 游戏目录（本地副本或安装目录）。
- 目标：目标语言、发布形态（补丁包 / 替换包 / 漫画页 / 内部测试 / 本地私人粗稿）、协作平台（ParaTranz、其它平台或 `none/local-only`）。
- 模板：仓库根 `../../../PROJECT_ONBOARDING_TEMPLATE.md`（游戏项目入口）；漫画项目用 `../../comics/COMIC_PROJECT_TEMPLATE.md`。

输出：

- 项目 README / run state：基于入口模板填写的身份、路径、命令配方（项目目录约定 worktree 根级 `<项目名>/`，拍平后形态；见 `../WORKTREE_BRANCH_GOVERNANCE.md`）。
- 六阶段适用条件：记录协作方式（`platform | local-only`）与交付形态（`private-draft | local-patch | release`），写明跳过哪些阶段动作；这是项目入口的一段说明，不是状态机或中央字段。
- 接入盘点清单结论：引擎、版本、文本位置、字体资源、协作平台五项齐备。
- local-only 约定：canonical local-only root 登记（见 `../CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md`）。

## 使用者介入点

- 提供游戏目录与目标（必须，AI 无法替代）。
- 确认协作平台与账号归属；在线写操作授权到 S3 才需要；本地私人项目确认跳过平台即可。
- 引擎类型、版本、文本来源等事实以文件和工具证据为准（版本文件、启动日志、解包/只读勘察）；用户确认目标、范围与取舍。无法核实时标注「未知/推断」并列出确认动作，不臆造。
- 云 OCR/MT/模型调用：首次、新 provider、敏感素材外发或超出项目已明确授权范围时确认；项目入口已记录 provider、范围和数据边界时，范围内连续执行，不逐批询问。

## 标准步骤（checklist）

开工前先核对 checkout 与 dirty 来源：`git status -sb`。不要求工作区 clean；dirty 项必须能说明来源与归属（当前工作单元、他人改动或 ignored 产物），来源不清时先停下核对。

### 接入盘点清单

1. 引擎类型：Ren'Py / Unity / Godot / 其它（含自制引擎、漫画项目）。
2. 引擎版本：读版本文件或启动日志；决定 TL 机制可用范围与脚本语法。
3. 文本位置：
   - TL 机制覆盖范围（Ren'Py：`game/tl/<语言>/`；Unity：本地化表；Godot：CSV 编译的 `.translation`，PCK 内嵌形态与三产线盘点法见 `../references/GODOT_LOCALIZATION_RULES_ZH.md` §1–2）。
   - 源码内嵌文本（TL 覆盖不到的字符串，如 Ren'Py `.rpy` 源码内文本）。
   - 资源包文本（图片内文字、字幕、竖排文本、字体文件）。
4. 字体与资源格式：CJK 字体覆盖、图片/音频/视频格式、是否需随包带字体。
5. 协作平台：ParaTranz 项目 ID、其它平台，或 `none/local-only`（本地私人项目）；本阶段只确认读权限，无平台则记录跳过理由。

### 一票否决项：CJK 字体与文字渲染

字体覆盖是能否开工的一票否决项，不是资源格式清单里的普通一项。字形缺失时所有译文都无法通过验收。

- 先判定现字符集/现字体是否含目标语言所需字形；三种引擎的判定位置不同：
  - Godot：`.translation` 表只管文本，字形由主题字体提供；查 PCK 内字体与 `gui/theme` 的字体引用（勘察与生死问题见 `../references/GODOT_LOCALIZATION_RULES_ZH.md`）。
  - Unity：查 TMP 字体资产（`TMP_FontAsset`）的字符集与 fallback 列表是否含 CJK 码位。
  - Ren'Py：查字体配置与字体回退（`FontGroup`）是否覆盖目标字形，缺字形会渲染为方块。
- 若结论为「现字符集无 CJK 且无可用回退」：S5 验收必然全部失败，必须在 S1/S2 阶段先落一个可玩的字体注入方案，再谈产能；不得先铺量译文。
- 判定依据为三份引擎规则文档：`../references/GODOT_LOCALIZATION_RULES_ZH.md`、`../references/UNITY_LOCALIZATION_RULES_ZH.md`、`../references/RENPY_LOCALIZATION_RULES_ZH.md`。
- 结论写入项目 README 的字体字段，并注明「已验证」或「未验证」；未验证不得当作已解决。

结论映射到入口模板字段：`Engine/framework`、`Source language / Target language`、`Collaboration Source`、`Main Paths`、`Local-Only And Safety`。不确定项写「未知」并列出下一步确认动作，不臆造。

示例小结（写进项目 README）：

```text
引擎: Ren'Py 7.5.3；TL 覆盖 game/tl/chinese；源码内嵌文本见 CODEX 路线（S2 处理）
字体: 需随包带 CJK 字体；协作平台: ParaTranz 12345（读权限已确认）
```

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。本阶段条目：

- `local_asset_governance.py`、`local_asset_roots.schema.json`：登记 canonical local-only root。
- `Invoke-WorkflowControl.ps1`：项目状态 / Resume 入口（编排层）。

## 相关专项文档

- `../../../PROJECT_ONBOARDING_TEMPLATE.md`：项目入口模板（仓库根）。
- `../../comics/COMIC_PROJECT_TEMPLATE.md`：漫画项目入口模板。
- `../WORKTREE_BRANCH_GOVERNANCE.md`、`../CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md`：工作树与 local-only 约定。
- `../AGENT_AUTONOMY_PROTOCOL.md`：本阶段默认连续执行，无 must-ask 门槛不暂停。
- `../references/GODOT_LOCALIZATION_RULES_ZH.md`：Godot 项目勘察/解包/字体的引擎识别与生死问题清单（SampleGodot47 实证）。

## 恢复与常见问题

- 目录缺失或版本不明：记「未知」并给出确认动作，不臆造引擎结论。
- 误判引擎或文本位置：随时可修正，同步更新项目 README 对应字段即可。
- 常见误区：把资源包当文本源；把 TL 覆盖范围当成全部文本；把平台状态当原文事实源；把「字体到时再解决」当成可延后事项——字体覆盖是一票否决项，先落方案再铺量。
