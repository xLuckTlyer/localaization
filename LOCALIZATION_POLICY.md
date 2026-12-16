# Localization Workspace Policy

This repository stores localization workflow and lightweight durable project facts. It is not the home for heavyweight source media, generated binaries, caches, or release packages that Git cannot review efficiently.

Protection exists to prevent irrecoverable fact loss, credential/privacy exposure, and unintended distribution. Git/reflog recovery and deterministic regeneration are valid lightweight safeguards; a file is not excluded merely because it contains complete text.

This file is the single canonical data-boundary contract for the workspace. Entry documents summarize it; project READMEs may be stricter (for example, keeping all source text local-only) and must record that stricter boundary. No project may be looser than this policy without an explicit review recorded in its README.

The current workflow-maintenance scope is defined in `WORKFLOW_SCOPE.md`. Workflow ownership does not imply default ownership of any game or comics project, project-specific release decision, or package in the release shelf.

## Recoverability First

- If Git, reflog, or a deterministic rebuild can cheaply restore the result, proceed within the declared project scope and fix failures rather than adding a preventive control plane.
- Ordinary review means the current owner checks the milestone diff and runs tests for the changed layer. A separate reviewer, full regression, hash registry, lock, installer, or audit task is not a default requirement.
- Explicit approval and stronger safeguards are reserved for state Git cannot restore: online writes, protected credentials/content, real installs, public release, destructive changes to formal local-only data, and shared-history or remote-destructive Git operations.

## What Belongs In Git

- Workflow documentation and handoff notes.
- Reusable scripts and small tools.
- Project entry READMEs and command recipes.
- Small manifests, mappings, validation rules, and audit summaries.
- ParaTranz API helper code that reads credentials only from local environment variables.
- Comics workflow templates, project READMEs, redacted source metadata, small page indexes, and small QA summaries.
- Chinese human-readable checkpoint reports that summarize status, blockers, next actions, and local-only paths without exposing protected content.
- Lightweight OCR/source text, translations, terminology, decisions, revisions, feedback, acceptance records, and manifests when they contain no credentials, personal information, contractual restriction, or other concrete distribution constraint. A project README may keep these local-only when the project boundary is stricter.

## What Must Stay Local

- API tokens, model keys, cookies, session data, and local credentials.
- Steam/game installation directories and unpacked commercial game files.
- ParaTranz full string exports, downloaded artifacts, manual export zips, and unpacked artifacts.
- Release packages, patch zips, installation test outputs, and generated build products. Package binaries stay out of Git (`03_Release_Packages/` in the main checkout keeps shared pieces only; project release materials live in the owning project directory).
- Historical dumps, snapshots, archive folders, and large extracted references unless explicitly reviewed.
- Fonts and media assets unless their license and redistribution status have been checked.
- Comic source pages, scans, OCR image caches, cleaned pages, lettered pages, PSD/CLIP/KRA/AI source files, CBZ/PDF exports, and delivery packages.
- Reproducible model/runtime caches, generated overlays, temporary editor state, and other heavyweight binary outputs.
- Contracts, authorization files, invoices, payment records, client contacts, private messages, and other work-translation sensitive materials.

## ParaTranz Rules

ParaTranz is the online collaboration source of truth for translation state. The full operation contract — read/write flows, dry-run, explicit approval gates, snapshots, and operation records — is `02_Localization_Resources/paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md`. This policy keeps only the data boundary:

- Local exports are caches for processing and review, not default Git content.
- Keep `PARATRANZ_TOKEN` in the local environment only. Never write it into scripts, docs, logs, commits, or chat.

## Safe RAG Rules

- These rules define what would be safe to index; they do not make RAG a mandatory or current-state source. Operational
  status is defined in `.agents/rag/USAGE.md`, and the current status is `suspended_not_default`.
- RAG should index workflow knowledge only: READMEs, handoff notes, policies, small scripts, and command recipes.
- Do not index full game text, ParaTranz full exports, release packages, unpacked assets, snapshots, or historical dumps.
- Do not index complete comic OCR dumps, translated full dumps, source pages, lettered pages, customer materials, or delivery packages.
- The local lightweight indexer lives in `.agents/rag/` and uses `rg --files`, so `.gitignore` is the retrieval boundary.
- Generated RAG index data under `.agents/rag/index/` is local cache and must not be committed.

