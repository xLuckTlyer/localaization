# Workflow Event Protocol

日期：2026-07-10

Workflow event 是任意 worktree 向可恢复工作流组件发布的持久事件。它替代“找到并通知某个固定全局线程”的脆弱协作方式。

## Event Sources

事件来源不局限于游戏项目：

- `workflow`：治理、模板、检索和全局规则。
- `game`：任意游戏本地化 worktree。
- `comic`：漫画/图像翻译 worktree。
- `release`：发布包和发布运营流程。
- `tooling`：ParaTranz、Ren'Py、OCR、构建或验证工具。
- `other`：尚未归类但确有跨范围影响的工作。

## Event Types

- `shared-change`：可能复用到其它范围的工具、规则或知识。
- `sync-needed`：某 worktree 需要在合适里程碑同步已接受 baseline（2026-10-18 活读化后共享层无同步动作：该枚举仅为 schema 兼容保留，不再为新共享层事项发布）。
- `blocker`：无法在来源范围内合理绕开的跨范围阻塞。
- `hotfix`：需要快速传播的安全或兼容性修复。
- `governance`：分支、worktree、授权、状态或流程合同问题。

纯本地项目事项不发布 workflow event。

## Reliability Layers

1. Git 可见的唯一 event JSON：事实源。
2. 持有该文件的 branch/ref 和 commit：耐久传输。
3. `Invoke-WorkflowControl.ps1` / `Get-WorkflowEvents.ps1`：发现和恢复。
4. Codex 任务消息、IDE 通知、聊天链接：可选 adapter。

任务消息失败、任务被归档、线程 ID 改变或更换 IDE，都不改变 event 状态。

## Record Location

```text
02_Localization_Resources/workflow/workflow_events/records/
  WEV-<YYYYMMDD>-<source-scope>-<source-slug>-<event-slug>.json
```

模板：

```text
02_Localization_Resources/workflow/workflow_events/workflow_event.template.json
```

每个事件使用独立文件，避免多个 worktree 争用一个中央 CSV。event ID 必须与文件名一致。

## Status

- `proposed`：来源 worktree 已发布，尚未分类。
- `triaged`：workflow operator 已确定处理归属。
- `accepted`：已经进入明确 workflow milestone。
- `integrated`：处理结果已经进入 `main`，并由 `integration_commit` 固定进入 `main` 的实现版本。event 出现在 `main` 但 `integration_commit` 不在 accepted baseline 中时，集成声明仍需审查。
- `deferred`：事件有效，但当前延后。
- `rejected`：有证据地判定不进入共享工作流。

`integrated`、`incorporated` 和 `adopted` 不得混用：

- `integrated` 是 event/main 层状态，只表示共享结果进入 `main`。
- `incorporated` 是 worktree 层派生事实，只表示 `integration_commit` 是该 worktree `HEAD` 的祖先。2026-10-18 活读化后项目分支不再合并 `main`，该判定作为项目侧信号退役；对应控制脚本输出（`SyncPlan`/`urgentAttention` 祖先矩阵）已随之拆除。
- `adopted` 是项目层验收结论，以项目适配和项目回归证据指针为准。明确“不适用”是另一种有证据的处置，不得写成 adopted。

Git 祖先关系不能证明项目采用；活读化后项目采用一律以 adopted 证据为准。Resume 的 `pendingEventSummary.count=0` 只表示没有待接管的非 `integrated/rejected` event，不表示任何项目已经 adopted。

已 `integrated` event 的 `evidence_paths` 是历史证据坐标，不保证在后续精简后的当前 `HEAD` 中继续存在。当前树缺少某条路径时，应分别在该 event 的 `evidence_commit` 和 `integration_commit` 中解析；任一提交仍包含该路径，就将其报告为可追溯历史证据，而不是活跃入口坏链。只有当前树与两个适用提交都无法解析时，才按损坏证据处理。不要为了让当前路径检查全绿而把已集成 event 改写成后来的替代文件。

## Classification

- `untriaged`
- `local-only`
- `shared-core`
- `shared-core-plus-adapter`

`proposed` 阶段由来源 worktree 维护。进入 `triaged` 后由 workflow operator 维护同一记录；来源若需补充，应创建关联 event 或让 operator 统一更新。

## Project Experience

