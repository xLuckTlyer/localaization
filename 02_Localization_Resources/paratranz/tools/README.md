# ParaTranz Reusable Tools

This directory is the shared ParaTranz API toolbox for the localization workspace.

Do not store real tokens in repo files. Set `PARATRANZ_TOKEN` locally and let scripts read it from the process, user, or machine environment.

For the full operation contract, read:

```text
02_Localization_Resources/paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md
```

For updates to API behavior or this tool, read:

```text
02_Localization_Resources/paratranz/docs/PARATRANZ_UPDATE_PLAYBOOK.md
```

## Stable Read Commands

以下示例在对应项目 worktree 根目录运行（`01_Games/` 只存在于所属分支 worktree，不在 main）；`12345` 为 SampleRenPy JSON 项目示例 ID。

Project metadata:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Project -ProjectId 12345
```

File list:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Files -ProjectId 12345
```

One strings page:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action StringsPage -ProjectId 12345 -Page 1 -PageSize 1000 -OutFile .\01_Games\<GameSlug>\paratranz_exports\12345\strings_response_page_0001.json
```

All strings, saving both raw responses and flat item pages:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action StringsAll -ProjectId 12345 -PageSize 1000 -OutDir .\01_Games\<GameSlug>\paratranz_exports\12345
```

`StringsAll` requires an explicit `-OutDir`. This prevents a read-only command from silently creating an export directory in the current working directory.

Artifact metadata:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Artifacts -ProjectId 12345
```

Download artifact zip:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DownloadArtifact -ProjectId 12345 -OutFile .\01_Games\<GameSlug>\paratranz_exports\12345\artifact.zip
```

## Write-Side Commands

These are intentionally guarded. They require `-Force`, and can be checked first with `-DryRun`.

`UploadFile -DryRun` works in Windows PowerShell 5.1 or PowerShell 7. Real `UploadFile` execution requires PowerShell 7+ (`pwsh`) because the multipart request uses `Invoke-RestMethod -Form`. The tool stops before reading the token or sending a request when run under Windows PowerShell 5.1.

Do not remove `-DryRun` or send a real write request until the user has explicitly approved the real ParaTranz change after reviewing the dry-run target.

Upload one file:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadFile -ProjectId 12345 -FilePath .\path\to\file.json -RemotePath CODEX -DryRun -Force
```

Reviewed real command shape, only after explicit approval following the dry-run:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadFile -ProjectId 12345 -FilePath .\path\to\file.json -RemotePath CODEX -Force
```

`RemotePath` is a remote directory. ParaTranz appends the local basename, so this example targets `CODEX/file.json`. The dry-run reports both `remoteDirectory` and `effectiveRemotePath`, and rejects `RemotePath CODEX/file.json` when the local file is already named `file.json`.

Verified behavior as of 2026-07-13: posting a file to an existing final path returns `File exists`. `UploadFile` does not append, merge, or overwrite an existing file. Use a new final path, `UpdateFileTranslation`, or the ParaTranz web UI. Do not retry the same path expecting an update.

