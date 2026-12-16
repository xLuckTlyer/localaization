# 项目经验记录规则

日期：2026-08-02

## 发生了什么

项目经验机制原来分三层：写入端（项目 `workflow/EXPERIENCE_LOG.md`）、中间层（扫描器 `Get-ProjectExperienceLogs.ps1` + 维护批次 + candidate 队列）、事件端（workflow event）。审计确认：写入端一直工作，事件系统闭环工作，**中间层没有消费者**，而且解析模型已经漂移。

## 影响什么

中间层被删除后，经验机制只剩两端：项目任务自己判断、自己写日志、自己升级 event。不再有「下一次维护批次来看」这种等待，也不再有全仓扫描。删除项：旧扫描器、晋升协议、表格模板、人工验收模板（清单见第五节）。

## 现在做什么

项目任务按本规则执行，共四步：里程碑收尾判断一次 → 有长期价值就追加一段 → 值得共享的直接升级 event → 需要时按需直读。以下逐节说明。

---

## 一、何时记：每个自然里程碑只判断一次

- 每个自然里程碑（含退役分支、发布、项目阶段收尾）结束时做**一次** durable learning 判断：这段经历对后续恢复、复现、路线选择、停止条件、重复成本或跨项目判断有没有长期价值？
- 没有长期价值：**不写**。不生成空报告、不发送纯确认、不为单条记录制造提交。
- 有价值：按第二节追加一段。
- 事实：普通修补、进度刷新、已有规则的普通复验，都不构成长期价值，不强制记录。

## 二、怎么记：一段式追加

在项目自己的 `workflow/EXPERIENCE_LOG.md` 末尾追加一段，格式固定：

```text
## YYYY-MM-DD：标题

（可选行首标记）1-3 句安全摘要，不含完整原文/译文/凭据。
证据指针：路径/提交/报告，多个用「；」分隔。
```

规则细节：

- **标题**一句话概括经验点；日期用实际记录日。
- **安全摘要**只写「发生了什么、影响了什么、怎么处理的」的脱敏结论；完整原文、完整译文、token、cookie、客户资料、截图一律不写入。
- **证据指针**必须可定向打开核对：可以是 Git 可见的仓库相对路径/commit/报告文件，也可以是已登记的 canonical local-only 路径；不要求证据本体入 Git，也不得为满足指针把受保护内容提交。
- **可选标记**：在摘要行首写「值得共享」，表示这条经验有跨项目升级潜力，第三节据此升级。

完整示例（参考 SampleRenPy 项目日志风格）：

```text
## 2026-07-14：魔改版 Ren'Py 必须按源码位置提取，TL 机制覆盖不完整

值得共享：SampleRenPy 是魔改版 Ren'Py，官方 game/tl/chinese 只能覆盖常规 TL 文本；源码内字符串需按源码位置提取为独立协作单元，重复文本只生成 advisory、不自动合并译文。逐位置投影已取代旧 include_auto 去重投影，旧结果仅保留为历史可行性证据。
证据指针：`<WORKTREES_ROOT>/<project-slug>/SampleRenPy/README.md`；同 worktree 内 `SampleRenPy/release_work_next/source_special_extraction/CODEX_EXTRACTION_MATCH_PATCHBACK_FEASIBILITY_ZH.md`
```

## 三、怎么升级：项目任务自己直接升级 event

- 带「值得共享」标记的段落，在项目自然里程碑、退役 milestone 分支或项目阶段收尾时，由**该项目任务自己**直接升级为既有 workflow event：按 `WORKFLOW_EVENT_PROTOCOL.md` 的发布流程创建/更新事件 JSON，只写安全摘要和证据指针。项目内容不回流 `main`，项目分支不 merge `main`；只有共享层成果经 event 进入 `main`。
- 没有维护批次、没有 candidate 队列、没有中间扫描：项目任务判断「值得共享」→ 直接走 event。
- blocker/hotfix、安全或权限问题、真实跨项目阻塞不等待里程碑，立即按 `WORKFLOW_EVENT_PROTOCOL.md` 使用现有 event。
- 普通项目观察、项目特例、失败尝试和 workaround 留在项目日志，不创建中央报告、周期审计或新 schema 字段。

## 四、怎么读：按需直接读

- 需要某项目经验时，直接读该项目 `workflow/EXPERIENCE_LOG.md` 文件路径；`Resume`/`Validate` 默认不扫描项目经验日志。
- 事实：全仓经验扫描已取消——没有扫描器、没有维护批次轮询、没有 `-AllRefs` 深扫流程。

## 五、已删除的旧机制及原因

| 已删除项 | 原因 |
|---|---|
| 旧扫描器 `Get-ProjectExperienceLogs.ps1` | 无消费者：扫描结果不进入 Resume/Validate，也没有维护批次读取 |
| `PROJECT_EXPERIENCE_PROMOTION_PROTOCOL.md`（晋升协议） | 解析模型漂移：维护批次/candidate 队列概念已废弃，职责并入本规则 |
| `PROJECT_EXPERIENCE_LOG_TEMPLATE.md`（表格模板） | 格式漂移：旧表格模板与实际一段式日志格式不一致，并入本规则第二节 |
| 人工验收报告模板 | 零实例化：无人按模板产出；人工验收改为就地记录——项目自己的 `workflow/EXPERIENCE_LOG.md` 与人机验收记录（实践见 `<WORKTREES_ROOT>/<project-slug>/SampleComic/notes/proofread/` 的 `*_human_report.md`） |

删除后不再引用旧文件名；需要「如何记录经验」的规范时，一律回到本文件。
