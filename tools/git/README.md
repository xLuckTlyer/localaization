# 提交与工作区核对

需要 Git 和 PowerShell。两个脚本默认检查脚本所在仓库；从共享目录调用时，显式传 `-RepoRoot` 指向项目根目录。

```powershell
.\tools\git\Test-GitSafety.ps1
.\tools\git\Test-WorktreeContext.ps1 -DeclaredBranch main -ExpectedWorktreeRoot (Get-Location).Path -RequireClean
```

- 安全检查列出候选文件，扫描已暂存文本差异的新增行；命中时返回失败，不打印密钥。`-ShowIgnored` 可查看忽略项样本。未暂存内容、旧历史与二进制不在扫描范围，仍需核对提交清单。
- 工作区检查报告实际路径、分支、上游、未提交项和共享 Git 目录；`-AsJson` 输出结构化结果。`-TaskBoundRoot` 应来自编辑器或任务实际打开的目录，不要用临时切换后的命令目录代替。未传时不证明任务绑定正确。`-RequireClean` 仅在确需干净状态时使用。

多项目时见[隔离与共享](../../skills/multi-project-workspace.md)。
