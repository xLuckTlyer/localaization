# 本地化共享工作流（六阶段脊柱）

本地化项目从接入到维护的共享工作流层。六个阶段按默认顺序推进，每阶段文档统一骨架：这一阶段做什么 / 输入与输出 / 使用者介入点 / 标准步骤 / 可用轮子 / 相关专项文档 / 恢复与常见问题。

六阶段是默认生产脊柱，不是强制状态机。本地私人、无 ParaTranz、无发布目标的项目按「适用条件」裁剪阶段动作；项目自己的入口优先（如 SampleComic 的 newchain 命令链），不要求改走六阶段，也不建立 profile 状态字段或中央追踪器。

## 六阶段总览

| 阶段 | 适用条件 | 做什么 | 入口文档 | 主要轮子 |
|---|---|---|---|---|
| S1 接入盘点 | 所有新接入/接管项目 | 弄清引擎/版本/文本位置/字体资源/协作平台，立项目入口 | `stages/S1_INTAKE_INVENTORY_ZH.md` | `local_asset_governance.py`、`Invoke-WorkflowControl.ps1` |
| S2 提取整理 | 所有需要提取文本的项目 | 文本变稳定单元（id/原文/上下文/位置）+ 变量规则 + 回填映射 | `stages/S2_EXTRACTION_ORGANIZATION_ZH.md` | 数据整理为主，引擎规则见 `references/` |
| S3 协作翻译 | 翻译/校对始终适用；平台写入仅 `Collaboration: platform` | 在本地或平台翻译校对；平台写入须用户明确授权，术语用户拍板 | `stages/S3_COLLABORATIVE_TRANSLATION_ZH.md` | `Invoke-Paratranz.ps1`（仅平台项目） |
| S4 拉取导回 | 平台项目拉取；本地项目改为本地汇总；写回/验证始终适用 | 汇总最新译文，token/格式/缺失验证后写回目标资源并回读 | `stages/S4_PULL_WRITEBACK_ZH.md` | `Invoke-Paratranz.ps1`（仅平台项目） |
| S5 构建测试 | 视觉验收始终适用；打包/包校验仅 patch/release 需要 | 适用的静态检查 + 实机/页面视觉验收，用户试玩或通读拍板 | `stages/S5_BUILD_TEST_ZH.md` | `Test-ReleasePackage.ps1`、`New-ReleasePackage.ps1`（仅打包项目） |
| S6 发布维护 | 发布门仅真实 candidate/release；有源版本更新时走差异维护 | 门禁发布；源版本更新后只处理差异 | `stages/S6_RELEASE_MAINTENANCE_ZH.md` | `Test-ReleasePackage.ps1`、`Get-SteamStoreInfo.ps1`（仅适用项目） |

用户介入点：S1 提供游戏目录与目标；S3 确认线上上传（仅平台项目）、翻译与术语判断；S5 试玩或通读并判断画面/页面效果；S6 确认 candidate/release（仅真实发布目标）。S2、S4 自动推进；本地私人项目跳过平台步骤，其余质量门不变。

## 共享脚本与数据路径

从项目 worktree 执行时，共享脚本一律经 main 工位定位，项目数据一律用项目内路径：

```powershell
$main = if ($env:LOCALIZATION_MAIN_ROOT) { $env:LOCALIZATION_MAIN_ROOT } else { '<LOCALIZATION_MAIN_ROOT>' }
# 共享脚本：$main\02_Localization_Resources\...
# 项目数据：(Get-Location).Path 下的项目目录
```

不要把共享层复制进项目 worktree，也不要把项目数据路径拼到 main 工位下。

## 轮子登记库

调用任何共享脚本前，先查 `TOOLS_REGISTRY.md`：条目名即脚本文件名，按阶段分组（编排层 / S1 / S3-S4 / S5-S6 / Godot 工具族 / 数据契约 / 项目专用适配器）。不临时重写已有共享脚本；工具行为需要修正时，先修共享脚本与其文档。

## 经验机制

跨项目经验（术语判断、踩坑、已决取舍）统一沉淀在 `PROJECT_EXPERIENCE_RULES_ZH.md`。阶段执行中遇到可复用经验，按该文件规则记录，不另建模板。

## 控制面附录

保留的治理文档（按主题打开，不默认进上下文）：

