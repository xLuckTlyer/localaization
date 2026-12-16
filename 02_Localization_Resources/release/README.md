# Release Package Tools

Tools in this directory support the release workflow（共享层脚本，只存在于 main 工位，从 main 工位调用）：

```text
03_Release_Packages/    （main 工位，共享件）
```

项目发布材料（包体、门禁记录、公告等）在所属项目 worktree 的项目目录内。

## Validate a Package

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\Test-ReleasePackage.ps1 -PackagePath ".\<项目名>\release_package\SampleNonEn_zh-Hans_patch_2026-06-29_candidate-1.zip" -AllowedRoots game
```

The validator checks for:

- missing root-level `PATCH_INFO.txt`
- absolute paths or `..` path traversal
- outer folder shells
- duplicated install-root folder patterns such as `SampleRenPy/SampleRenPy/game/...`
- obvious caches, saves, logs, raw exports, and archive work files
- suspicious full-game executable/runtime files
- any non-document file outside the declared install-relative roots
- duplicate zip entry paths

## Build a Zip From a Stage Directory

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\New-ReleasePackage.ps1 -StageDir ".\path\to\stage" -OutFile ".\<项目名>\release_package\Game_zh-Hans_patch_2026-06-29_candidate-1.zip" -AllowedRoots game
```

`New-ReleasePackage.ps1` compresses the contents of the stage directory, not the stage directory itself. This avoids accidental outer-shell packages.

It builds to a temporary zip and only publishes the final zip and `.sha256` after validation passes. `-SkipValidation` requires `-Force` and should be reserved for an explicitly reviewed diagnostic case.

Offline regression tests:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\tests\Test-ReleaseTools.ps1
```

## Fetch Steam Store Metadata

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\Get-SteamStoreInfo.ps1 -AppId 123456 -OutDir ".\<项目名>\source_meta"
```

This writes a raw JSON snapshot and a short text summary. Use it to fill developer, publisher, AppID, source URL, and source access date in `PATCH_INFO.txt`.
