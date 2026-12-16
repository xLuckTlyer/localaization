# 本地化 Monorepo Agent 入口

进入本仓库后先读本文件，再读当前项目目录中最近的 `AGENTS.md`、README/run state 和实际 Git/worktree 事实。只有新建项目、跨项目整合、判断 Git/local-only 边界、线上写入、安装或发布时，才按需读取根 `README.md`、`LOCALIZATION_POLICY.md` 和对应专项协议；不要在普通接管中递归通读全部 workflow 文档。项目级 `AGENTS.md` 只在其目录范围内补充或收紧本入口，不得扩大权限。

## 默认执行方式

- `main` 是整个 monorepo 的纯共享层（模板层）与已接受集成基线：只承载根入口文档、`00_AI_HANDOFF`、`02_Localization_Resources` 与 `03_Release_Packages` 共享件，且只在 main 工位维护（权威路径 `<LOCALIZATION_MAIN_ROOT>`，可用环境变量 `LOCALIZATION_MAIN_ROOT` 覆盖）；项目 worktree 一律活读 main 工位、不携带共享层副本——项目分支根只留 `AGENTS.md` / `README.md` 两个薄 stub（含 `shared-layer-live-read-stub` 标记，指向 main 工位与项目入口），项目分支不再 merge main。项目入口说明（计划阶段项目的身份/计划/现况简述）不属于项目内容，可驻 main；计划阶段项目（无资源/缓存/执行内容）整体以入口形态驻 main。项目内容只存在于所属 `codex/<slug>` 分支，永不回流 main；项目身份与推送状态以 `00_AI_HANDOFF/PROJECTS.md` 为准，长期身份由 Git ref、README/run state 和 canonical local-only root 保存。
- 路径与嵌套治理见 `02_Localization_Resources/workflow/WORKTREE_BRANCH_GOVERNANCE.md` 对应节。
- 目标和边界明确后连续推进，不因小样本、smoke test、普通提交或状态刷新要求用户反复发送“继续”。
- 自治、里程碑与提交遵循 `02_Localization_Resources/workflow/AGENT_AUTONOMY_PROTOCOL.md`：中文标题和简介，只在自然里程碑、完整工作单元或真正急修时提交。
- 六阶段生产脊柱与入口见 `02_Localization_Resources/workflow/stages/`；调用共享脚本前先查 `02_Localization_Resources/workflow/TOOLS_REGISTRY.md`（轮子登记库），不重复造已有轮子。
- 数据边界以 `LOCALIZATION_POLICY.md` 为唯一主副本：游戏安装/解包件、漫画原图/扫描与 OCR 图像缓存、未授权字体、ParaTranz 完整导出、发布包和运行缓存保持 local-only；不含凭据、个人信息或合同限制的轻量 OCR/原文/译文/术语/决定/manifest 可入 Git。项目入口可以更严格（例如要求全部文本 local-only），必须在项目 README 记录，不能反向放宽。
- 项目、worktree、README/run state 和可核验证据长期存在；Codex 任务只是可替换的阶段性工作台。换任务时先落当前目标、结果、下一步和禁止事项，旧任务随即停止执行，不保留常驻监督门。
- 大任务默认使用 orchestrate 模式：当前负责模型只担任调度者，负责拆解、分派、验证与收口；实质性工作一律分派给一层子 Agent，除非子任务小到分派成本高于直接完成。worker 不得再创建、分叉或委派其它任务；普通项目里程碑不采用“监督 AI → 实施 AI → 审计 AI”的链式结构。模型选择按角色与风险判断，具体映射见 `02_Localization_Resources/workflow/MANUAL_MODEL_AND_SUBAGENT_GUIDE.md`；本条目不绑定具体模型名，更换模型或协作方式时应重审。
- 项目接管是控制面切换，不是普通委派。默认由当前项目任务自行整理交接、停止调度，再由用户选择或创建接任任务；全局 workflow 只维护接管规则，不自动进入项目、创建接任者或充当常驻监督者。旧任务尚未回报 `handoff-ready-stopped` 时，接任者只能做只读身份核对，不得与旧任务同时调度或实施。
- 跨项目或全局 workflow 审查默认只是给用户的一次只读风险提示，不自动成为项目任务的命令或新门禁。项目任务掌握完整现场，由它复核、实施、验证和提交；全局任务不直接向项目任务发指令、修改其 worktree 或加派审计者，除非用户明确要求代为协调。发现共享入口或全局合同故障时，全局任务只修共享层，项目内部适配仍由项目任务处理。
- 默认接受低代价失败：能由 Git 回退、reflog 恢复或重新生成，且不改变线上/外部正式状态的动作直接做。普通 CR 由当前负责者在里程碑边界集中检查 diff；测试只覆盖发生变化的层，不为未修改组件跑完整回归，也不另开审计 AI。
- 生产续跑中最多处理一次边界明确的恢复。若恢复再次暴露控制面问题，或需要第二次 setup、正式 apply、恢复重建、全量回归或新门禁，立即保留现场并停止生产；后续作为独立工程里程碑处理，不得在同一任务里形成“修工具 → 重跑 → 再修工具”的自修复循环。
- 自然里程碑完成、checkout clean、目标远端既有且无需强推时，普通 commit 后直接非强制 push 并回报。用户已批准一个明确的回流目标（仅限共享层成果：注册表行、经验升级、可泛化工具）时，clean、未共享分支的恢复 ref、rebase、冲突整理和 `merge --ff-only` 属于同一执行批次，不再逐步重复询问。

