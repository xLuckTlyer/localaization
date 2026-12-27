# AI 辅助翻译与定点试校工具套件 v1.8

本目录提供零第三方依赖、默认离线的脚本工具（仅 API 执行器可显式联网），用于把 ParaTranz 导出的词条与术语表串成**防跑偏、可审计**的翻译与审校闭环：
**① 公告与快照盘点 → ② 预扫、隔离结果 → ③ 阶段 A 盲抽定稿指南（过开跑闸），阶段 B 试点/全量分目录切包 → ④ 翻译或试校（试点过扩量闸再扩全量） → ⑤ 同口径 QA、全语料风格精检、纯中文剧本审读/补丁核真与新版本目录回写（禁对冻结目录 `--in-place`）、独立二审与导出**。

首次操作先读 [S3 操作流程](../../skills/s3-ai-translate-and-qa.md)（写手侧读[写手基线](../../knowledge/translation-craft-and-polish.md)，审校侧读[独立审校与排雷清单](../../knowledge/translation-audit-checklist.md)）。出现术语漂移、重复句误覆盖或复测失真时，查[防漂移知识卡](../../knowledge/ai-mt-anti-drift.md)。

## 工具清单

| 文件 | 作用 |
|---|---|
| `inspect_pz_snapshot.py` | **只读盘点**：直接读取分页 `s*.json` + `files.json` + `terms*.json`，统计按文件 × `stage` 的条数、词数与格式健康度（换行丢失 / 半角直引号 / 英文照搬），区分早期机翻底稿与人工在审稿，列出 `--key-filter` 完整事件候选 |
| `extract_style_samples.py` | 从已校成品（默认 `stage >= 5`）按短/中/长与**文件体量平方根加权**分层抽样（多分页自动去重、样本带 `id`），同步写出 `*.meta.json` 抽样清单供盲测审计 |
| `prescan_entities.py` | 从已校短条反查定译，预扫目标专名、抽取角色对白样本并生成声音卡模板 |
| `build_web_packs.py` | 筛选待译/待校词条（`--mode translate\|review\|audit`，按 `stage`/文件名/`--key-filter` 过滤并默认保护逻辑组不腰斩、`--omit-key`/`--omit-context`），支持跨语种词数/词边界与 Token 估算、`index.json` 输入构成拆解与非阻断 `W_CONTEXT_BLOAT`/`W_CONTEXT_HTML` 提醒、A/B 档术语动态注入（豁免斜杠专名）、自动封签 `style_guide_sha256`、`announcements_sha256` 与可选自定义次级参考卡 `--reference-card`（封签 `reference_card_sha256`，优先级严格低于公告与风格指南） |
| `run_mt_api.py` | 默认零联网预演（末尾汇总跨包待跑估算总 Token，纯展示不阻断）；授权执行支持 OpenAI 兼容接口与 Gemini、逐包 QA 返修、断点续跑、滚动锁表，并自动汇总独立二审报告 |
| `qa_check.py` | 本地确定性 QA 硬门禁与审计器：按 `index.json` 顺序校验 ID 覆盖、空译文、多引擎占位符/富文本与 `&lt;tag&gt;` 计数（`--ignore-bracket-labels` 可豁免非 BBCode 可译方括号文本标签）、`<br>`/`&lt;br&gt;` 与通用换行（兼容 `\r\r\n` 并容忍孤立 `\r` 差异）、HTML 实体解码后数字核对、连续英文与非拉丁外文残留（`W_NON_LATIN_RESIDUAL`）、不含汉字译文告警（`W_ZERO_CJK_TRANSLATION`，跳过短缩写/代码/路径/`camelCase`/已知术语，`--no-zero-cjk-check` 可关）、R4 汉语拼音漏键（`W_IME_PINYIN_LEAK`）、斜杠英文/成对格式符、中文标点与空格（`--ignore-cjk-space`）及跨语种硬术语；支持 `--compare-baseline`（附配对差分 `W_NUM_WORD_DROPPED`）、`--render-diff`、`--audit-guide`（不导出时温和告警，加 `--strict-guide` 或 `--export-pz` 时指南审计失败/局部缺包均拒绝导出并返退出码 2）、`--audit-dir` 与 `--export-pz` |
| `style_lint.py` | **全语料确定性风格精检**：支持 `--packs-dir`+`--trans-dir` 或 `--strings`（兼容 `results`/`items`/`strings`/`units`/`entries`/`terms` 容器键与 `--json-key`），检查角色禁词与敬称（`L_VOICE_FORBIDDEN`/`L_VOICE_HONORIFIC`，先剥离 `<i>...</i>` 舞台旁白）、拉丁语系否定极性（`L_NEGATION_MISMATCH` [low]）、翻译腔（`L_TRANSLATIONESE`）、错字/异体分裂（`L_TYPO_VARIANT`/`L_VARIANT_DRIFT`）、跨分片未登记专名漂移（`L_TERM_DRIFT`，最长 span 术语去重 + Pass C 降噪）及可选 `--worldview non-cn` 文化穿越词（`L_WORLDVIEW_ANACHRONISM` [low]）；默认返回 0，`--fail-on high\|medium\|low` 作门禁 |
| `render_script.py` | **纯中文剧本导出、补丁双语核真与安全回写（v2）**：兼容 `units`/`entries`/`terms`/`strings` 容器键与 `--json-key`；`export` 默认输出零噪音 `clean` 剧本（连续选项自动合并单 `=== 选项菜单 ===` 头，支持 `--format clean\|legacy`、`--profile general\|ink`、角色/情绪映射、锁定前缀保护、极端边界 `<!-- raw:NNN -->` 自检）与旧值 `manifest.json`；`enrich-patch` 合并稀疏补丁、manifest/语料、多语种原稿（`--extra-lang` 支持 JSON/TSV）及同文件前后上下文（`--context-window`）为核真 JSON 与可选 `--render-md`；`apply` 凭双重旧值断言、锁定前缀防篡改与 `dup_of` 冲突/传播守卫安全回写 `--script` 或 `--patch` |
| `web_workbench.html` | 单文件离线 HTML 协作工作台：双击即用，加载 `pack_*.json` 一键复制给网页 AI，贴回译文或二审结果实时校验（同步 HTML 实体解码、XML 转义标签防混用、换行归一、标点/空格与 `W_NON_LATIN_RESIDUAL`，R4 拼音表终检由 `qa_check.py` 执行）并下载 JSON |
| `test_mt_tools.py` | 纯离线回归单测（`python -B .\tools\mt\test_mt_tools.py`），覆盖盘点、抽样、预扫、切包、参考卡、API 模拟返修、独立二审、工作台及 v1.8 QA/Linter 全部门禁 |
| `test_render_script.py` | 纯离线剧本 v2 回归单测（`python -B .\tools\mt\test_render_script.py`），覆盖 `clean`/`legacy` 往返、锁定前缀防篡改、连续选项合头、`ink` 档位、`dup_of` 守卫、容器键及 `enrich-patch` 多语核真 |

