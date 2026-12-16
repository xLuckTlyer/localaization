# S4 拉取导回（Pull & Writeback）

> 一句话：把最新译文（平台拉取或本地校对表汇总）逐项验证 token/格式/缺失后写回目标资源（游戏文件或漫画生产表），再回读确认，交给 S5 构建测试。

> 适用条件：所有项目适用。平台项目从平台拉取最新译文；本地私人/无平台项目以本地翻译/校对表为源汇总。写回与回读验证始终适用。

## 这一阶段做什么

- 发生了什么：翻译与校对完成后，译文从「平台词条」或「本地校对表」变回游戏资源或漫画生产输入。
- 影响什么：写回是补丁正确性的最后一关；验证漏项会直接变成游戏内错字、崩溃或缺字。
- 现在做什么：汇总 → 验证 → 写回 → 回读；自动推进。

## 输入与输出

输入：

- 最新译文来源：平台项目用 `StringsAll` 拉取或 artifact 下载（local-only 缓存）；本地项目用本地翻译/校对表。
- S2 回填映射（译文 → 写回位置）。
- 项目 README 中的构建/转换命令。

输出：

- 写回后的目标资源（Ren'Py `game/tl/<语言>/`、漫画生产表或其它对应位置）。
- 验证报告：token/格式/缺失逐项结论。
- 回读确认记录。

## 使用者介入点

- 自动推进；仅在验证出现无法自动裁决的冲突（如原文漂移）时询问用户。

## 标准步骤（checklist）

汇总（平台项目执行第 1-2 步拉取，读操作，详见 `../../paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md`「读操作」节；本地项目直接以本地表为准，跳过第 1-2 步）：

1. `-Action StringsAll -OutDir <项目 local-only 缓存>` 拉全量；或 `DownloadArtifact` 取项目导出。示例：

   ```powershell
   # 在项目 worktree 根运行
   $main = if ($env:LOCALIZATION_MAIN_ROOT) { $env:LOCALIZATION_MAIN_ROOT } else { '<LOCALIZATION_MAIN_ROOT>' }
   $project = (Get-Location).Path
   powershell -NoProfile -ExecutionPolicy Bypass -File "$main\02_Localization_Resources\paratranz\tools\Invoke-Paratranz.ps1" -Action StringsAll -ProjectId <ProjectId> -PageSize 1000 -OutDir "$project\<项目名>\game\paratranz_exports\<ProjectId>"
   ```

2. 核对 ProjectId、页数、Strings 计数与日期，记录摘要。

验证（写回前必须全过）：

3. 缺失检查：列出原文存在但译文空/缺失的条目。
4. token/占位符检查：`[]`、`{}`、`%s`、`\n` 等按 S2 变量规则逐条比对原文/译文。
5. 格式检查：引擎语法（Ren'Py：`.rpy` 结构、`translate` 块、重复 `old` 会触发运行时异常）、文件编码、目标文件归属。

写回：

6. 按 S2 回填映射写回资源；重复原文经映射展开，不制造重复 key/old。
7. 回读确认：写回后的资源重新提取，与映射预期一致；发现漂移立即停止。
8. 二次消费验证（CASE-EXP-010）：译文会被二次拼入 XML、富文本或模板时，必须在 token 展开边界前后分别验证最终片段；最终扫描优先限定到相对干净基线发生变化的值，避免把未触碰内容误报为本地化故障（SampleBinaryRPG 的 Fish → 颜文字 tooltip XML 崩溃案例）。

## 与发布门禁的衔接

S4 验证报告是 `../RELEASE_GATE_CONTRACT.md` 门禁记录的输入之一：目标游戏版本、译文来源、下游消费边界检查都从这里取数。S4 不判定发布，只产出可核验的写回证据；私人粗稿/无发布目标项目不套发布门禁。

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。本阶段条目：

- `Invoke-Paratranz.ps1`：拉取（Project / Files / StringsAll / Artifacts / DownloadArtifact）。
- `tools/renpy/rpy_source_patcher.py`：Ren'Py 源码回填先预演，核对裁决表、变量和比较点；失败即拦截，应用须指定独立输出目录（规则 §17）。

## 相关专项文档

- `../../paratranz/docs/PARATRANZ_OPERATION_CHECKLIST.md`：读操作节与操作记录模板。
- `../RELEASE_GATE_CONTRACT.md`：门禁记录字段与证据要求（下游衔接）。
- `../references/RENPY_LOCALIZATION_RULES_ZH.md`：写回前检查最低要求。
- `../references/GODOT_LOCALIZATION_RULES_ZH.md`：Godot 写回（PCK 回填、ink 重压缩、.gdc 常量池替换）与修订流水线幂等姿势（§3/§6/§10）。

## 恢复与常见问题

- 拉取中断：缓存可重拉，命令幂等。
- 写回失败：先修格式/token 问题再重试；不绕过验证强行写回。
- 常见误区：把「平台已翻译 100%」当「无缺失」；跳过回读；把 artifact 直接塞进补丁包。
