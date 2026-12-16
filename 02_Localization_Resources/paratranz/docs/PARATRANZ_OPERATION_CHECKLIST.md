# ParaTranz 通用操作清单

日期：2026-07-03
最近口径更新：2026-07-23

本清单用于跨项目复用 ParaTranz 拉取、读取、下载、上传、更新流程。实际 API 调用统一使用：

```text
02_Localization_Resources/paratranz/tools/Invoke-Paratranz.ps1
```

不要为单次任务临时重写 ParaTranz API 脚本。若工具行为需要修正，优先修正这个共享脚本和本文档。

如果 ParaTranz API、网页行为或本地脚本需要更新，先读：

```text
02_Localization_Resources/paratranz/docs/PARATRANZ_UPDATE_PLAYBOOK.md
```

## 基本原则

- ParaTranz 是在线协作翻译状态的源头。
- 本地导出、artifact、分页 JSON、解包内容都是缓存或工作产物，默认不进 Git。
- `PARATRANZ_TOKEN` 只放本机环境变量，不写入脚本、文档、日志、提交信息或聊天。
- 只读操作可以直接执行；它们只能读取项目元数据、文件列表、strings、artifact，并写入本地忽略缓存。
- 任何会修改 ParaTranz 在线状态的操作都必须先获得用户明确同意。上传、更新、删除、状态变更、文件变更、项目设置变更都属于写操作。
- 写操作可以先运行 `-DryRun -Force`，但 dry-run 不是同意本身。去掉 `-DryRun` 执行真实写入前，必须再次获得用户明确同意。
- 对支持译文字段的项目文件，ParaTranz 可以在导入文件时一并接收译文。这是平台级能力，不限于某个项目或 JSON 12345。只有用户明确决定把机翻或本地稿作为待校对初稿导入时，才生成带译文的导入文件，避免先上传空词条、再逐条调用更新接口；不得据此默认上传全部本地译文，也不得把初稿标作已审核译文。
- “文件可携带译文导入”不等于远端已有路径可以覆盖或合并，也不扩大线上写入授权。上传前仍须按目标项目的解析格式核对原文、译文、key、状态和上下文，并通过 dry-run、canary 与写后回读确认实际导入结果。
- 每个具体游戏只在项目 README 或操作日志中保存命令配方、项目 ID、路径和结果摘要，不保存大体量原始导出。
- 命令中的路径先使用项目本地工作目录；可发送包和发布运营材料归入所属项目的项目目录（`03_Release_Packages/` 只存在于 main 工位、只放共享件）。

### 初稿译文与上下文口径

- “文件格式或上传链支持译文字段”不等于“所有首次上传都必须为空译文”，也不等于“默认自动填入译文”。是否携带译文由用户确认的项目路线、译文来源和当前审校阶段决定。
- 用户明确选择机翻或本地稿作为待校对初稿，且目标格式和已验证上传链能安全表达原文、译文、key、context 与状态时，首次文件上传可以直接携带该初稿译文。没有通用规则要求先上传空词条，再逐条调用 `UpdateString` 补译文。
- `UpdateString` 仍用于后续单条修正、状态更新，或目标格式无法在首次文件上传中安全携带译文的情况；它不是所有项目的必经初始化阶段。
- 直接携带初稿前，dry-run/manifest 应至少核对：非空译文数量、来源类别（机翻/本地稿/人工稿）、key 与 original 对齐、token/占位符/换行、context、预期 stage/check 以及目标文件归属。Git 只记录计数、哈希、来源类别和结论，不记录完整原文/译文。
- canary 回读必须确认 ParaTranz 没有丢弃、错位或改判译文字段，且既有记录没有计划外漂移；真实上传和后续 fan-out 仍受本清单的明确授权与可观测边界约束。
- context 没有统一模板。SampleRenPy 旧 TL 路线可以作为一个方向上的实例，但不能直接升级为所有项目的默认结构。每个项目应根据自己的 identity/key、文件格式、译者可见面、token 风险和导回方式验证 context 粒度；SampleBinaryRPG 的当前试验只证明 SampleBinaryRPG 路线，除非出现独立跨项目证据。
- 当项目确实需要 occurrence、identity 或 reinjection registry 时，建议把它保留在 local-only 工程层，只向平台投影译员所需的出现位置、文本用途和必要约束；没有这类 registry 的项目不必为统一形式新增一层。
- 初译种子、术语层和最终校对是不同协作层：机器/本地初稿必须标为待校对；术语提供规范约束但不能自动证明正文正确；最终结论仍由项目约定的校对事实源确认。
- ParaTranz 显示全部条目已有译文、译文非空或 `100% translated`，只证明当前协作数据中每条都有译文；项目报告必须把初稿来源、人工 checked/reviewed、结构 QA、当前构建实机验收和发布决定分开，不得由其中一项推导其它项已经完成。

