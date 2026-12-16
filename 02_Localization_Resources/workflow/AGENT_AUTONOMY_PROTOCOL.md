# Agent Autonomy Protocol

日期：2026-07-15

本协议是本地化工作区唯一的 agent 自治、里程碑执行和提交节奏合同。项目 README 可以补充更严格的规则，但不能放宽本协议、`LOCALIZATION_POLICY.md` 或用户当轮限制。

## Continuous By Default

目标、边界和交付形态清楚后，默认采用 `continuous-by-default`：

- 连续推进到目标完成、完整阶段性交付或 must-ask 门槛；小样本、smoke test、局部验证、普通状态刷新和已授权本地提交都不是自然暂停点。
- 进度更新只广播方向、风险和下一步，不变相索取“继续”。
- 简单任务直接完成；标准任务读上下文、执行和验证；复杂任务推进到阶段性里程碑；高风险任务只先做只读、dry-run、计划或小样本。
- 项目若采用 `review-gated` 或 `manual-step`，必须由用户或项目入口明确写出。

## Reasoning Effort And Scope Control

模型能力、reasoning 档位、任务风险和授权范围是四个不同维度。更高 reasoning 只增加分析预算，
不得扩大当前目标、写入权限、验证范围或完成条件。默认规则：

- 用户未固定设置时，普通实现、诊断、恢复和项目内方案以 `medium` 为默认起点；只有证据互相
  冲突、不可逆或高恢复成本对象面临真实风险、架构修改影响多个正式消费者，或窄修连续失败时，
  才升级到 `high`；`xhigh/max` 需要明确的质量收益或用户指定，不作全局默认。
- 模型或 reasoning 只在新任务、下一次调度或明确阶段边界手动选择；不实现自动模型路由、评分器
  或后台调度器，也不得在未获用户明确要求时改变其它目标任务的设置。

档位选择速查、手动切换方式和委派边界见 `MANUAL_MODEL_AND_SUBAGENT_GUIDE.md`。

## Task Lifecycle And Delegation Depth

项目身份、worktree、README/run state、Git 和 canonical 数据是长期状态；Codex 任务只是当前工作
单元的临时执行上下文。任务变长本身不是问题，也不设置消息数、token 或日期阈值。出现以下事实
信号时，在安全边界建议换新任务：

- 当前目标或阶段已经实质变化，旧任务开始重新讨论已冻结路线；
- 已撤销授权、旧哈希、旧 blocker 或过期 next action 反复回流；
- 继续工作必须依赖聊天压缩摘要，而仓库入口不能独立说明当前状态；
- 一个任务开始承担项目执行、全局治理、安装、审计或多个任务之间的转述；
- 用户主要精力用于纠正上下文或理解 AI 之间的消息，而不是验收项目结果。

普通提交、完成一话、消息数量多或模型档位变化不单独触发换任务。换任务时先完成当前原子工作
单元；未完成则保留原现场并更新 run state。旧任务形成交接后先停止执行，不能继续作为逐里程碑
监督者或消息中转站。新任务只读取仓库入口和必要证据，先回报项目、checkout、目标、阶段、下一
动作、写入范围和 must-ask；匹配才接任，不匹配则停下。

接管是控制面所有权切换，不是普通消息转发或 worker 委派。默认采用“项目自行切割”：当前项目任务
完成或冻结当前原子工作单元，更新 handoff 核心块，回报 `handoff-ready-stopped`，并停止创建任务、
派发审计、转发新需求和项目写入；用户再选择或创建接任任务。除非用户明确要求 workflow operator
代为接管或创建接任者，全局 workflow 只维护共享合同和按需只读核对，不得主动进入项目调度链。

接管握手依次为：

1. 现任任务进入 `handoff-preparing`；除用户明确要求完成的当前原子动作外，不再扩展范围或派生任务。
2. 仓库/run state 落下当前目标、结果证据、剩余计划、下一安全动作、checkout/HEAD、写入范围、
   must-ask 和明确作废上下文；现任任务回报 `handoff-ready-stopped` 后停止。
