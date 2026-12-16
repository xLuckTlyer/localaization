# S5 构建测试（Build & Test）

> 一句话：把写回的资源变成可运行副本或可阅读页面：先过适用的静态检查，再做视觉验收；用户试玩或通读后拍板效果。

> 适用条件：视觉验收始终适用；构建测试包、包结构静态检查和发布包校验仅在需要本地补丁或对外发布时执行。本地私人漫画可只生成可读页面并做页面视觉验收，不生成发布包。

## 这一阶段做什么

- 发生了什么：S4 写回的资源要变成可运行、可阅读的验收证据。
- 影响什么：静态检查只能证明其覆盖的格式与结构，画面/页面效果只能由实际观察证明；需要发布包时两者都不可省。
- 现在做什么：生成验证副本或页面 →（按交付形态）构建测试包与静态检查 → 实机/页面视觉验收 → 用户判断。

## 输入与输出

输入：

- S4 写回后的游戏资源。
- 项目 README 中的构建/转换命令与引擎信息（S1 盘点结论）。

输出：

- 可运行的验证副本或可阅读页面（按项目交付形态）；可发送测试包（仅 patch/release）。
- 适用的静态检查报告（需要打包时，包检查必须无错误）。
- 视觉验收证据（截图/日志/人工结论，local-only 为主）。

## 使用者介入点

- 试玩或通读并判断效果：缺字、溢出、截断、排版、字体等视觉结论以用户实际观察为准。
- 人工验收结论按项目本地 human report 约定记录（实践见 `<WORKTREES_ROOT>/<project-slug>/SampleComic/notes/proofread/` 的 `*_human_report.md`）。

## 标准步骤（checklist）

1. 构建：按项目命令生成可运行副本或可阅读页面；需要补丁/发布时再构建测试包。
2. 静态检查（仅需要打包/发布时）：`../../release/Test-ReleasePackage.ps1`（包结构、`PATCH_INFO.txt`、禁入内容、AllowedRoots 约束）；`../../release/New-ReleasePackage.ps1` 生成包体。脚本只存于共享层，从项目 worktree 用 main 工位路径调用，包体位于项目 worktree 的 `out/release_package/`。示例：

   ```powershell
   # 在项目 worktree 根运行
   $main = if ($env:LOCALIZATION_MAIN_ROOT) { $env:LOCALIZATION_MAIN_ROOT } else { '<LOCALIZATION_MAIN_ROOT>' }
   $project = (Get-Location).Path
   powershell -NoProfile -ExecutionPolicy Bypass -File "$main\02_Localization_Resources\release\Test-ReleasePackage.ps1" -PackagePath "$project\<项目名>\out\release_package\<包名>.zip" -AllowedRoots game
   ```

3. 引擎级检查（Ren'Py 项目）：lint 或文本溢出日志，见 `../references/RENPY_LOCALIZATION_RULES_ZH.md` 第 10 节；**字体覆盖闸门（Ren'Py 项目打包前必跑）**：`tools/renpy/font_coverage_gate.py --stage <stage\game> --fonts <随包字体…> --fail-on-gap`，stage 最终用字 × 随包字体 cmap 逐字体比对，任一缺口即构建失败，缺口处置优先级（换译>同风格抽取>部件拼装≫算法光栅化）见同文档第 14 节；（Godot 项目）字体 cmap 覆盖复核、「展示文本当钥匙」审计 fix=0、实机逐屏识图查漏，见 `../references/GODOT_LOCALIZATION_RULES_ZH.md` §5/§7/§10。**名称键一致性闸门（Godot 字节码替换项目必跑）**：以翻译映射表为准绳双向扫描 gdc 常量池 × `.scn` 全值面（含内部资源），任一映射内英文串残留即构建失败；参考实现 `codex/sample-godot-44` 分支 `tools/consistency_check.py`（2026-10-20 固化，首跑即抓 3 条真实残留）。
4. 实机/页面视觉验收：按 `../HUMAN_AI_COST_ROUTING_PROTOCOL.md` 选择 human-first / ai-assisted / automated；先锁定本批唯一验收问题（例如：CJK 字体缺字？长对话溢出？漫画页面是否妨碍阅读？），不把「截图很多」当「已验收」。校对期实机核对原文可用游戏内双语对照模式（Ren'Py：`tools/renpy/build_bilingual_tl.py` 镜像 tl/bilingual + 设置页第三语言按钮，配置与边界见 `../references/RENPY_LOCALIZATION_RULES_ZH.md` 第 15 节），漫画则用原图/成品切换，不必来回替换文件。
5. 记录：验收覆盖单元、新增证据、未覆盖项。

## 可用轮子

调用共享脚本前先查 `../TOOLS_REGISTRY.md`。本阶段条目：

- `Test-ReleasePackage.ps1`：包校验。
- `New-ReleasePackage.ps1`：包体生成。
- `tools/renpy/rpy_patch_gate.py --stage stage\game --fail-on-error`：打包前扫描 Ren'Py 全树的重复 old、格式损坏和编译残留；传 `--positions` 与 `--decisions` 检查共用键两端（规则 §18）。
- `tools/renpy/font_coverage_gate.py`：Ren'Py 字体覆盖闸门（步骤 3 必跑项）。
- `tools/renpy/font_supplement.py`：Ren'Py 字体自动补字（缺口处置用，优先级见规则文档 §14）。
- `tools/renpy/build_bilingual_tl.py`：Ren'Py tl 双语镜像树生成器（步骤 4 校对辅助）。
- `Get-SteamStoreInfo.ps1`：Steam 元数据快照（S6 填包内说明用，可顺带取数）。
- `Test-GitSafety.ps1`：涉及提交/分支操作时。

## 相关专项文档

- `../HUMAN_AI_COST_ROUTING_PROTOCOL.md`：实机/GUI 路线选择与读图证据批次。
- `../../release/README.md`：发布工具用法。
- `../RELEASE_GATE_CONTRACT.md`：测试包对应的门禁记录形态（test 状态）。

## 恢复与常见问题

- 静态检查报错：按报错修包结构，不豁免。
- 视觉问题：记「未覆盖」或修译文/资源后重试；不用静态检查结果冒充实机验收。
- 常见误区：只跑静态检查不上实机；把截图堆量当验收；实机结论跨组件扩散。