## 输入数据格式兼容说明

- **词条文件（`--strings`，支持多文件、通配符或目录）**：兼容 [ParaTranz 脚本](../paratranz/tools/Invoke-Paratranz.ps1) 的 `strings_all.json`、分页 `s*.json`（按自然页码顺序合并并按 `id` 去重）及单文件词条数组；`style_lint.py` 与 `render_script.py` 另兼容 `strings`/`units`/`entries`/`terms` 容器键、`{uid: zh}` 映射与显式 `--json-key <name>`。
- **术语文件（`--terms`，可传多分页或通配符）**：兼容含 `results`/`terms` 数组的分页对象或纯术语数组 JSON。

## 从仓库根目录操作（PowerShell、Python 3.10+ 标准库）

示例用一轮英译简中试校。把 `local_work` 换成本机不公开的工作目录，每轮新建子目录，命令加 `python -B` 避免残留字节码。仅跑离线单测可执行：

```powershell
python -B .\tools\mt\test_mt_tools.py
python -B .\tools\mt\test_render_script.py
```

### 1. 先读公告，再查快照

下列 ParaTranz 请求会联网，须有项目访问授权；`PARATRANZ_TOKEN` 仅从环境读取。多页公告用 `-Page` 分页保存后合并成一份 Markdown 再切包。

```powershell
$work = 'local_work/round01'
$pz = "$work/pz_export"
$projectId = [int](Read-Host 'ParaTranz 项目编号')
New-Item -ItemType Directory -Force -Path $pz | Out-Null
& .\tools\paratranz\tools\Invoke-Paratranz.ps1 -Action Announcements -ProjectId $projectId -OutDir $pz
```

检查公告中的禁译字段和外发限制。快照仅有分页词条时改用 `$strings = "$pz/s*.json"`，无文件清单或术语表时移除相应参数。

```powershell
$strings = "$pz/strings_all.json"
$sourceArgs = @('--strings', $strings, '--files', "$pz/files.json", '--terms', "$pz/terms*.json")
python -B .\tools\mt\inspect_pz_snapshot.py @sourceArgs --target-stages 1 --json-out "$work/inventory.json"
```

### 2. 预扫角色和专名

