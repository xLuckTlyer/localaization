# 本地化工作流状态词汇表（Workflow Lifecycle）

最近整理：2026-10-16

本文件是一份**共享词汇表**：人、AI 与项目文档在指同一件事时，用这里的状态词保持一致。

它**不是**状态追踪系统。没有项目必须填报的状态字段，也没有第二套状态记录；`Invoke-WorkflowControl.ps1` 的 `Resume`/`Validate` 不读取本文件。项目当前事实一律以项目 README/run state 与 Git 现场为准；本文件只回答「这个词在本工作区通常指什么」。

## State Map

| 状态 | 指什么 |
|---|---|
| `inbox`（刚到） | 素材或游戏刚到手，范围还没定。 |
| `scoped`（已定范围） | 项目边界清楚：来源、目标语言、协作渠道、已知风险。 |
| `extracting`（提取整理） | 正在抽取文本/素材，整理成可翻译单元。 |
| `translating`（翻译中） | 正在 ParaTranz、本地文件或其他渠道翻译。 |
| `integrating`（回填整合） | 把译文转回游戏可用文件。 |
| `testing`（测试中） | 本地或外部测试安装正在核对。 |
| `candidate`（候选包） | 可发送的候选包已存在，但还不是最终发布。 |
| `release`（发布） | 面向公开或群组分发的包。 |
| `post_release`（发布后维护） | 反馈、急修与支持仍在进行。 |
| `archive`（归档） | 工作保留但不再活跃。 |

## State Rules

以下只是经验惯例，具体检查以唯一合同为准；本文件不构成自动门禁，也不会因为某个状态词而触发校验。

- 不建议从 `extracting` 或 `integrating` 直接跳到 `release`：中间缺的是可安装产物和测试证据。
- 发布门禁（包校验、根级 `PATCH_INFO.txt` 等）以 `02_Localization_Resources/workflow/RELEASE_GATE_CONTRACT.md` 与 `02_Localization_Resources/workflow/stages/S6_RELEASE_MAINTENANCE_ZH.md` 为准。
- Git 可见与 local-only 的边界以根 `LOCALIZATION_POLICY.md` 与 `.gitignore` 为准。
- 项目内的构建输出不是发布架；可发送包的目录与归档约定见 `02_Localization_Resources/workflow/RELEASE_GATE_CONTRACT.md`（main 的 `03_Release_Packages/` 只保留共享件，不建项目子目录）。

## Comics Mapping

根级 `<ComicSlug>/`（所属分支 worktree 内）的漫画项目沿用同一套状态词；历史 `04_Comics/` 路径仅指拍平前布局。实际对应关系：

- `extracting`：页面接入、OCR、文本区域 ID、阅读顺序、原文复核。
- `translating`：翻译、术语表、角色语气、音效（SFX）策略。
- `integrating`：清理、嵌字、艺术字重绘、导出准备。
- `testing`：页序、文本溢出、缺字、图像质量、整篇连读检查。
- `candidate` 或 `release`：只在授权模式、交付意图与 local-only 素材边界已记录后使用。

## Lightweight Evidence

优先选未来维护者能信任的最小持久证据；不要求逐项产出：

- 项目 README 里的一节，记项目状态。
- 项目 run state，记当前目标、下一步与未决的项目风险。
- CSV 目录行，记包/素材。
- 真实跨项目 blocker、hotfix 或共享反例：用现有 workflow event，见 `02_Localization_Resources/workflow/WORKFLOW_EVENT_PROTOCOL.md`。
- 阶段需要用户验收或路线决策时：中文人工验收报告。
- candidate/release 决策：release gate 记录，见 `02_Localization_Resources/workflow/RELEASE_GATE_CONTRACT.md`。
- 只有上下文大到 README 一行放不下时，才单独写 handoff note。

## Inspired-By References

本词汇表的用词借用了两类本地工作流的思路，不引入其内容：

- 工程类项目风格：可路由的入口、规格与门禁证据。
- 写作类工作流风格：状态/风险分层、原始记录与决策轨迹、证据支撑的治理。