### 可选术语审计清单

只在项目实际建立术语层时使用，不要求所有项目建立术语库：

- 区分规范概念、反复出现且有协作价值的特殊源句式，以及一次性普通短语。
- 规范概念只保留一个主译，variant 单独登记；已决注释应能直接指导译员，而不是继续保留开放式候选措辞。
- 特殊句式可以保留为提示，但必须注明不可机械全文替换；一次性普通短语通常移出术语库。
- 以真实项目语料命中验证术语价值；术语变更不自动改正文，既有正文冲突进入单独复核队列。

## 前置检查

从工作区根目录运行命令：

```powershell
git status -sb
```

确认 Token 是否存在，只输出状态，不输出 Token 内容：

```powershell
if ([Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Process') -or [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'User') -or [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Machine')) { 'PARATRANZ_TOKEN is set.' } else { 'PARATRANZ_TOKEN is missing.' }
```

推荐先在项目 README 中确认这些字段：

```text
GameSlug:
ParaTranz project ID:
Local export/cache path:
Build or conversion command:
Upload/update risk:
```

## 推荐目录约定

项目内缓存目录示例：

```text
01_Games/<GameSlug>/paratranz_exports/<ProjectId>/
01_Games/<GameSlug>/workflow/paratranz_exports/<ProjectId>/
01_Games/<GameSlug>/release_work_next/paratranz_exports/<ProjectId>/
```

任选一种贴合该项目现有结构的路径，并写进项目 README。不要把这些目录强行加入 Git。

可提交内容：

- 项目 README 中的命令配方。
- 小型字段映射、转换规则、验证规则。
- 导出统计、问题摘要、审计结论。

默认不提交内容：

- `strings_response_page_*.json`
- `strings_page_*.json`
- `strings_all.json`
- `artifact*.zip`
- 解包 artifact、raw export、manual download。
- 含大量游戏原文或译文的完整导出。

## 读操作

读操作用于确认项目、拉取文件列表、拉取翻译分页、下载 artifact。除 Token 必需接口外，不会修改 ParaTranz 在线状态。

### 读取项目元数据

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId <ProjectId>
```

保存到本地缓存：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId <ProjectId> -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\project.json
```

### 读取文件列表

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Files -ProjectId <ProjectId> -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\files.json
```

使用场景：

- 上传前确认远端路径。
- 判断项目采用单文件、多文件、目录映射还是 artifact 流程。
- 给项目 README 补“协作源”和“拉取命令”。

### 读取单页 strings

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action StringsPage -ProjectId <ProjectId> -Page 1 -PageSize 1000 -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\strings_response_page_0001.json
```

使用场景：

- 快速确认字段结构。
- 验证 Token 权限。
- 抽样检查状态、原文、译文、key、file 等字段。

### 读取全部 strings

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action StringsAll -ProjectId <ProjectId> -PageSize 1000 -OutDir .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>
```

工具会写出：

- 原始响应：`strings_response_page_0001.json`
- 展平分页：`strings_page_0001.json`
- 汇总数组：`strings_all.json`

`StringsAll` 必须显式提供 `-OutDir`。只读权限不等于允许把导出物散落到当前目录；临时读取应使用系统临时目录，项目快照应使用该项目的 canonical local-only root。

完成后记录：

```text
ProjectId:
PageSize:
Pages:
Strings:
OutDir:
Date:
```

### 查看 artifact 元数据

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Artifacts -ProjectId <ProjectId>
```

