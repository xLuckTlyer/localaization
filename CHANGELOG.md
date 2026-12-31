# 技术变更索引（Changelog）

本文件按版本号速查「本地化来」（LocaLaization）的模块与参数级改动；想用大白话快速了解近期对使用者有实际体感的变化，推荐先看 [里程碑更新日志（给人看的版本）](updates/README.md)。

## [Unreleased]

> 人话导读：[字体选型、外部审阅与自动排查升级：实机同帧画廊、中线校准与 Unity 深度体检](updates/2026-12-30-font-gallery-and-unity-checks.md)

- **Unity Mono IL/反射硬门禁与字体视觉中线判据修复**：新增 `tools/unity/scan_mono_il.py`、`test_unity_tools.py` 与 `README.md`（接入第 14 套离线自测 `-Suite Unity` 与 CI），提供全程序集 `ldstr`→UI 扫描核平、场景覆写交叉检查、ASCII 清洗告警、`disasm`/`callers` 及 Harmony/反射契约第 1 层硬门禁（`verify-plugin` 退码 `2`，含 `[HarmonyPatch]`/类级字段/`??` 回退链/多态与字面量零误报护栏）；`audit_font_metrics.py` 改用 CJK 相对拉丁 `H`/数字视觉中线对齐判据与拉丁 `H` 基线漂移告警，并修复 `--render-strip` 宽样本裁切/TTC 面号/`#` 路径与空「国」轮廓（`test_font_tools.py` 10/10）；同步 Unity 排雷卡与 S5 失活队列 Hook、TMP `Truncate`+CJK 避头尾及热键掩盖盲区。
- **跨引擎字体实机对照画廊与同字族选型门禁**：新增 `tools/utils/build_font_gallery.py` 与 `test_build_font_gallery.py`（原版首位 `[0]`、等分辨率、防缩略图、`baseline_style`/`match_reason` 同源依据、`audit_font_metrics` 硬伤阻断、软告警/RFN 顶置及 `--export-mobile-md`/`--crop` 手机 1:1 特写轮播）；同步 S1/S5 同字族选型、6 项对照条件与 Unity 零抢前台后台取证边界。
- **外部只读两层审阅（L1/L2）与 MT 工具链补强**：`qa_check.py` 补 `--protect-bracket-regex`、`W_INVISIBLE_CHAR`、`--allow-extra-paired-tags`、`--context-byte-limit`、二审硬异常自检/`--strict-audit-suggestions`、`consistency` 档、`--split-by-file`、`--export-csv`/`--split-punctuation-csv`、`--pz-project-id` 直达链接、`--export-patch` 待人裁分流与最长 span 术语掩码；`run_mt_api.py` 透传约束并拦二审硬异常；`inspect_pz_snapshot.py`、`extract_style_samples.py`、`build_web_packs.py`、`web_workbench.html`、`style_lint.py`（`L_FUNC_STUTTER`）与 `render_script.py`（盲读 `bilingual_verified: true` 硬锁）同步升级。
- **写审拆料、主动回查与 S1/S5 实盘升级**：落地汇总裁决主动回查、超大语料多波次术语回灌、写审拆料（`translation-craft-and-polish.md` / `translation-audit-checklist.md`）、开跑/扩量双闸与冻结目录防覆写；S1/S5 与 Unity 排雷卡补既有补丁只查结构禁搬译文、字体两段解耦、`NotoSansTC > NotoSansSC` 热修、外部 `.ttf` 重描边回退材质校准、延迟 `.cctor()`、纯 .NET SHA256 与文档目录解析；首页与 CI 统一[离线审校示例](examples/README.md)并修 pip 缓存与逗号套件参数。

## [v1.8.0] - 2026-12-27

> 人话导读：[v1.8 工作流更新：写审分离、开跑双闸、试玩反馈伴侣与一键补丁套件](updates/2026-12-27-v1.8-mt-and-playtest-companion.md)

### 新增
- **试玩反馈伴侣（M1）**：`tools/utils/playtest_companion/`（托盘常驻、`Alt+Q` 定格红框/备注、采日志增量、`issues.jsonl` 与防入库）及 `capture_window.py` DPI 裁切/黑帧检测。
- **字体体检与绕向校准**：`tools/utils/audit_font_metrics.py`、`calibrate_font.py` 与 `test_font_tools.py`（三表度量、字形外框、居中标点、TTF 绕向体检与 `--fix-winding` 清失效 hinting、许可提示与标尺图）。
- **MT v1.8 精检与剧本核真**：`tools/mt/style_lint.py`（角色禁词/敬称、译腔、错字异体、跨片专名、Pass C 降噪）与 `tools/mt/render_script.py`（`clean` 剧本、`enrich-patch` 与双旧值断言回写）。
- **零原版 Patch Kit 与环境自检**：`tools/release/New-PatchKitPackage.ps1`、`patch_kit/`（L1 `Overlay` > L2 `Sidecar` > L3 `DiffInstaller`，玩家端零 Python）与 `check_build_env.py`；新增 `tests/Run-AllTests.ps1`、Windows CI、贡献指南与模板。

### 变更与强化
- **MT 与 ParaTranz 护栏**：`qa_check.py` 前置指南审计与零汉字/非拉丁/拼音校验；`build_web_packs.py` 输入拆解与 `--omit-context`；`Invoke-Paratranz.ps1` 高危写 12 位 `confirmHash` / 多人 `-ConfirmHash` 与 `-OptionalAuth`。
- **范例、知识卡与守卫**：Godot 4 `pck_tool.py`（v2/v3/v4）与 `.gdc`（v100/v101）、Ren'Py 重键守卫与字体单测；刷新 `templates/`、`examples/` 与 `tests/test_repo_hygiene.py`（`tools/INDEX.md` 双向覆盖、`.ps1` BOM / `.bat` ASCII+CRLF 门禁）。

## [v1.5.0] - 2026-12-18

- 新增 [中文翻译、润色与独立盲审知识卡](knowledge/translation-craft-and-polish.md) 与 [冷启动风格指南模板](templates/STYLE_GUIDE_TEMPLATE.md)，确立质量三档与术语 A/B 分级。
- 升级 `tools/mt/` 至 v1.5：新增 `--mode audit` 独立二审通道、五字段白名单裁剪、中文标点与空格 QA 及离线工作台二审校验。

## [v1.1.0] - 2026-12-17

- 重构为渐进式分层工作流：默认单项目零负担起步，多项目 `worktree` 隔离保留在按需加载卡 `skills/multi-project-workspace.md`。
- 物理分离跨游戏通用工具（`tools/`）与单游戏参考范例（`recipes/`），新增 4 段式引擎排雷卡与仓库自动卫生守卫 `tests/test_repo_hygiene.py`；聚焦游戏本地化主线。

## [v1.0.0] - 2026-12-16

- 初始公开发布：六阶段本地化工作流、AI 翻译与盲测定点试校工具链、ParaTranz 安全护栏、Unity / Godot 4 / Ren'Py 避坑知识与 Ren'Py 嵌入式文案回填闸门。