## Game Project Rules

Each game directory should keep a short README that identifies:

- ParaTranz project ID or collaboration source.
- Pull/export command.
- Build or conversion command.
- Review/check command.
- Release output location.
- Directories that are generated, cached, or forbidden from Git.

Workspace-level sendable packages and release materials (gate records, announcements, distribution notes) belong in the owning project directory (`<项目名>/`，如 `package_docs/`、`announcements/`)；包体保持 local-only。 `03_Release_Packages/` only exists in the main checkout and keeps shared pieces (共享说明、目录模板与索引); project-local `patch_dist/` and `release_package/` directories are build outputs, and the project directory is the personal retrieval area for packages that are intended to be sent, tested externally, or reviewed for release.

## Comics Project Rules

Comics projects live at the root-level `<ComicSlug>/` directory inside their owning branch worktree (main 不携带项目目录) and should use `02_Localization_Resources/comics/COMIC_PROJECT_TEMPLATE.md` for intake. Historical `04_Comics/` paths refer to the pre-flatten layout only.

Each comics project README should identify:

- Authorization mode: `hobby_no_authorization`, `work_authorized`, or `unknown`.
- Record level: `minimal`, `standard`, or `work_full`.
- Source language, target language, reading direction, page/chapter range, and source path.
- OCR engine/languages, page text table location, and manual review rule.
- Translation, proofread, lettering, export, and delivery paths.
- Font/license requirements and online OCR/MT/model restrictions.
- Directories that are local-only, generated, cached, confidential, or forbidden from Git.

For `hobby_no_authorization`, keep original pages and final exports local by default and avoid treating the project as public-release ready.

For `work_authorized`, keep contracts, customer materials, authorization evidence, payment records, and private communications local by default. Git may contain only redacted workflow state, templates, and small manifests unless the project README explicitly records that the material is safe to commit.

For `unknown`, keep the project in `inbox` or `scoped` until authorization and distribution intent are clarified.

## Workflow Lifecycle Rules

- Use `WORKFLOW_LIFECYCLE.md` for the shared state vocabulary; it is a glossary, not a state-tracking system, and projects are not required to record these state names.
- Use `PROJECT_ONBOARDING_TEMPLATE.md` before adding a new project-specific workflow.
- Use `02_Localization_Resources/workflow/AGENT_AUTONOMY_PROTOCOL.md` for continuous execution, must-ask boundaries, natural-milestone Definition of Done, local commit authority, and commit timing.
- Use `02_Localization_Resources/workflow/WORKFLOW_COMPONENT_PROTOCOL.md` to wake or rebuild the replaceable workflow operator role from repository facts.
- Use `02_Localization_Resources/workflow/WORKFLOW_EVENT_PROTOCOL.md` for durable events from any worktree; task messages are not the source of truth.
- Keep project-specific current facts and unresolved risks in the project README/run state; use workflow events only for real cross-project blockers, hotfixes, or shared counterexamples.
- Use `02_Localization_Resources/workflow/RELEASE_GATE_CONTRACT.md` before marking a package as `candidate` or `release`.
- Keep evidence lightweight, but make every release decision traceable.

## Agent Autonomy, Commit And Worktree Rules

Agent autonomy and commit rules are owned by `02_Localization_Resources/workflow/AGENT_AUTONOMY_PROTOCOL.md`; worktree and branch rules are owned by `02_Localization_Resources/workflow/WORKTREE_BRANCH_GOVERNANCE.md`. Those contracts cover continuous-by-default execution, reasoning defaults, must-ask boundaries, delegation depth, milestone commit authority and timing, and worktree/branch gates.

This policy fixes only the data boundary: none of those contracts authorizes committing, pushing, or force-adding content this policy keeps local-only, and ordinary local milestone commits or non-force pushes to an existing remote do not require repeated approval.

## Before Pushing To GitHub

1. Check the staged/committed path list and confirm no unexpected local-only file is tracked; do not enumerate every ignored cache unless the diff or project boundary changed.
2. Inspect changed content for actual credentials or protected payloads. Placeholder names such as `TOKEN` in documented code are not failures by themselves.
3. Do not force-add ignored files unless their license and sensitivity are reviewed.
4. Prefer committing workflow changes separately from project-content changes.
5. Keep the GitHub repository private unless every included asset is safe for public redistribution.
