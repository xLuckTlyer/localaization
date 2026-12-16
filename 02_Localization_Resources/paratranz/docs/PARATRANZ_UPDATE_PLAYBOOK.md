# ParaTranz 工具更新 Playbook

日期：2026-07-03

本文件回答一个问题：当 ParaTranz API、网页行为或本地脚本疑似变化时，如何可靠更新本工作区的 ParaTranz 工具和文档。

背景：过去尝试读取 ParaTranz 官网 API 文档时，拿到的可能只是前端页面壳或不可用页面。不要把“没有读到官网文档”当作停止条件，也不要凭猜测直接改写写接口。

## 能力发现与行为验证

先把“平台是否提供能力”和“该能力在当前项目如何表现”分开判断。

能力发现按以下顺序：

1. ParaTranz 官方 API/OpenAPI，确认具体 endpoint、method、参数和响应定义。
2. 工作区已有 connector、CLI、共享工具和已记录的官方接口映射。
3. ParaTranz 网页人工操作及其实际网络行为。
4. 旧聊天记录、搜索摘要、第三方文章只能作为线索，不能单独证明能力存在或不存在。

不要因为官方文档网页抓取失败、只返回前端壳或当前网络不可达，就推断平台没有 API。应继续查找官方 OpenAPI 文件、现有 connector/CLI 和共享工具中的已验证映射。

能力存在后，再按以下证据验证当前行为：

1. 经用户明确授权的最小真实 probe 及写后回读，是写接口实际行为的最强本地证据。
2. 最近一次已记录、字段和版本仍适用的本地验证结果。
3. 官方 API/OpenAPI 的明确合同，以及 ParaTranz 页面实际网络行为或用户提供的可靠截图/记录。

最小真实 probe 是行为验证手段，不是能力发现的默认第一步，也不产生或扩大线上写入授权。只读检查可以直接执行；任何 probe 写入、清理或正式写入仍须获得针对具体对象和范围的明确同意。

## 何时需要更新

出现以下情况时，启动本 playbook：

- `Invoke-Paratranz.ps1` 的读操作失败，且不是 Token、网络或项目权限问题。
- ParaTranz 返回字段结构变化，例如 strings 分页不再含预期字段。
- artifact 下载入口返回非 zip、空文件或新的错误格式。
- 上传文件或更新 string 的 dry-run 命令与实际需要不匹配。
- 用户要求支持新的 ParaTranz 操作，例如删除文件、创建文件夹、批量更新、状态变更。
- 用户提供新的官方文档、页面截图、网络请求记录或错误输出。

## 禁止事项

- 不要把真实 `PARATRANZ_TOKEN` 写进任何文件。
- 不要为了验证写接口而对真实项目直接执行非 dry-run 请求。
- 不要把完整 strings 导出、artifact zip、解包目录或 raw export 提交到 Git。
- 不要因为官网文档抓取失败就复制旧的一次性脚本继续扩散。
- 不要在没有小样本验证的情况下增加批量写入功能。

## 更新流程

### 1. 先确认问题类型

记录问题属于哪类：

```text
read_project / read_files / read_strings / artifact / upload_file / update_string / new_feature / docs_only
```

同时记录：

```text
ProjectId:
Action:
Command:
Error summary:
PowerShell version:
Date:
```

错误输出可以摘要记录；不要贴 Token 或完整大响应。

### 2. 先排除本地环境问题

从工作区根目录检查：

```powershell
git status -sb
```

确认 Token 只输出存在状态：

```powershell
if ([Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Process') -or [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'User') -or [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Machine')) { 'PARATRANZ_TOKEN is set.' } else { 'PARATRANZ_TOKEN is missing.' }
```

确认脚本入口：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId <ProjectId>
```

`UploadFile` 真实执行固定使用 PowerShell 7+ `pwsh`；Windows PowerShell 5.1 只用于 dry-run 和其它兼容操作。不要把运行时错误误判成 API endpoint 变化。

### 3. 使用最小探针验证读接口

读接口按风险从低到高验证：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId <ProjectId>
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Files -ProjectId <ProjectId>
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action StringsPage -ProjectId <ProjectId> -Page 1 -PageSize 10 -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\probe_strings_page_0001.json
```

探针输出文件仍是本地缓存，默认不进 Git。

需要记录的字段：

```text
Endpoint:
Method:
Auth required:
Response shape:
Count fields:
Item fields:
Observed error:
```

如果响应结构变化，只更新 `Get-StringsItems`、`Get-TotalCount` 或相关解析逻辑，不要重写整套脚本。

### 4. 使用最小探针验证 artifact

先看元数据：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Artifacts -ProjectId <ProjectId>
```

再下载到项目缓存目录：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DownloadArtifact -ProjectId <ProjectId> -OutFile .\01_Games\<GameSlug>\paratranz_exports\<ProjectId>\artifact_probe.zip
```

验证点：

- 文件是否存在且非空。
- 是否为 zip。
- zip 内是否有预期翻译文件。
- 是否下错 ProjectId。
- 是否需要先在 ParaTranz 页面触发生成 artifact。

不要把 `artifact_probe.zip` 提交。

### 5. 写接口只做 dry-run，除非用户明确确认

