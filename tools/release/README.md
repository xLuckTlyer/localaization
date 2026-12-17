# 构建并检查覆盖式补丁

在仓库根目录使用 Windows PowerShell 5.1。以下示例用 `game` 表示游戏安装目录下允许修改的子目录。请按实际布局替换；多个目录用 `$roots = @('game', 'fonts')`。

## 准备文件

在空的 `stage` 中按安装相对路径放入要分发的差异文件。将[补丁说明模板](../../templates/release/PATCH_INFO_TEMPLATE.txt)另存为根层 `PATCH_INFO.txt` 并填完。示例：

```text
stage/
  PATCH_INFO.txt
  game/
    tl/chinese/dialogue.rpy
```

可选：仅在允许联网时运行 [Get-SteamStoreInfo.ps1](Get-SteamStoreInfo.ps1)，将示例编号替换为实际 AppID。原始 JSON 和摘要保留在包外，说明中只摘录必要事实、来源和访问日期。

```powershell
.\tools\release\Get-SteamStoreInfo.ps1 -AppId 123456 -OutDir .\source_meta
```

## 构建和复核

```powershell
$roots = @('game')
$zip = '.\dist\patch-zh-Hans-v1.zip'
.\tools\release\New-ReleasePackage.ps1 -StageDir .\stage -OutFile $zip -AllowedRoots $roots
.\tools\release\Test-ReleasePackage.ps1 -PackagePath $zip -AllowedRoots $roots
if ($LASTEXITCODE -ne 0) { throw '补丁结构检查失败' }
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
    $stream = [System.IO.File]::OpenRead((Resolve-Path -LiteralPath $zip).Path)
    try { $sum = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose() }
}
finally { $sha.Dispose() }
if ($sum -ne ((Get-Content -LiteralPath "$zip.sha256") -split '\s+')[0]) { throw '校验值不符' }
```

[构建脚本](New-ReleasePackage.ps1)压缩暂存目录的内容，不带外层目录。输出目录应在暂存目录外。默认先检查临时包，成功后才写出 ZIP 和同名 `.sha256`。已有文件需 `-Force` 才会替换；`-SkipValidation` 仅供诊断，必须同时指定 `-Force`，发布时不要使用。

[校验脚本](Test-ReleasePackage.ps1)遇到空包、缺少根层说明、路径重复、绝对路径、`..` 或越界文件时返回失败。多套一层目录通常也会越界。相邻重名目录、存档、缓存、日志、导出物、运行库和游戏资源包会产生警告；请逐条确认，警告不会阻止出包。结构检查不能判定译文、授权或安装效果，仍需在干净副本上[试装并回滚](../../skills/s5-s6-font-test-release.md)。

## 离线回归

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\tests\Test-ReleaseTools.ps1
```
