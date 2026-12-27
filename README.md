# LocaLaization｜本地化来

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/xLuckTlyer/localaization/actions/workflows/ci.yml/badge.svg)](https://github.com/xLuckTlyer/localaization/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B%20%E6%A0%B8%E5%BF%83%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93-green.svg)](tools/mt/README.md)
[![Workflow](https://img.shields.io/badge/Workflow-Agent--First%20%E5%85%AD%E9%98%B6%E6%AE%B5-orange.svg)](AGENTS.md)

**一套面向 AI Agent 与本地化实践者的游戏本地化工作流**：覆盖从“拿到游戏不知道文本在哪”到“防跑偏 AI 翻译试校、字体度量与绕向校准、实机试玩取证与可回滚补丁发布”的完整闭环。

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
| **实战引擎排雷与翻译知识库** | [knowledge/README.md](knowledge/README.md) | 沉淀 Unity、Godot 4、Ren'Py、AI 防漂移与**写审分离（写手基线 + 独立审校排雷清单）**知识卡 |
| **通用工具底座** | [tools/INDEX.md](tools/INDEX.md) | 纯标准库 MT v1.8（全库精检/剧本核真）与构建自检；ParaTranz 安全读写（多人确认码）；字体度量/绕向校准、跨引擎试玩反馈伴侣与 L1–L3 零原版 Patch Kit |
| **单游戏绿皮参考范例** | [recipes/README.md](recipes/README.md) | Godot 4 + Ink（独立/内嵌 PCK、v100/v101 GDC）与 Ren'Py 嵌入式文案/双语镜像/字体补字范例（抄思路用，严禁裸跑） |
| **建档、风格与交付模板 / 样例** | `templates/` · [examples/](examples/README.md) | 项目建档、**冷启动风格指南**、L1–L3 补丁发布与试玩反馈模板，及 5 分钟离线跑通的 v1.8 虚构样例 |

---

## 快速开始

### 方式 A：接上 AI 编辑器直接开工（推荐）

**环境准备**：Python 3.10+（MT 翻译套件与构建自检仅需标准库；字体体检/校准按需装 `fonttools`，截图/试玩伴侣按需装 `pillow`）；Windows PowerShell 5.1（ParaTranz 真实文件上传需 PowerShell 7+ `pwsh`）。

```powershell
git clone https://github.com/xLuckTlyer/localaization.git
```

用任意支持读写本地文件的 AI 编辑器（Cursor、Trae、Antigravity、Claude Code、Codex 等）打开本目录，直接发送：

> 请先读根目录的 `AGENTS.md`。我想把一款游戏本地化为中文。请告诉我还缺哪些信息，先只读检查我指定的游戏副本，给出引擎证据、文本和字体位置，以及用一条文本验证提取与回填的方案。先离线操作，不要修改原安装目录。

> **安全提醒**：ParaTranz 令牌或模型 API Key **只通过本机环境变量传入**（如 `PARATRANZ_TOKEN`），切勿粘贴到聊天框或写入仓库文件。

### 方式 B：5 分钟离线体验 AI 翻译与 QA 套件（无需游戏、账号或联网）

使用自带虚构样例（完整 5 步说明见 [examples/README.md](examples/README.md)），在仓库根目录打开 PowerShell 运行：

```powershell
# 1. 只读盘点快照（各文件 × 阶段条数、英文照搬、换行与直引号）
python -B .\tools\mt\inspect_pz_snapshot.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json
# 2. 抽样生成风格提炼包，并锁定指南切批（动态注入命中术语与哈希封签）
python -B .\tools\mt\extract_style_samples.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --out .\work_demo\style_extract_prompt.md
python -B .\tools\mt\build_web_packs.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --style-guide .\examples\sample_style_guide.md --out-dir .\work_demo\packs
# 3. v1.8 全库确定性风格精检 + 导出零噪音纯中文剧本（顺读审校与双语核真）
python -B .\tools\mt\style_lint.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --worldview non-cn --report .\work_demo\style_lint.json --render-md .\work_demo\style_lint.md
python -B .\tools\mt\render_script.py export --strings .\examples\sample_strings.json --out .\work_demo\review_script.md
```

完成后可双击打开离线工作台 [tools/mt/web_workbench.html](tools/mt/web_workbench.html) 载入 `work_demo\packs\pack_001.json` 体验免联网搬运与实时校验，或查阅 `work_demo\style_lint.md`、`work_demo\review_script.md`；完整五步流见 [S3 行动卡](skills/s3-ai-translate-and-qa.md) 与 [MT 工具说明](tools/mt/README.md)。

---

## 六阶段工作流与按需入口

```text
S1 接入盘点 ─▶ S2 提取与回填校验 ─▶ S3 协作翻译 / AI 试校 ─▶ S4 拉取导回 ─▶ S5 字体与实机冒烟 ─▶ S6 打包与版本差异维护
```

| 你现在手头的目标 | 直接打开 |
|---|---|
| 找游戏文本与字体、给新游戏写提取/回填脚本并做 roundtrip 自测 | [S1–S2 接入与提取](skills/s1-s2-inspect-and-extract.md) · [引擎排雷卡](knowledge/README.md) |
| 用 AI 批量翻译或试校，管住术语、角色口吻、标签与换行 | [S3 AI 翻译与质检](skills/s3-ai-translate-and-qa.md) · [写手基线](knowledge/translation-craft-and-polish.md) · [审校清单](knowledge/translation-audit-checklist.md) |
| 从 ParaTranz 拉公告/词条，或经预演后安全回写译文 | [S3–S4 ParaTranz 同步](skills/s3-s4-paratranz-sync.md) |
| 排查缺字/绕向、试玩伴侣取证、打可回滚补丁包与适配更新 | [S5–S6 实机与发布](skills/s5-s6-font-test-release.md) |
| **进阶**：同时维护 ≥2 个项目，需要独立分支与素材目录隔离 | [多项目工作区升档](skills/multi-project-workspace.md) |

---

## 仓库结构

```text
localaization/
├── AGENTS.md                 # AI 极薄总路由（六阶段骨架 + 四条红线 + 按场景触发）
├── LOCALIZATION_POLICY.md    # 数据、凭据与版权分发边界
├── skills/                   # 按场景按需加载的 5 张行动卡（含多项目升档）
├── knowledge/                # Unity / Godot 4 / Ren'Py / AI 防漂移与中文翻译润色知识卡
├── tools/                    # 通用工具（mt v1.8、paratranz、Patch Kit、字体度量/绕向校准、试玩反馈伴侣）
├── recipes/                  # Godot 4 + Ink / Ren'Py 单游戏参考范例（抄思路用）
├── templates/                # 新项目建档、冷启动风格指南与 L1–L3 发布/反馈模板
├── examples/                 # 5 分钟离线跑通的 v1.8 虚构样例与导览
└── tests/                    # 仓库卫生守卫（链接/体量/编码/索引）与一键离线自测入口
```

---

## 本地离线自测

修改脚本或提 PR 前，可在仓库根目录一键跑完全部 12 套离线单测（无需网络与密钥）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1
# 或按模块分跑：-Suite Hygiene,MT,Font,Playtest,Recipes,ParaTranz,Release
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1 -Suite Hygiene,MT
```

## 参与贡献与开源许可

欢迎通过 Issue 或 PR 补充引擎排雷卡、修复边界或改进提示流（详见[贡献指南](CONTRIBUTING.md)与[更新日志](CHANGELOG.md)）；提交前请通过上方离线自测且不含商业素材或凭据。原创文档、脚本与虚构样例采用 **[MIT License](LICENSE)**，第三方素材与译文遵循各自授权（见 [数据与隐私边界](LOCALIZATION_POLICY.md)）。

## 致谢与延伸参考

- 感谢 `miyako4828`、`Zoophyte`、`Irsar` 以及历年共同参与本地化协作、分享校对经验与平台实践的伙伴们；感谢 `流风` 协助审阅仓库并提出改进建议。
- **延伸开源参考**：
  - [SorceryFontHook](https://github.com/psychommuhalo/SorceryFontHook)：Inkle/Ink 字体 SDF Hook 与动态模板句思路参考。
  - [Paratranz-Agent](https://github.com/RandyLuaW/Paratranz-Agent)：面向 ParaTranz 的可视化 WebUI 与全流程自动化工具参考，按需选用。

<details>
<summary>交流角落</summary>

独立游戏交流群「独立游戏来」（QQ 群：`333577734`），平时聊独立游戏为主，偶尔也带点游戏本地化话题。
</details>
