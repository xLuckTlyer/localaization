# Workflow Event Records

存放跨项目共享变更、热修、规则反例与阻塞事件 JSON（遵循同级目录 `workflow_event.template.json`）。
公开模板仓默认不包含作者私人项目的历史事件记录；使用 `Invoke-WorkflowControl.ps1 -Action Publish` 时新记录会写入此处。
