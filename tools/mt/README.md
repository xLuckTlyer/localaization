# AI 辅助翻译与定点试校工具套件 v1.5

本目录提供一套零第三方依赖、默认离线的脚本工具（仅 API 执行器可显式联网），用于把 ParaTranz 导出的词条与术语表串成**防跑偏、可审计**的五步闭环：
**① 公告与快照盘点 → ② 预扫、隔离结果 → ③ 阶段 A 盲抽、定稿，阶段 B 切包 → ④ 翻译或试校 → ⑤ 同口径 QA、盲测审计与导出**。

首次操作先读 [S3 操作流程](../../skills/s3-ai-translate-and-qa.md)。出现术语漂移、重复句误覆盖或复测失真时，查[排错知识卡](../../knowledge/ai-mt-anti-drift.md)。

## 工具清单

| 文件 | 作用 |
|---|---|
| `inspect_pz_snapshot.py` | **只读盘点**：直接读取分页 `s*.json` + `files.json` + `terms*.json`，统计按文件 × `stage` 的条数、词数与格式健康度（换行全丢率 / 半角直引号率 / 英文照搬率），区分早期机翻底稿与人工在审稿，并列出可直接用于 `--key-filter` 的完整事件候选清单 |
| `extract_style_samples.py` | 从已校对成品（默认 `stage >= 5`）按短/中/长与**文件体量平方根加权**分层抽样（支持直接读取多分页 `s*.json`、自动去重、样本带 `id`，动态生成匹配已覆盖文体与标记的提示词），同时写出配套 `*.meta.json` 抽样清单供下游盲测审计 |
| `prescan_entities.py` | 从已校短条反查定译，预扫目标专名、抽取角色对白样本并生成声音卡模板 |
| `build_web_packs.py` | 筛选待译/待校词条（支持直接读取多分页 `s*.json`、`--mode translate\|review\|audit`、按 `stage`/文件名/`--key-filter` 过滤），**默认保留 `key` 并保护同事件/同前缀逻辑组不腰斩**，按 A 档硬术语 / B 档语境参考术语分级动态注入（豁免 `/专名/` 斜杠术语），自动封签 `style_guide_sha256` 与切包时间，扫描多引擎占位符/标签并估算 Token |
| `run_mt_api.py` | 默认零联网预演；授权执行时支持 OpenAI 兼容接口与 Gemini、逐包 QA 返修、断点续跑、滚动锁表，并自动识别独立二审批次与汇总报告 |
| `qa_check.py` | 本地确定性 QA 硬门禁与审计器：校验 ID 覆盖、空译文、多引擎占位符/富文本标签（`<<...>>`、`%var%`、`{...}`、`%s`、`<tag>`、`[tag]`、`\\n`）多重集合计数、换行、数字、连续英文及 `/english/` 残留、成对 `/斜体/` 与 `*强调*`、中文直引号、省略号/破折号/半角标点与汉字间空格提醒（`--ignore-cjk-space`），以及多选译名/同条多次计数/多处斜杠计数；支持 **`--compare-baseline` 一键同口径对照原译**、**`--render-diff` 自动生成对照 Markdown**、**`--audit-guide` + `--samples-meta` 核验盲测隔离**与 **`--audit-dir` 离线汇总独立二审报告**，通过后可按文件导出 ParaTranz 初稿 JSON |
| `web_workbench.html` | 单文件离线 HTML 协作工作台：双击即用（不联网、零插件），加载 `pack_*.json` 一键复制给网页端 AI，贴回译文或独立二审结果实时校验（含严格换行、B 档开关、汉字间空格开关、A/B 档徽章、核心 QA 与标点规则、二审格式校验）并下载结果 JSON |
| `test_mt_tools.py` | 纯离线单元测试脚本（`python test_mt_tools.py`），覆盖预扫、声音卡、公告、跨包传播、模拟 API 返修与锁表、盘点、多分页自然序加载、去重加权抽样、事件分组与 `key` 保留、斜杠专名 A 档分级、多引擎标签/残英文/多处斜杠/中文标点 QA、独立二审闭环、一键同口径对照及盲测审计（含篡改指南与样本外 ID 负例） |

