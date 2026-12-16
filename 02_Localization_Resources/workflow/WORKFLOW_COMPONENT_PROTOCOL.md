# Workflow Control Component Protocol

日期：2026-07-15

本组件是本地化仓库的可恢复工作流入口。它定义的是仓库职责，不是固定 Codex 任务、线程 ID、IDE 会话或常驻进程。

任何旧任务或新任务只要能读取仓库和可见 Git refs，就可以运行同一个入口并临时承担 workflow operator 角色。
workflow operator 的权限只覆盖共享工作流职责；它不会因此取得具体项目的接管权或任务调度权。

必须区分四层生命周期：Workflow、SampleNonEn、SampleRenPy、SampleBinaryRPG、SampleComic 等是稳定的项目/职责身份；
Codex 任务和 Codex-managed worktree 是可替换的阶段性执行上下文；项目的 Git ref、README/run state
与 canonical local-only root 承担长期恢复；`codex/*` milestone branch
是短期集成载体。用户可以保留熟悉的命名或置顶入口，但聊天任务不是状态真源，也不必跨所有里程碑
永久执行。新任务接管后，旧任务停止执行；归档、重命名或创建替代任务仍由用户明确决定。

## Stable Entry Point

在 main 工位运行（共享层只存于 main 工位，项目 worktree 不携带该脚本；`Publish` 一律在 main 工位执行）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\Invoke-WorkflowControl.ps1 -Action Resume
```

组件入口：`Invoke-WorkflowControl.ps1`

底层事件扫描器：`Get-WorkflowEvents.ps1`

## Actions

- `Resume`：快速恢复 accepted baseline、当前 checkout、worktree 基本状态和 pending event 摘要；结果 JSON 含 `sharedCopyPresentCount` 与 `sharedCopyPresentInCheckout`（项目 worktree 携带共享层副本的计数、当前 checkout 是否在列；只报告事实，不自动修复）。tolerant 扫描遇到冲突副本时，结果 JSON 增加 `conflict_count`，并在结果末尾用醒目分隔块重复冲突总数与冲突 `event_id`（避免逐条警告被滚动输出冲掉）。
- `Status`：查看当前 checkout、当前可见事件和 worktree 状态。
- `Publish`：在 main 工位创建一个通用 workflow event；只写本地 JSON，不 stage、commit 或 push。
- `Validate`：严格校验当前 working tree 和全部可见 refs 中的 workflow events；已登记但无法检查的 worktree（路径缺失 `worktree-path-missing` 或检查失败 `worktree-inspection-failed`）单列为 `uncovered` 并计数 `uncovered_count`，结果末尾用醒目分隔块声明该次 `pass` 覆盖面不完整。既有 pass/fail 判定不变：这类 worktree 仍不计入 `mismatchCodes`。另判 `shared-copy-present`：项目 worktree 的提交树携带共享层副本（`00_AI_HANDOFF`/`02_Localization_Resources`/`03_Release_Packages`/`99_Unsorted_Archive` 四树或 `LOCALIZATION_POLICY.md`/`WORKFLOW_LIFECYCLE.md`/`WORKFLOW_SCOPE.md`/`PROJECT_ONBOARDING_TEMPLATE.md` 四根文档任一路径），或 `AGENTS.md`/`README.md` 缺失或不含 `shared-layer-live-read-stub` 标记时，`result=fail` 且 `mismatchCodes` 含 `shared-copy-present`；结果含 `sharedCopyCheckedWorktreeCount`/`sharedCopyPresentCount`/`sharedCopyPresent`（条目含 copyPathCount/copiedPaths/truncated/stubMissing/remediation），控制台打印醒目块 `SHARED LAYER COPY PRESENT IN PROJECT WORKTREE`。

使用 `-AsJson` 可以输出机器可读快照，供其它 IDE、脚本或未来 adapter 使用。每次选定 baseline 都输出一行说明所选 ref 及原因（如 `baseline: origin/main (preferred over local main)`、`baseline: main (local main; refs/remotes/origin/main absent)`）；上述人类可读说明与醒目分隔块只在非 `-AsJson` 模式打印，`-AsJson` 的成功流仍是纯 JSON。

## State Model

组件不维护一个容易冲突的中央可变总表。它从以下事实重建状态：

1. `main`/远端 baseline 中的已接受合同。
2. 每个 worktree 的实际 checkout、HEAD、dirty state 和 branch。
3. 本地与远端 refs 中的唯一 workflow event JSON。
4. 项目/run state 和 human report 中的证据路径。

生成的状态快照是派生结果，不是新的事实源，不需要提交 Git。

Resume 的 `pendingEventSummary.count=0` 只表示没有待接管的非 `integrated/rejected` event，不表示项目已适配或采用共享结果；项目采用以项目 run state / human report 中的适配与回归证据为准（`SyncPlan` 祖先矩阵及 incorporation/urgentAttention 判定已于 2026-10-18 活读化后拆除）。

## Wake And Resume

旧任务恢复或新任务接管时：

1. 读取根 `README.md`，以及当前项目最近的 `AGENTS.md`、README 和 run state。
2. 运行 `Invoke-WorkflowControl.ps1 -Action Resume`。
3. 以组件输出的 branch/worktree/ref 事实覆盖聊天记忆中的过期状态。
4. 先处理 checkout mismatch、unexpected detached、损坏事件和 must-ask gate，再继续原目标。
5. 只有当前项目入口与 Git/Resume 无法恢复，或明确需要追溯历史时，才按需读取 `00_AI_HANDOFF/`。

项目经验不进入默认 Resume 或 Validate。需要时按 `PROJECT_EXPERIENCE_RULES_ZH.md` 直接读项目 `workflow/EXPERIENCE_LOG.md`；无维护批次轮询、无扫描器。

组件不会自动唤醒一个没有运行的 agent。它保证的是任意任务可以随时、确定性地恢复工作流。需要后台调度时，可以另接 Codex automation、CI 或计划任务，但调度器不能成为事实源。

## Task Rollover And Takeover

任务换新判据与接管握手的唯一合同是 `AGENT_AUTONOMY_PROTOCOL.md` 的「Task Lifecycle And Delegation Depth」节（`handoff-preparing` → `handoff-ready-stopped` → `takeover-accepted`/mismatch，双控制中心收束）。本组件只保留组件侧义务：

- 全局 workflow 在项目自行切割期间只维护合同，不自动接管项目，不读取、修改、归档、恢复或监督项目任务。
- 用户明确指定组件承担某一项接管动作时，只执行那一项，完成后退出项目调度链。
- 新任务按本协议 Wake And Resume 生成接管回执，不默认读取完整旧聊天或历史 handoff。

## Worktree Contract

任务绑定、文件写权限、Git 元数据权限与业务授权的四层边界、`Test-WorktreeContext.ps1` 用法和沙箱审批顺序的唯一来源是 `WORKTREE_BRANCH_GOVERNANCE.md`。工具行为保留：`Test-WorktreeContext.ps1` 的 `mismatchCodes` 返回 task/root mismatch 与 unexpected detached；`Invoke-WorkflowControl.ps1` 的 worktree/checkout 快照对 detached 输出 `detached=true`、`inspectionResult=mismatch`（`Validate` 为 `result=fail`），不得因空 branch 对 `.Trim()` 调用崩溃。组件侧只保留：

- 项目内部事项留在自身范围，不发布全局事件；共享能力、跨范围阻塞、安全急修或治理问题发布 workflow event（`Publish` 一律在 main 工位执行）。
- 不直接依赖其它项目 worktree 的物理路径；共享能力通过已接受提交进入 `main`、由各工作位活读传播。
- PR/改远端、force push、远端删除、共享历史重写、任务归属型 branch/worktree 操作和线上写入继续经过明确授权；普通非强制 push 与已授权共享成果回流批次按自治协议执行。
- 任务绑定、模型、权限、worktree 和 IDE 环境请求属于控制面操作；处理期间暂停项目执行，环境不支持时报告阻塞，不自动执行项目工作或创建重复 worktree 作为替代。

## Recovery Guarantees

- 线程/任务损坏：从仓库合同和 refs 恢复。
- 找不到原任务：新任务运行 `Resume` 即可接管。
- 旧任务已归档：不影响项目恢复，也不要求重新打开旧聊天。
- 更换 IDE：JSON、Git 和命令入口不依赖 IDE 插件。
- 本地分支仍在：可恢复未推送事件，但只限同一仓库。
- 远端分支仍在：新克隆或换机后 fetch refs 可恢复。
- 某个 worktree 暂时不可读：该项标记为 `inspection-failed`，其余恢复结果继续输出。
- 仓库和远端同时丢失：超出组件保证范围，需要独立备份策略。

## Authority Boundary

`Status`、`Resume` 和 `Validate` 是只读操作。`Publish` 只创建本地安全 JSON。

组件不会自动执行：

- Git push/PR/merge/rebase。
- branch/worktree 创建、切换或删除。
- ParaTranz 或其它线上写入。
- 真实安装、公开发布或版权/授权判断。
