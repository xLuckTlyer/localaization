# Localization Project Onboarding Template

用于未来项目建立最小入口；不要把通用自治协议、模型路由或成本审计复制进项目 README。

## Project Identity And State

- Project name:
- Project slug:
- Stable project/worktree display name:
- Current active Codex task label / ID (optional pointer, not a fact source):
- Task-bound worktree root:
- Task lifecycle: `current-work-unit | rollover-recommended | handoff-ready | archived-history`
- Resume/takeover command:
- Successor first action:
- Superseded context that must not be inherited:
- Store/source URL:
- App/project ID:
- Engine/framework:
- Source language / target language:
- Lifecycle state: `inbox | scoped | extracting | translating | integrating | testing | candidate | release | post_release | archive`
- Current owner/request:
- Last updated:
- Next concrete action:
- Project experience log: `workflow/EXPERIENCE_LOG.md`（只在自然里程碑有长期价值经验时更新安全摘要）

## Collaboration Source

- ParaTranz project or other collaboration source（本地私人项目写 `local-only` / `none`）:
- Six-stage applicability notes（按阶段文档裁剪；本地私人/无平台/无发布目标项目必须写明跳过哪些阶段动作；不建状态机）:
- Source-of-truth rule:
- Credential handling:
- Online OCR/MT/model authorization: provider / scope / data boundary（项目已明确授权范围内连续执行；首次、新 provider、敏感素材外发或超范围仍需确认；不登记预算或有效期）
- Read-only pull source:
- Online write authority/status:

## Commands

- Pull/extract:
- Build/convert:
- Validate/QA:
- Package:
- Runtime check:
- Rebuild derived evidence/output from fixed input:
- Recovery/uninstall:

## Human Use And Distribution

- Human quick-start / project supplement:
- First successful user action:
- Normal operator steps:
- Human review and acceptance checkpoints:
- Supported OS/runtime/dependency versions:
- Install/configure/update/uninstall route:
- Safe sample or redacted fixture:
- User-visible privacy/network behavior:
- Troubleshooting and recovery entry:
- Version/schema compatibility notes:
- Distribution readiness: `internal-only | guided-pilot | distributable-candidate | distributable-approved`
- Missing distribution materials:

## Main Paths

- Project root:
- Source/reference (read-only):
- Recovery fact source (read-only):
- Working input:
- Canonical workspace (read/write):
- Canonical output (read/write):
- Canonical cache (read/write, regenerable):
- Regenerable derived evidence/output:
- Integrated output:
- Build/stage output:
- Release shelf:

## Project Directory Zones（项目目录四区骨架，2026-10-18 立）

项目目录内除入口文件（`README.md`、`state/`或`run_state.md`、`workflow/EXPERIENCE_LOG.md`）外，只许四个区；同职能目录不得成对增生（禁止 `archive`+`archive_files`、`reference`+`reference_files` 式分裂）：

- `tools/` 技术区：脚本、解析器、构建链。Git tracked；PS1 含中文必须 UTF-8 BOM。
- `out/` 产出区：**给人拿的**成品——最新可发送包、安装说明、QA 摘要。小包可 tracked；大型货架（zip 群/解包模板）必须 local-only 但固定放此区，并用 `.gitignore` 显式忽略。
- `game/` 游戏文件区：解包件、参考 dump、注入载荷等游戏本体相关。即项目 canonical local-only root（登记与写入门禁见 `CANONICAL_LOCAL_ASSET_ROOT_PROTOCOL.md`），Git 只记指针不记实物。
- `notes/` 其他区（可选）：归档、快照、杂项；没有就不建，不得建空目录充数。

worktree 根层 purity：根 = stub `AGENTS.md`/`README.md` + 单个项目名目录（+`.agents`/`.gitignore`/`.gitattributes`）；禁止其它项目的入口副本（main 已不驻留项目内容，不复制任何项目入口壳）、禁止根层散落调试文件；`local/` 等数据根一律收进项目目录内对应区，不在 worktree 根另立。

存量项目（2026-10-18 前建立）在各自自然里程碑归并到此骨架，归并时同步改指 `local_asset_roots.json` 与项目内引用；过渡期内以已登记 canonical root 为准，不设独立整改批次。

## Local-Only And Safety

数据边界以根 `LOCALIZATION_POLICY.md` 为唯一主副本；本项目可以更严格，但必须在下面写明，不能反向放宽。

- Canonical local-only root:
- Access adapter: `direct | env | config | junction`
- Allowed writer:
- Permission route: native precise roots -> one-shot permission bundle -> project-specific immutable launcher only for proven repeated fixed capability
- Default safe actions:
- May commit:
- Must stay local:
- Large/copyright-sensitive paths:
- Token/secret handling:
- License/authorization status:
- Must ask before:

## Git, Main Integration And Release

- Persistent worktree root: `<WORKTREES_ROOT>/<slug>`（默认）
- Persistent worktree branch: `codex/<slug>`（默认）
- Current project branch:
- Project baseline: `<commit>`（项目自身基线；共享层活读 main 工位，不登记 main HEAD）
- Shared-layer contribution status: `none | event-drafted | event-published | shared-layer-updated`（只记共享层成果回流；项目内容不回流，项目分支不 merge main）
- Shared changes separated from project content:
- Release status: `not-candidate | candidate-awaiting-user | release-approved`
- Intended package shape/output:
- Required release-gate evidence:
- Known release blockers:
