# 协作翻译个案经验汇编

核对日期：2026-10-16

本文件是跨项目协作翻译（平台词条翻译与校对）的个案经验汇编，条目来源为 SampleBinaryRPG 项目 `workflow/EXPERIENCE_LOG.md`「记录」表中「处置」列标为 `absorbed-shared` 的记录（CASE-EXP-002/005/006）；该日志行首另有「值得共享」标记，属另一类记录。规则正文在 `../stages/S3_COLLABORATIVE_TRANSLATION_ZH.md`（见其「质量进入门槛」节）；本文件只作检索与出处引用，不复述规则。

## CASE-EXP-002 译员上下文与工程映射分离

平台 context 只放出现位置、文本用途和必要翻译约束；完整 occurrence、identity、写回路径和 AI 判断依据留在本地 registry，不进平台。译员看到的是干净上下文，工程回填信息不暴露到协作端。

## CASE-EXP-005 初稿携带口径

首次上传文件可携带明确标记的待校对初稿——只写 translation、进入 stage 1，机器稿不能冒充终稿，既有人工译文保持不动；翻译与校对结论由平台协作者决定。

## CASE-EXP-006 术语三层清单

规范术语只能有一个主译；反复出现的特殊源句式可因协作价值保留，但必须注明不可机械替换；一次性普通短语移出术语库。术语更新不自动改正文，旧译冲突走「有疑问」复核。

出处指针：`<WORKTREES_ROOT>/<project-slug>/SampleBinaryRPG Ambitions/workflow/EXPERIENCE_LOG.md`（实体在 `codex/sample-binary` 分支）。