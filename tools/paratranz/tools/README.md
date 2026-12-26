# ParaTranz 命令行工具

从仓库根目录启动 PowerShell 7（`pwsh`）。[脚本](Invoke-Paratranz.ps1) 负责与平台交换数据，游戏格式的解析、回填和构建由项目工具负责。
按任务查阅：[同步流程](../../../skills/s3-s4-paratranz-sync.md) · [操作清单](../docs/PARATRANZ_OPERATION_CHECKLIST.md) · [API 速查](../docs/PARATRANZ_API_QUICKREF.md)。

## 先读项目和文件

确认项目 ID、语言方向和本次使用的本地缓存目录。示例使用系统临时目录下的独立快照；保留长期记录时改用项目已忽略的目录。`PARATRANZ_TOKEN` 只由本机环境提供，脚本按进程、用户、系统顺序查找。不要贴出令牌、请求头或内部公告。

```powershell
$tool = './tools/paratranz/tools/Invoke-Paratranz.ps1'
$projectId = [int](Read-Host '项目 ID')
$cache = Join-Path ([IO.Path]::GetTempPath()) ("paratranz-$projectId-" + [guid]::NewGuid())
& $tool -Action Project -ProjectId $projectId -OutFile "$cache/project.json"
& $tool -Action Files -ProjectId $projectId -OutFile "$cache/files.json"
& $tool -Action Announcements -ProjectId $projectId -Page 1 -PageSize 20 -OutDir $cache
& $tool -Action Terms -ProjectId $projectId -Page 1 -PageSize 20 -OutFile "$cache/terms-1.json"
```

`Project`、`Files` 与 `Announcements` 均启用 `-OptionalAuth`：未配置 `PARATRANZ_TOKEN` 时按公开接口读取，已配置令牌时自动携带 Bearer 认证，兼容 `privacy=2` 私密项目与成员内部公告（`internal: true`）。`Announcements` 每次取一页，`-OutDir` 会覆盖同名 `announcements.json`，多页请逐页指定不同的 `-OutFile`。文件列表中的 `id` 是文件 ID，`name` 是完整远端路径。

## 抽查、全量拉取与下载

```powershell
$fileId = [int](Read-Host '文件 ID')
& $tool -Action StringsPage -ProjectId $projectId -FileId $fileId -Page 1 -PageSize 10 -OutFile "$cache/sample.json"
$summary = & $tool -Action StringsAll -ProjectId $projectId -OutDir "$cache/strings"
$summary | Select-Object pages, expectedPages, strings, expectedStrings
& $tool -Action Artifacts -ProjectId $projectId -OutFile "$cache/artifacts.json"
& $tool -Action DownloadArtifact -ProjectId $projectId -OutFile "$cache/artifact.zip"
```

按需要选用命令。`StringsPage` 省略 `-FileId` 时取全项目的一页。`StringsAll` 拉取全项目可见词条，必须显式指定 `-OutDir`；`$summary.allFile` 指向汇总数组。归档可能早于当前协作版本，先核对生成时间再下载。导出、归档和解包文件仅留本地。

## 写操作示例：仅预演

**每项写操作都必须先带 `-DryRun -Force` 预演，展示结果并获得明确人工确认后才能正式执行。** `-Force` 是脚本参数，不能代替同意。下面是三个独立选项；按实际目标替换示例文件、目录、ID 和译文，勿整段执行。

```powershell
& $tool -Action UploadFile -ProjectId $projectId -FilePath './dialog.json' -RemotePath 'chapters' -DryRun -Force
& $tool -Action UpdateFileTranslation -ProjectId $projectId -FileId $fileId -ExpectedRemotePath 'chapters/dialog.json' -FilePath './changes.json' -DryRun -Force
& $tool -Action UpdateString -ProjectId $projectId -StringId 123 -Translation '继续' -DryRun -Force
```

新增时检查 `effectiveRemotePath`。针对 5 项高危文件/术语写操作（`UploadFile`、`UpdateFileTranslation`、`DeleteFile`、`ImportTerms`、`DeleteTerm`），`-DryRun -Force` 会输出绑定操作、项目、目标与本地文件 SHA-256 的 12 位 `confirmHash`；真实执行时自动核对项目成员数——**多人协作项目（`members > 1` 或人数未知）强制要求携带匹配的 `-ConfirmHash`**，单人自管项目（`members <= 1`）可省略（显式传错码仍拒），`UpdateString` 不受此限以免拖慢批量单条更新。已有文件更新必须从最新 `Files` 复制路径，默认不要加 `-ForceOverwrite`，批写前先跑单文件金丝雀确认 `stage` 变化。`UpdateString` 仅将显式传入的参数（`-Translation` / `-Stage`）写入请求体，单独改阶段（如 `-Stage 0` 或 `-Stage 2`）不会误发空译文清空线上文本；确需清空时再显式传入 `-Translation ''`。其他写操作、覆盖风险和回读步骤见操作清单。Windows PowerShell 5.1 可预演上传，真实上传、文件译文更新、术语导入及图片上传使用 PowerShell 7+。

## 离线测试

```powershell
pwsh -NoProfile -File ./tools/paratranz/tests/Test-ParatranzTool.ps1
```

[测试脚本](../tests/Test-ParatranzTool.ps1) 用本地样例替代认证和网络请求，覆盖 `-OptionalAuth`、分页、公告权限、文件筛选、`UpdateString` 防误清译、写入保护及 Windows 下的旧版运行时检查。
