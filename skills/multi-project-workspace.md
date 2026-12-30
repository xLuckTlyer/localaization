# 同时维护两个以上项目

一个工作树（worktree）是同一 Git 仓库的独立检出目录。每个项目用一个长期分支和目录，避免切分支时混用译文、缓存或发布目标。

## 划定三处位置

| 位置 | 内容与责任 |
|---|---|
| `main` 检出目录 | 只维护入口、通用工具、排雷卡与模板，指定一份可信来源。 |
| 同级项目目录，分支 `project/<slug>` | 项目建档、版本、键映射、适配脚本、允许跟踪的文本与验证记录。 |
| 仓外独立素材目录，每项目一份 | 安装副本、解包件、字体、完整导出、缓存、测试及发布产物。 |

先用 `git worktree list` 和 `git status -sb` 找出现有归属。已有项目优先复用；不要在另一个项目里嵌套检出。变更分支或目录归属前与使用者确认；已有项目不能直接把含素材的分支当作共享主线。

## 首次建项目

从干净的共享根目录开始。以 `demo` 为例，使用支持 `worktree add --orphan` 的 Git 创建无共享文件副本的新分支；路径和分支名须未占用。

```powershell
$env:LOCALIZATION_MAIN_ROOT = (Get-Location).Path
git worktree add --orphan -b project/demo ../loc-demo
```

在新目录按[建档模板](../templates/PROJECT_ONBOARDING_TEMPLATE.md)填写项目 README，写明分支、入口、素材位置代号、文本权限、当前阶段、验证与下一步。添加简短的 Agent 入口，指向环境变量所指的共享入口及本项目记录。先提交这些轻量文件，再做内容工作。已有分支未检出时可用 `git worktree add ../loc-demo project/demo`。

## 每次开工

在项目会话里将 `LOCALIZATION_MAIN_ROOT` 设为可信共享检出目录。直接从那里读入口、按需调用工具，不复制整套目录、不把主分支合入项目分支。记录这次使用的共享版本，固定本批输入和项目输出目录。

```powershell
$shared = $env:LOCALIZATION_MAIN_ROOT
$project = (Get-Location).Path
& "$shared/tools/git/Test-WorktreeContext.ps1" -RepoRoot $shared -DeclaredBranch main -ExpectedWorktreeRoot $shared
& "$shared/tools/git/Test-WorktreeContext.ps1" -RepoRoot $project -DeclaredBranch project/demo -ExpectedWorktreeRoot $project
```

若编辑器提供实际任务根，再向第二条传 `-TaskBoundRoot`。任一检查失败先停写，核对目录、分支及任务归属。项目脚本用显式输入输出，不能依赖共享工具的当前目录。提交前执行 `& "$shared/tools/git/Test-GitSafety.ps1" -RepoRoot $project`，同时核对[数据边界](../LOCALIZATION_POLICY.md)。

## 回流与收尾

- **落经验四层分流（代码优先、文档兜底）**：沉淀可复用经验时不把所有规则堆进文档，按优先级落入四层：① **共享工具/校验门禁/默认模板**（可确定性防呆的优先写成代码，失败非零阻断）；② **工具运行时告警/产物抬头**（不宜硬阻断但易漏的风险，在犯错当刻亮警）；③ **共享规范 `.md`**（仅留工具无法判定的原则与选路，并清理已被工具接管的冗余文字）；④ **单项目记录**（仅留单游戏特例与局部 workaround）。
- **硬软分界红线**：仅「100% 客观可机算、近零误报」的约束才进第 1 层非零硬拦截；凡依赖语境、审美或世界观取舍的规则停在第 2 层软告警或交人裁，严禁滥升硬阻断，守住硬门禁公信力。
- 确有通用价值时，在共享目录用虚构输入复现，单独更新对应排雷卡或工具及测试，只提交脱敏后的通用差异，不合并项目分支。具体路径、原文、角色表与发布记录留在项目。
- 结束前记录未决事项、回滚点和素材保管位置。移除工作树前先确认人工稿、未跟踪文件与仓外资产已妥善保留，核对 `-RequireClean`；干净状态不代表已备份。