项目经验何时记录、如何写入 `<project>/workflow/EXPERIENCE_LOG.md`，以及「值得共享」段落如何由项目任务在自然里程碑、退役分支或阶段收尾时直接升级为既有 event，统一按 `PROJECT_EXPERIENCE_RULES_ZH.md` 执行。没有维护批次、没有 candidate 队列；默认 Resume/Validate 不读取项目经验日志。

blocker/hotfix、安全或权限问题、真实跨项目阻塞应立即使用现有 event，不等待经验整理。普通项目观察、已有规则复验和项目特例留在项目日志，不创建中央报告、周期审计或新 schema 字段。

## Publishing

`Publish` 一律在 main 工位执行（项目 worktree 不携带 `02_Localization_Resources/workflow/workflow_events/` 记录树，记录必须落在 main 工位；字段与证据可由来源项目任务提供）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\Invoke-WorkflowControl.ps1 `
  -Action Publish `
  -SourceScope game `
  -SourceId SampleRenPy `
  -SourceSlug sample-renpy `
  -EventType shared-change `
  -EventSlug renpy-parser `
  -Summary "发现可复用的 Ren'Py 提取能力"
```

`Publish` 只生成并校验 working-tree JSON，不 stage、commit 或 push。事件记录随 main 侧的提交进入 Git（并入其所属的 workflow/治理提交，或按急修单独提交），并保持职责和证据可辨；只有安全、阻塞、共享工具急修或必须立即传播的事项才形成独立急修提交。不要为了通知、普通经验或状态刷新制造 event 小提交。

## Recovery

扫描器按 `event_id` 合并 WORKTREE、HEAD、本地分支和远端 ref 中可见的同一事件：

- `updated_at` 最新的记录是当前版本，输出中的 `refs` 保留所有可见来源。
- 同一 `updated_at` 下内容不一致视为冲突；严格扫描失败，灾后扫描报警后按 WORKTREE、HEAD、本地分支、远端 ref 的顺序选择可继续恢复的副本。逐条警告容易被滚动输出冲掉，因此 `Invoke-WorkflowControl.ps1 -Action Resume` 会在结果末尾用醒目分隔块重复冲突总数与冲突 `event_id`，并在结果 JSON 中给出 `conflict_count`（无冲突时不打印该块）。
- 跨 ref 内容通过 Git blob 对象读取，避免 Windows 对长 `ref:path` 执行路径消歧时触发 `Filename too long`。

扫描器向 Workflow Control 暴露现有 `integration_commit` 和 `affected_scopes` 字段。活读化后控制脚本不再做跨 worktree 的祖先关系判定（`SyncPlan`/`urgentAttention` 矩阵已于 2026-10-18 拆除）：`integration_commit` 只是事件记录中的历史坐标，`Resume` 只汇总待接管的非 `integrated/rejected` event。项目归属或适用范围不得按 branch 名猜测。adoption 证据不属于 event schema v1 的逐项目状态；未解析项目 run state/human report 时，不得把 `integrated`（进入 `main`）当成 adopted。

严格扫描：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\Get-WorkflowEvents.ps1 -AllRefs -WorkingTree
```

灾后扫描允许报告并跳过损坏事件，同时继续发现其它有效记录：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\Get-WorkflowEvents.ps1 -AllRefs -WorkingTree -ContinueOnError
```

正式接管前仍需修复或明确隔离坏 ref。

## Branch Retirement Guard

不得删除某个未接管 event 的唯一 branch/ref。要跨设备或仓库恢复，事件必须进入经授权推送的远端分支或已接受的 `main`；仅有本地 commit 不能抵抗本机仓库损坏。

## Data Boundary

Event 只保存安全摘要、仓库相对路径和小型证据指针。禁止写入：

- 完整游戏文本、完整译文、raw export 或 artifact。
- token、cookie、密钥、私密聊天或客户资料。
- 机器绝对路径作为唯一证据。
- 未经审查的二进制、图片、字体或发布包。

## Optional Adapter Message

```text
Workflow event：<event_id>
来源 ref：<branch-or-commit>
摘要：<one sentence>
事实源：02_Localization_Resources/workflow/workflow_events/records/<event_id>.json
```

Adapter 消息失败不是阻塞点。事件已提交且 ref 被保留时，来源 worktree 可以继续完成自己的里程碑。
