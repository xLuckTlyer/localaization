# 项目清单（模板）

> 本文件用于登记当前本地化工作区下的各项目与持久 worktree 映射。公开版仅保留脱敏示例，克隆后请替换为你的实际项目。
> `main` 为纯共享层（模板层）；各具体项目实体驻留在各自的 `codex/<slug>` 分支与独立 worktree，不回流 `main`。

## SampleGame（示例项目）

- 定位：Unity / Godot / Ren'Py 游戏英→简中本地化示例。
- Worktree：`<WORKTREES_ROOT>/sample-game`
- 分支：`codex/sample-game`
- 阶段/计划：S1 接入盘点（示例）。
- 入口：worktree 内 `SampleGame/README.md` 与 `SampleGame/state/run_state.md`。
- ParaTranz：`https://paratranz.cn/projects/12345`（如使用协作平台）。
- Canonical root：`<WORKTREES_ROOT>/sample-game/SampleGame/game`（local-only，不入 Git）。
- 须授权：ParaTranz 等线上写入、真实安装目录写入、公开发布（见根 `AGENTS.md`）。