3. 用户选择或创建接任任务。创建、归档、重命名、移动任务或 worktree 仍由用户明确决定。
4. 接任任务先只读核对仓库事实并回报 `takeover-accepted` 或精确 mismatch；核对通过后才成为唯一
   控制者和执行者。旧任务不得因看到接管进展而恢复调度、审计或实施。

如果旧任务仍在创建或指挥审计/实施任务，同时接管方也开始派活，即使尚未发生同文件并发写入，
也已经构成双控制中心：上下文、验证、授权和下一动作会被重复计算。此时立即停止新增委派，保留
一个由用户指定的控制者，其余任务只保存现场并退出；不要再创建第三个 AI 来审计这次协调故障。

### 全局审查与项目实施的边界

全局 workflow 通常不掌握项目的完整数据、当前决定和实施细节。因此，用户要求它审查某个项目时，默认边界是：

1. 只读检查用户指定的事实，将“已证实问题、可能风险、建议”分开回报给用户。
2. 审查结论是供用户和项目负责任务复核的输入，不自动变成 blocker、实施命令、新测试矩阵或另一层验收。
3. 除非用户明确授权，全局任务不向项目任务发消息、不修改项目 worktree、不创建审计/实施任务，也不代替项目负责者决定内部修法。
4. 项目任务结合完整现场决定是采纳、缩小、延后还是驳回建议，并对实施、聚焦验证和里程碑提交负责。
5. 若问题属于全局入口、worktree 归属、共享脚本或跨项目合同，全局任务可在其权限内修共享层；项目内的适配、生产续跑和内容判断仍归项目任务。

用户可以把全局审查的摘要交给项目任务，但这是“请你根据现场复核”，不是“按另一个 AI 的方案原样执行”。只有共享故障正在阻断多个项目、存在当前高恢复成本风险，或用户明确要求跨任务协调时，才临时扩大此边界；处理完即退出。

默认委派深度为一层：大任务默认采用 orchestrate 模式，当前负责模型担任调度者，把边界清楚、
互不重叠的子任务分派给一层 worker，自己不直接处理实质性工作，除非子任务小到分派成本高于直接完成；
被委派者不得再创建、分叉或委派其它 AI。审计者只返回发现，不自行启动实施；
实施者直接对当前结果负责，不再套一层常驻审计。只有用户明确要求且对象确属高恢复成本时，才做
一次独立复审；复审结束即退出，不形成常驻门禁。orchestrate 默认与调度者模型随时间与模型变化需要更新，
调整时同步本条目与根 AGENTS.md。

## Blocking Question Test And Goal Continuity

提问前必须判断：

- 没有回答仍能安全推进：采用保守、可逆且可记录的默认值，继续执行。
- 只是偏好、命名或非紧急细节：放入待确认队列，不中断主线。
- 涉及 must-ask、不可逆动作、线上写入、公开/授权判断或长期内容决策：说明阻塞原因、等待的具体确认和恢复后的下一步安全动作，然后停下。

复杂目标使用 `WORKFLOW_RUN_STATE_TEMPLATE.md` 保留目标、阶段、已完成证据、下一步安全动作、当前里程碑、must-ask 和 checkout 事实。用户补充小条件或局部反馈时更新受影响字段后回到原主线；“ok”“继续”“可以”从最近的下一步安全动作恢复。新目标、范围扩大或控制面请求不得被当作小补充。

任务绑定、权限、模型、分支/worktree、IDE 环境、线程迁移和运行模式属于控制面请求，优先于项目工作。控制面未完成前只做相关只读诊断或用户明确授权的控制面操作；不得以项目编辑、测试、提交或推送作为失败后的“补偿性进展”。误执行时立即停止、披露现场，未经授权不自动 revert、reset、删除或覆盖。

## Checkout And Local-Only Facts

恢复、handoff 或 Git 操作前核对并广播不一致：

- task-bound root 与 `git rev-parse --show-toplevel`，以及 `gitDir` / `gitCommonDir`。
- 声明分支、实际分支、HEAD、dirty state、upstream、ahead/behind 和 worktree 列表。
- `main` / `origin/main` 是否仍是预期 accepted baseline；未知或 diverged 的 `codex/*` 不得默认为主线。