## 输入数据格式兼容说明

- **词条文件（`--strings`，支持传多个文件、通配符或目录）**：直接兼容 [ParaTranz 脚本](../paratranz/tools/Invoke-Paratranz.ps1) 的 `-Action StringsAll` 产出的 `strings_all.json`、分页导出的 `pz/s*.json`（按自然页码顺序自动合并并按 `id` 去重），以及单个 ParaTranz 文件 JSON（对象数组，每条含 `key`、`original`，可选 `id`、`translation`、`stage`、`context`、`file`）。
- **术语文件（`--terms`，可传多个分页文件或通配符）**：直接兼容 `-Action Terms` 产出的分页 JSON（含 `results` 数组），也兼容纯术语数组 JSON（每条含 `term`、`translation`，可选 `variants`、`caseSensitive`、`note`、`pos`）。

## 从仓库根目录操作（PowerShell、Python 3.10+ 标准库）

示例用一轮英译简中试校。把 `local_work` 换成本机不公开的工作目录，每轮新建子目录。输入为同一份只读快照，逐步运行并核对结果。仅运行离线测试可用 `python tools/mt/test_mt_tools.py`。

### 1. 先读公告，再查快照

已备齐公告可直接使用本地副本。下列 ParaTranz 请求会联网，须有项目访问授权；`PARATRANZ_TOKEN` 仅从环境读取。项目有多页公告时用 `-Page` 分页并指定不同 `-OutFile`，合并成一份获准使用的 Markdown 后再切包。

```powershell
$work = 'local_work/round01'
$pz = "$work/pz_export"
$projectId = [int](Read-Host 'ParaTranz 项目编号')
New-Item -ItemType Directory -Force -Path $pz | Out-Null
& ./tools/paratranz/tools/Invoke-Paratranz.ps1 -Action Announcements -ProjectId $projectId -OutDir $pz
```

检查公告中禁止翻译的字段和外发限制。以下示例假定快照含 `strings_all.json`、`files.json` 和 `terms*.json`；若只有词条分页，改用 `$strings = "$pz/s*.json"`，不要混入其他快照。没有文件清单或术语表时移除相应参数。

```powershell
$strings = "$pz/strings_all.json"
$sourceArgs = @('--strings', $strings, '--files', "$pz/files.json", '--terms', "$pz/terms*.json")
python tools/mt/inspect_pz_snapshot.py @sourceArgs --target-stages 1 --json-out "$work/inventory.json"
```

### 2. 预扫角色和专名

```powershell
python tools/mt/prescan_entities.py @sourceArgs --min-confirmed-stage 5 `
  --target-stages 1 --min-freq 2 --max-quotes 6 --out-dir "$work/scan"
```

核对预扫报告，把有依据的角色卡填好，另存为 `$work/character_voices.json`。没有可靠对白就省略 `--voices`。预扫结果只供切包和复核，指南作者不得查看。

### 3. 阶段 A：只用公告和已校样本写指南

```powershell
python tools/mt/extract_style_samples.py @sourceArgs --min-stage 5 `
  --max-samples 60 --max-words 9000 --out "$work/samples.md"
```

把公告和 `samples.md` 交给未接触待校内容的译者或模型。人工核准文体、人称、格式和译例，写成同目录的 `guide.md`，与 `samples.meta.json` 一起封存。样本不足时先补人工校稿。

#### 阶段 B：锁定指南后切试点包

下例假定已确认重复原文可复用同一译文；否则移除 `--dedup` 及第 5 步的 `--propagate-dups`。

```powershell
python tools/mt/build_web_packs.py @sourceArgs --style-guide "$work/guide.md" `
  --announcements "$pz/announcements.json" --extra-terms "$work/scan/provisional_terms.json" `
  --voices "$work/character_voices.json" --mode review --target-stages 1 `
  --max-items 30 --max-words 2500 --limit-items 80 --dedup --enable-discovery `
  --out-dir "$work/packs"
```

`--limit-items` 限制总量，不能保证覆盖各文体；按盘点结果配合 `--file-filter`、`--key-filter` 选完整事件，核对首尾和实际条数。初译改用 `--mode translate --target-stages 0`，同步调整盘点与预扫范围。正式批次另开目录，试点通过后才移除总量限制。

