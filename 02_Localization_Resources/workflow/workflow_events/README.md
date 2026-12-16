# Workflow Events

此目录保存任意 worktree 发布给可恢复工作流组件的结构化事件。JSON 是事实源；任务消息和 IDE 通知只是可选 adapter。

创建方式：

1. 优先使用 `../Invoke-WorkflowControl.ps1 -Action Publish`。
2. 或按 `workflow_event.template.json` 创建 `records/WEV-<YYYYMMDD>-<source-scope>-<source-slug>-<event-slug>.json`。
3. event ID 与文件名必须一致，slug 使用小写 ASCII。
4. 证据和共享范围只使用仓库相对路径。
5. 不写完整原文、译文、token、raw export、二进制资源或私密内容。
6. 提交前运行 `../Get-WorkflowEvents.ps1 -WorkingTree`。
7. 删除来源 branch 前，确认事件已经进入 workflow branch、`main` 或其它明确保留 ref。

状态、所有权和恢复规则见 `../WORKFLOW_EVENT_PROTOCOL.md`。