上传文件 dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadFile -ProjectId <ProjectId> -FilePath .\path\to\file.json -RemotePath <remote/path/directory> -DryRun -Force
```

更新 string dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId <ProjectId> -StringId <StringId> -Translation "译文" -DryRun -Force
```

真实写入前必须满足：

- 用户在 dry-run 之后明确允许真实写入。
- 目标是安全测试项目，或目标真实项目的具体影响已被用户接受。
- 已有 dry-run 输出。
- 已记录远端目录、本地 basename、dry-run 计算出的最终路径或 string ID。
- 已有回查计划，例如写入后 `Files` 或 `StringsPage` 再读一次。
- 多文件、多记录或不可原子回滚的写入已按 `PARATRANZ_OPERATION_CHECKLIST.md` 建立 local-only 可观测前态、canary 和 fan-out 前二次快照；dry-run 不得代替这些边界。

已验证的上传边界：

- `RemotePath` 是目录；服务端会追加本地 basename。
- 同一最终路径再次上传返回 `File exists`，不是追加、覆盖或合并。
- ParaTranz OpenAPI 0.5.1 提供 `DELETE /projects/{projectId}/files/{fileId}`；共享工具用 `DeleteFile` action 封装，并以 `ExpectedRemotePath` 和当前文件列表作删除前置条件。
- 保护既有记录的 `no-write` 与用户明确要求新增 source units 是两个不同判断，不能把前者扩大成取消后者。

当只读证据只剩一个可由最小真实 probe 裁决的关键未知时，应把该 probe 的写目标、可观测字段、残留和清理方式压缩成一个授权点。未经同意不得执行；获得同意后也不要继续扩展多套低收益假设。

注意：用户允许执行 dry-run 不等于允许真实写入。删除 `-DryRun`、上传文件、更新译文、删除远端文件、修改状态或任何未来写操作，都必须重新获得明确同意。

### 6. 更新共享脚本

只在确认行为变化后编辑：

```text
02_Localization_Resources/paratranz/tools/Invoke-Paratranz.ps1
```

更新原则：

- 保持已有 action 名称稳定，除非必须破坏兼容。
- 新 endpoint 新增 action，不要塞进无关 action。
- 写操作必须继续要求 `-Force`。
- 能 dry-run 的写操作必须保留 `-DryRun`。
- 输出路径必须通过参数显式指定，或写到当前目录下带时间戳的本地缓存。
- 不要让脚本打印 Token、完整认证头或敏感环境变量。

### 7. 更新文档

根据变化同步这些文件：

```text
02_Localization_Resources/paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md
02_Localization_Resources/paratranz/docs/PARATRANZ_API_QUICKREF.md
02_Localization_Resources/paratranz/tools/README.md
```

已验证的共享行为写入 `PARATRANZ_API_QUICKREF.md`；改变日常操作顺序时更新 `PARATRANZ_OPERATION_CHECKLIST.md`。

项目专属未决风险留在项目 README/run state。只有真实跨项目 blocker/hotfix/共享反例才使用现有 workflow event。

如果新增或修复脚本 action，更新 `tools/README.md`。

“待真实写 probe”只记录为等待具体授权的项目风险，不得解释为默认执行或已有线上写入权限。

### 8. 更新后验证

至少运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\git\Test-GitSafety.ps1
```

重建 RAG：

```powershell
node .agents/rag/indexer.js
```

检索验证：

```powershell
node .agents/rag/retriever.js "ParaTranz 如何更新 API 文档 失败 dry-run"
```

如果改了脚本，还要至少运行一个低风险读探针：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId <ProjectId>
```

## 官网文档不可读时怎么办

如果打开或下载 ParaTranz 官网 API 文档失败：

1. 记录失败方式：打不开、空页面、前端壳、登录限制、网络错误或内容缺 endpoint。
2. 不要把失败网页当作权威内容提交。
3. 继续查找官方 OpenAPI 文件，并检查现有 connector、CLI、共享工具和本地 quick reference 是否已有 endpoint 映射。
4. 如果能力仍无法确认，只读接口可使用最小只读探针；写接口只能先形成最小 probe 方案并等待具体授权。
5. 把新的实际行为写入 `PARATRANZ_API_QUICKREF.md`，注明验证日期和验证方式。
6. 如果用户之后提供有效官方文档，再对照本地验证结果做差异更新。

当前已知记录：

```text
02_Localization_Resources/paratranz/docs/archive_unusable_web_shell/API 文档 - ParaTranz.htm
```

该文件此前只是 ParaTranz 前端壳，不是可用 API 文档。

## 更新记录模板

```md
## ParaTranz 工具更新记录 - <YYYY-MM-DD>

- Trigger:
- ProjectId used for probe:
- Affected action:
- Old behavior:
- Observed behavior:
- Script change:
- Docs changed:
- Dry-run result:
- Real write performed: yes / no
- Validation:
- Follow-up:
```

项目专属记录放在项目 README/run state；已验证的共享行为回写 QUICKREF 或操作清单。不要记录 Token 或完整大导出。

## 提交规则

ParaTranz 工具更新提交必须使用中文标题和正文简介。

提交正文至少说明：

- 改了哪个 action 或文档。
- 为什么更新。
- 用了什么探针或验证。
- 是否涉及真实写入。
- 是否有后续待验证项。