### 4. 选一种方式处理同一轮包

- **人工或网页端**：用 [离线工作台](web_workbench.html) 打开 `pack_001.json`，复制完整提示词交给获准使用的模型，贴回 JSON，修复错误，下载为 `$work/run/pack_001_out.json`。也可用同包的 `pack_001_prompt.txt`。按包重复。工作台本身不联网，粘贴到外部服务仍属于外发。
- **API**：先在本地预览。预演不会生成译文；确认模型、外发范围与费用后，才可把 `--dry-run` 替换为 `--execute`。详见下方执行边界。

```powershell
python tools/mt/run_mt_api.py --packs-dir "$work/packs" --out-dir "$work/run" `
  --provider openai --terms "$pz/terms*.json" --strict-newline --dry-run
```

#### 独立二审（可选）

`--mode audit` 只报必改和高价值润色（自动忽略 `--enable-discovery` 与 `--dedup`）。`--drafts-dir` 按 UID 读取上轮 `pack_*_out.json`（目录内须至少有一份结果文件，未命中沿用快照；试点范围请沿用同组 `--file-filter` / `--key-filter` / `--limit-items` 参数以免混入范围外旧译）；默认跳过空译，加 `--include-empty-drafts` 可保留。切包未传 `--style-guide` 时默认附通用中文底线，可用 `--polish-baseline` / `--no-polish-baseline` 强制开关。

```powershell
$packs = "$work/audit_packs"
$audit = "$work/audit"
python tools/mt/build_web_packs.py @sourceArgs --mode audit --target-stages 1 --limit-items 80 --style-guide "$work/guide.md" --announcements "$pz/announcements.json" --drafts-dir "$work/run" --out-dir $packs
python tools/mt/run_mt_api.py --packs-dir $packs --out-dir $audit --dry-run
python tools/mt/qa_check.py --packs-dir $packs --audit-dir $audit
```

预演后用工作台将 `pack_*_audit.json` 存入 `$audit`，再运行末行。API 执行时自动生成同样的 `audit_summary.json` 和 `audit_report.md`。译文 QA 与离线工作台均新增四项中文标点与空格提醒（`W_ELLIPSIS_STYLE`、`W_DASH_HALF`、`W_ASCII_PUNCT_IN_ZH`、`W_CJK_EXTRA_SPACE`）；`--ignore-cjk-space` 同时关闭原译和新稿的空格提醒。

### 5. 先做全包 QA，再单独导出

```powershell
$qaArgs = @(
  '--packs-dir', "$work/packs", '--trans-dir', "$work/run", '--strict-newline',
  '--propagate-dups', '--audit-guide', "$work/guide.md", '--samples-meta', "$work/samples.meta.json",
  '--compare-baseline', '--render-diff', "$work/diff.md", '--report', "$work/qa.json"
)
python tools/mt/qa_check.py @qaArgs
```

试校看 `baseline_comparison` 和 `diff.md`；没有现译的初译移除 `--compare-baseline` 和 `--render-diff`。要求包数齐全、`overall_gate` 为 `PASS`、`guide_audit.ok` 为真。指南告警不会自动阻止导出，不能只看退出码。逐条处理警告，完成语义盲审后，保持输入不变，另行执行：

```powershell
python tools/mt/qa_check.py @qaArgs --export-pz "$work/export" --export-stage 1
```

只生成本地初稿。导出后独立核对文件、键、条数和可导入性。不要用 `--allow-partial` 的局部结果放行整轮。

## 预扫、切包与回复协议

- `confirmed_lexicon.json` 从已校标题（默认 `_(Title|AlternateTitle|Name)$`，可用 `--title-key-regex` 改写）和有 `context` 的短条取定译。`provisional_terms.json` 与 `prescan_report.md` 分列 `matched_from_confirmed` 和 `unregistered_candidates`；频次和样例 ID 供人筛选，后者不会自动入包。
- `voice_samples.md` 和 `character_voices.template.json` 从已校对白抽样，自动识别 `_(Character|NPC|Companion)_Title$`，也可用 `--characters Mira Tal` 指定人名。提及角色不等于该角色发言；人工核对例句、补 `voice` 与 `aliases` 后另存为 `character_voices.json`。切包加 `--voices "$work/character_voices.json"`，只注入本批原文、键或上下文命中的卡片。
- `--announcements` 接收单页 ParaTranz JSON 或 Markdown，公告优先于指南，摘要封签 `announcements_sha256` 与原指南封签独立。多页请先在本地整理成一份 Markdown。可重复 `--extra-terms`，传预扫已确认项或上轮 `discovered_registry.json`；官方术语及别名优先。常规切包保持默认 25 条，开启发现默认 40 条；建议每包 20–40 条，长文本同时用 `--max-words` 控制。
- `--dedup` 在本轮内跨包标 `dup_of`。每条仍返回自己的 UID。对需要统一复用的批次，在第 5 步保留 `--propagate-dups`，以主条覆盖重复条后再校验、对照和 `--export-pz`；缺主条时不能导出。相同原文因人物或语境需要不同译法时不要开启传播。
- 默认仍可返回 `{"<uid>":"<译文>"}`。`--enable-discovery` 启用下列协议，`type` 取 `proper_noun` 或 `character_quirk`；没有发现时返回空数组。`qa_check.py` 与离线工作台仅对 `translations` 做词条门禁，工作台下载时保留发现数组。

```json
{"translations":{"<uid>":"<译文>"},"discovered_terms":[{"en":"<原词>","zh":"<定译>","type":"proper_noun","note":"<依据>"}]}
```

- `--mode audit` 启用稀疏二审协议，`checked_count` 须等于本批条数，`findings` 仅列有问题条目（无问题填 `[]`），`severity` 取 `must_fix` 或 `polish`，`category` 取 `mistranslation` / `omission` / `term` / `tone` / `punctuation` / `format` / `truncation`。解析端宽容无害多余字段，落盘或工作台下载 `pack_*_audit.json` 时自动裁剪为标准五字段：

```json
{"checked_count":25,"findings":[{"uid":"<uid>","severity":"must_fix","category":"mistranslation","issue":"<问题与依据>","suggestion":"<最小修改建议>"}]}
```

## API 执行边界与续跑

遇 HTTP 429/500/502/503/504 或瞬时传输错误，每次请求最多重试 `--http-retries` 次（默认 3，0 禁用），优先按数字 `Retry-After` 等待，否则从 `--retry-base-delay`（默认 5 秒）逐次翻倍，均受 `--retry-max-delay`（默认 30 秒）限制；`http_retries` 与 QA 返修 `retries` 分开计数。

`run_mt_api.py` 默认预演，省略 `--dry-run` 也不会发请求。预演列出服务、模型、逐包命中量、估算 Token 和断点；不能预测尚未实际返回的新增词。`system` 放固定规则、公告和指南，`user` 放动态术语、声线、已锁新增词与条目。重复前缀是否计入缓存由服务商决定。

**只有 `--execute` 会外发数据并可能计费**。首次调用、更换服务商或外发内部公告、敏感语料须事先取得明确授权。`--provider openai` 使用 Chat Completions，兼容服务用 `--base-url` 指向 API 根（例如以 `/v1` 结尾），`--provider gemini` 使用 `generateContent`。默认分别读 `OPENAI_API_KEY` / `GEMINI_API_KEY`，可回退到 `MT_API_KEY`；`--api-key-env` 只传环境变量名。不要把密钥写进 URL、命令、日志或仓库。

执行时逐包本地 QA，硬错带具体 UID 与错误详情返修，`--max-retries` 默认 2。`run_manifest.json` 逐包记录重试数、服务端用量和 `passed` / `rework_needed` / `failed`；续跑跳过通过包。更换输入或规则请使用新的切包与运行目录。用第 5 步的 `--trans-dir "$work/run"` 复核 `pack_*_out.json`，保留同口径对照与盲测审计。

只有通过的包才登记到 `discovered_registry.json`，同译累计来源，异译写入 `conflicts` 并保留先到译名。下包只注入原文命中的新增专名与口癖。人工复核 `discovered_review.md` 和 `discovered_pz_terms.json` 后再决定是否采用；脚本不上传 ParaTranz。