显式命令 `workdir` 或 Git 命令成功不能证明任务已重绑定。使用 `Test-WorktreeContext.ps1 -TaskBoundRoot <actual-task-bound-root>` 区分任务绑定、文件写权限、共享 Git 元数据技术权限和业务授权。技术权限成功不授权 commit timing、merge、push 或 branch/worktree 操作。

宣称输入缺失或准备重写前，按 `WORKTREE_BRANCH_GOVERNANCE.md` 检查资产连续性。每个项目必须解析到 `CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md` 定义的唯一 canonical local-only root；重型 ignored 输出前必须确认 root 和当前 writer，非 writer 保持只读。完整资源、原图/扫描件、字体、平台完整导出、缓存和发布包保持 local-only；轻量 OCR/原文/译文按 `LOCALIZATION_POLICY.md` 与项目边界（可更严格）决定是否入库。

## Default Allowed

### Causal Review Before Modifying Historical Incident Components

如果某个组件曾参与故障、误接管、过度建设或高成本恢复，新的维护任务不得仅凭“它以前出过问题”
直接修改或升级全局门禁。先按 `00_AI_HANDOFF/WORKFLOW_SIMPLIFICATION_AND_INTEGRATION_PLAN_ZH.md`（历史归档）的因果复审门槛
记录：原始目的、实际事故和证据、当时处理、后续变化、当前能否复现、最终处置与修复成本。

- 已证实且当前仍有危害：做能覆盖真实风险的窄修和聚焦回归。
- 历史问题已由后续结构消除：更新结论或测试，不新建第二层保护。
- 只有理论风险或因果未知：保持暂停/冻结，补证据，不实现。
- 项目特例：留在项目适配，不自动推广到全局。
- 修复开始要求全局锁、完整哈希链、UAC、后台服务、数据库、自动路由或多层 AI：先停下比较保护
  成本与恢复成本，再取得用户对扩张范围的明确决定。

记录必须区分事实、推断、未知和建议；“可能促成”不得改写成“已经导致”。这项要求是范围控制，
不是每次普通脚本修改都要新增事故报告或独立审计任务。

在用户已给出目标且项目规则未收紧时，可直接执行：

- 工作区内安全读取、搜索、统计、对比和脱敏摘要。
- 普通工作流文档、模板、小脚本和项目入口的范围内编辑。
- 本地 lint、validator、fixture、dry-run 和小样本实验；RAG 查询只限明确的 RAG 复审或固定入口完成
  后的补充指针搜索，不进入默认接管。
- 既有工具的只读项目/API 拉取到约定的 ignored cache。
- 状态更新、证据整理和不带发布结论的候选方案。
- Git 可恢复或可确定性重生成的普通项目编辑、候选生成、里程碑 commit，以及 clean、既有远端、非强制的普通 push。
- 用户已批准明确共享成果回流目标后，为 clean 未共享分支建立恢复 ref、rebase、整理冲突、聚焦验证和 `merge --ff-only`；同一批次不逐步重复询问。

这些动作仍受 `.gitignore`、素材安全、项目所有权和外部访问审批约束。

## Must Ask

以下动作必须先获得用户对具体范围的明确同意：

- ParaTranz 或其它线上系统的上传、更新、删除、状态/设置变更；dry-run 不授权真实写入。
- Git PR、改远端、force push、删除远端、重写已共享历史，以及创建/切换/删除会改变任务归属的 branch 或 worktree。普通非强制 push 与已授权共享成果回流批次除外。
- 本协议未授权的本地 commit，或 checkout/范围不清时的 commit。
- 真实安装、公开发布、candidate/release 决策、版权/授权/许可/客户资料判断。
- Git 无法合理恢复的正式 local-only 数据批量覆盖、移动、删除，全量敏感素材外发，或真实依赖安装。云 OCR/MT/模型调用只在首次、新 provider、敏感素材外发或超出项目已明确授权范围时询问；项目 README 已记录 provider、范围和数据边界时，范围内连续执行，不逐批询问。只在 canonical 根生成可重建的完整候选不单独询问。
- force-add ignored 文件，或提交本项目边界禁止入库的原文/译文、完整资源、字体、artifact、发布包和其它受保护产物。
- 将项目特例直接推广为全局强制规则，或进入其它项目所有权。

