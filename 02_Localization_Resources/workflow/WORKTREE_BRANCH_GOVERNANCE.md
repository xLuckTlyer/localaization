# Worktree And Branch Governance

日期：2026-08-03（2026-10-18 共享层活读化修订）

本合同定义本地化 monorepo 中 worktree、分支、项目线程和全局工作流之间的关系。目标是允许全局工作流、SampleComic、SampleRenPy 等任务并行，同时避免形成长期漂移的项目主分支。

## Core Model

- `main` 是纯共享层（模板层）与已接受集成基线：只承载根入口文档、`00_AI_HANDOFF`、`02_Localization_Resources` 与 `03_Release_Packages` 共享件，且只在 main 工位维护（权威路径 `<LOCALIZATION_MAIN_ROOT>`，可用环境变量 `LOCALIZATION_MAIN_ROOT` 覆盖）；项目 worktree 一律活读、不携带副本。项目内容只存在于所属 `codex/<slug>` 分支，永不回流 main。
- worktree 是并行 checkout 的实体目录，用于隔离未提交文件和当前分支；它不是独立仓库；共享层规则由项目 worktree 直接活读 main 工位获得，不需要同步副本。
- worktree 目录可以长期保留，但任务分支按里程碑创建和退役。
- 不长期维护 `workflow`、`sample-comic`、`sample-renpy` 三条彼此漂移的永久主分支。
- `<LEGACY_DRIVE>\` 是 `<WORK_DRIVE>\` 的 subst 会话级别名（非权威）；文档与脚本中的权威路径一律使用 `D:`。

推荐命名：

```text
codex/workflow-<milestone>
codex/sample-comic-<milestone>
codex/sample-renpy-<milestone>
codex/hotfix-<scope>
```

## 当前持久 worktree 现实

持久 worktree 固定根为 `<WORKTREES_ROOT>/<slug>`，分支统一为
`codex/<slug>`，这是现行实践。当前在册 worktree 的清单与推送状态以
`00_AI_HANDOFF/PROJECTS.md` 为准，不在本文档复制状态表。上文“不使用永久漂移分支”的口径
精确含义是：`codex/<slug>` 是项目身份载体（长期存在），与 `main` 永久独立——不携带共享层副本、
不再 merge main，共享层由项目 worktree 活读 main 工位（2026-10-18 起）；它不是与 `main` 平行
的永久主分支，也不再有需要定期收敛的漂移。

## 规模判断与拆仓触发条件（2026-08-03）

monorepo 保持单仓。拆仓（工具仓/项目仓分离）只在以下任一条件成立时再议：工具出现第二个消费方；可见性边界分化（如工具开源、项目保持私有）；克隆体积成为实际压力。拆仓不能消除副本漂移，只会换成 submodule/版本对齐问题。真到抽离时，只抽零项目耦合的纯通用工具（如 ParaTranz 工具箱），治理文档与项目永远同仓。

共享层副本漂移的治理最终落定为「活读化」（2026-10-18）：共享层只在 main 工位维护单一主副本，项目 worktree 不再携带第二份，读取时直接活读 main 工位（项目分支携带副本会被 `Invoke-WorkflowControl.ps1 -Action Validate` 判 `shared-copy-present`）；项目分支与 `main` 自此永久独立、不再 merge main，共享层不再有 main→项目同步通道。2026-08-03 模板化重构后不拆仓结论不变：三触发条件（工具出现第二个消费方；可见性边界分化；克隆体积成为实际压力）仍均不成立，治理文档与项目仍同仓。

健康指标（每次接管核对）：项目 worktree 不携带共享层副本、`AGENTS.md`/`README.md` 为带 `shared-layer-live-read-stub` 标记的薄 stub（`Validate` 的 `shared-copy-present` 判据，目标：全部项目 0 例）；单次接管需要修复的过期文档处数（目标趋近 0；2026-08-03 基线为 5+）。

## Project Checkout Layout And Codex App Boundary

原工作区继续作为集成/全局入口。项目的长期身份由项目目录、Git ref、README/run state 和 canonical
local-only root 共同保存，不由某个 Codex opaque worktree 路径保存。

Codex 管理的 `.codex/worktrees/<opaque-id>` 是任务随附 checkout：归档任务时可能自动回收，恢复时
也可能按提交重建为 detached checkout。用户管理的固定 worktree 可以用于终端或其它 IDE，但**不能
预先假定 Codex 桌面端会把同一 monorepo 下的外部 linked worktree 登记为另一个本地项目**。

SampleComic 已于 2026-07-25 将 `<WORKTREES_ROOT>/<project-slug>` 激活为用户管理的长期项目
worktree，并把项目资源物理收拢到项目内 `local/`。后续 SampleComic 会话应直接从该目录启动；Codex opaque
worktree 只作临时实现或恢复入口，不得再次成为默认生产根。

接管时仍核对 cwd、branch、HEAD、upstream 和 dirty，但任务 UI 是否把 linked worktree 列成单独项目
不再替代 Git 与实际工作区事实，也不应因可恢复的绑定元数据差异阻塞普通本地工作。只有实际命令仍从
错误 checkout 写入，或出现两个并发 writer，才构成执行阻塞。

## Codex 桌面端 worktree 边界

Codex 任务和 Git worktree 不是同一个东西。桌面端为任务自动创建的 `.codex/worktrees/<随机编号>` 可能在任务归档时被自动清理，恢复任务时也可能只重建为 detached checkout；长期项目不能依靠它。判断接管是否成立不看 UI 是否把目录列为独立项目，要求报出实际 `cwd`、`branch`、`HEAD` 和 `git worktree list`，事实一致才算接管。

外部固定 worktree 与 Codex 登记可能互相不感知：外部 worktree 已占着 `codex/<project>` 时，新任务 checkout 同一分支会被 Git 拒绝；存档旧任务、重启 Codex 或重新点工作区都不会释放外部 worktree 持有的分支。需要让新 Codex 任务接管时，标准模式是：确认外部 worktree 干净且成果已提交推送 → 用户允许后把外部 worktree 转为 detached 备份（只松开分支，不删文件）→ 从 Codex 保存的 monorepo 项目创建新 worktree 并选择项目分支 → 把已释放的分支挂到新目录。detached 备份保留原提交，不删除；归档任务可能清理随附的随机 worktree，长期可恢复性靠 Git 分支/远端、README/run state 和 canonical root，不靠随机 worktree 路径。

## Stable Project And Worktree Naming

- 项目创建时按项目性质确定稳定项目名和 worktree 显示名；Codex 任务标题可以附当前阶段，不要求
  永久与项目名或旧任务一致。
- 用户管理的稳定项目/worktree 后续阶段不改名；只有用户明确要求“改名为 X”时才执行。Codex 随
  任务生成的 `.codex/worktrees/<opaque-id>` 不作为跨归档稳定项目根。
- 阶段性任务完成后，只在任务 idle、成果和下一步已经进入 README/run state、没有唯一 local-only
  数据，且相关归档动作已获用户授权时退出或归档。

## Task Binding And Sandbox Permissions

Git worktree 隔离 working tree 和 index，但默认共享主仓库的 objects、refs 和其它 common Git metadata。这四层边界源于 SampleComic 双控制中心事故（`00_AI_HANDOFF/WORKFLOW_SIMPLIFICATION_AND_INTEGRATION_PLAN_ZH.md` §2：错误 checkout 的接任任务与旧任务同时调度，技术能力与业务授权错位）。必须区分：

1. **任务绑定**：Codex/IDE 任务记录的实际根目录必须等于该项目 worktree 根目录；移动 worktree 不会自动重绑定旧任务，重启 IDE 也不能替代。
2. **文件写权限**：普通源码编辑只有在物理路径位于该任务 writable roots 内时才是工作区内写入；Git 关系相同不代表沙箱路径授权相同。
3. **Git 元数据权限**：linked worktree 的 `git add`/`git commit`/`git merge` 会写共享 `gitCommonDir`，可能需要独立的技术授权。
4. **工作流业务授权**：技术上允许执行某条 Git 命令，不代表用户已经授权 commit、merge、push、切换分支或修改 worktree。

接手、移动或恢复 worktree 时运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\git\Test-WorktreeContext.ps1 `
  -DeclaredBranch <branch> `
  -ExpectedWorktreeRoot <target-worktree-root> `
  -TaskBoundRoot <actual-task-bound-root>
