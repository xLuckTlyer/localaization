# LocaLaization｜本地化来

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B%20%E9%9B%B6%E7%AC%AC%E4%B8%89%E6%96%B9%E4%BE%9D%E8%B5%96-green.svg)](tools/mt/README.md)
[![Workflow](https://img.shields.io/badge/Workflow-Agent--First%20%E5%85%AD%E9%98%B6%E6%AE%B5-orange.svg)](AGENTS.md)

**一套面向 AI Agent 与本地化实践者的游戏本地化工作流**：覆盖从“拿到游戏不知道文本在哪”到“防跑偏 AI 翻译试校、字体补全、实机测试与可回滚补丁发布”的完整闭环。

---

## 为什么做这个仓库？

做游戏本地化时，最容易踩的三个痛点：

1. **每个游戏结构都不同，万能解包器不存在**：与其强行套用脆弱的通用脚本，不如给 AI 提供经过实战验证的**引擎排雷卡**和**单游戏参考范例**，让它为眼前这款游戏现场写出带回环自测（roundtrip）的专属提取/回填脚本。
2. **AI 翻译容易漂移、吞标签、看题改考纲**：靠口头提示词管不住长会话下的模型跑偏。本仓内置零第三方依赖的 **AI 翻译与试校套件（v1.8）**，用确定性脚本锁死公告优先、隐性专名与声线预扫、两阶段盲测、动态术语分级、API 滚动锁表、独立二审、全库精检与纯中文剧本核真。
3. **新手怕重、老手停不下来**：克隆即用，默认围绕**单款游戏**零负担跑完六阶段；等你同时开第 2、3 个坑时，再按需切入**多项目 `worktree` 隔离工作区**，共用同一套工具与经验，不把新手一进门劝退。

---

## 核心模块一览

| 模块 | 路径 | 解决什么问题 |
|---|---|---|
| **Agent 总路由与六阶段行动卡** | [AGENTS.md](AGENTS.md) · `skills/` | 极薄入口按场景按需加载，避免把无关规则塞爆上下文；内置单项目默认与多项目升档方案 |
| **实战引擎排雷与翻译知识库** | [knowledge/README.md](knowledge/README.md) | 沉淀 Unity、Godot 4、Ren'Py、AI 防漂移与**中文翻译润色 / 独立盲审**可执行排雷卡 |
| **零依赖通用工具底座** | [tools/INDEX.md](tools/INDEX.md) | AI 翻译与全库精检/剧本核真套件（`mt/` v1.8）、ParaTranz 安全读写壳（多人高危写确认码）、字体度量体检与校准、跨引擎试玩反馈伴侣、零原版 Patch Kit 与构建自检 |
| **单游戏绿皮参考范例** | [recipes/README.md](recipes/README.md) | Godot 4 + Ink 与 Ren'Py 嵌入式文案/双语镜像/字体补字的完整参考脚本，供 AI 抄思路重写（严禁直接裸跑） |
| **建档、风格与交付模板 / 样例** | `templates/` · `examples/` | 项目建档、**冷启动风格指南**、发布公告、反馈清单与补丁说明模板，及 5 分钟离线可跑通虚构样例 |

---

## 快速开始

### 方式 A：接上 AI 编辑器直接开工（推荐）

**环境准备**：Python 3.10+（仅标准库即可运行主产线）；Windows PowerShell 5.1（ParaTranz 真实文件上传需 PowerShell 7+ `pwsh`）。

```powershell
git clone https://github.com/xLuckTlyer/localaization.git
```

用任意支持读写本地文件的 AI 编辑器（Cursor、Trae、Antigravity、Claude Code、Codex 等）打开本目录，直接发送：

> 请先读根目录的 `AGENTS.md`。我想把一款游戏本地化为中文。请告诉我还缺哪些信息，先只读检查我指定的游戏副本，给出引擎证据、文本和字体位置，以及用一条文本验证提取与回填的方案。先离线操作，不要修改原安装目录。

> **安全提醒**：ParaTranz 令牌或模型 API Key **只通过本机环境变量传入**（如 `PARATRANZ_TOKEN`），切勿粘贴到聊天框或写入仓库文件。

### 方式 B：5 分钟离线体验 AI 翻译与 QA 套件（无需游戏、账号或联网）

使用自带虚构样例，在仓库根目录打开 PowerShell 运行：

```powershell
# 1. 只读盘点快照（各文件 × 阶段条数、换行丢失、直引号与英文照搬情况）
python .\tools\mt\inspect_pz_snapshot.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json

# 2. 从已校成品抽样，生成“风格指南提炼包”与 .meta.json 盲测清单
python .\tools\mt\extract_style_samples.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --out .\work_demo\style_extract_prompt.md

# 3. 锁定风格指南后切批，自动动态注入命中术语与约束
python .\tools\mt\build_web_packs.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --style-guide .\examples\sample_style_guide.md --out-dir .\work_demo\packs
```

完成后可双击打开离线工作台 [tools/mt/web_workbench.html](tools/mt/web_workbench.html) 载入 `work_demo\packs\pack_001.json` 体验免联网搬运与实时校验；完整五步流（含公告抓取、预扫声线、API 滚动锁表与同口径 QA）见 [S3 行动卡](skills/s3-ai-translate-and-qa.md) 与 [MT 工具说明](tools/mt/README.md)。

---

## 六阶段工作流与按需入口

```text
S1 接入盘点 ─▶ S2 提取与回填校验 ─▶ S3 协作翻译 / AI 试校 ─▶ S4 拉取导回 ─▶ S5 字体与实机冒烟 ─▶ S6 打包与版本差异维护
```

| 你现在手头的目标 | 直接打开 |
|---|---|
| 找游戏文本与字体、给新游戏写提取/回填脚本并做 roundtrip 自测 | [S1–S2 接入与提取](skills/s1-s2-inspect-and-extract.md) · [引擎排雷卡](knowledge/README.md) |
| 用 AI 批量翻译或试校，管住术语、角色口吻、标签与换行 | [S3 AI 翻译与质检](skills/s3-ai-translate-and-qa.md) · [防漂移](knowledge/ai-mt-anti-drift.md) · [翻译与盲审](knowledge/translation-craft-and-polish.md) |
| 从 ParaTranz 拉公告/词条，或经预演后安全回写译文 | [S3–S4 ParaTranz 同步](skills/s3-s4-paratranz-sync.md) |
| 排查缺字、后台抓图冒烟、打可回滚补丁包与适配游戏更新 | [S5–S6 实机与发布](skills/s5-s6-font-test-release.md) |
| **进阶**：同时维护 ≥2 个项目，需要独立分支与素材目录隔离 | [多项目工作区升档](skills/multi-project-workspace.md) |

---

## 仓库结构

```text
localaization/
├── AGENTS.md                 # AI 极薄总路由（六阶段骨架 + 四条红线 + 按场景触发）
├── LOCALIZATION_POLICY.md    # 数据、凭据与版权分发边界
├── skills/                   # 按场景按需加载的 5 张行动卡（含多项目升档）
├── knowledge/                # Unity / Godot 4 / Ren'Py / AI 防漂移与中文翻译润色知识卡
├── tools/                    # 零依赖通用工具（mt v1.8、paratranz、release Patch Kit、字体度量校准、试玩反馈伴侣）
├── recipes/                  # Godot 4 + Ink / Ren'Py 单游戏参考范例（抄思路用）
├── templates/                # 新项目建档、冷启动风格指南与发布说明模板
├── examples/                 # 5 分钟离线跑通的虚构样例
└── tests/                    # 仓库链接、体量与安全卫生自动守卫测试
```

---

## 本地离线自测

修改脚本或提 PR 前，可在仓库根目录一次性跑完所有离线单测（无需网络与密钥）：

```powershell
python .\tests\test_repo_hygiene.py
python .\tools\mt\test_mt_tools.py
python .\tools\mt\test_render_script.py
python .\tools\utils\test_font_tools.py
python .\tools\utils\playtest_companion\tests\test_playtest_companion.py
python .\recipes\renpy-embedded-sample\test_renpy_tools.py -v
python .\recipes\godot4-ink-sample\test_pck_tool.py
python .\recipes\godot4-ink-sample\test_gdc_v100.py
python .\tools\release\tests\test_check_build_env.py
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\paratranz\tests\Test-ParatranzTool.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\tests\Test-ReleaseTools.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\tests\Test-PatchKit.ps1
```

## 参与贡献与开源许可

欢迎通过 Issue 或 PR 补充引擎排雷卡、修复边界或改进提示流；提交前请通过上方离线自测且不含商业素材或凭据。原创文档、脚本与虚构样例采用 **[MIT License](LICENSE)**，第三方素材与译文遵循各自授权（见 [数据与隐私边界](LOCALIZATION_POLICY.md)）。

## 致谢与延伸参考

- 感谢 `miyako4828`、`Zoophyte`、`Irsar` 以及历年共同参与本地化协作、分享校对经验与平台实践的伙伴们；感谢 `流风` 协助审阅仓库并提出改进建议。
- **延伸开源参考**：
  - [SorceryFontHook](https://github.com/psychommuhalo/SorceryFontHook)：Inkle/Ink 字体 SDF Hook 与动态模板句思路参考。
  - [Paratranz-Agent](https://github.com/RandyLuaW/Paratranz-Agent)：面向 ParaTranz 的可视化 WebUI 与全流程自动化工具参考，按需选用。

<details>
<summary>交流角落</summary>

独立游戏交流群「独立游戏来」（QQ 群：`333577734`），平时聊独立游戏为主，偶尔也带点游戏本地化话题。
</details>
