# Release Gate Contract

Use this contract before treating a package as `candidate` or `release`.

The goal is not bureaucracy. The goal is that a future maintainer can see what was packaged, what was checked, what remains risky, and where the evidence lives.

## Required Gate Record

Create a short Markdown note in（项目发布材料在所属项目分支的项目目录内；`03_Release_Packages/` 只存在于 main 工位、只放共享件）:

```text
<项目名>/package_docs/
```

Suggested name:

```text
RELEASE_GATE_<YYYY-MM-DD>_<candidate-N|release|test>.md
```

## Minimum Fields

```md
# Release Gate - <GameName> <status>

- Gate ID:
- Game:
- Package status: test / candidate-N / release / hotfix
- Package path:
- SHA256 path:
- Stage directory:
- Source build/output:
- Target game version:
- Gate date:

## Inputs

- Translation source:
- Integration-only inputs:
- Runtime/test resource set:
- Pristine release baseline (required for differential packages; otherwise N/A):
- Candidate output:
- Integration/build command:
- Package command:
- Package info document:

## Checks

- Package validator:
- Install test:
- Launch/runtime test:
- Text/UI smoke test:
- Downstream consumer syntax check (when translated values enter XML/rich text/templates; otherwise N/A):
- Known issue review:

## Result

- Result: pass / partial / fail / blocked / skipped
- Blocking issues:
- Non-blocking warnings:
- Skip reasons:

## Evidence

- Validator output:
- Test notes:
- Catalog row:
- Related materials:

## Next Action

- continue / revise / ask_human / release / archive
```

These input roles must not be silently collapsed into one generic "baseline". A translation artifact, an integration
overlay, a diagnostic/runtime pair, the untouched files used to build a differential package, and the final candidate
may be different objects. Record only the roles that apply, and use `N/A` with a short reason for the others.

When translated values are later embedded into another syntax such as XML, rich text, or a template, parsing the
source JSON/table alone is insufficient. Validate the changed values at the actual downstream consumption boundary
and validate the generated result. Keep this check scoped to changed or provenance-linked values; this contract does
not require a new whole-project parser when no such second consumer exists.

## Canonical local-only evidence

当发布输入或候选产物使用 local-only 数据时，门禁记录必须额外声明：

- Project ID:
- Registry schema version:
- Canonical root locator description (不得写机器绝对路径):
- Local-only preflight result:
- Inventory manifest/reference and digest:
- Relevant local-only input/output hashes:

这些字段只记录来源与证据；不得将 local-only 源数据、缓存、原始导出或完整资源包纳入发布包。

## Pass Criteria

A package may be marked `candidate` only when:

- `PATCH_INFO.txt` is present at zip root.
- `Test-ReleasePackage.ps1` reports no errors.
- SHA256 exists.
- Known warnings are understood and written down.
- Applicable input roles and baselines are identified without treating a modified runtime/test resource as pristine.
- A differential package records the pristine input hash and proves that applying the delta reconstructs the candidate.
- Applicable downstream consumer checks pass for changed translated values.
- User or maintainer accepts candidate status.

A package may be marked `release` only when:

- Candidate evidence exists.
- User or maintainer accepts release status.
- Distribution message includes package name and checksum.
- `catalog.csv` is updated.

## Blockers

Treat these as blocking until fixed or explicitly waived:

- Missing root-level `PATCH_INFO.txt`.
- Outer folder shell in zip.
- Full game resources included without a specific reviewed need.
- Token, raw export, ParaTranz artifact, save/log/cache, or unrelated archive inside zip.
- No recovery/uninstall guidance.
- Unknown package source or target game version.