```

`TaskBoundRoot` 必须来自 Codex/IDE 任务元数据或启动上下文，不能用当前命令的 `workdir` 冒充。未提供 `TaskBoundRoot` 的通过结果只证明 Git checkout 正确，不证明任务绑定正确；unexpected detached 必须返回 fail。任务绑定核对用于发现真实写错 checkout 的风险，不是重型审批系统：实际 Git 根、声明分支和目标项目 worktree 一致即可继续普通本地工作；显式命令在另一个 checkout 写入、分支被多个 writer 竞争或目标根不唯一时才暂停。

权限治理顺序：

- 保留标准 linked worktree，不因审批提示改成独立 clone。
- 为必要的 `git add`/`git commit`/`git merge` 等直接 Git 命令保存窄前缀授权，不开放整个共享 `.git` 任意写入；每次工具调用只执行一个 Git 写操作并直接调用 `git`，避免 `powershell -Command "git ..."`、重定向、动态变量、通配符或复杂复合命令绕过已有前缀。
- 普通源码修改仍频繁申请时，先检查任务根目录与物理 worktree 是否一致，而不是继续扩张 Git 命令权限。
- PR、改远端、force push、远端删除、共享历史重写和任务归属型 branch/worktree 改动等 must-ask 门槛不因沙箱前缀获准而消失。

## Local-Only Asset Continuity

linked worktree 只从 Git 还原 tracked 内容；主 checkout、旧工作目录或其它本地资产架中的 ignored/untracked 文件不会自动出现。因此“当前 worktree 不存在”不能直接写成“项目不存在”。

在宣告脚本、baseline、snapshot、字体、UI、历史包或其它输入缺失，并据此重写工具或扩大里程碑前，必须先：

1. 读取当前 delegation、run state 和项目 README 中登记的本地路径。
2. 只读检查当前 worktree、主 checkout、登记的 local-only 根和已知迁移清单。
3. 将资产分为 `missing-in-current-worktree`、`available-local-only-at-other-root`、`stale-or-unverified`、`truly-missing`，不得混写。
4. 记录证据来源、观察时间和取得者；跨轮恢复时先检查上一轮自己的工具结果，不把自己的既有改动误报为外部并发变化。
5. 优先审计、复用或修补已有资产；只有证据证明不可用时，才进入重写。

local-only 迁移先生成精确 allowlist，写明文件数/字节、来源/目标、排除项、hash 和 ignored 边界，再取得一次明确授权。不要整棵复制商业资源，也不要把 Git opt-in 当成本地验证的前置条件；是否跟踪工具应在验证其价值后决定。跨根读取与复制同时遵守 `EXTERNAL_ACCESS_PERMISSION_BUNDLE_PROTOCOL.md`。

### Canonical Local-Only Root

ignored 数据不按 worktree 隔离。每个项目按 `CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md` 登记唯一 canonical local-only root，所有 worktree 解析到同一物理根；登记、写入门禁、迁移与退役清理规则以该协议为准。

## Ownership

默认由全局 workflow 分支维护：

- 根 `README.md`、`LOCALIZATION_POLICY.md`、`WORKFLOW_*`、`PROJECT_ONBOARDING_TEMPLATE.md`
- `.gitignore`、`.agents/rag/`
- `02_Localization_Resources/paratranz/`、`release/`、`git/`、`workflow/`
- 跨项目模板和验证器

项目分支默认维护：

- 拍平后项目为根级 `<项目名>/`（现行目标形态，见下文拍平节）；未拍平项目沿用历史形态：
- `04_Comics/<ComicSlug>/`
- `01_Games/<GameSlug>/`
- 项目自己的 README、run state、报告和适配脚本

以上项目目录只存在于所属分支 worktree，main 不携带任何项目副本。

任意 worktree 发现共享能力、跨范围阻塞、安全急修或治理问题时，应按 `WORKFLOW_EVENT_PROTOCOL.md` 发布持久 workflow event（`Publish` 一律在 main 工位执行；项目 worktree 不携带事件记录树）。通用修正优先在独立 workflow milestone 分支实现；如果必须在来源分支实现，通用改动必须与来源内容拆成独立提交。

## Content Isolation（内容隔离）

- 项目内容（完整原文/译文、游戏资源、项目专属脚本、报告、run state 与适配材料）只存于所属分支，永不回流 `main`。
- 项目分支不携带共享层副本：根 `AGENTS.md`/`README.md` 为含 `shared-layer-live-read-stub` 标记的薄 stub（指向 main 工位与项目入口）；其余共享路径（`00_AI_HANDOFF`/`02_Localization_Resources`/`03_Release_Packages`/`99_Unsorted_Archive` 四树与 `LOCALIZATION_POLICY.md`/`WORKFLOW_LIFECYCLE.md`/`WORKFLOW_SCOPE.md`/`PROJECT_ONBOARDING_TEMPLATE.md` 四根文档）一律不得出现在项目分支提交树中（`shared-copy-present` 判据）。
- 项目发布/归档里程碑只记录验收时的共享层指针（`main` 工位 commit 哈希），不把共享层文件拷入项目分支留档。
- 允许回流 `main` 的只有三类：注册表行（`00_AI_HANDOFF/PROJECTS.md` 的项目身份与推送状态）、经验升级（按 `PROJECT_EXPERIENCE_RULES_ZH.md` 标记「值得共享」并经 event 升级）、可泛化工具（按 `WORKFLOW_EVENT_PROTOCOL.md` 发布 event 后由 workflow 侧合入）。
- `main` 不再充当项目完成档案柜；项目里程碑的回流一律以共享层成果为限（见下节 B→A 修订）。
- 项目入口说明（计划阶段项目的身份/计划/现况简述）不属于项目内容，可驻 main；计划阶段项目（无资源/缓存/执行内容）整体以入口形态驻 main。
- worktree 是项目实际工作根：项目实物（local-only/canonical root）随所属 worktree 保存；main 工位不承载项目实物（搁置项目 SampleGodot44 除外）；env 根指向 worktree 侧。

## 路径与嵌套治理

- 内容侧完整路径预算 ≤240 字符（Windows MAX_PATH=260，留 20 余量）；worktree 根本身已回答「哪个项目」，不再新增「分类层（01_Games/04_Comics）+ 项目名层」双层嵌套，也不得新增 `issue00N\…\issue00N` 式自我套环命名（生成侧目录名单段 ≤40 字符）。
- 拍平按用户裁定 A 方案在各项目各自里程碑执行：项目内容直接置于 worktree 根下，共享层（00/02/03）与根文档位置不动；改指清单（env 根、`local_asset_roots.json` 的 project_path/root_locator、`00_AI_HANDOFF/PROJECTS.md` 行、项目内脚本/文档/run_state 路径引用）与验收要求（git clean + 管线级 smoke）见指南。
- 迁移/脚本遇 MAX_PATH 用 `\\?\` 前缀的 .NET API（如 `[System.IO.File]::Move`）；系统级 LongPathsEnabled 用户已裁定先不开。
- 现状测量入口：`python .\02_Localization_Resources\workflow\tools\local_asset_governance.py path-budget --project <id> [--budget 240] [--max-path 260] [--limit 50]`（只读；复用项目 `inventory_manifest` 排除，报告 `max_absolute_length`/`over_budget_count`/`over_max_path_count` 与 >40 目录段样例，`--limit` 只截断样例）；`inventory` 的遍历与输出已使用 extended-length path（`\\?\`，UNC 为 `\\?\UNC\`），>260 的既有树可先测量、后按本节预算拍平，不因超限自动改文件。
- Windows 下 Git 自身的长路径访问另用仓库本地设置：在主仓工位执行 `git config core.longpaths true`；该 `.git/config` 设置由 linked worktrees 继承，不改全局 Git 或系统注册表，只覆盖 Git built-in 命令，不能替代 `\\?\`、PowerShell/.NET 或第三方工具自身的支持。本机主仓已启用。
- 详细规范与各项目专案见 `PROJECT_FLATTEN_GUIDE_ZH.md`。

## Propagation

全局改进传播：

1. 在 `codex/workflow-<milestone>` 实现和验证。
2. 审阅后合入 `main`，event 此时才是 `integrated`。
3. 活读化后无项目侧同步动作：合入 `main` 的共享层改动对全部项目 worktree 即时可见；项目分支与 `main` 永久独立，旧的「把 `main` 合入项目分支、`integration_commit` 进入项目 `HEAD` 才是 `incorporated`」判定随之退场。
4. 在项目 worktree 运行项目适配和项目级回归检查；证据成立后才可称 `adopted`。

注：控制脚本 `SyncPlan`/`urgentAttention` 等祖先关系判定机制已拆除（2026-10-18）——项目分支与 `main` 永久独立、不再有同步动作，这类判定没有行动语义；`Resume`/`Status` 只报告 checkout、worktree 与事件事实。

项目经验按需共享：

1. 项目只在自然里程碑发现长期价值时更新 `<project>/workflow/EXPERIENCE_LOG.md`；项目特例直接修复和验证，不创建 event。
2. 经验读取按需进行：需要时按 `PROJECT_EXPERIENCE_RULES_ZH.md` 直接读项目 `workflow/EXPERIENCE_LOG.md`；不设维护批次轮询、不设扫描器。
3. blocker/hotfix、安全或权限问题、真实跨项目阻塞立即创建现有 workflow event，不等待扫描。通用部分进入 workflow 分支；项目适配和 local-only 证据留在项目目录。
4. 全局修正合入 `main` 后，其它项目无需同步动作（活读即时可见），在其自然里程碑按需运行项目适配回归；只有反例、漂移或适配失败需要回传关联 event。

不要直接把 SampleComic 分支合入 SampleRenPy，或反向操作。项目间联动必须通过通用提交进入 `main`；项目内容也不得直接拷入其它分支或 main。

## Project-To-Main Integration (B→A)

`main` 是已接受基线，不是项目完成后的最终档案柜。项目达到一个可独立验证、可恢复、职责清楚的
自然里程碑时，就应判断该里程碑的 integration disposition；不需要等待整个项目、全部翻译或所有
远期功能完成。

每个里程碑只选一种或组合使用以下处置：

- `selective_promotion`：只把跨项目工具、规则或经验整理为独立共享提交；项目特例留在项目范围。这是项目里程碑回流的唯一合法形式。
- `project_only`：完整内容、local-only 数据、实验或暂无共享价值的实现继续留在项目分支/数据根。
- `defer_with_reason`：存在真实冲突、未完成验证、敏感内容或未决用户决定，明确原因后延期。

`full_integration` 已随 2026-08-03 main 模板化废止：项目内容整体进入 `main` 不再允许。

项目分支不整合时，成果不会消失，但只存在于该 ref，后续接管、共享发现和冲突处理成本会逐步增加。
整合进入 `main` 后共享层对全部项目 worktree 即时可见（活读）；其它项目在自然里程碑按 Propagation 流程完成适配验证。

### Integration Strategy

- 共享层成果（工具、规则、经验）按 `WORKFLOW_EVENT_PROTOCOL.md` 发布 event，整理为独立共享提交后进入 `main`；项目内容一律不进入。
- 项目分支与 `main` 之间已无 `main`→项目的同步通道：不再 `merge main`，共享层活读即时生效；保留的方向只有一条——把项目内值得共享的成果按上条以独立共享提交回流 `main`。
- force push、改远端、删除共享 ref 或重写共享历史仍单独询问；恢复 ref 和普通非强制 push 不因技术上
  属于不同 Git 命令而拆成重复批准。
- 整合前重查 local-only/ignored 边界，不能把项目边界禁止入库的完整文本、资源、缓存或发布包随分支带入 Git。

SampleBinaryRPG 的 B→A 人工试点事实与结论属历史证据（试点时的 main 仍含项目目录），见 `00_AI_HANDOFF/WORKFLOW_SIMPLIFICATION_AND_INTEGRATION_PLAN_ZH.md`（已归档）。

## Sync Policy

- 开始任务：检查实际分支、worktree、dirty state、upstream 和 ahead/behind。
- 同时从任务元数据取得任务绑定根目录，用 `-TaskBoundRoot` 确认它与 worktree 根目录一致，并记录 linked worktree 的 `gitCommonDir`。
- 项目分支不合并 `main`：共享层改动不进入项目分支历史，由活读即时生效；需要分享的共享成果走独立共享提交回流 `main`。
- 里程碑前：把项目改动与通用改动拆成不同提交。
- 删除 branch/worktree、force push、远端删除和共享历史重写仍属于明确 Git 门槛；普通 push 与已授权
  回流目标内的 rebase/fast-forward 按一个连续批次执行。

## Shared Updates During An Active Work Unit

Resume 中 `pendingEventSummary.count=0` 不表示项目已适配或采用共享结果；活读化后项目侧不再有同步动作，祖先关系判定（`SyncPlan`/`urgentAttention`）已拆除（2026-10-18），项目采用以适配/回归证据为准。进行中工作单元收到共享更新时按 event 类型和可靠适用范围处置：

- `shared-change`、`sync-needed`、`governance`：记录到当前 run state，在完整工作单元或自然里程碑边界统一审查并按需适配；不打断当前安全动作，不为每个普通补丁另开分支或制造提交。
- `blocker`：如果该 blocker 已 integrated 到 `main` 且明确影响当前范围，暂停受影响动作并形成恢复点；保存当前证据、下一步安全动作和 adoption 所需回归。未受影响的动作可以继续。
- `hotfix`：如果该 hotfix 已 integrated 到 `main` 且明确影响当前范围，立即停止受影响的写操作；先审查并按需适配，再以项目适配/回归证据确认 adopted，或用明确证据证明不适用，之后才恢复这些写操作。
- scope 只能判为 `review-needed` 时，先审查项目身份和 `affected_scopes`；这不是“已影响”或“已阻断”的声明。不得从分支名猜项目归属。

blocker/hotfix 的恢复点遵循 `AGENT_AUTONOMY_PROTOCOL.md`：已完整的工作单元可在授权允许且时机成立时提交；尚不完整则更新 run state 和安全证据，不用半成品提交换取表面干净。普通共享更新仍延后到完整边界。

## Milestone Branch Lifecycle

```text
create -> execute -> validate -> human report -> commit -> integrate -> retire
```

退役前必须确认：

- worktree 干净，无未跟踪的重要文件。
- 分支提交已进入目标集成分支，或已有明确保留理由。
- 该分支不是某个未接管 workflow event 的唯一 ref；否则先保留或转移记录。
- 本地报告和 ignored 产物已有路径记录。
- 没有正在运行的 agent/thread 仍占用该 worktree。
- 用户已授权删除 branch/worktree。

### Temporary Worktree Retirement On Windows

Windows/Codex 下，`git worktree remove` 可能已经解除 Git 登记，却因任务或进程仍持有目录句柄而无法删除物理目录。临时实施 worktree 退役必须按以下顺序收尾：

1. 确认临时实施任务已经 idle，且没有命令、编辑器或 agent 仍使用该目录。
2. 确认该分支的目标提交已经进入预定集成分支；需要远端耐久性时，还要确认已经进入授权的远端 ref。进入 `main` 和进入 `origin/main` 是两个不同事实。
3. 执行经用户授权的 worktree/branch 退役操作后，重新读取 `git worktree list` 和相关 refs；不要仅凭删除命令的退出结果判断 Git 登记或物理目录状态。
4. 如果 Git 登记已经消失但物理目录仍在，先释放或归档**仅为该次实施创建的临时任务**，再精确解析并核对残留目录的绝对路径，确认其位于预期 worktree parent 且没有唯一 local-only 数据，然后才删除该孤立目录。
5. 不得因为清理 worktree 句柄而擅自归档仍是唯一执行者或唯一恢复入口的任务。项目职责可以由新
   任务接管，但必须先把当前事实、结果、下一步和禁止事项落入项目入口，并由用户决定任务归档或替换。

不要用递归扫描后拼接删除命令清理未知目录，也不要为解除句柄而归档仍承担当前执行或唯一恢复
职责的任务。物理目录删除失败本身不证明 Git worktree 仍登记；反之，`git worktree list` 中消失
也不证明目录内没有残留数据。

## Workflow Events

跨 worktree 持久事件的事实源是 Git 可见 JSON（事件记录树只在 main 工位携带，`Publish` 一律在 main 工位执行），不是任务、线程 ID、IDE 消息或聊天历史。类型/状态/分类、发布与恢复流程、分支退役守卫和数据边界的完整合同见 `WORKFLOW_EVENT_PROTOCOL.md`。

## Current Repository Interpretation

2026-08-03 起 `main` 已是纯共享层（模板层）：项目目录（`01_Games`、`04_Comics`、`03_Release_Packages/SampleRenPy`）已剥离，项目身份收进 `00_AI_HANDOFF/PROJECTS.md`，内容实体一律以所属 `codex/<slug>` 分支为准（分支内目录形态以分支现状为准：dice/sample-non-en/sample-renpy/head-will-roll 已于当日拍平为根级 `<项目名>/`，sample-comic 已于 2026-10-18 拍平为 `SampleComic/`）。治理约束新工作：保持提交职责单一，项目内容只进所属分支，共享层改动以 `main` 为已接受集成基线。2026-10-18 起共享层活读化：项目分支不携带共享层副本（根 `AGENTS.md`/`README.md` 为指向 main 工位的薄 stub）、不再 merge main。