需要留本地记录时：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Artifacts -ProjectId <ProjectId> -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\artifacts.json
```

### 下载 artifact zip

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DownloadArtifact -ProjectId <ProjectId> -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\artifact.zip
```

下载后先检查：

- zip 是否来自正确项目。
- zip 内是否是预期文件结构。
- 是否需要解包到项目本地工作目录。
- 是否含不应进入补丁包的 ParaTranz 元数据或临时文件。

artifact zip 和解包目录默认不进 Git，也不直接放进发布包。

## 写操作

写操作包括创建项目、上传文件、删除文件和更新单条 string。它们会修改 ParaTranz 在线状态，必须按下面顺序执行。

### 多文件、多记录写入的可观测边界

当一次操作会写入多个文件或多条记录、平台不能原子提交/回滚，或 API 没有可靠 delete/restore 能力时，必须使用“可观测快照 + canary + fan-out 前二次快照”。该规则也适用于具有相同风险形状的其它在线协作平台；平台适配器负责把下面字段映射到实际 API。

快照统一写到项目 canonical local-only root，并记录时间、查询命令、计数和文件 SHA-256。完整 `Project`、`Files`、`StringsAll` 响应、raw export 和正文不得进入 Git；Git 只保存安全统计、哈希、结论和 local-only 路径说明。

在 API 可观测范围内，快照至少覆盖：

- 项目元数据和总计数。
- 文件 ID、路径/名称、记录数、hash、version 或 `updatedAt`。
- string ID、`fileId`、key、original、translation、stage/check、context、version/hash 或 `updatedAt`。
- 当前 API 未暴露的评论、讨论、贡献归属和内部历史字段清单。

执行顺序：

1. **写入前态**：在任何清理或正式写入前保存当前远端可观测状态。
2. **清理后基线**：若先删除探针、临时文件或测试记录，清理后立即回读并保存无探针基线；正式写入必须与该基线比较。
3. **最小 canary**：只写能代表真实路径、格式和字段行为的最小文件/记录；写后立即回读并比较旧记录和新记录。
4. **fan-out 前边界**：canary 通过、准备扩展其余文件/记录前，再保存一次 canary 后状态。已明确授权的同一批次可以在门禁通过后连续执行，不把该快照变成新的无意义审批点。
5. **逐写回读**：其余写入逐文件或逐小批执行；每次写后回读计数、路径、ID、字段和重复项，再进入下一批。
6. **最终快照**：全部写入完成后保存最终状态和安全摘要，并与清理后基线、canary 后边界分别比较。

出现以下任一情况立即停止，不继续 fan-out：

- 既有 file/string ID、fileId、key/original、translation、stage/check、context 或可观测版本字段发生计划外漂移。
- 出现新的重复 key/记录、路径嵌套或 basename 异常、计数与计划不符。
- 新增条目出现计划外非空译文、状态变化或文件归属错误。
- 写入结果、回读结果或平台错误语义无法确定。
- local-only 快照不完整、无法解析、hash 不一致，或无法证明当前比较基线是哪一份。

这些快照只证明“已保存 API 当前可见字段”，不得宣称完整备份或自动回滚。API 不可见的评论、讨论、贡献归属和内部历史仍是残余风险；平台没有 delete/restore API 时，也不得把本地 JSON 描述成可一键恢复远端状态。

风险裁剪：单记录、可原子 CAS、可回读且已验证可逆的写入，可以缩减为写前读取、dry-run、真实写入和写后回读；仍不得省略明确授权，也不得把 dry-run 当备份、canary 或回滚证据。

### 写操作门槛

1. 确认项目 ID、远端路径、目标文件或 string ID，并判断是可裁剪单记录还是不可原子批量写入。
2. 确认本地文件来源、编码、格式和生成命令；批量写入先建立上述写入前态。
3. 先运行 `-DryRun -Force`。
4. 把 dry-run 输出、写入计划、快照边界、canary 和停止条件给用户或维护者确认。
5. 获得用户对真实写入的明确同意；同意必须发生在 dry-run 之后。
6. 去掉 `-DryRun` 才执行真实写入；按清理后基线、canary、fan-out 前边界和逐写回读推进。
7. 写入后保存最终快照，并在项目 README、操作日志或 handoff 中记录安全摘要和不可观测残余风险。

### 创建项目

ParaTranz 建项走网页同一接口 `POST /api/projects`（前端 `CreateProject` 页面调用）。共享脚本以 `CreateProject` action 封装，读 JSON 载荷文件：

```powershell
# Dry-run
pwsh -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action CreateProject -PayloadFile .\path\to\project_payload.json -DryRun -Force
# 真实建项
pwsh -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action CreateProject -PayloadFile .\path\to\project_payload.json -Force
```

载荷字段（网页实测口径）：`name`、`desc`、`logo`、`game`、`license`、`source`、`dest`、`privacy`、`extra{isMod,link,credit,creditLink,version,compatible,reviewMode,joinMode}`。`game` 取 `GET /api/config/games` 的键；未收录的游戏用 `other`（并在 `desc` 写明原名与商店链接）。

注意：

- `CreateProject` 不需要 `-ProjectId`（该参数已改为非必填；其它 action 仍强制正数项目 ID）。
- 建项是**原子单次 POST**，按上文「风险裁剪」以「写前读取（确认无重复项目）+ dry-run + 真实写入 + 写后回读」推进：写后用 `-Action Project -ProjectId <newId>` 回读字段，再 `-Action Files` 建立上传基线。
- `GET https://paratranz.cn/openapi.json` 返回 SPA 前端壳，非独立 OpenAPI 文件；能力以网页网络行为为准（见 `PARATRANZ_UPDATE_PLAYBOOK.md`）。

### 上传单个文件

Dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadFile -ProjectId <ProjectId> -FilePath .\path\to\file.json -RemotePath <remote/path/directory> -DryRun -Force
```

真实上传：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadFile -ProjectId <ProjectId> -FilePath .\path\to\file.json -RemotePath <remote/path/directory> -Force
```

注意：

- `RemotePath` 是远端目录，不是完整文件路径；最终路径为 `RemotePath + 本地 basename`。dry-run 必须显示并人工核对 `effectiveRemotePath`。
- 本地文件格式支持 `translation` 或等价译文字段，且用户已明确决定把机翻或本地稿作为待校对初稿导入时，初稿可直接随文件上传；无需先清空译文再逐条 `UpdateString`。这不是默认携带本地译文的规则，也不改变初稿的待校对状态。canary 回读必须核对译文值、状态、key 和记录数是否按预期导入。
- 2026-07-13 实测：同一最终路径再次 `POST` 返回 `File exists`，不会追加、合并或覆盖。已有路径不得使用 `UploadFile` 冒充更新操作。
- `RemotePath` 必须来自文件列表、项目规范或明确人工确认。
- 不要上传临时审计文件、AI 中间稿、未检查编码的文件。
- 上传前保留本地源文件路径和生成命令，方便回滚或复查。
- `UploadFile` dry-run 可在 Windows PowerShell 5.1 执行；真实上传固定使用 PowerShell 7+ 的 `pwsh`。共享脚本会在旧运行时发请求前停止。
- **导入文件可携带逐条 `stage`（2026-10-13 SampleUnity2019 12345 实测）**：JSON 每条的 `stage` 字段会被平台采纳。省略 `stage` 且 `translation` 非空 → 导入为 `stage: 1`（已翻译／待校对）；显式 `"stage": 0` 且 `translation` 非空 → 保持 `stage: 0`，词条仍计入“未翻译”，译文却已在槽内（`file.translated == 0`、项目 `stats.translated == 0`）。因此“初稿待校对”（stage 1）与“待翻译 + 译文预填”（stage 0）都由导入文件显式决定，不要依赖默认值；`stage: 2` 会被平台额外标 `disputed`，非必要不用。写后回读必须核对 `stage`、`translation`、`key`、`fileId` 与 `file.translated`。
- **根级目标名与既有平铺文件同名时，必须先删后传**：`POST /projects/{id}/files` 对已存在的最终路径返回 `File exists`（不覆盖、不合并）。文件夹化改组时，`dialogue/ch1.json` 这类新目录路径可与旧平铺文件并存，但 `barks.json` 这类同名根级目标必须先 `DeleteFile` 旧平铺文件再上传（旧文件仅含原文且本地有完整副本时属可恢复删除）。
- ParaTranz OpenAPI 0.5.1 已提供按 file ID 删除的官方接口；写探针应通过共享 `DeleteFile` action 清理，不再默认转交网页人工操作。

### 术语库写入（terms）

- 能力与端点（2026-10-13 实测，共享脚本已封装为 action）：`GET /projects/{id}/terms`（`Terms`）、`POST /projects/{id}/terms`（`CreateTerm`，JSON 载荷）、`PUT /projects/{id}/terms`（`ImportTerms`，multipart 字段 `file`，JSON 或 CSV，返回 `{inserted, updated}`）、`DELETE /projects/{id}/terms/{termId}`（`DeleteTerm`）。
- 术语字段：`term`、`translation`、`pos`、`variants`（同义原文形态数组）、`note`、`caseSensitive`。批量导入先做 2 条 canary（可用临时术语名），回读逐字段比对后删除探针，再导全量；导入不会按 `term` 去重，重复导入会产生重复条目。
- 术语导出/导入的 CSV 表头是本地化名称，跨语言不稳；优先 JSON。
- 术语变更不自动改正文，也不代表正文已正确。

### 项目设置与图片上传

- 项目设置：`PUT /projects/{id}`（`UpdateProject`）。网页“保存”是按字段最小提交（例如 `{"logo": "..."}`、`{"extra": {...}}`），因此补丁载荷只放目标字段，不要把 `GET` 到的整份项目对象回写。
- 图片：`POST /images`（`UploadImage`，multipart 字段 `file`）返回 `{name, url, res}`。**该接口校验 multipart 部件的 Content-Type**：`Invoke-RestMethod -Form` 发出的 `application/octet-stream` 会被拒（`Only supports image upload`），共享脚本改用 `System.Net.Http.HttpClient` 显式设置 `image/*` 部件类型。项目 logo 用返回值 `url` 再 `PUT /projects/{id}` `{"logo": "<url>"}`。
- 项目设置的“校对等级”字段是 `extra.reviewMode`（0 无须校对 / 1 一次校对 / 2 二次校对），顶层 `reviewMode` 同步。
- 2026-10-13 实测（SampleUnity2019 12345）：导入时 ParaTranz 会把「无可翻译文本」的条目自动标为 `hidden`（空 `original`，或仅含标记如 `<sprite=N>`）。这类条目仍计入 `file.total`，但不出现在 `/strings` 列表端点，因此 `StringsAll` 条数会小于各文件 `total` 之和。对账须以**逐文件 `total` vs 本地 original 计数**为准，并核对 `visible == total - hidden`。
  - 补充（同日同项目复测）：该自动隐藏并非稳定规则 —— 同样的 2727 条在**带逐条显式 `stage`** 的导入文件下 `hidden: 0`，`/strings` 列出全部 2727 条。因此对账时不要假设差额恒等于无文本条目数，必须读当次的 `file.hidden`。
- 2026-10-13 实测：`context` 字段在远端被 HTML 转义并小写标签名（`<BR>`→`<br>`、`<`→`&lt;`、`>`→`&gt;`、`<I>`→`<i>` 等）；`original`/`translation` 不受此影响、保持逐字节不变。这属平台确定性归一化，非数据漂移，但会使 `context` 回读与本地生成值不一致。

### 删除单个文件

Dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DeleteFile -ProjectId <ProjectId> -FileId <FileId> -ExpectedRemotePath '<remote/path/file.json>' -DryRun -Force
```

真实删除：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DeleteFile -ProjectId <ProjectId> -FileId <FileId> -ExpectedRemotePath '<remote/path/file.json>' -Force
```

注意：

- 删除前保存 Project、Files、StringsAll 的完整可观测备份；备份只能证明和恢复 API 可见字段，不能宣称评论、归属或内部历史可自动回滚。
- `FileId` 必须来自最新 `Files` 回读，`ExpectedRemotePath` 必须与同一记录的 `name` 完全一致。
- 真实执行会再次读取文件列表；ID 不唯一、ID 不存在或路径不匹配时不会发送 DELETE。
- 删除后立即回读 `Files` 与 `StringsAll`，核对只减少目标文件及其词条，旧 ID 和可观测字段无漂移。
- 多文件写批次中，每一步都应有停止条件；删除回读未通过时不得继续上传。

