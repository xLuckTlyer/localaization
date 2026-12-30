# 更新日志（Changelog）

本文件记录「本地化来」（LocaLaization）公开仓库的主要版本与功能里程碑。

## [Unreleased]

- **跨引擎字体实机对照画廊与正向同字族选型门禁**：新增 `tools/utils/build_font_gallery.py` 与 `test_build_font_gallery.py`（接入第 13 套离线自测与 CI），硬门禁强制原版首位 `[0]`、同场景等分辨率、防缩略图、`baseline_style`/`match_reason` 同源依据、`audit_font_metrics` 硬伤阻断与软告警/RFN 顶置，并支持 `--export-mobile-md` / `--crop` 手机 1:1 特写轮播；同步 S1/S5 正向同字族锚定、6 项实机对照条件与 Unity 零抢前台后台取证边界。
- **外部只读两层审阅（L1/L2）与 MT 工具链补强**：`qa_check.py` 新增方括号冒号变量保护（`--protect-bracket-regex`）、`W_INVISIBLE_CHAR`、`--allow-extra-paired-tags`、`--context-byte-limit`、二审全路径硬异常自检与 `--strict-audit-suggestions`、可选 `consistency` 档、`--split-by-file`、`--export-csv`/`--split-punctuation-csv` 与 `--pz-project-id` 直达链接；`run_mt_api.py` 透传约束并拦截二审硬异常；`inspect_pz_snapshot.py` 补转义换行泄漏/技术 ID 分流/术语自检；`extract_style_samples.py` 新增 `--fallback-stage`；`build_web_packs.py` 与 `web_workbench.html` 支持 `||<id>||` 分组及 `consistency`；`style_lint.py` 新增 `L_FUNC_STUTTER` 并去「登录/登陆」误报；`render_script.py` 强制盲读补丁 `bilingual_verified: true` 硬锁；同步 ParaTranz 网页词条直达 URL 契约、经验四层分流与硬软分界红线及独立复审防回音室红线。
- **审校主动回查、超大语料多波次与写审拆料**：落地汇总裁决方主动回查同类漏错与已采纳误改、超大语料（>5,000 条）波次间术语回灌与覆盖对账、`qa_check.py --export-patch` 待人裁分流与最长 span 术语掩码、写审拆料（`translation-craft-and-polish.md` / `translation-audit-checklist.md`）、开跑/扩量双闸、冻结目录防覆写及统一 Windows UTF-8 输出。
- **S1/S5 与 Unity 2021+ 实盘升级**：S1 新增第 0 步既有补丁结构摸底（禁搬译文）与字体两段解耦（`--render-strip` 仅供内部排雷）；S5 补隐式拼接短条与旧存档默认名排查；Unity 排雷卡补 `NotoSansTC > NotoSansSC` 热修、运行时外部 `.ttf` 与重描边回退材质校准、延迟 `.cctor()` 钩子、纯 .NET SHA256 与文档目录解析；首页与 CI 统一[离线审校示例](examples/README.md)并修复 pip 缓存与 `Run-AllTests.ps1` 逗号套件参数。

## [v1.8.0] - 2026-12-27