```powershell
python -B .\tools\mt\prescan_entities.py @sourceArgs --min-confirmed-stage 5 `
  --target-stages 1 --min-freq 2 --max-quotes 6 --out-dir "$work/scan"
```

核对预扫报告，填好有依据的角色卡后另存为 `$work/character_voices.json`（无可靠对白省略 `--voices`）。预扫结果仅用于切包与复核，指南作者不得查看。

### 3. 阶段 A 盲抽定稿指南，阶段 B 锁定后切包

```powershell
python -B .\tools\mt\extract_style_samples.py @sourceArgs --min-stage 5 `
  --max-samples 60 --max-words 9000 --out "$work/samples.md"
```

将公告与 `samples.md` 交给未接触待校内容的译者或模型，对照[写手基线](../../knowledge/translation-craft-and-polish.md)定稿 `$work/guide.md`（不倒灌长串排雷清单），连同核心专名候选与种子译例经人工确认锁定（完成**开跑闸**），并与 `samples.meta.json` 一并封存；切包后严禁回改指南。确认重复原文可统一复用时保留 `--dedup` 与第 5 步 `--propagate-dups`；可选 `--reference-card` 挂自定义次级参考卡。

```powershell
python -B .\tools\mt\build_web_packs.py @sourceArgs --style-guide "$work/guide.md" `
  --announcements "$pz/announcements.json" --extra-terms "$work/scan/provisional_terms.json" `
  --voices "$work/character_voices.json" --mode review --target-stages 1 `
  --max-items 30 --max-words 2500 --limit-items 80 --dedup --enable-discovery `
  --out-dir "$work/pilot_packs"
```

按盘点结果配合 `--file-filter`、`--key-filter` 选完整事件；初译改用 `--mode translate --target-stages 0`。**试点包与全量包目录必须物理分离**；50–100 条试点经人工完整对照过目放行（通过**扩量闸**）后，再另建全量包目录并移除 `--limit-items`。

### 4. 处理同一轮包（网页工作台或 API）

- **人工或网页端**：用 [离线工作台](web_workbench.html) 打开 `pack_001.json` 复制提示词，贴回 JSON 修复错误后下载为 `$work/run/pack_001_out.json`（工作台不联网，粘贴到外部服务仍属外发）。
- **API**：默认零联网预演；确认模型、外发范围与费用后才可将 `--dry-run` 改为 `--execute`。

```powershell
python -B .\tools\mt\run_mt_api.py --packs-dir "$work/packs" --out-dir "$work/run" `
  --provider openai --terms "$pz/terms*.json" --strict-newline --dry-run
```

### 5. 同口径 QA、风格精检、剧本核真、二审与导出

```powershell
$qaArgs = @(
  '--packs-dir', "$work/packs", '--trans-dir', "$work/run", '--strict-newline',
  '--propagate-dups', '--audit-guide', "$work/guide.md", '--samples-meta', "$work/samples.meta.json",
  '--compare-baseline', '--render-diff', "$work/diff.md", '--report', "$work/qa.json"
)
python -B .\tools\mt\qa_check.py @qaArgs
```

初译无现译时移除 `--compare-baseline` 与 `--render-diff`；遇可译非 BBCode 方括号标签可按需加 `--ignore-bracket-labels`。要求包数齐全、`overall_gate` 为 `PASS`、`guide_audit.ok` 为真（不要用 `--allow-partial` 放行整轮）。

#### 全语料风格精检与纯中文剧本审读/核真（v1.8）

```powershell
# A. 全语料确定性风格精检（非中式语境可加 --worldview non-cn）
python -B .\tools\mt\style_lint.py --packs-dir "$work/packs" --trans-dir "$work/run" `
  --voices "$work/character_voices.json" --terms "$pz/terms*.json" `
  --worldview non-cn --report "$work/style_lint.json" --render-md "$work/style_lint.md"

# B. 纯中文 clean v2 剧本导出 -> 补丁双语/原语核真富化 -> 新版本目录安全回写
#    注意：纯中文盲读候选须经双语/原生语核真后再回写；严禁对已冻结版本目录（v1/v2/...）使用 --in-place，
#    先 --dry-run 人眼核对 patch_review.md 后再落盘到新目录并重跑 qa_check.py
python -B .\tools\mt\render_script.py export --packs-dir "$work/packs" --trans-dir "$work/v1_out" `
  --speaker-map "$work/character_voices.json" --out "$work/review_script.md"
python -B .\tools\mt\render_script.py enrich-patch --patch "$work/ai_patch.json" `
  --manifest "$work/review_script.manifest.json" --extra-lang "fr=$work/fr.json" `
  --context-window 2 --out "$work/enriched_patch.json" --render-md "$work/enriched_patch.md"
python -B .\tools\mt\render_script.py apply --patch "$work/ai_patch.json" `
  --manifest "$work/review_script.manifest.json" --target "$work/v1_out" `
  --out "$work/v2_out" --propagate-dups --render-review "$work/patch_review.md" --dry-run
```

