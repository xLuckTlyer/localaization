# AI 辅助翻译与定点试校工具套件 v1.8

这套工具用 Python 标准库处理本地词条和术语表，默认离线。模型 API 只有在显式执行时才联网。无需实际项目即可[离线试跑](../../examples/README.md)。
**① 公告与快照盘点 → ② 预扫、隔离结果 → ③ 阶段 A 盲抽定稿指南（过开跑闸），阶段 B 试点/全量分目录切包 → ④ 翻译或试校（试点过扩量闸再扩全量） → ⑤ 同口径 QA、独立二审与剧本核真、人工裁决、另存新版后复检与导出**。

首次操作先读 [S3 操作流程](../../skills/s3-ai-translate-and-qa.md)（写手侧读[写手基线](../../knowledge/translation-craft-and-polish.md)，审校侧读[独立审校与排雷清单](../../knowledge/translation-audit-checklist.md)）。出现术语漂移、重复句误覆盖或复测失真时，查[防漂移知识卡](../../knowledge/ai-mt-anti-drift.md)。

## 工具清单

| 文件 | 作用 |
|---|---|
| `inspect_pz_snapshot.py` | **只读盘点**：直接读取分页 `s*.json` + `files.json` + `terms*.json`，统计按文件 × `stage` 的条数、词数与格式健康度（换行丢失 / 半角直引号 / 英文照搬），区分早期机翻底稿与人工在审稿，列出 `--key-filter` 完整事件候选 |
| `extract_style_samples.py` | 从已校成品（默认 `stage >= 5`）按短/中/长与**文件体量平方根加权**分层抽样（多分页自动去重、样本带 `id`），同步写出 `*.meta.json` 抽样清单供盲测审计 |
| `prescan_entities.py` | 从已校短条反查定译，预扫目标专名、抽取角色对白样本并生成声音卡模板 |
| `build_web_packs.py` | 筛选待译/待校词条（`--mode translate\|review\|audit`，按 `stage`/文件名/`--key-filter` 过滤并自动识别下划线与三段冒号事件分组防腰斩、`--omit-key`/`--omit-context`），单文件包头部声明文件并用单行紧凑条目 JSON 降壳开销，支持跨语种词数/词边界与 Token 估算、`index.json` 输入构成拆解与非阻断 `W_CONTEXT_BLOAT`/`W_CONTEXT_HTML` 提醒、A/B 档术语动态注入（支持显式 `"tier": "strict"\|"context"` 与斜杠专名豁免）、自动封签 `style_guide_sha256`、`announcements_sha256` 与次级 `--reference-card` |
| `run_mt_api.py` | 默认零联网预演（末尾汇总跨包待跑估算总 Token，纯展示不阻断）；授权执行支持 OpenAI 兼容接口与 Gemini、逐包 QA 返修、断点续跑、滚动锁表，并自动汇总独立二审报告 |
| `qa_check.py` | 本地确定性 QA 硬门禁与审计器：按 `index.json` 顺序校验 ID 覆盖、空译文、多引擎占位符/富文本与 `&lt;tag&gt;` 计数（`--ignore-bracket-labels` 可豁免非 BBCode 可译方括号文本标签）、`<br>`/`&lt;br&gt;` 与通用换行（兼容 `\r\r\n` 并容忍孤立 `\r` 差异）、HTML 实体解码后数字核对、连续英文与非拉丁外文残留（`W_NON_LATIN_RESIDUAL`）、不含汉字译文告警（`W_ZERO_CJK_TRANSLATION`，`--no-zero-cjk-check` 可关）、R4 汉语拼音漏键（`W_IME_PINYIN_LEAK`）、斜杠英文/成对格式符、中文标点与空格（`--ignore-cjk-space`）及跨语种硬术语（最长 span 原文掩码防长术语误报短子术语）；支持 `--compare-baseline`（附 `W_NUM_WORD_DROPPED`）、`--render-diff`、`--audit-guide`（`--strict-guide` 或 `--export-pz` 阻断违规/局部导出）、`--audit-dir`（支持 `--export-patch` / `--patch-severity` 导出候选补丁与独立 `*_pending.json` 待人裁分流清单）与 `--export-pz` |
| `style_lint.py` | **全语料确定性风格精检**：支持 `--packs-dir`+`--trans-dir` 或 `--strings`（兼容 `results`/`items`/`strings`/`units`/`entries`/`terms` 容器键与 `--json-key`），检查角色禁词与敬称（`L_VOICE_FORBIDDEN`/`L_VOICE_HONORIFIC`，先剥离 `<i>...</i>` 舞台旁白）、拉丁语系否定极性（`L_NEGATION_MISMATCH` [low]）、翻译腔（`L_TRANSLATIONESE`）、错字/异体分裂（`L_TYPO_VARIANT`/`L_VARIANT_DRIFT`）、跨分片未登记专名漂移（`L_TERM_DRIFT`，最长 span 术语去重 + Pass C 降噪）及可选 `--worldview non-cn` 文化穿越词（`L_WORLDVIEW_ANACHRONISM` [low]）；默认返回 0，`--fail-on high\|medium\|low` 作门禁 |
| `render_script.py` | **纯中文剧本导出、补丁双语核真与安全回写（v2）**：兼容 `units`/`entries`/`terms`/`strings` 容器键与 `--json-key`；`export` 默认输出零噪音 `clean` 剧本（连续选项自动合并单 `=== 选项菜单 ===` 头，支持 `--format clean\|legacy`、`--profile general\|ink`、角色/情绪映射、锁定前缀保护、极端边界 `<!-- raw:NNN -->` 自检）与旧值 `manifest.json`；`enrich-patch` 合并稀疏补丁、manifest/语料、多语种原稿（`--extra-lang` 支持 JSON/TSV）及同文件前后上下文（`--context-window`）为核真 JSON 与可选 `--render-md`；`apply` 凭双重旧值断言、锁定前缀防篡改与 `dup_of` 冲突/传播守卫安全回写 `--script` 或 `--patch` |
| `web_workbench.html` | 单文件离线 HTML 协作工作台：双击即用，加载 `pack_*.json` 一键复制给网页 AI，贴回译文或二审结果实时校验（同步 HTML 实体解码、XML 转义标签防混用、换行归一、标点/空格与 `W_NON_LATIN_RESIDUAL`，R4 拼音表终检由 `qa_check.py` 执行）并下载 JSON |
| `test_mt_tools.py` | 纯离线回归单测（`python -B .\tools\mt\test_mt_tools.py`），覆盖盘点、抽样、预扫、切包、参考卡、API 模拟返修、独立二审、工作台及 v1.8 QA/Linter 全部门禁 |
| `test_render_script.py` | 纯离线剧本 v2 回归单测（`python -B .\tools\mt\test_render_script.py`），覆盖 `clean`/`legacy` 往返、锁定前缀防篡改、连续选项合头、`ink` 档位、`dup_of` 守卫、容器键及 `enrich-patch` 多语核真 |

