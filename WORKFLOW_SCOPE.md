# Workflow Scope

This workspace thread is responsible for workflow-related infrastructure and maintenance for localization projects, including games and the comics extension area.

## In Scope

- Cross-project localization workflow rules and documentation.
- Reusable ParaTranz, Git, release, packaging, validation, and retrieval tools.
- Reusable comics localization intake, OCR, translation, proofread, lettering, and delivery templates.
- Safe Git/GitHub boundaries, ignore rules, and pre-publish checks.
- Release workflow templates and package validation standards.
- Lightweight RAG/indexing rules for workflow knowledge.
- Complexity-driven agent autonomy and must-ask boundaries.
- Persistent-worktree and short-lived milestone-branch governance.
- Chinese human-readable acceptance reports for user-facing checkpoints.
- Project-specific examples only when they clarify or test a workflow.

## Out Of Scope By Default

- Owning any game project by default.
- Owning any comics project by default.
- Owning project-specific content or release decisions by default.
- Owning every package under `03_Release_Packages/` by default.
- Editing or redistributing complete game resources, raw exports, artifacts, or historical dumps.
- Editing or redistributing heavyweight comic pages, client materials, lettering exports, credentials, or concretely restricted content by default. Lightweight durable OCR/source text, translations and decisions are project facts and may be tracked when the project owns them and no specific restriction applies.
- Treating one project's release needs as a rule for every project without review.

## Operating Rule

When working on a specific game such as SampleRenPy, treat it as a concrete workflow task or example unless the user explicitly assigns project ownership for that task. Keep project decisions, release readiness, and content changes scoped to the user's current request.
