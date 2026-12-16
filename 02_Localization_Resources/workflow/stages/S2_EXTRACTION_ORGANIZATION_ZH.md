# S2 提取整理（Extraction & Organization）

> 一句话：把文本变成稳定的翻译单元——每条都有 id、原文、上下文和位置，变量占位符有规则，译文将来能按回填映射写回原处。

> 适用条件：所有需要提取文本的项目，包括本地私人、无协作平台项目；无平台时输出直接作为本地翻译/校对表，不经过上传。

## 这一阶段做什么

- 发生了什么：S1 盘点完成后，从游戏/漫画里把文本提出来，整理成可协作、可回填的结构化产物。
- 影响什么：本阶段的稳定文本单元是 S3 翻译校对（平台项目同时上传）、S4 导回/写回、S6 差异更新的共同锚点；单元不稳定，后面每一步都要返工。
- 现在做什么：按下面的提取整理模板骨架建立产物；自动推进，默认不需要用户介入。

## 输入与输出

输入：

- S1 接入盘点结论（引擎、文本位置、字体资源）。
- 引擎规则参考：`../references/RENPY_LOCALIZATION_RULES_ZH.md`（Ren'Py 专用）。
- Godot 项目：`../references/GODOT_LOCALIZATION_RULES_ZH.md`（三产线提取、.translation 键恢复、ink 语料、.gdc 常量池）。
- 漫画侧：`../../comics/OCR_WORKFLOW.md`（OCR 提取与文本表）。

输出（默认放项目内工作区；不含凭据/个人信息/合同限制的轻量文本单元、术语、映射可按 `../../../LOCALIZATION_POLICY.md` 与项目边界入 Git，项目可更严格；原图、扫描件与缓存保持 local-only）：

- 稳定文本单元表：id / 原文 / 上下文 / 位置。
- 变量与占位符规则。
- 回填映射：译文 → 写回位置（文件、行、key、block）。

## 使用者介入点

- 自动推进；只有文本来源归属、重复原文去重归属等无法自动判断的取舍才询问用户。

## 标准步骤（checklist）

### 提取整理模板骨架

1. 稳定文本单元：每条记录 `id`、`original`（原文）、`context`（出现位置/用途）、`location`（文件与行或 key）。示例：

   ```text
   id: rw_c01_s003_d002
   original: "Hello, world."
   context: 对话，角色 A 对 B 的问候
   location: game/script.rpy:42（translate 块 rw_c01_s003）
   ```

2. 变量与占位符规则：按引擎语法列出必须保护的 token，形成检查规则供 S3/S4 复用。Ren'Py 示例（详见 `../references/RENPY_LOCALIZATION_RULES_ZH.md`）：`[pcname]` 等 `[]` 插值不译不改名；`{color=...}{/color}` 等 `{}` 标签原样保留；`%s`/`%(name)s` 数量与原文一致；显式 `\n` 与换行数一致。
3. 回填映射：译文 → 写回位置的一一对应；重复原文先去重，再经映射展开回填（参考 `../references/RENPY_LOCALIZATION_RULES_ZH.md` 第 4、11 节）。

### 非英语原文与语言中间层

S1 已确认原文语言 ≠ 协作语言（或平台以另一语言作为 reference）时，本条定义中间层与回填基准；原作为俄语、日语等非英语语言的项目按此执行。

- 稳定文本单元必须显式记录原文与参考语言的来源，例如「原文：俄语，取自源码内嵌文本；参考：英语，来自平台 reference 字段」，不允许只保留译文侧字段。
- 机翻/中间层底本只允许作为待校对初稿进入平台或本地待校对表，必须标注来源与生成方式（引擎、模型、日期）；回填映射的锚点一律以原文为准，不以中间语言译文为准。
- 抽查以原文为依据：中间语言参考本身可能偏离原文，不得据中间语言判定原文误译。
- 场景顺序不得按平台 key 排序推断（key 可能含哈希后缀）；需要场景上下文时按源码行/label 段重建，并标注互斥分支不可串读。

### 检查清单

- 单元 id 稳定，不随导出顺序漂移。
- 原文、上下文、位置三件套齐全。
- 变量/占位符/换行 token 在原文中登记完整。
- 回填映射覆盖每个译文到至少一个写回位置。
- 原文/参考语言来源已记录（原作为非英语语言时为必填项）。
- 场景位置由可核验源码位置（文件行/label 段）建立，未按平台 key 排序推断。
- Godot 项目：抽取面覆盖 `.scn` `_bundled` 值**之外**的内部资源记录（内嵌子资源 `name`、`AnimationLibrary._data` 键、`Animation` `resource_name` 与 `tracks/*` 显示赋值）——只扫 `_bundled` 会漏掉名称键面，后果与判据见 `../references/GODOT_LOCALIZATION_RULES_ZH.md` §2/§7 字节码变体；gdc 常量分类排除项须做**碎片复审**：与已译装配前缀（如 `[center]Can roll `）同文件的 very_short/identifier-shape 短词可能是拼接显示碎片（`one`/`infinite`/`of any` 实例见 SampleGodot44 热修报告 §8）。
- 漫画侧：页码完整、低置信度 OCR 已标记、阅读顺序已检查（见 `../../comics/OCR_WORKFLOW.md` 质量门槛）。

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。引擎规则见相关专项文档，拉取与写回脚本在 S3/S4 出现。

- `tools/renpy/rpy_embedded_scan.py`：提取 Ren'Py 嵌入式代码文案，按变量与字面量双端审计绿皮键。保留位置表，默认只送译未被 TL 覆盖的安全项（规则 §16）。

## 相关专项文档

- `../references/RENPY_LOCALIZATION_RULES_ZH.md`：Ren'Py 规则与风险参考（占位符、回填、检查最低要求）。
- `../../comics/OCR_WORKFLOW.md`：漫画 OCR 提取、文本表与质量门槛。
- `../LOCALIZATION_WORKFLOW_USER_GUIDE_ZH.md`：人工快速上手与角色边界。

## 恢复与常见问题

- 提取中断：单元表是幂等构建产物，重跑提取命令即可恢复，不回滚已确认结论。
- 原文变动：游戏更新后走 S6 差异流程，不重跑全量。
- 常见误区：把显示文本与代码 token 混在一条单元里；同一原文制造重复 id；上下文写成机器绝对路径导致跨机器不可读。
