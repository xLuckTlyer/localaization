# Git Safety Tools

Small helper scripts for checking this workspace before committing or pushing.

Run from the workspace root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\git\Test-GitSafety.ps1
```

Ordinary takeover first checks cwd/worktree root, branch, HEAD, dirty state, upstream, and ahead/behind. Use the full context helper only when those facts conflict or a branch/worktree ownership operation is planned:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\git\Test-WorktreeContext.ps1 `
  -DeclaredBranch <branch> `
  -ExpectedWorktreeRoot <target-worktree-root> `
  -TaskBoundRoot <actual-task-bound-root>
```

`-RepoRoot` is a test-fixture-only override that points the probe at a target repository; by default the probe anchors to its own repository.

Add `-RequireClean` at integration or worktree-retirement gates. The worktree/branch lifecycle contract is `02_Localization_Resources/workflow/WORKTREE_BRANCH_GOVERNANCE.md`.

`TaskBoundRoot` must come from Codex/IDE task metadata or the task launch context — never the shell command's explicit `workdir`; changing a command directory does not rebind a task. The four permission layers (task binding, file write, shared Git metadata, workflow authorization), the meaning of a pass without `TaskBoundRoot`, and the narrow-prefix rules are defined in `02_Localization_Resources/workflow/WORKTREE_BRANCH_GOVERNANCE.md` (Task Binding And Sandbox Permissions). The context result also reports `gitDir`, `gitCommonDir`, and `usesSharedGitMetadata`.

The conservative first commit file list is `first_commit_files.txt`.

Commit messages should follow the workspace policy:

- Use a Chinese title by default.
- Add a short Chinese body for non-trivial changes.
- Mention scope, reason, main impact, and validation.
- Prefer milestone commits for coherent workflow progress.
- Use hotfix commits only for urgent safety, blocker, shared-tool, or bad-rule corrections.
- Prefer `git commit -F <utf8-message-file>` on Windows when writing Chinese messages.

At a natural milestone or complete work unit, review the diff once, run directly relevant tests, and create the Chinese local commit without a separate approval. Then perform an ordinary push automatically when the worktree is clean, the current branch already has an upstream, the push is non-force, no remote branch is created, and the outgoing diff contains no protected or force-added ignored content. Fetch and check ahead/behind first; rebase automatically only when every local commit is absent from all remote refs. Stop on conflict or shared history.

PRs, branch/worktree creation/switch/deletion, force pushes, remote deletion, shared-history rewrites, and merges without a user-authorized target remain explicit gates. An authorized target may receive `merge --ff-only` without repeated approval. Full details are in `02_Localization_Resources/workflow/AGENT_AUTONOMY_PROTOCOL.md`.