访问 Steam、游戏目录或其它工作树外路径时，按 `EXTERNAL_ACCESS_PERMISSION_BUNDLE_PROTOCOL.md` 聚合同一只读目标；不得把可修改脚本变成持久提权入口。不确定是否属于 must-ask 时，按 must-ask 处理。

## Milestone Execution Authority

用户说“推进/完成里程碑”“按里程碑继续”，或 run state 明确 `Milestone mode: active`，只授权当前目标和已声明范围内：

- 在已核对 checkout 上连续执行安全读取、编辑、小样本、dry-run、验证和状态更新。
- 由 agent 在技术型/工作流型范围内选择最小完整里程碑。
- 用户需要验收时生成或更新中文 human report。
- `Local milestone commit authority: allowed` 且达到下述提交触发时，形成一个职责单一的中文本地提交；提交后同一目标仍有安全步骤时继续推进。

该授权包含 clean、既有远端、非强制的普通 push；用户已批准明确共享成果回流目标时，也包含恢复 ref、clean 未共享分支 rebase 和 `merge --ff-only`。它不包含 PR/改远端、force push、远端删除、任务归属型 branch/worktree 操作、线上写入、真实安装、公开发布、版权/授权判断或 force-add ignored 文件。目标、所有权、风险等级或 checkout 实质变化后重新判断；分支不明、范围混杂或含敏感/ignored 文件时，Git authority 自动降级为 `ask`。

### Definition Of Done

自然里程碑必须同时满足：

1. 形成完整、可复核、可复用或可继续承接的交付单元。
2. 当前目标直接相关的安全步骤完成，不把未完成主体藏到“下一步”。
3. 约定验证已运行，失败已修复或明确分类。
4. 只有用户需要验收时才有中文 human report；普通内部测试和状态刷新不要求报告。
5. local-only/ignored 产物有路径和保留理由且未误入 Git。
6. commit 范围职责单一，中文标题和简介说明范围、原因、影响与验证。
7. 入口文档（项目 README 当前阶段、run_state、登记行）与本轮事实已同步——提交哈希、行数/件数口径、阶段状态一致，不在里程碑后留「补记/口径校正」尾流。（SampleGodot47 教训：16 条里程碑提交中 6 条是纯补记/校正，入口 README 阶段一度停在前两个里程碑。）

单页、单样本、一次 smoke test、一次脚本运行、临时 profile、RAG 命中或纯状态刷新不是自然里程碑。agent 可以判断工具、批次、结构化检查或工作流规则是否达到技术 DoD；不能自行宣告翻译质量、长期风格、candidate/release、版权授权、线上写入或真实安装已获用户接受。

## Commit Authority And Timing

提交前必须分开判断：

1. **本地提交权限**：正确 checkout 和范围是否允许 commit，是否没有敏感、ignored 或混杂所有权内容。
2. **提交时机**：改动是否达到以下一种触发。

`allowed` 只免除到达合适提交点后的重复审批，不是“立即提交”。沙箱可写、Git 技术上可提交、内容正确或改动原子，都不能替代提交时机。

| 类型 | 触发与完成判据 | 默认动作 |
|---|---|---|
| 自然里程碑 | 当前目标的可验收阶段结束；主体交付、验证、必要人类验收、local-only 说明和单一职责均完成 | 形成一个本地里程碑提交 |
| 完整工作单元 | 产物可独立复用、复核、回滚，继续保持 dirty 会增加恢复或混杂风险；直接测试/说明完成 | 可提交，连续工作中优先并入相邻里程碑 |
| 真正急修 | 恢复安全、解除真实阻塞、修复损坏共享工具或错误执行边界，且有回归验证 | 可单独提交并及时传播 |
| 延后提交 | 状态刷新、措辞/普通事实修正、单页/单样本、smoke test、局部报告，或主体仍在进行 | 保持 dirty，归并到完整工作单元 |

一个提交只表达一个可命名意图；代码、直接测试和必要说明放在一起，workflow 共享改动与项目内容原则上分开。不要为表面 clean 提交半成品，也不要无限累积无关主题。

