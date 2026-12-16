# AI 辅助翻译与定点试校工具套件（纯 Python 3 标准库 + 离线工作台）

本目录提供一套完全本地、零第三方依赖、确定性的脚本工具，用于把 ParaTranz 导出的词条与术语表串成**防跑偏、可审计**的五步闭环：
**① 只读快照盘点 → ② 分层抽样与盲测封签指南 → ③ 切批与动态术语切片 → ④ 翻译/试校（本地或网页端工作台） → ⑤ 同口径 QA 硬门禁 + 盲测审计 + 导出 ParaTranz JSON**。

## 工具清单

| 文件 | 作用 |
|---|---|
| `inspect_pz_snapshot.py` | **第 0 步只读盘点**：直接读取分页 `s*.json` + `files.json` + `terms*.json`，统计按文件 × `stage` 的条数、词数与格式健康度（换行全丢率 / 半角直引号率 / 英文照搬率），区分早期机翻底稿与人工在审稿，并列出可直接用于 `--key-filter` 的完整事件候选清单 |
| `extract_style_samples.py` | 从已校对成品（默认 `stage >= 5`）按短/中/长与**文件体量平方根加权**分层抽样（支持直接读取多分页 `s*.json`、自动去重、样本带 `id`，动态生成匹配已覆盖文体与标记的提示词），同时写出配套 `*.meta.json` 抽样清单供下游盲测审计 |
| `build_web_packs.py` | 筛选待译/待校词条（支持直接读取多分页 `s*.json`、`--mode translate\|review`、按 `stage`/文件名/`--key-filter` 过滤），**默认保留 `key` 并保护同事件/同前缀逻辑组不腰斩**，按 A 档硬术语 / B 档语境参考术语分级动态注入（豁免 `/专名/` 斜杠术语），自动封签 `style_guide_sha256` 与切包时间，扫描多引擎占位符/标签并估算 Token |
| `qa_check.py` | 本地确定性 QA 硬门禁与审计器：校验 ID 覆盖、空译文、多引擎占位符/富文本标签（`<<...>>`、`%var%`、`{...}`、`%s`、`<tag>`、`[tag]`、`\\n`）多重集合计数、换行、数字、连续英文及 `/english/` 残留、成对 `/斜体/` 与 `*强调*`、中文直引号，以及多选译名/同条多次计数/多处斜杠计数；支持 **`--compare-baseline` 一键同口径对照原译**、**`--render-diff` 自动生成对照 Markdown**、**`--audit-guide` + `--samples-meta` 核验盲测隔离（抓切包后改指南与样本外 ID 越界引用）**，全 PASS 可导出 ParaTranz 初稿 JSON |
| `web_workbench.html` | 单文件离线 HTML 协作工作台：双击即用（不联网、零插件），加载 `pack_*.json` 一键复制给网页端 AI，贴回译文实时校验（含严格换行、B 档开关、A/B 档徽章与核心 QA 规则）并下载结果 JSON |
| `test_mt_tools.py` | 纯离线单元测试脚本（`python test_mt_tools.py`），覆盖盘点、多分页自然序加载、去重加权抽样、事件分组与 `key` 保留、斜杠专名 A 档分级、多引擎标签/残英文/多处斜杠 QA、一键同口径对照及盲测审计（含篡改指南与样本外 ID 负例） |

## 输入数据格式兼容说明

- **词条文件（`--strings`，支持传多个文件、通配符或目录）**：直接兼容 `Invoke-Paratranz.ps1 -Action StringsAll` 产出的 `strings_all.json`、分页导出的 `pz/s*.json`（按自然页码顺序自动合并并按 `id` 去重），以及单个 ParaTranz 文件 JSON（对象数组，每条含 `key`、`original`，可选 `id`、`translation`、`stage`、`context`、`file`）。
- **术语文件（`--terms`，可传多个分页文件或通配符）**：直接兼容 `Invoke-Paratranz.ps1 -Action Terms` 产出的分页 JSON（含 `results` 数组），也兼容纯术语数组 JSON（每条含 `term`、`translation`，可选 `variants`、`caseSensitive`、`note`、`pos`）。

## 防跑偏五步标准命令（试校 / 翻译通用）

```powershell
# 0. 运行本套件纯离线单测
python tools/mt/test_mt_tools.py

# 1. 只读盘点快照：看清各文件×stage 健康度（区分机翻底稿与人工在审稿），挑选完整事件候选
python tools/mt/inspect_pz_snapshot.py `
  --strings local_work/pz_export/s*.json `
  --files local_work/pz_export/files.json `
  --terms local_work/pz_export/terms*.json `
  --target-stages 1

# 2. 【阶段 A：盲测出指南】从已校对成品抽样，生成 samples.md 与 samples.meta.json
#    仅依据 samples.md 撰写并定稿 local_work/guide.md，定稿后即锁定，不得再看考题回头改写！
python tools/mt/extract_style_samples.py `
  --strings local_work/pz_export/s*.json `
  --files local_work/pz_export/files.json `
  --terms local_work/pz_export/terms*.json `
  --min-stage 5 `
  --max-samples 60 `
  --max-words 9000 `
  --out local_work/samples.md

# 3. 【阶段 B：切包】用锁定的 guide.md 切包（定点事件可直接用 --key-filter，自动封签 guide SHA-256）
python tools/mt/build_web_packs.py `
  --strings local_work/pz_export/s*.json `
  --files local_work/pz_export/files.json `
  --terms local_work/pz_export/terms*.json `
  --style-guide local_work/guide.md `
  --mode review `
  --target-stages 1 `
  --file-filter "events_batch" `
  --key-filter "<从第1步选出的完整事件前缀>" `
  --out-dir local_work/pilot_packs

# 4. 严格基于 pack_001_prompt.txt（或用 web_workbench.html 配合网页端 AI）产出 local_work/pilot_out/pack_001_out.json

# 5. 一键同口径 QA 对照 + 盲测审计 + 生成对照报告（必要时可追加 --export-pz 导出初稿）
python tools/mt/qa_check.py `
  --packs-dir local_work/pilot_packs `
  --trans-dir local_work/pilot_out `
  --strict-newline `
  --compare-baseline `
  --audit-guide local_work/guide.md `
  --samples-meta local_work/samples.meta.json `
  --render-diff local_work/diff_report.md `
  --report local_work/pilot_qa_report.json
```
