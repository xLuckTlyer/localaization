# S3 协作翻译（Collaborative Translation）

> 一句话：把整理好的文本单元检查后在本地或平台上完成翻译与校对；有 ParaTranz（或其它协作平台）时按写入纪律上传，术语口径由用户拍板。

> 适用条件：翻译与校对始终适用；只有 `Collaboration: platform` 才执行平台写入。本地私人/无 ParaTranz 项目跳过上传，直接在本地表翻译校对，「质量进入门槛」同样适用。

## 这一阶段做什么

- 发生了什么：S2 的文本单元进入翻译与校对循环——平台项目变成平台上的词条，本地项目保持本地文本表。
- 影响什么：平台项目的上传是第一次在线写操作，授权纪律从这里开始；上传内容决定译员看到什么、S4 能拉回什么。本地项目不涉及线上状态，但同样受质量门约束。
- 现在做什么：检查产物 →（平台项目）dry-run → 用户确认 → 真实上传 → 平台翻译校对；本地项目直接在文本表上翻译校对。

## 输入与输出

输入：

- S2 提取整理产物（文本单元、变量规则、回填映射）。
- 协作平台信息（仅平台项目：ParaTranz 项目 ID、RemotePath 规划）。

输出：

- 平台词条（平台项目：原文/译文/key/context/状态）或本地翻译/校对表（本地项目）。
- 操作记录摘要（平台项目：写入前态快照、canary 结果、安全统计）；轻量原文/译文/术语是否入库按 `../../../LOCALIZATION_POLICY.md` 与项目边界决定，项目可更严格。

## 使用者介入点

- 确认上传（仅平台项目）：任何 ParaTranz（或其它在线平台）写入必须用户明确授权；dry-run 不是授权，去掉 `-DryRun` 执行真实写入前要再确认。本地项目跳过此项。
- 术语判断：规范概念的主译、变体与已决注释由用户/校对方拍板；已决注释应能直接指导译员，不留开放式候选。

## 质量进入门槛

校订开始前先过这道门。本节是 S3 的质量判据；个案与出处见 `../references/COLLABORATION_CASES_ZH.md`。

### 底本质量抽审

- 平台显示 100% translated、或「已上传的机翻初稿」都不构成质量证据；进入校订前先做分层抽样抽审（按文件、批次、文本类型分层）。
- 首次上传文件可携带明确标记的待校对初稿：只写 translation、进入 stage 1，机器稿不能冒充终稿，既有人工译文保持不动；翻译与校对结论由平台协作者决定。
- 抽审必须记录：抽样口径与条数、原文语言、机翻来源与生成方式；结论只覆盖被抽到的部分。
- 不同作品、不同批次的机翻底本质量会两极分化，不能据小样本给全篇定论。已核验实证：`codex/sample-unity-2019` 分支 `<WORKTREES_ROOT>/<project-slug>/SampleUnity2019/docs/M2_MT_PLAN_20261013.md`（机翻门禁与独立第二道门）、同目录 `S2_STYLE_GUIDE_ZH.md`。

### 场景与上下文复原

- 词条 key 可能含哈希后缀，平台列表顺序不等于剧情顺序；按 key 排序无法恢复叙事结构。
- 场景位置必须由源码行、label 段等可核验位置重建，并标注「互斥分支不得串成连续剧情」。
- 平台 context 字段只放出现位置、文本用途和必要翻译约束；完整 occurrence、identity、写回路径和 AI 判断依据留在本地 registry，不暴露到协作端。
- 已核验样例：`codex/sample-non-en` 分支 `<WORKTREES_ROOT>/<project-slug>/SampleNonEn/README.md`（场景阅读与俄语主导校订节）；同分支 local-only `<WORKTREES_ROOT>/<project-slug>/SampleNonEn/Loc/output/scene-pilot-20261016.md` 仅作路径指针，不复制其内容。

### 原文语言不等于协作语言

- 非英语原文（俄语、日语等）时，英语参考资料只是参考、不替代原文；判定误译以原文为依据，英语参考本身也可能偏离原文。
- 可复用结论：存在语言中间层时，抽审与校订都要以原文为准。

### 术语三层清单

- 规范术语只能有唯一主译；反复出现的特殊源句式可保留，但必须注明不可机械替换；一次性普通短语移出术语库。
- 术语更新不自动改正文，旧译冲突走「有疑问」复核。

### 质量结论的处置动作