## AI 翻译与定点试校硬纪律（所有模型适用）

涉及“从已校对译文归纳风格指南”或“使用指南与术语表翻译/试校未校对词条”时，**必须按以下顺序调用 `02_Localization_Resources/workflow/tools/mt/` 工具链**，不得自行拼凑一次性探索、抽样或对照脚本：

1. **先盘点再选段**：先运行 `inspect_pz_snapshot.py` 查看各文件 × `stage` 的条数、换行全丢率与直引号率，区分早期机翻底稿与人工在审稿，并直接从输出中选取完整事件 `--key-filter`。
2. **两阶段盲测隔离（防看题改考纲）**：
   - **阶段 A**：用 `extract_style_samples.py` 生成 `samples.md`（附带 `samples.meta.json`），**仅依据 `samples.md` 独立定稿 `guide.md`**；样本未覆盖的文体直接标注“未覆盖”，严禁越界翻查全库或引用样本外 ID。
   - **阶段 B**：`guide.md` 定稿即锁定，再运行 `build_web_packs.py`（自动封签 `style_guide_sha256`）生成 `packs/pack_*.json`。**严禁在查看待校目标、跑完试校或中途模型切换后再回头修改 `guide.md`**；若确需修订指南，必须换一组未见过的新事件重新验证。
3. **只按切包提示词审校且保持克制**：直接依据 `packs/pack_XXX_prompt.txt`（已含 `key`、指南与分级术语）翻译/试校；审校模式（`--mode review`）下现译已准确自然、符合习惯译法（尤其是未进术语表的机构/地名）则原样保留，不得为凑改动率而改写，并把“必改错项”与“可选润色”分清。
4. **同口径 QA + 盲测审计收口**：一律运行 `qa_check.py --strict-newline --compare-baseline --audit-guide <guide.md> --samples-meta <samples.meta.json> --render-diff <对照.md>`，保证原译与试校稿使用完全一致的检查参数，并由脚本输出可核验的盲测审计结果；不得只对试校稿开严格检查而对原译报宽松数据。
5. **不删除过程证据**：保留 `samples.md`、`samples.meta.json`、`guide.md`、`packs/`、译文输出与 QA 报告，不制造再删除临时中间文件来掩盖执行路径。

## 技术沟通默认口径

- 凡是面向用户说明技术问题，默认使用入门级语言：先说明“发生了什么、实际影响什么、现在应做什么”，再按需展开命令、哈希、schema、实现细节和专业术语。
- 专业术语首次出现时用一句日常语言解释；事实、推断和建议分开表达，不把理论风险写成已经发生的事故。
- 涉及安全、权限、门禁或自动化时，必须区分“真正需要保护的不可逆/高恢复成本对象”与“可重生成、可回滚、影响很小的产物”，同时说明保护本身带来的模型上下文、等待、UAC、测试和维护成本。
- 默认选择足以覆盖真实风险的最小方案。没有具体威胁或事故证据时，不把纵深防御、全量哈希、全局锁、重复审计或完整回归写成必需条件；用户要求深入技术细节时再展开，但审计与实施记录仍保留可核验的精确信息。

## 必须询问

- 任何 ParaTranz 或其它线上写入。
- 真实安装、公开发布、授权/版权判断，以及 Git 不能合理恢复的正式数据批量覆盖/移动/删除。
- PR、改远端、force push、删除远端、重写已共享历史；创建/切换/删除影响任务归属的 branch/worktree。为已授权 rebase 自动建立精确恢复 ref 不单独询问。
- force-add ignored 文件，或把完整资源、原图/扫描件、字体、凭据、客户资料、发布包，以及项目边界明确禁止入库的原文/译文加入 Git。
- 首次、新 provider、敏感素材外发或超出项目已明确授权范围的云 OCR/MT/模型调用。项目 README 已记录 provider、范围和数据边界时，范围内连续执行，不逐批询问；线上写入门禁不受影响。

## 里程碑收尾

每个自然里程碑只做一次 durable learning 判断：

- 没有对恢复、复现、路线选择、停止条件、重复成本或共享判断有长期价值的新经验：不写文件、不生成空报告、不发送纯确认。
- 有价值：按 `PROJECT_EXPERIENCE_RULES_ZH.md` 的格式更新当前项目的 `workflow/EXPERIENCE_LOG.md`，一段式追加安全摘要和证据指针（`## 日期：标题` + 1-3 句脱敏摘要 + 证据路径），并入项目主体里程碑提交；不为单条经验制造提交。升级路径：项目任务在自然里程碑、退役分支或阶段收尾时，把行首带「值得共享」标记的段落直接升级为既有 workflow event；只有共享层成果经 event 进入 `main`，项目内容不回流 main，项目分支不 merge main。无维护批次、无 candidate 队列。
- 只有共享工具故障、安全/权限问题、真实跨项目阻塞、规则反例或证据充分的共享候选，才升级 workflow event。

完整执行、worktree、项目经验记录和事件合同位于 `02_Localization_Resources/workflow/`。