## 输入数据格式兼容说明

- **词条文件（`--strings`，支持多文件、通配符或目录）**：兼容 [ParaTranz 脚本](../paratranz/tools/Invoke-Paratranz.ps1) 的 `strings_all.json`、分页 `s*.json`（按自然页码顺序合并并按 `id` 去重）及单文件词条数组；`style_lint.py` 与 `render_script.py` 另兼容 `strings`/`units`/`entries`/`terms` 容器键、`{uid: zh}` 映射与显式 `--json-key <name>`。
- **术语文件（`--terms`，可传多分页或通配符）**：兼容含 `results`/`terms` 数组的分页对象或纯术语数组 JSON。

## 从仓库根目录操作（PowerShell、Python 3.10+ 标准库）

下列命令按顺序分段执行，示例是一轮英译简中试校。把 `local_work` 换成本机不公开的工作目录，每轮新建子目录，命令加 `python -B` 避免残留字节码。仅跑离线单测可执行：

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

将公告与 `samples.md` 交给未接触待校内容的译者或模型，对照[写手基线](../../knowledge/translation-craft-and-polish.md)定稿 `$work/guide.md`，不把审校清单塞进写作提示词。没有可靠已校样本时跳过抽样，改用[冷启动模板](../../templates/STYLE_GUIDE_TEMPLATE.md)，后面删去 `--samples-meta` 及其参数。