### 新增
- **跨引擎试玩反馈伴侣（M1）**：新增 `tools/utils/playtest_companion/`（Windows 托盘常驻、目标游戏前台动态 `Alt+Q` 定格画红框/备注、自动采日志增量、`issues.jsonl` 落盘与 `git check-ignore` 防误入库）并扩展 `capture_window.py`（DPI 裁切与黑帧检测）。
- **字体度量与 TTF 轮廓绕向校准套件**：新增 `tools/utils/audit_font_metrics.py`、`calibrate_font.py` 与 `test_font_tools.py`，支持 `hhea`/`OS/2` 三表度量、真实字形外框、港台居中标点、TTF 轮廓绕向反转自动体检、`--fix-winding` 修复与失效 hinting 清理、许可提示及离线标尺图渲染。
- **MT v1.8 全库精检与纯中文剧本核真**：新增 `tools/mt/style_lint.py`（角色禁词/敬称、剥离 `<i>` 舞台旁白、译腔、错字异体、跨片专名漂移、Pass C 降噪、`--worldview non-cn`）与 `tools/mt/render_script.py`（v2 `clean` 零噪音剧本、连续选项合头、`enrich-patch` 双语/多语核真富化、双重旧值断言安全回写）。
- **零原版 Patch Kit 与构建环境自检**：新增 `tools/release/New-PatchKitPackage.ps1`、`patch_kit/`（L1 `Overlay` > L2 `Sidecar` > L3 `DiffInstaller`，玩家端零 Python、PS 5.1/7+ 兼容、原子写与对称卸载）及开发者端 10 秒离线自检 `tools/release/build_env/check_build_env.py`。
- **一键离线自测与 CI 门面**：新增 `tests/Run-AllTests.ps1`、GitHub Actions Windows CI（`.github/workflows/ci.yml`）、`examples/README.md`、`CONTRIBUTING.md` 及 Issue/PR 模板。

### 变更与强化
- **MT 套件护栏**：`qa_check.py` 指南审计前置并阻断违规/局部导出（支持 `--strict-guide`、拼音漏键、非拉丁残留、零汉字漏译、`--ignore-bracket-labels`）；`build_web_packs.py` 新增输入构成拆解、`context` 膨胀/HTML 非阻断提醒与 `--omit-context`；`run_mt_api.py` 预演汇总跨包总 Token。
- **ParaTranz 多人写护栏**：`Invoke-Paratranz.ps1` 为 5 项高危文件/术语写操作增加 `-DryRun` 12 位 `confirmHash` 与按项目成员数自动分流的 `-ConfirmHash` 护栏，`Project`/`Files`/`Announcements` 统一 `-OptionalAuth` 兼容私密项目，修复 `UpdateString` 漏传误清译。
- **引擎范例与排雷卡**：Godot 4 范例 `pck_tool.py` 支持独立 `.pck` v2/v3/v4，`.gdc` 支持 v100/v101 双版本；排雷卡沉淀独立 `zh` locale 阶梯、`Node.name`/缓存 `tr()` 暗坑、TTF 绕向/漏孔、零原版 3 文件外挂、CJK 双宽截断与 `--headless oversampling=1.0`；Ren'Py 范例补 `--extra-strings` 重键守卫与字体工具单测。
- **模板与守卫全面翻新**：刷新 `templates/release/` 四件套（覆盖 L1–L3 Patch Kit 与试玩伴侣）、`STYLE_GUIDE_TEMPLATE.md`、`PROJECT_ONBOARDING_TEMPLATE.md` 与 `examples/`；`tests/test_repo_hygiene.py` 新增 `tools/INDEX.md` 双向覆盖校验与 `.ps1` BOM / `.bat` ASCII+CRLF 编码门禁。

## [v1.5.0] - 2026-12-18

- 新增 [中文翻译、润色与独立盲审知识卡](knowledge/translation-craft-and-polish.md) 与 [冷启动风格指南模板](templates/STYLE_GUIDE_TEMPLATE.md)，确立质量三档与术语 A/B 分级。
- 升级 `tools/mt/` 至 v1.5：新增 `--mode audit` 独立二审通道、五字段白名单裁剪、中文标点与空格 QA 及离线工作台二审校验。

## [v1.1.0] - 2026-12-17

- 重构为渐进式分层工作流：默认单项目零负担起步，多项目 `worktree` 隔离保留在按需加载卡 `skills/multi-project-workspace.md`。
- 物理分离跨游戏通用工具（`tools/`）与单游戏参考范例（`recipes/`），新增 4 段式引擎排雷卡与仓库自动卫生守卫 `tests/test_repo_hygiene.py`；聚焦游戏本地化主线。

## [v1.0.0] - 2026-12-16

- 初始公开发布：六阶段本地化工作流、AI 翻译与盲测定点试校工具链、ParaTranz 安全护栏、Unity / Godot 4 / Ren'Py 避坑知识与 Ren'Py 嵌入式文案回填闸门。