Update translations of an existing file by immutable file ID, guarded by its current remote path (`POST /projects/{id}/files/{fileId}/translation`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateFileTranslation -ProjectId 12345 -FileId 123456 -ExpectedRemotePath 'path/file.json' -FilePath .\path\to\file.json -DryRun -Force
```

Add `-ForceOverwrite` only when explicitly overwriting existing translations (`force=true`; default is `false`). Real execution requires PowerShell 7+ (`pwsh`) and runs a file-list preflight requiring exact `FileId` + `ExpectedRemotePath` match before sending POST. Note: offline guards are unit-tested; before the first real online write on a project, run a reviewed canary and readback per `PARATRANZ_OPERATION_CHECKLIST.md`.

Create a new project from a JSON payload (the payload is the web form's project object):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action CreateProject -PayloadFile .\path\to\project_payload.json -DryRun -Force
```

After reviewing the dry-run and obtaining explicit approval, remove `-DryRun`. The action posts the payload to `POST /projects` and returns the created project. It does not take `-ProjectId`. Payload fields: `name`, `desc`, `logo`, `game`, `license`, `source`, `dest`, `privacy`, `extra{isMod,link,credit,creditLink,version,compatible,reviewMode,joinMode}`; `game` comes from `GET /config/games` (use `other` for unlisted games).

Update one string:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId 12345 -StringId 123456 -Translation "译文" -DryRun -Force
```

Optionally set the official ParaTranz workflow stage in the same guarded request:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateString -ProjectId 12345 -StringId 123456 -Stage 2 -DryRun -Force
```

Use `-Stage 0|1|2|3|5`. The retired `-Status` parameter is rejected instead of sending an unsupported `status` field.

Delete one file by immutable file ID, guarded by its current remote path:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DeleteFile -ProjectId 12345 -FileId 123456 -ExpectedRemotePath 'probe/sample.json' -DryRun -Force
```

After reviewing the dry-run and obtaining explicit approval, remove `-DryRun`. Real execution first reads the current file list and sends `DELETE` only when exactly one file has the requested ID and its case-sensitive `name` equals `ExpectedRemotePath`. Always keep a pre-delete observable backup and read back both `Files` and `StringsAll` after deletion.

Update project settings with a partial patch (the web settings form saves one field at a time):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UpdateProject -ProjectId 12345 -PayloadFile .\path\to\patch.json -DryRun -Force
```

`PATCH.json` holds only the fields to change, e.g. `{"logo": "/media/<hash>.jpeg"}` or `{"extra": {...}}`. Do not echo back a whole `GET /projects/{id}` object.

Upload an image to the shared image host (used for project logos):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action UploadImage -FilePath .\path\to\logo.jpg -DryRun -Force
```

Real execution requires `pwsh` and a real image extension (`.jpg/.jpeg/.png/.gif/.webp/.bmp`); the action sets the multipart part content type explicitly because `POST /images` rejects `application/octet-stream` with `Only supports image upload`. Set the returned `url` through `UpdateProject`.

Terms (glossary):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action Terms -ProjectId 12345 -PageSize 1000 -OutFile .\terms.json
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action CreateTerm -ProjectId 12345 -PayloadFile .\term.json -DryRun -Force
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action ImportTerms -ProjectId 12345 -FilePath .\terms.json -DryRun -Force
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1 -Action DeleteTerm -ProjectId 12345 -TermId 123456 -DryRun -Force
```

`CreateTerm` posts a JSON term payload (`term`, `translation`, `pos`, `variants`, `note`, `caseSensitive`). `ImportTerms` PUTs a `.json` or `.csv` file as the multipart field `file` and returns `{inserted, updated}`; it requires `pwsh`. Imported terms are not de-duplicated by `term`, so run a two-term canary and read the list back before the full import.

Note on import files: the JSON importer honors a per-item `stage`. Omitting `stage` with a non-empty `translation` imports as `stage: 1`; an explicit `"stage": 0` keeps the row untranslated while the translation slot is filled. See `docs/PARATRANZ_API_QUICKREF.md` for the verified probe results.

The read/download endpoints were verified locally in June and July 2026. The upload path semantics above were verified with an explicitly authorized isolated probe. ParaTranz OpenAPI 0.5.1 documents `DELETE /projects/{projectId}/files/{fileId}` with a 200 response; an authorized 2026-07-14 deletion and full readback verified the shared action against a disposable SampleBinaryRPG probe. These capability records do not authorize future writes.

Offline guard tests do not read a token or send a request:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tests\Test-ParatranzTool.ps1
```

## SampleRenPy Project IDs

- `12345`: JSON / normal Ren'Py `game/tl/chinese` route.
- `12345`: old source replacement project, historical evidence.
- `12345`: old RPY project, deprecated/history only.