- 「0 reviewed / 仅 99 disputed」这类平台状态意味着下一步要安排人工校订与复核；不得当成已验收、不得当成发布依据、不得据平台百分比声称质量。
- 校订产物必须区分「明确误译 / 待确认 / 合理意译 / 风格建议」，允许结论为「无需修改」；不得以逐字对应挑错，也不得为凑修改量改写。

## 标准步骤（checklist）

主干（平台项目）：执行 `../../paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md` 的「写操作」节，顺序不可省。本地/无平台项目跳过第 1-6 步的平台写入流程，直接在本地表翻译校对，并按「质量进入门槛」验收。

1. 读清单：项目 ID、远端路径、目标文件；判断可裁剪单记录 vs 不可原子批量写入。
2. 建写入前态：保存 Project / Files / StringsAll 可观测快照到 canonical local-only root。
3. 运行 `-DryRun -Force`，核对 effectiveRemotePath、计数、token/占位符/换行。示例：

   ```powershell
   # 在项目 worktree 根运行
   $main = if ($env:LOCALIZATION_MAIN_ROOT) { $env:LOCALIZATION_MAIN_ROOT } else { '<LOCALIZATION_MAIN_ROOT>' }
   $project = (Get-Location).Path
   powershell -NoProfile -ExecutionPolicy Bypass -File "$main\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1" -Action UploadFile -ProjectId <ProjectId> -FilePath "$project\<项目名>\file.json" -RemotePath <remote/path/directory> -DryRun -Force
   ```

4. 把 dry-run 输出、写入计划、快照边界、canary 与停止条件提交用户确认。
5. 获得明确同意后去掉 `-DryRun` 执行真实写入（真实上传固定用 PowerShell 7+ 的 `pwsh`）；按 清理后基线 → 最小 canary → fan-out 前边界 → 逐写回读 推进。
6. 写入后保存最终快照，记录安全摘要与不可观测残余风险。

停止条件（任一触发立即停，不继续 fan-out）：既有记录计划外漂移、出现重复 key、计数与计划不符、写入/回读语义无法确定、快照不完整。

平台项目在平台完成翻译与校对；本地项目在本地表完成，并等价执行抽样、初稿标记和复核要求。初稿（机翻/本地稿/人工稿）必须标为待校对。「平台显示 100% translated」只证明协作数据有译文，不证明人工验收，且不适用于本地项目。

SampleBinaryRPG 项目个案经验（译员上下文与工程映射分离 CASE-EXP-002、初稿携带口径 CASE-EXP-005、术语三层清单 CASE-EXP-006）：合并摘录与出处见 `../references/COLLABORATION_CASES_ZH.md`；其中译员上下文口径、初稿携带口径与术语口径均已提炼进本文「质量进入门槛」节。

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。本阶段条目：

- `Invoke-Paratranz.ps1`：唯一 ParaTranz API 入口（UploadFile / DeleteFile / UpdateString / UpdateFileTranslation）。
- `tools/mt/`（`inspect_pz_snapshot.py` / `extract_style_samples.py` / `build_web_packs.py` / `qa_check.py` / `web_workbench.html` / `test_mt_tools.py`）：本地只读盘点、盲测风格抽样、事件级动态术语切包、同口径 QA 对照与指南盲测审计套件。

## 相关专项文档

- `../../paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md`：写操作节为主干，含可观测快照与停止条件。
- `../../paratranz/docs/PARATRANZ_UPDATE_PLAYBOOK.md`：平台/脚本行为需要更新前必读。
- `../PROJECT_EXPERIENCE_RULES_ZH.md`：术语判断与踩坑经验的沉淀处。
- `../references/COLLABORATION_CASES_ZH.md`：协作翻译个案经验汇编（CASE-EXP-002/005/006 合并摘录与出处指针）。
- `../references/AI_MT_PIPELINE_ZH.md`：AI 辅助翻译与定点试校方法论（盲测隔离、动态术语切片、同口径 QA 门禁与 50–100 条试点门槛）。

## 恢复与常见问题

- 上传失败：先确认 PowerShell 版本与远端路径，再查清单「故障排查」节（401/403、multipart）。
- 误上传：不默认「本地 JSON 可一键恢复远端」；恢复能力以平台 API 实测为准。
- 常见误区：把 dry-run 当同意；批量写前不建写入前态；把初稿译文直接当最终结论；把「平台显示 100% translated / 机翻初稿已上传」当成质量已验收。
