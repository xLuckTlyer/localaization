# 更新日志（Changelog）

本文件记录「本地化来」（LocaLaization）公开仓库的主要版本与功能里程碑。

## [Unreleased]

- **审校收尾主动回查与超大语料多波次纪律**：接入汇总裁决方主动回查同类漏错与已采纳误改（`AGENTS.md` / `skills/s3` / `knowledge/translation-audit-checklist.md`）；补齐超大语料（>5,000 条）波次间术语回灌、`待人裁`非静默拦截、收口全库精检与审校覆盖对账及 ≥200 条分级人裁规范（`knowledge/ai-mt-anti-drift.md`）。
- **S1/S5 与 Unity Mono 实盘经验升级**：S1 新增第 0 步既有补丁与社区生态摸底（仅查结构禁搬译文）、外置表与场景硬编码双面盘点；明确字体「能显示门（S1/S2）」与「好看门（S5）」两段解耦，**严禁用 `audit_font_metrics.py --render-strip` 离线样本条替代实机多界面选型演示**；补齐 S5 隐式拼接短条与旧存档默认名变量排查；Unity 排雷卡新增内置 `NotoSansTC > NotoSansSC` 顺位热修、Unity 2021+ 运行时外部 `.ttf` 与 `F8` 热切对比、重描边白字材质回退副本校准与弧形字刷新、延迟 `.cctor()` Harmony 钩子、跨 Shell `.NET SHA256` 及 Windows 文档目录解析。
- **MT 工具链与字体体检修复**：`qa_check.py` 新增 `--audit-dir --export-patch`（自动输出兼容 `render_script.py` 的候选补丁与独立 `*_pending.json` 待人裁分流清单，附异常标红）与硬术语最长 span 原文掩码；`build_web_packs.py` 支持三段冒号事件分组、术语显式 `"tier"` 覆写及单文件紧凑提示词降壳开销；`style_lint.py` 修复 `如来`/`月老`/`进行曲`/`当……的时候` 边界假阳性、Pass C 共享短核心与句首 `... I` 误报及 `pack_id` 缺省键异常；四脚本统一 Windows UTF-8 输出防乱码，`audit_font_metrics.py` 标尺图硬印内部排雷声明。
- **试校与合稿**：照抄原文的现译不再被误报为改动；二审报告区分格式通过与采纳，批量零发现提示抽查。预演只列拟改，正式写入后回读一致才生成实改卡。
- **离线示例**：首页与 CI 共用[同一条命令](examples/README.md)，从 5 条虚构交稿回放到 3 项建议、2 条实改和新版复检；修正手册试点包、交稿和导出目录不一致。
- **写审拆料与翻译双闸纪律**：将 [中文翻译写法基线（写手侧）](knowledge/translation-craft-and-polish.md) 与新增的 [中文翻译独立审校与排雷清单（审校侧）](knowledge/translation-audit-checklist.md) 彻底拆开（不把长串排雷清单倒进翻译提示词，删去共享层虚构句改由真实种子译例定标），确立开跑闸/扩量闸双人工闸门、审校直接给可替换整句、大批（≥50 条）零发现异常抽查、二手英译主动引入原语核查及冻结版本目录严禁 `--in-place` 覆写纪律。
- **CI 与一键自测修复**：为 `.github/workflows/ci.yml` 的 `actions/setup-python@v5` 显式指定 `cache-dependency-path: tools/release/build_env/requirements-build.txt` 修复 pip 缓存报错；`tests/Run-AllTests.ps1` 支持 `-File` 模式下逗号分隔的 `-Suite Hygiene,MT` 参数。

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
