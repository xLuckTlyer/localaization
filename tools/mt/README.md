# AI 辅助翻译与定点试校工具套件 v1.8

纯 Python 3 标准库，默认离线（仅 `run_mt_api.py --execute` 联网）。可先[离线试跑](../../examples/README.md)，按 [S3](../../skills/s3-ai-translate-and-qa.md) 推进，写手/审校分别读[写手基线](../../knowledge/translation-craft-and-polish.md)与[审校清单](../../knowledge/translation-audit-checklist.md)，异常查[防漂移卡](../../knowledge/ai-mt-anti-drift.md)。

## 工具清单（参数详参各脚本 `--help`）

| 文件 | 核心职责与新增护栏 |
|---|---|
| `inspect_pz_snapshot.py` | 只读盘点 `s*.json`/`files.json`/`terms*.json`：文件×`stage`、真/转义换行、真实回车泄漏、疑似技术 ID 分流、术语表自检（全角标点/零命中）及 `prefix_id_`/三段冒号/`\|\|<id>\|\|` 事件候选 |
| `extract_style_samples.py` | 从已校成品（默认 `stage >= 5`；低 `stage` 传 `--fallback-stage` 现状采样并标非终稿）分层去重抽样并输出 `*.meta.json` |
| `prescan_entities.py` | 从已校短条反查定译，预扫专名、角色对白样本与声音卡模板 |
| `build_web_packs.py` | 切分 `translate\|review\|audit` 批次（组保护、`--omit-key`/`--omit-context`、单文件紧凑 JSON、`input_breakdown` 与 `W_CONTEXT_BLOAT`/`W_CONTEXT_HTML`、A/B 档与显式 `"tier"` 术语、指南/公告/参考卡 SHA-256 封签） |
| `run_mt_api.py` | 默认零联网预演（汇总估算总 Token）；授权执行支持 OpenAI 兼容/Gemini、逐包 QA 返修（透传 `--ignore-bracket-labels`/`--protect-bracket-regex`/`--allow-extra-paired-tags`/`--context-byte-limit`，二审拦空改/破坏标记/零宽/超字节）、续跑、滚动锁表与二审汇总 |
| `qa_check.py` | 确定性 QA 硬门禁：ID/空译/占位符/富文本（默认保护 `[q:...]`/`[var:...]` 冒号变量，可配 `--protect-bracket-regex`、`--allow-extra-paired-tags` 校跨标签嵌套）、换行、`--context-byte-limit`、数字、残英文/非拉丁、零汉字、拼音漏键、`W_INVISIBLE_CHAR`、标点/空格与最长 span 术语；支持 `--compare-baseline`、`--render-diff`、`--audit-guide`（`--strict-guide`/`--export-pz` 阻断违规/缺包）、`--audit-dir`（全路径检建议硬异常、可选 `--strict-audit-suggestions` 退码 2、可选 `consistency` 档、分卡 `--split-by-file`、BOM CSV `--export-csv`/`--split-punctuation-csv`、`--pz-project-id` 直达链接、`--export-patch` 待人裁分流）与 `--export-pz` |
| `style_lint.py` | 全语料确定性精检：角色禁词/敬称（剥 `<i>` 旁白）、否定极性、译腔、错字、虚词叠字（`L_FUNC_STUTTER`）、异体分裂（已去「登录/登陆」误报）、跨片专名漂移及 `--worldview non-cn`；`--fail-on` 作门禁 |
| `render_script.py` | 纯中文剧本 v2（`export` 导 `clean` 剧本与 `manifest.json`；`enrich-patch` 挂多语原稿与上下文并留 `blind_zh` 溯源；`apply` 凭旧值断言、锁定前缀、`dup_of` 守卫与盲读 `bilingual_verified: true` 硬锁写入 `--out`） |
| `web_workbench.html` | 单文件离线 HTML 工作台：加载 `pack_*.json` 实时校验译文或二审（含可选 `consistency` 档）并下载 JSON |
| `test_mt_tools.py` / `test_render_script.py` | 纯离线回归单测（`python -B .\tools\mt\test_mt_tools.py` 与 `test_render_script.py`），覆盖全套件与剧本核真硬锁 |

## 输入数据兼容

- `--strings`（多文件/通配符/目录）：兼容 [ParaTranz 脚本](../paratranz/tools/Invoke-Paratranz.ps1) 的 `strings_all.json`、分页 `s*.json` 及单文件数组；`style_lint.py` / `render_script.py` 另兼容 `strings`/`units`/`entries`/`terms` 容器键、`{uid: zh}` 与 `--json-key`。
- `--terms`：兼容含 `results`/`terms` 数组的分页对象或纯术语数组 JSON。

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

查看 `audit/audit_report.md`（紧凑表格 + 长条 `<details>` 折叠；加 `--split-by-file` 拆 `cards/*.md`，`--export-csv` 导 UTF-8 BOM CSV，`--split-punctuation-csv` 分纯标点表，`--pz-project-id` 附直达链接）。汇总自动标出空改/破坏标记/换行差/零宽/超字节上限等建议硬异常（加 `--strict-audit-suggestions` 退码 2 阻断）；`--export-patch`（`--patch-severity all|must_fix|must_fix_and_consistency`）同步分流 `*_pending.json` 待人裁清单。单包或累计 ≥50 条零发现须抽查。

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

## 预扫、切包与协议要点

- `confirmed_lexicon.json` 取已校标题（`--title-key-regex` 可改）与带 `context` 短条；`unregistered_candidates` 不自动入包；`--voices` 仅注入本批命中角色卡。
- `--announcements` 优先于指南并独立封签；`--extra-terms` 可重复（官方术语优先）；`input_breakdown` 报 `W_CONTEXT_BLOAT`/`W_CONTEXT_HTML` 仅提醒不阻断，可用 `--omit-context` 剥离。
- `--dedup` 跨包标 `dup_of`，需统一复用时 QA/合稿传 `--propagate-dups`（缺主条拒导出）。
- 译文默认 `{"<uid>":"<译文>"}`；`--enable-discovery` 用 `{"translations":{...},"discovered_terms":[{"en":"...","zh":"...","type":"proper_noun|character_quirk","note":"..."}]}`。
- `--mode audit` 稀疏协议：`{"checked_count":25,"findings":[{"uid":"<uid>","severity":"must_fix|consistency|polish","category":"mistranslation|omission|term|tone|punctuation|format|truncation","issue":"...","suggestion":"<可替换整句或留空>"}]}`（`consistency` 可选），落盘裁剪五字段。

## API 执行边界与续跑

- HTTP 429/5xx 或瞬时错误按 `--http-retries`（默认 3）退避重试，优先遵循 `Retry-After`，与 QA 返修 `retries` 分开计数。
- `run_mt_api.py` 默认预演不联网，**仅 `--execute` 外发并可能计费**；`--provider openai`（`--base-url` 接兼容服务）与 `gemini` 仅从环境变量读密钥（`OPENAI_API_KEY`/`GEMINI_API_KEY`/`MT_API_KEY`/`--api-key-env`）。
- 逐包 QA 返修（`--max-retries` 默认 2），`run_manifest.json` 记账支持续跑；仅通过包写入 `discovered_registry.json`（先到先锁、冲突记 `conflicts`），不上传 ParaTranz。
