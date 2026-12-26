# S3–S4：用 ParaTranz 协作并取回译文

适用于已有稳定键和文件映射、准备发给译员，或准备把协作译文导回本地的项目。仅需拉取时直接做只读检查和回填。同步完成的依据是记录能对齐、资源能重新生成、游戏里能正确显示。

[工具用法](../tools/paratranz/tools/README.md) · [操作清单](../tools/paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md) · [API 速查](../tools/paratranz/docs/PARATRANZ_API_QUICKREF.md)

## S3：确认协作范围

准备当前版本的原文清单、稳定键、文件路径、占位符与回填规则。确认目标语言、项目 ID、哪些状态允许用于构建，以及谁负责确认线上写入。令牌只通过本机环境变量 `PARATRANZ_TOKEN` 提供。

在仓库根目录打开 PowerShell（只读拉取与 `-DryRun` 预演兼容 Windows PowerShell 5.1；真实上传/更新文件、导入术语和上传图片需 PowerShell 7+ `pwsh`）。先查项目和文件，再查看公告、术语和一小页词条（`Project`、`Files`、`Announcements` 均支持 `-OptionalAuth`，配置 `PARATRANZ_TOKEN` 时自动兼容私密项目）。以下命令只读远端，原始内容保存在独立的本地缓存中。

```powershell
$tool = './tools/paratranz/tools/Invoke-Paratranz.ps1'
$projectId = [int](Read-Host '项目 ID')
$cache = Join-Path ([IO.Path]::GetTempPath()) ("paratranz-$projectId-" + [guid]::NewGuid())
& $tool -Action Project -ProjectId $projectId -OutFile "$cache/project.json"
& $tool -Action Files -ProjectId $projectId -OutFile "$cache/files.json"
& $tool -Action Announcements -ProjectId $projectId -Page 1 -PageSize 20 -OutFile "$cache/announcements-1.json"
& $tool -Action Terms -ProjectId $projectId -Page 1 -PageSize 20 -OutFile "$cache/terms-1.json"
$fileId = [int](Read-Host '从 files.json 选取文件 ID')
& $tool -Action StringsPage -ProjectId $projectId -FileId $fileId -Page 1 -PageSize 10 -OutFile "$cache/sample.json"
```

公告可能包含成员限定内容，按 `pageCount` 逐页查看。比对样例的键、原文、上下文、译文和阶段；文件内同键对应多个位置时先明确映射。只向译员提供必要的场景、说话人和格式约束，本地回填所需的详细位置另行保留。

## S3：需要线上改动时

新增文件用 `UploadFile`，既有文件更新译文用 `UpdateFileTranslation`，单条修订用 `UpdateString`。同名路径不会自动合并。是否携带初稿、是否更改阶段分别确认。例：向已有文件导入少量译文，先按最新文件记录替换路径和 ID。

```powershell
& $tool -Action UpdateFileTranslation -ProjectId $projectId -FileId $fileId -ExpectedRemotePath 'chapters/dialog.json' -FilePath './changes.json' -DryRun -Force
```

1. 写前按操作清单留存远端可见快照。**所有写入都必须先用 `-DryRun -Force` 预演，再取得明确人工确认。** 展示范围、最终路径、覆盖风险、清理计划和回读方法。针对 5 项高危文件/术语写操作（`UploadFile`/`UpdateFileTranslation`/`DeleteFile`/`ImportTerms`/`DeleteTerm`），预演会输出 12 位 `confirmHash`：多人协作项目（`members > 1` 或人数未知）正式执行时须传入匹配的 `-ConfirmHash` 防跳步或载荷漂移，单人自管项目可省略。没有确认就停在预演；`-Force` 不能替代授权。
2. 确认后复查并行修改，仅对获准命令去掉 `-DryRun`。注意：`UpdateFileTranslation` 即便 `force=false` 仍会对非空译文强置 `stage=1`（既降 `stage=3` 又升显式 `"stage": 0`，与 `POST /files` 相反），保护条目须客户端主动过滤且批写前必跑单文件金丝雀；`-ForceOverwrite` 须单独确认。`UpdateString` 仅提交显式参数，已防漏传 `-Translation` 误清译（清空须显式传 `""`）。
3. 批量任务先试写最小样本，逐页回读比对目标与未改行；通过后再存快照小批执行，异常即停。含动态钩子的运行层成品反向回流 ParaTranz 前，须先剥离钩子并反查还原中文再预演。

## S4：拉取、回填、验证

1. 拉取全项目可见词条到新目录：`$result = & $tool -Action StringsAll -ProjectId $projectId -OutDir "$cache/pull"`。使用 `$result.allFile` 指向的 `strings_all.json`，不要把返回摘要或单页样本当成全量输入。若项目依赖导出包，先查 `Artifacts` 再用 `DownloadArtifact`，核对时间、语言和包内结构。
2. 对照本次 `Files` 和分页元数据核对可见数、隐藏数、重复 ID 和缺失键。以文件映射和稳定键定位，再核对原文与版本。原文变更、同键多义、缺译及未达到约定阶段的行单列复核，保留原文或项目约定的回退文本，禁止按行号硬套译文。
3. 用项目转换工具在副本上回填，保留编码、换行、转义、占位符、富文本和不可译字段。重新解析输出，比较条目数、键集合、占位符及非目标字段，确认没有误改。检查导出元数据未混入可发布资源。
4. 在当前构建中抽查菜单、长句、变量替换和回退路径，记录缺字、截断与错位。报告本次来源版本、拉取数、回填数、跳过原因、结构检查与实机结果。翻译覆盖率、人工审校和发布验收分别记录。

## 网页端协作与排检避坑

- **URL 排序排检**：浏览器查词条列表时，可在地址栏末尾附加 `&orderBy=words`（短到长）、`&orderBy=-words`（长到短）或 `&orderBy=key`（按键名归组），方便集中复核长句或同前缀事件。
- **单条传递用“复制链接”**：讨论疑难词条或交接复核时，点击条目旁的“复制链接”发送直达地址，不要只靠截图文本或页码行号口头定位。
- **严禁随手将词条设为“已隐藏”**：隐藏词条会从默认视图与常规 `StringsAll` 拉取中消失，造成漏填与计数偏差；确需排除不可译条目须由负责人统一操作并登记。
- **避免多人同时校对同一批**：开工前按文件、键前缀或页码区间明确分工，防止多人并行修改同一批词条引发覆盖冲突或重复返工。

## 接口变化时怎样更新工具

- 记录日期、运行时、操作名、脱敏错误及旧行为。先排除权限、网络和 PowerShell 版本问题。核对官方 API 或 OpenAPI、现有工具映射，再看网页实际请求。文档页只返回网页外壳不能证明接口不存在。
- 用 `Project`、`Files` 和小页 `StringsPage` 依次核对方法、认证、字段和计数。归档异常先查生成状态再检查 ZIP。写入行为无法只读确认时，列出最小试写的对象、可观察字段、残留和清理方式，遵守同样的预演与人工确认要求。
- 确认变化后只调整相关解析或操作，保留已有命令、显式输出位置和写入保护。同步更新速查、清单、示例与[离线测试](../tools/paratranz/tests/Test-ParatranzTool.ps1)。按工具说明执行离线测试，再用获准的只读样例核对。记录验证方式与尚未确认的行为，不保存认证头、完整导出或内部公告。