#### 独立二审与本地导出

审校口径见[独立审校与排雷清单](../../knowledge/translation-audit-checklist.md)（与写手基线分离）。`--mode audit` 只报必改与高价值润色（自动忽略 `--enable-discovery` 与 `--dedup`）；`--drafts-dir` 按 UID 覆盖快照现译（沿用同组过滤参数），默认跳过空译（`--include-empty-drafts` 可保留）。完成二审并复跑 QA 通过后，另行导出本地初稿：

```powershell
python -B .\tools\mt\build_web_packs.py @sourceArgs --mode audit --target-stages 1 --limit-items 80 `
  --style-guide "$work/guide.md" --announcements "$pz/announcements.json" --drafts-dir "$work/run" --out-dir "$work/audit_packs"
python -B .\tools\mt\run_mt_api.py --packs-dir "$work/audit_packs" --out-dir "$work/audit" --dry-run
python -B .\tools\mt\qa_check.py --packs-dir "$work/audit_packs" --audit-dir "$work/audit"
python -B .\tools\mt\qa_check.py @qaArgs --export-pz "$work/export" --export-stage 1
```

## 预扫、切包与回复协议

- `confirmed_lexicon.json` 从已校标题（默认 `_(Title|AlternateTitle|Name)$`，`--title-key-regex` 可改）与带 `context` 短条取定译；`provisional_terms.json` 的 `unregistered_candidates` 仅供筛选，不自动入包。
- `character_voices.template.json` 自动识别 `_(Character|NPC|Companion)_Title$`，也可用 `--characters` 指定；切包传 `--voices` 时仅注入本批命中的卡片。
- `--announcements` 接收单页 ParaTranz JSON 或 Markdown，优先于指南并独立封签；可重复 `--extra-terms`（官方术语及别名优先）；未传 `--style-guide` 时默认附通用中文底线（`--polish-baseline`/`--no-polish-baseline` 可开关）。切包同时在 `index.json` 输出 `input_breakdown` 估算占比，遇 `W_CONTEXT_BLOAT`（`context` 超原文 1.5 倍且 ≥500 字）或 `W_CONTEXT_HTML`（含 HTML 排版代码）仅温和提醒不阻断：误打包可清洗或加 `--omit-context` 重切，确属必要语境则说明成本后继续。
- `--dedup` 跨包标 `dup_of`，每条仍输出各自 UID；需统一复用时第 5 步加 `--propagate-dups`，缺主条拒绝导出。
- 译文默认返回 `{"<uid>":"<译文>"}`；`--enable-discovery` 改用 `{"translations":{"<uid>":"<译文>"},"discovered_terms":[{"en":"...","zh":"...","type":"proper_noun|character_quirk","note":"..."}]}`。
- `--mode audit` 采用稀疏二审协议：`{"checked_count":25,"findings":[{"uid":"<uid>","severity":"must_fix|polish","category":"mistranslation|omission|term|tone|punctuation|format|truncation","issue":"...","suggestion":"<可直接替换的完整建议译文，拿不准可留空>"}]}`，落盘自动按标准五字段裁剪。

## API 执行边界与续跑

- HTTP 429/500/502/503/504 或瞬时传输错最多重试 `--http-retries` 次（默认 3，0 禁用），优先遵循数字 `Retry-After`，否则从 `--retry-base-delay`（默认 5 秒）指数退避至 `--retry-max-delay`（默认 30 秒），与 QA 返修 `retries` 分开计数。
- `run_mt_api.py` 默认预演（省略 `--dry-run` 亦不联网），`system` 放固定规则/公告/指南/次级参考卡，`user` 放动态术语/声线/已锁新增词与条目。**只有 `--execute` 会外发数据并可能计费**；首次调用、换服务商或外发敏感语料须先获明确授权。
- `--provider openai` 走 Chat Completions（兼容服务用 `--base-url`），`--provider gemini` 走 `generateContent`；密钥仅从 `OPENAI_API_KEY` / `GEMINI_API_KEY` / `MT_API_KEY` 或 `--api-key-env` 指定的环境变量读取，严禁写入命令、日志或仓库。
- 逐包本地 QA 返修（`--max-retries` 默认 2），`run_manifest.json` 记录 `passed`/`rework_needed`/`failed` 并支持断点续跑；仅通过包登记至 `discovered_registry.json`（先到先锁、冲突写入 `conflicts`），脚本不上传 ParaTranz。