### 更新单条 string

Dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId <ProjectId> -StringId <StringId> -Translation "译文" -DryRun -Force
```

真实更新：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId <ProjectId> -StringId <StringId> -Translation "译文" -Force
```

可选 stage 更新：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId <ProjectId> -StringId <StringId> -Stage 2 -DryRun -Force
```

注意：

- `StringId` 必须来自最新拉取结果或 ParaTranz 页面。
- 翻译文本含引号、换行、特殊占位符时，优先写入临时文件并人工检查，再决定是否扩展工具支持从文件读取。
- ParaTranz 官方字段名是 `stage`；共享工具接受 `-Stage 0|1|2|3|5`，并拒绝旧的 `-Status`，防止 dry-run 与真实 API body 脱节。不清楚项目希望进入哪个阶段时，不要传 `-Stage`。
- 批量更新前必须先做小样本验证；当前共享工具只承诺单条更新入口。

## 操作记录模板

每次重要操作后，在项目 README、项目 handoff 或专门日志中写一个小摘要即可：

```md
## ParaTranz 操作记录 - <YYYY-MM-DD>

- ProjectId:
- Action: Project / Files / StringsPage / StringsAll / Artifacts / DownloadArtifact / UploadFile / DeleteFile / UpdateString
- Local input:
- Local output:
- Remote path or StringId:
- Write class: atomic-single / non-atomic-batch
- Dry-run result:
- Observable snapshot paths/hashes: local-only
- Canary scope/result:
- Pre-fan-out snapshot: local-only
- Observable/unobservable fields:
- Stop condition triggered: yes / no
- Real write: yes / no
- Result summary:
- Rollback claim: none / verified capability only
- Next action:
```

不要把完整 Token、完整 strings 导出、artifact zip、解包目录或大段原文/译文贴进记录。

## AI 接手要求

给 AI 处理 ParaTranz 任务时，先要求它读取：

```text
02_Localization_Resources/paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md
02_Localization_Resources/paratranz/docs/PARATRANZ_UPDATE_PLAYBOOK.md
02_Localization_Resources/paratranz/tools/README.md
对应项目 README
```

AI 应该先说明：

- 本次是读操作还是写操作。
- 使用哪个 ProjectId。
- 读取或写入的本地路径。
- 哪些产物不能进 Git。
- 写操作的 dry-run 命令。

不要把 Token 发给 AI；让工具从本机环境变量读取。

## 故障排查

- `PARATRANZ_TOKEN is not set`：设置本机环境变量后重开终端或会话。
- `401` / `403`：检查 Token、项目权限、是否使用了需要登录的接口。
- 页数或总数异常：先用 `StringsPage` 抽样确认响应结构，再决定是否修正 `Invoke-Paratranz.ps1`。
- artifact 下载后不可用：检查项目是否已生成 artifact、下载的 zip 是否为空、是否下错 ProjectId。
- 上传失败：先确认 PowerShell 版本是否支持 multipart `-Form`，再确认远端路径和文件格式。
- 更新单条失败：确认 `StringId` 来自最新项目、当前 Token 有写权限、body 字段符合 ParaTranz 当前 API。

## 当前已知项目 ID 记录

SampleRenPy 历史记录：

- `12345`：JSON / normal Ren'Py `game/tl/chinese` route。
- `12345`：old source replacement project，历史证据。
- `12345`：old RPY project，已弃用/仅作历史。

SampleUnity2019 记录：

- `12345`：`https://paratranz.cn/projects/12345`，en → zh-cn，JSON 文件夹化结构（`dialogue/`、`lore/`、`cards/` + 根级 `barks`/`ritual`/`extras`/`ui`）。项目专属命令配方与里程碑摘要见项目 worktree 的 `docs/M2_PZ_*.md`。

项目 ID 记录应逐步迁移到对应项目 README；本节只保留跨线程常用索引。
