# Workflow Run State Template

日期：2026-07-15

用于复杂目标的当前主线、恢复和 handoff。复制核心块；可选块只在相关时填写，不把通用协议镜像进项目状态。

## Core

- Objective:
- Current phase:
- Completed evidence/pointer:
- Next safe action:
- Current milestone:
- Definition of Done:
- Local milestone commit authority: `allowed | ask`
- Commit disposition: `defer | milestone-ready | complete-unit-ready | urgent-fix`
- Commit trigger/defer reason:
- Must ask before:
- Expected delivery:

## Checkout And Baseline

- Task-bound root:
- Worktree root:
- Declared branch:
- Actual branch:
- HEAD:
- Accepted baseline ref/commit:
- Dirty entries / upstream / ahead-behind:
- Checkout mismatch handling:

## Local-Only And Evidence

- Canonical local-only root:
- Access adapter: `direct | env | config | junction`
- Current writer: `<task/worktree> | none/read-only`
- Local-only outputs:
- Validation/evidence pointers:
- Human checkpoint report: `<path> | not-required`
- User review language: `zh-Hans` by default

## Optional: Task Continuity

- Current work unit:
- Active task role: `sole-executor | read-only-audit | paused`
- Handoff authority: `project-self-cut | user-routed`
- Control owner task label / ID (optional pointer):
- Handoff phase: `active | handoff-preparing | handoff-ready-stopped | takeover-readonly-check | takeover-accepted`
- No parallel dispatcher/writer confirmed: `yes | no`
- Rollover state: `stay | recommended | handoff-ready`
- Rollover reason:
- Successor first action / takeover receipt:
- Current facts and result pointers to inherit:
- Superseded chat/plan/authorization that must not be inherited:
- Old task disposition after handoff: `stop | archive-after-user-confirmation`

## Optional: Human/Model Route

- Execution route: `human-first | ai-assisted | automated`
- Minimal user action / feedback format:
- Route switch condition / next action after feedback:
- Model or sub-agent choice and reason:

## Optional: Shared Update, Adoption And Recovery

- Event id/type/affected scope:
- Disposition: `defer-to-complete-boundary | scope-review | recovery-point | review-now`
- Integration status:
- Adoption or not-applicable evidence:
- Recovery point:
- Affected-action resume condition:

普通 shared/sync/governance 更新延后到完整边界。明确影响范围的 blocker/hotfix 必须记录恢复点和恢复条件；共享层已进入 `main`（`integrated`）不等于项目 `adopted`。

## Resume Check

- 目标、边界和下一步仍一致。
- 未跳过 must-ask 或控制面请求。
- task-bound root、实际 checkout、HEAD 和 accepted baseline 已重新核对。
- canonical root 已解析，当前任务是 writer 或保持只读。
- commit authority 与 commit timing 已分开判断。
- 普通更新已延后；urgent blocker/hotfix 有恢复点。
- adopted / not-applicable 有各自证据，没有把 `integrated`（共享层进入 `main`）写成 adopted。
- 用户需要验收时已有中文 human report；普通内部状态不强制报告。

## Handoff

handoff 复制 Core、Checkout And Baseline、Local-Only And Evidence 和相关 Task Continuity 字段，并只附
其它相关可选块。不要复制完整聊天、历史哈希镜像或已冻结方案。接管者先生成项目/checkout/目标/
阶段/下一动作/写入范围/must-ask 回执；一致即回报 `takeover-accepted`，不一致才询问。旧任务必须
先达到 `handoff-ready-stopped`，新任务在此之前只做只读身份核对；两者不得形成监督—实施—再审计链。
默认由项目任务自行切割，workflow operator 不自动进入项目调度。用户补充小条件后更新受影响字段
并回到 `Next safe action`；新目标或控制面请求单独处理。