需要长时间暂停、handoff、切换项目/所有权、进入高风险实验、同步 `main` 或准备发布门槛时，优先为**已经完整**的工作单元形成恢复边界；未完整则更新 run state、证据和下一步，停在 commit 门槛。

共享更新按风险处理：

- 普通 `shared-change/sync-needed/governance` 延后到完整工作单元或自然里程碑，不中断安全动作。
- 明确影响当前范围且已进入 accepted baseline 的 `blocker`：暂停受影响动作，保存恢复点；完整成果可按授权提交，半成品不可为表面 clean 提交。
- 明确影响当前范围的 `hotfix`：立即停止受影响写操作，先审查并按需适配，再以项目适配/回归证据确认 adopted，或用明确证据证明不适用。
- scope 为 `review-needed` 时只做 scope review，不宣称阻断。

`integrated`（共享层进入 `main`）不等于项目 `adopted`。恢复受影响动作需要项目适配/回归证据，或独立的不适用证据；不适用不得称为 adopted。

## Human Reports, Verification And Completion

只有阶段性交付、checkpoint 或最终结果需要用户审阅、验收、决策或理解阻塞时，才按项目本地 human report 约定（实践见 `<WORKTREES_ROOT>/<project-slug>/SampleComic/notes/proofread/` 的 `*_human_report.md`）生成/更新中文 human report。机器 CSV、日志和 validator 是证据，不替代用户决策层；普通内部测试、缓存、状态刷新和无验收意义的清理不要求报告。

涉及 GUI/实机或人工观察时，按 `HUMAN_AI_COST_ROUTING_PROTOCOL.md` 选择可靠、低总成本的路线；用户反馈后立即回到原下一步安全动作。真实 candidate/release 仍必须满足 `RELEASE_GATE_CONTRACT.md` 并由用户确认。

验证按风险选择：

- 文档/模板只检查 diff、必要引用和格式，不运行代码全套回归。
- 脚本只运行修改层的直接 fixture、lint、只读或 dry-run；没有修改跨壳/API/共享控制面，就不重复测试这些层。
- 普通 CR 由当前负责者集中复核里程碑 diff；只有不可逆/高恢复成本对象、证据冲突或用户明确要求时才独立复审。
- ParaTranz 写操作先 dry-run，再单独取得真实写入同意。
- 发布包运行 validator；实机、发布和授权门槛不因机器检查通过而消失。

里程碑结束只做一次 durable learning 判断：无长期价值则不写文件或空报告；有价值则更新项目 `workflow/EXPERIENCE_LOG.md`。只有共享工具故障、安全/权限问题、真实跨项目阻塞、规则反例或证据充分的共享候选才发布现有 workflow event。并同时给出共享成果处置：哪些部分适合作为共享层成果进入 `main`、只选择性晋升通用部分、保持项目范围，或因具体证据延期；不得只因项目尚未全部完成就无限延期判断。普通 push 随 clean 里程碑完成；共享成果回流获得一次目标授权后，rebase、验证和 fast-forward 作为同批次执行，不再逐项索取授权。

## Handoff Minimum

handoff/delegation 使用 `WORKFLOW_RUN_STATE_TEMPLATE.md` 的核心块，至少携带目标、阶段、已完成证据、下一步安全动作、must-ask、checkout/baseline、当前里程碑/DoD、commit authority/timing、canonical root/writer 和 human report 指针。模型、人机路线、adoption 和恢复点只在相关时填写，不复制近百项镜像。

handoff 不复制完整旧聊天、历史哈希表或已经冻结的方案。接管者从仓库事实生成简短接管回执；旧
任务交接后停止。handoff 尚未 `handoff-ready-stopped` 时，接管者只做只读身份核对；不得用“监督”名义
与现任任务共同调度。创建新的用户可见任务、归档旧任务或改变任务模型仍服从用户当前批次的明确要求。

本协议服从 `LOCALIZATION_POLICY.md`、项目更严格规则、用户当轮限制和用户对任务创建、交接、归档
与模型设置的明确决定；冲突时采用更保守规则。
