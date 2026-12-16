# Release Workspace

This is the shared release-workspace area（共享件所在处：`03_Release_Packages/` 只存在于 main 工位）. It keeps shared pieces: this README, `catalog.csv`, `materials_catalog.csv`, and `templates/`; project release materials live in the owning project's directory inside its branch.

Use the release workflow for material that supports an external release: final/candidate patch zips, package documentation, source metadata snapshots, announcement drafts, simple video plans, AI voiceover scripts, and small community-operation documents.

Do not put ParaTranz artifacts, raw exports, unpacked game files, full game copies, or general archives into the shared area.

## Release Gate

The single gate contract for `candidate` / `release` status is
`02_Localization_Resources/workflow/RELEASE_GATE_CONTRACT.md`. The package and verification rules in this
README are consistent with it; when in doubt, the gate contract wins.

## Directory Layout

Use one directory per game in the owning project's directory inside its branch（`03_Release_Packages/` 只存在于 main 工位、只放共享件：README、目录索引与模板）：

```text
03_Release_Packages/            （main 工位，共享件）
  catalog.csv
  materials_catalog.csv
  templates/

<项目名>/                        （所属分支的项目目录，项目发布材料）
  release_package/
    <GameSlug>_zh-Hans_patch_<YYYY-MM-DD>_candidate-1.zip
    <GameSlug>_zh-Hans_patch_<YYYY-MM-DD>_candidate-1.sha256
  package_docs/
    PATCH_INFO_<YYYY-MM-DD>_candidate-1.txt
  source_meta/
  media/
    video/
    screenshots/
    thumbnails/
  announcements/
  community/
  post_release/
  archive/
```

Suggested package name:

```text
<GameSlug>_zh-Hans_patch_<YYYY-MM-DD>_<candidate-N|release|test>.zip
```

Keep release materials together in the owning project's directory; project-local `patch_dist/` stays build output, and the project directory is the personal retrieval shelf for packages that are intended to be sent, tested externally, or reviewed for release.

## What Goes Where

- `release_package/`: sendable patch zips and `.sha256` files only.
- `package_docs/`: final or near-final package documents such as `PATCH_INFO.txt`, PDF/Word copies, changelog drafts, and install instructions.
- `source_meta/`: store metadata snapshots used to fill package docs, for example Steam appdetails output.
- `media/video/`: video beat sheets, shot lists, AI voiceover scripts, captions, and edit notes. A beat sheet should cover: opening, localization showcase, gameplay/story highlights, install steps, status statement, and download/feedback entry. Keep each AI voiceover script in its own file and annotate platform, duration, speaking rate, pronunciation notes, and off-limit phrasing.
- `media/screenshots/`: selected release screenshots and screenshot lists. Avoid spoilers, personal information, unauthorized assets, and wording that suggests an official Chinese version.
- `media/thumbnails/`: thumbnail drafts and notes.
- `announcements/`: release posts for Steam, Bilibili, QQ, Discord, forums, etc. Keep one file per channel; do not mix platforms in a single file. Refer to store information only as a short quote with source URL and access date recorded.
- `community/`: small-community documents such as homepage, rules, FAQ, feedback guide, triage policy, moderator notes. Ask for these feedback fields: patch version, game version, screenshot, scene, problem description, suggested fix. Community boundaries: no game copies, no piracy discussion, no impersonating official announcements.
- `post_release/`: changelog, known issues, feedback summaries, hotfix plans. After release, move hotfixes, known issues, and feedback summaries here.
- `archive/`: old release-operation drafts that should not appear in the active view.

This keeps release materials together while separating final packages from promotional and community work.

## Contacting The Original Developer

The first contact is a conversation opener, not an integration proposal. This is especially important for a small developer who has already said that localization support is not a near-term priority.

- Briefly say that a playable fan localization exists and that some polishing may remain.
- Acknowledge the developer's earlier localization plans and make clear that no immediate work is expected.
- Ask only whether they may be interested in receiving or looking at the translation in the future.
- Do not prescribe file replacement, source-tree paths, or an i18n architecture before learning how the source project is organized.
- Do not send a large directory tree or technical package in the opening Discord message. After a positive reply, ask which format and delivery channel are convenient.
- Treat translation handoff and permission to publish an unofficial patch as separate decisions. Ask them in separate messages by default. If both decisions are genuinely pending and one concise message would reduce the burden on a time-limited developer, present them as conditional branches: if official localization is of interest, offer the reusable translation work; otherwise, ask whether a clearly unofficial patch or mod may be shared. Never present public patch distribution as already approved.
- Be transparent about tool assistance without underselling the human work: translators own translation, terminology, and playtesting; tools may assist extraction, building, and validation.
- Add credentials only when they are concrete and relevant. A playable build, structured terminology, collaboration history, or recorded in-game QA is stronger evidence than a long personal introduction.