- `AGENT_AUTONOMY_PROTOCOL.md`：连续执行、must-ask 门槛、里程碑 DoD、本地提交权限与提交时机。
- `WORKTREE_BRANCH_GOVERNANCE.md`：稳定工作树与短命分支。
- `WORKFLOW_COMPONENT_PROTOCOL.md`：可替换操作者角色，与 `Invoke-WorkflowControl.ps1` 的 Resume/Status/Validate/Publish 入口。
- `WORKFLOW_EVENT_PROTOCOL.md`：跨工作树 blocker/hotfix/共享反例证据（`Get-WorkflowEvents.ps1`、`workflow_events/`）。
- `CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md`：唯一 local-only 根与登记（`local_asset_roots.json`、`local_asset_governance.py`）。
- `EXTERNAL_ACCESS_PERMISSION_BUNDLE_PROTOCOL.md`：有界外部读访问。
- `MANUAL_MODEL_AND_SUBAGENT_GUIDE.md`：模型与子代理分工（含 2026-07-11 模型路由决策的日期附录节）。
- `RELEASE_GATE_CONTRACT.md`：唯一发布门禁合同。
- `HUMAN_AI_COST_ROUTING_PROTOCOL.md`：实机/GUI 路线取舍。
- `LOCALIZATION_COST_AUDIT_GUIDE_ZH.md`：token、时间、存储等成本口径。
- `WORKFLOW_RUN_STATE_TEMPLATE.md`：紧凑运行状态。
- `references/`：小体积可复用参考（如 `references/RENPY_LOCALIZATION_RULES_ZH.md`、`references/GODOT_LOCALIZATION_RULES_ZH.md`）。

其它常用入口：平台操作清单 `../paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md`；发布工具 `../release/README.md`；漫画侧扩展 `../comics/`（`COMIC_PROJECT_TEMPLATE.md`、`OCR_WORKFLOW.md`）；人工快速上手 `LOCALIZATION_WORKFLOW_USER_GUIDE_ZH.md`。

项目特定现状与未决风险放项目 README / run state；跨项目 blocker 才写 workflow event。

## Default Cost Rule

Routine work uses a recoverability-first rule: if Git/reflog or a deterministic rebuild can cheaply restore a failure and no external formal state changes, the current owner proceeds, reviews the milestone diff once, tests only the changed layer, and pushes the clean non-force milestone to the existing remote. Separate audit agents, full regressions, hash registries, locks, installers, and repeated Git approvals are not defaults.

Explicit approval remains for online writes, protected data, real installs, public release, destructive Git-external formal-data changes, PR/remote changes, force push, remote deletion, shared-history rewrites, and task-ownership branch/worktree changes. An approved shared-outcome integration goal covers its recovery ref, clean unshared rebase, focused validation, fast-forward, and ordinary push as one batch. Project branches never merge `main`, and project content never flows into `main`; only shared-layer outcomes do.

## Technology Map

Keep the working system understandable in layers:

- Core: Git/branches/worktrees, project README/run state, `.gitignore`, and one canonical local-only root.
- On demand: `Invoke-WorkflowControl.ps1`, workflow event JSON, ParaTranz wrappers, release checks, and project-experience rules.
- Project-specific: adapters such as `SampleComic/tools/comic_fixed_entry.py`（实体在 `codex/sample-comic` 分支的项目目录内，项目专属、不占共享工具位；main 不携带）; they do not become global requirements.
- Suspended: `.agents/rag/` is not a takeover or Resume input; causal review concluded `keep_suspended` because there
  is no proven current need and no evidence that the SampleComic incident actually invoked it.
- Frozen: the SampleComic immutable bundle in `tool_museum/` is retained for possible later reuse, not routine operation.

既往的因果评审、B-to-A 试点与简化顺序记录已归档到 `../../00_AI_HANDOFF/`（历史记录，不是当前状态跟踪器或自动集成服务）。`tool_museum/comic_immutable_bundle_example/` 保持冻结：不扩展其动作或哈希，不触发普通写入者 UAC，不作为接管或生产门禁，现有安装保持不动；重新激活需要用户明确批准与真实需求证据。

Keep this layer small and out of default project context. Ordinary takeover reads root `AGENTS.md`, the nearest project entry/run state, and Git facts; the contracts below are references opened only when their subject is active. Move project-specific rules to the project README or run state; do not create central replacement trackers or dated status reports.

## SampleComic Entry Pointer

SampleComic 是项目专用适配器案例，调用约定、行为边界和测试入口以 `codex/sample-comic` 分支内的项目 `README.md` / `state/run_state.md` 与 `00_AI_HANDOFF/PROJECTS.md` 的 SampleComic 行为准；共享层只在 `TOOLS_REGISTRY.md` 保留一行登记。不要把项目策略复制回共享 README，也不要安装到 ProgramData 或恢复已归档 bundle。