**开跑前停在这里**：新项目或大语料先请人确认指南、核心专名候选和 10–20 条种子译例，确认后再切试点包。指南定稿后不能根据待校内容回改。按盘点结果在 `$scope` 加 `--file-filter`、`--key-filter` 选完整事件；初译改用 `--mode translate` 和阶段 `0`。下例假设同文同义可复用，否则删去 `--dedup` 和后续所有 `--propagate-dups`。

```powershell
$scope = @('--target-stages', '1', '--limit-items', '80')
$rules = @('--style-guide', "$work/guide.md", '--announcements', "$pz/announcements.json",
           '--extra-terms', "$work/scan/provisional_terms.json", '--voices', "$work/character_voices.json")
python -B .\tools\mt\build_web_packs.py @sourceArgs @scope @rules --mode review `
  --max-items 30 --max-words 2500 --dedup --enable-discovery --out-dir "$work/pilot_packs"
```

### 4. 处理同一轮包（网页工作台或 API）

- **人工或网页端**：用[离线工作台](web_workbench.html)打开 `$work/pilot_packs/pack_001.json`，贴回 JSON 校验后下载为 `$work/v1_out/pack_001_out.json`，其余包同样处理。工作台不联网，粘贴到外部服务仍属外发。
- **API**：以下命令只预演，不联网也不产生交稿。确认模型、外发范围与费用后才可将 `--dry-run` 改为 `--execute`。检查各包结果文件齐全再继续。

```powershell
python -B .\tools\mt\run_mt_api.py --packs-dir "$work/pilot_packs" --out-dir "$work/v1_out" `
  --provider openai --terms "$pz/terms*.json" --strict-newline --dry-run
```

### 5. 对照、独立二审与合稿

#### 先看完整试点，不只看变化的句子

```powershell
$qaArgs = @('--packs-dir', "$work/pilot_packs", '--strict-newline', '--propagate-dups',
            '--audit-guide', "$work/guide.md", '--strict-guide', '--samples-meta', "$work/samples.meta.json")
python -B .\tools\mt\qa_check.py @qaArgs --trans-dir "$work/v1_out" `
  --compare-baseline --render-diff "$work/diff.md" --report "$work/qa_v1.json"
```

试校对照保留真实原译，照抄原文的现译只从写手提示中隐藏。`diff.md` 的文本变化率不是人工认定的必改率。**初译**去掉 `--compare-baseline` 和 `--render-diff` 及输出路径，另用 `python -B .\tools\mt\render_script.py export --packs-dir "$work/pilot_packs" --trans-dir "$work/v1_out" --include-source --out "$work/pilot.md"` 展示完整对照。方括号确为可译选项时，才在 `$qaArgs` 加 `--ignore-bracket-labels`。

要求包数齐全、`overall_gate=PASS` 且 `guide_audit.ok=true`。逐条核对告警，不能用 `--allow-partial` 放行整轮。**扩量前**：50–100 条试点须经人完整过目并明确放行，再另建工作目录和全量包目录、沿用锁定指南并按正式范围调整 `$scope`，不要复用试点输出。

#### 独立二审：建议不是补丁

换干净上下文，按[独立审校清单](../../knowledge/translation-audit-checklist.md)审同一版交稿。`--drafts-dir` 按 UID 读取 `v1_out`，切包沿用原范围和指南。核对“初稿覆盖”条数；若显示“沿用快照”，先确认是否漏了交稿。默认跳过空译，按需加 `--include-empty-drafts`。

```powershell
python -B .\tools\mt\build_web_packs.py @sourceArgs @scope @rules --mode audit `
  --drafts-dir "$work/v1_out" --out-dir "$work/audit_packs"
python -B .\tools\mt\run_mt_api.py --packs-dir "$work/audit_packs" --out-dir "$work/audit" --dry-run
```