For Discord, prefer two or three short paragraphs in ordinary language. A suitable shape is: what was made, why there is no urgency, and what small set of materials can be prepared if the developer is interested.

Project-specific outreach drafts belong under the owning project's `announcements/` directory（如 `<项目名>/announcements/`）。Keep optional credentials and longer technical explanations in the draft file, but add them to the actual opening message only when they reduce uncertainty for the recipient.

## Package Shape

Patch zips must be overlay packages. The zip root must contain files exactly as they should appear relative to the game install directory.

Correct:

```text
game/tl/chinese/...
game/fonts/...
PATCH_INFO.txt
```

Wrong:

```text
SampleRenPy/SampleRenPy/game/...
SampleNonEn-Chinese-Patch/game/...
full_game_folder/game/...
```

Rules:

- Package only the files required for the localization patch.
- Do not package the whole game.
- Do not package files unrelated to localization.
- Do not package an outer folder shell.
- Do not include ParaTranz artifacts, raw exports, editor workspaces, logs, saves, caches, or screenshots unless they are intentionally part of documentation.
- Ren'Py projects should keep install-relative paths such as `game/...`.
- For Godot/Unity or other engines where a resource pack must be replaced, confirm the replacement pack is the minimal viable patch.
- Include a root-level `PATCH_INFO.txt` in every zip. Optional `PATCH_INFO.pdf` or `PATCH_INFO.docx` may also be included, but the text file is the required portable baseline.

## Documentation

Use `templates/PATCH_INFO_TEMPLATE.txt` as the starting point for the included package document.

Recommended document policy:

- Required: `PATCH_INFO.txt`
- Optional: `PATCH_INFO.pdf` for a harder-to-edit user-facing copy
- Optional: `PATCH_INFO.docx` only when rich formatting is genuinely useful

PDF is not real tamper protection. For tamper evidence, publish a `.sha256` checksum next to the zip in this release area and, when sharing publicly, include the checksum in the post or message that distributes the package.

`PATCH_INFO.txt` must state the patch status (`test`, `candidate-N`, or `release`), the install method, the uninstall/recovery method, the target game version, and known issues. If fonts, images, or other third-party resources ship inside the package, record their source and license status. When referencing Steam/GOG/itch store information, keep it to a short summary and record the source URL and access date.

## Pre-Release Check

From the main checkout（脚本只存于共享层；`-PackagePath` 指向项目 worktree 内项目目录中的包）:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\Test-ReleasePackage.ps1 -PackagePath ".\<项目名>\release_package\<GameSlug>_zh-Hans_patch_2026-06-29_candidate-1.zip" -AllowedRoots game
```

For engines that require a root-level replacement file, pass the allowed root/file prefix explicitly:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\Test-ReleasePackage.ps1 -PackagePath ".\<项目名>\release_package\SomeGame_zh-Hans_patch_2026-06-29_candidate-1.zip" -AllowedRoots game,SomeGame.pck
```

Publish only when the checker reports no `error`. A `warning` does not necessarily block release, but the reason must be understood before publishing.

## Catalog

`catalog.csv` is the active package index. Keep it focused on sendable packages only, not work archives. Each row records package name, status, path, checksum, source link, and notes. When distributing a package externally, include both the package name and its SHA256 in the post or message so recipients can verify it.

`materials_catalog.csv` is the release-material index. Use it for announcement drafts, video plans, AI voiceover scripts, community documents, selected screenshots, and other release-operation files.

For Steam store metadata snapshots, use:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\Get-SteamStoreInfo.ps1 -AppId <SteamAppID> -OutDir ".\<项目名>\source_meta"
```

Use the output as reference for `PATCH_INFO.txt`, but write a short original game summary instead of copying long store text.

## Templates

- `templates/PATCH_INFO_TEMPLATE.txt`: required package document baseline.
- `templates/RELEASE_PLAN_TEMPLATE.md`: release schedule, risks, and ownership.
- `templates/VIDEO_BEAT_TEMPLATE.md`: simple video pacing and shot plan.
- `templates/AI_VOICEOVER_SCRIPT_TEMPLATE.md`: AI narration script with pronunciation notes.
- `templates/ANNOUNCEMENT_POST_TEMPLATE.md`: release announcement body.
- `templates/COMMUNITY_HOME_TEMPLATE.md`: small community landing document.
- `templates/COMMUNITY_RULES_TEMPLATE.md`: community rules and moderation basics.
- `templates/FEEDBACK_AND_QA_TEMPLATE.md`: post-release feedback/QA triage.
