# ParaTranz API Quick Reference

Date: 2026-07-19

This file records API behavior verified locally across localization projects. Do not store a real token in this file.

Reusable local tooling now lives at:

```text
02_Localization_Resources/paratranz/tools/Invoke-Paratranz.ps1
02_Localization_Resources/paratranz/tools/README.md
```

Prefer that script over one-off API snippets when pulling files, strings, or artifacts.

When API behavior appears to have changed, use `PARATRANZ_UPDATE_PLAYBOOK.md` before editing scripts or relying on web documentation.

## Token

Use a local environment variable:

```powershell
$token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Process')
if (-not $token) { $token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'User') }
if (-not $token) { $token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Machine') }
if (-not $token) { throw 'PARATRANZ_TOKEN is not set.' }
$headers = @{ Authorization = "Bearer $token" }
```

ParaTranz examples use:

```text
Authorization: Bearer <token>
```

## Verified Endpoints

Base URL:

```text
https://paratranz.cn/api
```

Public endpoints:

```text
GET /projects
GET /projects/{projectId}
GET /projects/{projectId}/files
GET /config/games
```

Write endpoint (verified 2026-10-13 against the web app's own network behavior):

```text
POST /projects   # create a project; sees the exact payload the web form sends
```

The web frontend (`CreateProject` page) calls `POST /projects` with `{name, desc, logo, game, license, source, dest, privacy, extra{isMod,link,credit,creditLink,version,compatible,reviewMode,joinMode}}`. `https://paratranz.cn/openapi.json` returns the SPA shell, not a standalone OpenAPI file; discover capability from the web app's actual requests. The shared tool exposes this as the `CreateProject` action (`-PayloadFile`, `-DryRun`/`-Force`).

Token-required endpoints:

```text
GET /projects/{projectId}/strings?page={page}&pageSize={pageSize}
GET /projects/{projectId}/artifacts
GET /projects/{projectId}/artifacts/download
```

`/artifacts/download` returns a zip file.

Further endpoints verified 2026-10-13 against the web app's own requests (SampleUnity2019 12345):

```text
GET    /projects/{projectId}/terms?page={page}&pageSize={pageSize}&text=&orderBy=   # term list; response: results/page/pageSize/rowCount/pageCount
POST   /projects/{projectId}/terms                                                 # create one term (JSON body)
PUT    /projects/{projectId}/terms                                                 # bulk import terms; multipart field `file` (JSON or CSV); returns {inserted, updated}
GET    /projects/{projectId}/terms/{termId}                                        # single term
GET    /projects/{projectId}/terms/{termId}/history                                # term history
DELETE /projects/{projectId}/terms/{termId}                                        # delete one term
PUT    /projects/{projectId}                                                       # project settings; the web form sends a single-field pick, e.g. {logo} or {extra}
POST   /images                                                                     # shared image host; multipart field `file`; returns {name, url, res}
```

The shared tool exposes these as `Terms`, `CreateTerm`, `ImportTerms`, `DeleteTerm`, `UpdateProject` and `UploadImage`.

Term object fields accepted by both create and import: `term`, `translation`, `pos`, `variants` (array of alternative source forms), `note`, `caseSensitive`. The import response counts only insertions; re-importing the same term text is not de-duplicated by `term` alone — verify with a readback.

## Write-Side Verification State

- `UploadFile`, `DeleteFile`, `UpdateString`, `CreateProject`, `UpdateProject`, `UploadImage`, `CreateTerm`, `ImportTerms` and `DeleteTerm` dry-run guards are locally verified without network requests by `tests/Test-ParatranzTool.ps1`.
- Real `UploadFile` requires PowerShell 7+ (`pwsh`); Windows PowerShell 5.1 lacks `Invoke-RestMethod -Form`.
- An explicitly authorized isolated probe verified that `RemotePath` is a directory and ParaTranz appends the local basename.
- `POST /projects/{projectId}/files` to an existing final path returns `File exists`; it does not append, merge, or overwrite.
- ParaTranz OpenAPI 0.5.1 documents `DELETE /projects/{projectId}/files/{fileId}` as deleting a file by ID with a 200 response. On 2026-07-14, an authorized SampleBinaryRPG probe deletion returned `OK`; readback removed only file `3194621` and its two strings, with zero drift in the remaining 38 files and 2744 strings. The shared `DeleteFile` action additionally requires `ExpectedRemotePath` and performs a current file-list preflight before sending DELETE.
- ParaTranz OpenAPI uses `stage`, not `status`, for string workflow state. The shared `UpdateString` action now emits `body.stage` from `-Stage 0|1|2|3|5` and fails closed on the retired `-Status` parameter.
- Authorized 2026-07-19 SampleBinaryRPG probes verified that a context-only string PUT can preserve translation, stage, version, key/original/file identity and string IDs while refreshing string `uid/updatedAt`, target-file `modifiedAt`, and project `stats.modifiedAt`. Restoring old context does not restore those metadata values, and public history cannot prove that internal contribution/history state is untouched.
- Context-only update is a verified capability but is not yet exposed as a shared action. A future implementation must perform per-ID pre-write reread/CAS, dynamically skip touched rows, report metadata side effects, and retain `-DryRun`/`-Force`; this record does not authorize future writes.
- Public `Project`/`Files` reads remain compatible without a token. Private-project authenticated variants still need a separately reviewed shared-tool entry rather than making every public read require a token.
- 2026-10-13 (SampleUnity2019 12345, 29 files / 2727 strings): `POST /projects` created project 12345, verified by `GET /projects/12345` readback. JSON import accepted all 2727 rows (per-file `total` matched local exactly), but ParaTranz auto-marked 50 no-text rows (empty `original` or markup-only like `<sprite=N>`) as `hidden`; hidden rows count in `file.total` yet are absent from the `/strings` listing, so `StringsAll` (2677) is smaller than the sum of `file.total` (2727). Reconcile per-file `total` and check `visible == total - hidden`.
- 2026-10-13: the imported `context` field is HTML-escaped and tag-name lowercased on the server (`<BR>`→`<br>`, `<`→`&lt;`, `>`→`&gt;`, `<I>`→`<i>`); `original`/`translation` are preserved byte-for-byte. Treat this as a deterministic platform normalization, not context drift.
- 2026-10-13 (SampleUnity2019 12345, authorized probes on a disposable `_omp_probe` file, deleted afterwards): the JSON importer **honors a per-item `stage` field**. Omitting `stage` while `translation` is non-empty imports the row as `stage: 1` (translated); `stage: 0` with a non-empty `translation` is preserved as `stage: 0`, so a file can carry a draft translation while the row still counts as untranslated (`file.translated: 0`, project `stats.translated: 0`). `stage: 2` imported as `stage: 2` and was additionally flagged `disputed: 1` on the file record, while the `stage: 0` + translation row stayed `disputed: 0`. `original`/`translation`/`key` were byte-exact in every case.
- 2026-10-13 (SampleUnity2019 12345): rows that carry an explicit `stage` are no longer auto-`hidden`. The same 2727 rows imported flat with empty translations earlier in the day produced 50 auto-hidden no-text rows (49 `<sprite=N>`-only + 1 empty original); after the folder-scoped re-import with explicit `"stage": 0` the same file/row layout reported `hidden: 0` and `/strings` listed all 2727 rows. Reconcile both `file.total` and `file.hidden` rather than assuming the auto-hide rule is stable.
- 2026-10-13 (SampleUnity2019 12345): `POST /images` accepts the file only when the multipart part carries a real image content type. `Invoke-RestMethod -Form` sends `application/octet-stream` and the API answers `{"message":"Only supports image upload"}`; the shared `UploadImage` action therefore builds the multipart body with `System.Net.Http.HttpClient` and an explicit `image/*` part content type. For the project logo the returned `url` (`/media/<hash>.jpeg`) is then written with `PUT /projects/{projectId}` body `{"logo": "<url>"}`.
- 2026-10-13 (SampleUnity2019 12345): `PUT /projects/{projectId}` accepts a partial single-field body exactly like the web settings form (`{"logo": ...}` for the logo field, `{"extra": {...}}` for the review-mode select). Readback after both writes showed only `logo`, `termsCount` and `updatedAt` changed; `stats`, `reviewMode`, `filesCount` and every other field were unchanged.
- Also verified the same day: `POST /projects/{projectId}/files` refuses a final path that already exists (`File exists`), so a root-level target whose flat namesake still occupies the project root must be deleted before it can be re-uploaded under the same name; a folder-scoped path (`lore/ch8.json`) uploads fine even while the flat `lore_ch8.json` exists, and cross-file duplicate keys are tolerated (SampleBinaryRPG 12345 already runs 2744 rows over 1506 unique keys).
- These observations document capability; they do not authorize future ParaTranz writes.

## PowerShell Examples

Fetch project metadata:

```powershell
$projectId = 12345
Invoke-RestMethod -Uri "https://paratranz.cn/api/projects/$projectId"
```

Fetch file list:

```powershell
$projectId = 12345
Invoke-RestMethod -Uri "https://paratranz.cn/api/projects/$projectId/files"
```

Fetch one strings page:

```powershell
$projectId = 12345
$page = 1
$pageSize = 1000
Invoke-RestMethod -Headers $headers -Uri "https://paratranz.cn/api/projects/$projectId/strings?page=$page&pageSize=$pageSize"
```

Verified page responses use `results`, `page`, `pageSize`, `rowCount`, and `pageCount`. `StringsAll` must treat `rowCount` and `pageCount` as authoritative pagination metadata and use the response `pageSize` when the server returns a different size from the request. Falling back to the first page length as a total silently truncates multi-page projects.

`StringsAll` requires an explicit output directory. Its result object is a summary; the aggregated string rows are written to `strings_all.json` under that directory.

Download artifact zip:

```powershell
$projectId = 12345
$out = "artifact_$projectId.zip"
Invoke-WebRequest -Headers $headers -Uri "https://paratranz.cn/api/projects/$projectId/artifacts/download" -OutFile $out
```

## Observed SampleRenPy Counts

SampleRenPy source replacement project `12345`:

- strings: 196095
- pages with `pageSize=1000`: 197
- artifact download: zip

SampleRenPy JSON project `12345`:

- strings: 24641
- pages with `pageSize=1000`: 25
- artifact download: zip

SampleNonEn project `12345` (verified 2026-07-11):

- strings: 7225
- pages with `pageSize=1000`: 8
- page response fields: `results`, `page`, `pageSize`, `rowCount`, `pageCount`
- the previous `StringsAll` implementation stopped after page 1 because it did not recognize `rowCount`

SampleBinaryRPG project `12345` (verified 2026-07-11):

- strings: 2744 rows / 1506 unique keys
- pages with `pageSize=1000`: 3
- page response total field: `rowCount`

## Local Web Page Archive

The downloaded `API 文档 - ParaTranz.htm` was only a small ParaTranz frontend shell, not a useful offline API document. It is archived at:

```text
02_Localization_Resources/paratranz/docs/archive_unusable_web_shell/API 文档 - ParaTranz.htm
```

Use this quick reference and verified scripts instead of that HTML file.

If current official documentation cannot be read or only returns a frontend shell, follow `PARATRANZ_UPDATE_PLAYBOOK.md` and verify behavior with minimal local probes.