上面的预演不会生成审校意见。先用工作台或已获准的 API 取得各包的 `$work/audit/pack_*_audit.json`，再汇总：

```powershell
python -B .\tools\mt\qa_check.py --packs-dir "$work/audit_packs" --audit-dir "$work/audit" `
  --export-patch "$work/audit_patch.json" --patch-severity all
```

查看 `audit/audit_report.md` 的必改与可选润色。格式通过不代表已采纳；加 `--export-patch` 可直接生成兼容 `render_script.py apply --patch` 的候选补丁（附缩句/数字/标签/非对白引号异常标红）与独立 `*_pending.json` 待人裁/冲突分流清单，严禁静默跳过待人裁项。单包或累计 ≥50 条零发现时抽查原文和现译。

#### 核对上下文，裁决后另建新版

```powershell
$styleArgs = @('--packs-dir', "$work/pilot_packs", '--voices', "$work/character_voices.json",
               '--terms', "$pz/terms*.json", '--worldview', 'non-cn')
python -B .\tools\mt\style_lint.py @styleArgs --trans-dir "$work/v1_out" `
  --report "$work/style_v1.json" --render-md "$work/style_v1.md"
python -B .\tools\mt\render_script.py export --packs-dir "$work/pilot_packs" --trans-dir "$work/v1_out" `
  --speaker-map "$work/character_voices.json" --out "$work/review_script.md"
```

`non-cn` 仅用于非中式语境。无角色卡时移除 `--voices`、`--speaker-map` 和对应路径。纯中文顺读产生的候选补丁要核对双语，不能直接应用。原作不是英语时还要核对原语，以下以法语为例；没有候选补丁就跳过这条命令。

```powershell
python -B .\tools\mt\render_script.py enrich-patch --patch "$work/ai_patch.json" `
  --manifest "$work/review_script.manifest.json" --extra-lang "fr=$work/fr.json" `
  --context-window 2 --out "$work/enriched_patch.json" --render-md "$work/enriched_patch.md"
```

只将核真后采纳的项归并为 `verified_patch.json`（[格式示例](../../examples/accepted.json)），记录未采纳和待裁决的理由。先看预演：

```powershell
$applyArgs = @('apply', '--patch', "$work/verified_patch.json", '--manifest', "$work/review_script.manifest.json",
               '--target', "$work/v1_out", '--out', "$work/v2_out", '--propagate-dups')
python -B .\tools\mt\render_script.py @applyArgs --dry-run --render-review "$work/planned.md"
```

目视核对 `planned.md` 后再执行下列命令。冻结版本严禁 `--in-place`。写入失败或回读不一致时停下，不把预演当实改。核对本次生成的 `applied.md` 后复检新版：

```powershell
python -B .\tools\mt\render_script.py @applyArgs --render-review "$work/applied.md"
if ($LASTEXITCODE) { throw '合稿未成功，请检查输出。' }
python -B .\tools\mt\qa_check.py @qaArgs --trans-dir "$work/v2_out" --report "$work/qa_v2.json"
python -B .\tools\mt\style_lint.py @styleArgs --trans-dir "$work/v2_out" --report "$work/style_v2.json"
```

仅在复检和人审通过后导出本地文件。没有采纳项就不生成空补丁，直接使用已复核的 `v1_out`。以下以已合稿的 `v2_out` 为例，不会上传：

```powershell
python -B .\tools\mt\qa_check.py @qaArgs --trans-dir "$work/v2_out" --report "$work/qa_export.json" `
  --export-pz "$work/export" --export-stage 1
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
