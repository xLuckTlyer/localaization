# LocaLaization｜本地化来

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/xLuckTlyer/localaization/actions/workflows/ci.yml/badge.svg)](https://github.com/xLuckTlyer/localaization/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B%20%E6%A0%B8%E5%BF%83%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93-green.svg)](tools/mt/README.md)
[![Workflow](https://img.shields.io/badge/Workflow-Agent--First%20%E5%85%AD%E9%98%B6%E6%AE%B5-orange.svg)](AGENTS.md)

**一套干净、透明、对译者和 AI 都友好的游戏本地化工作流**。无论你是独立译者、汉化组校对、试玩挑错玩家，还是配合 AI 编辑器干活的开发者，都可以按需取用其中的某一段，不用一口气背完一整套规则。

---

## 它能帮你解决什么问题

1. **换一款游戏就换一套格式，万能解包器并不存在**：这里不吹嘘「一键通吃」，而是把实战验证过的引擎避坑经验和参考范例整理好，让 AI 能为你眼前这款游戏现场写出带无损回读自测的提取/回填脚本。
2. **批量翻译最怕走样、吞标签、越改越乱**：把写译和审校拆开，先过风格定标和小批量试点再扩全量；原译对照、审校意见和实际落盘改动各自独立呈现，方便人一眼拍板取舍。
3. **挑字体、进游戏试玩和打补丁太费杂活**：提供实机同帧字体对照画廊、边玩边圈画记错的试玩伴侣，以及面向玩家的一键装卸补丁打包套件，尽量把琐碎体力活自动化。

---

## 按你手头的事，直接选入口

| 你现在想做什么 | 直接打开 |
|---|---|
| **先花 5 分钟看看跑起来什么样**（不用准备游戏或账号） | [5 分钟离线试校示例](examples/README.md) |
| **接手一款新游戏，找文本、查字体、建提取与回填流程** | [S1–S2 接入与提取](skills/s1-s2-inspect-and-extract.md) · [引擎排雷卡](knowledge/README.md) |
| **批量翻译、定点试校，或给协作团队做只读审校** | [S3 翻译与质检](skills/s3-ai-translate-and-qa.md) · [写手基线](knowledge/translation-craft-and-polish.md) · [审校清单](knowledge/translation-audit-checklist.md) |
| **对接 ParaTranz 拉公告/词条，或经预演后安全回写** | [S3–S4 ParaTranz 同步](skills/s3-s4-paratranz-sync.md) |
| **挑中文字体、边玩边记错、给玩家打一键补丁** | [S5–S6 字体、实机与发布](skills/s5-s6-font-test-release.md) |
| **进阶：同时维护多款游戏，需要隔离素材与工作目录** | [多项目工作区指南](skills/multi-project-workspace.md) |

---

## 近期更新（给人看的版本）

想用几分钟了解工作流最近有哪些好用变化，直接看 [里程碑更新日志](updates/README.md)：

- **2026/12/30** · [字体选型、外部审阅与自动排查升级：实机同帧画廊、中线校准与 Unity 深度体检](updates/2026-12-30-font-gallery-and-unity-checks.md)
- **2026/12/27** · [v1.8 工作流更新：写审分离、开跑双闸、试玩反馈伴侣与一键补丁套件](updates/2026-12-27-v1.8-mt-and-playtest-companion.md)

---

## 5 分钟上手

### 方式 A：接上 AI 编辑器直接开工（推荐）

环境只需要 Python 3.10+（翻译质检与构建自检仅靠标准库；字体体检按需装 `fonttools`，截图与试玩伴侣按需装 `pillow`；Windows 下做 ParaTranz 真实文件上传建议用 PowerShell 7+ `pwsh`）。

```powershell
git clone https://github.com/xLuckTlyer/localaization.git
```

用任意能读写本地文件的 AI 编辑器（Cursor、Trae、Antigravity、Claude Code、Codex 等）打开本目录，直接对它说：

> 请先读根目录的 `AGENTS.md`。我想把一款游戏本地化为中文。请告诉我还缺哪些信息，先只读检查我指定的游戏副本，给出引擎证据、文本和字体位置，以及用一条文本验证提取与回填的方案。先离线操作，不要修改原安装目录。

> **安全提醒**：ParaTranz 令牌和模型 API Key **只通过本机环境变量传入**（如 `PARATRANZ_TOKEN`），不要粘贴进聊天或写入任何仓库文件。

### 方式 B：离线回放一次试校（零配置体验）

```powershell
python -B .\examples\run_demo.py
```

依次翻看生成的 `work_demo/01_pilot.md`（5 条试点对照）、`audit/audit_report.md`（3 条独立审校建议）和 `03_applied.md`（最终只采纳 2 条的实际改动），对照 [示例导览](examples/README.md) 就能直观体会这套「写审分离、人来拍板」的节奏。

---

## 给 AI 与开发者看的技术入口

如果你是来接入 AI 代理、查阅脚本参数、维护代码或提交 PR 的，从下面几份技术入口开始即可：

- **AI 极薄总路由**：[AGENTS.md](AGENTS.md)（六阶段完成条件、四条红线与按场景触发卡）
- **通用工具与单游戏范例**：[tools/INDEX.md](tools/INDEX.md) · [recipes/README.md](recipes/README.md)（抄思路用，勿对真实游戏裸跑）
- **数据边界与技术变更**：[数据与隐私边界](LOCALIZATION_POLICY.md) · [技术变更索引](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md)

```text
localaization/
├── AGENTS.md                 # AI 总路由（纯机器入口）
├── README.md                 # 给人看的项目首页
├── updates/                  # 按里程碑分篇的人话更新日志
├── skills/                   # 按场景按需加载的行动卡
├── knowledge/                # Unity / Godot 4 / Ren'Py / 翻译与审校知识卡
├── tools/                    # 通用工具（翻译质检、Unity 扫描、ParaTranz、字体、试玩伴侣、补丁套件）
├── recipes/                  # 单游戏参考范例（抄思路用）
├── templates/ · examples/    # 建档/风格/发布模板与 5 分钟离线示例
└── tests/                    # 仓库卫生守卫与 14 套离线自测
```

**本地离线自测**（改脚本或提 PR 前在根目录执行，无需网络与密钥）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1
```

## 许可、致谢与延伸开源参考

原创文档、脚本与虚构样例采用 **[MIT License](LICENSE)**；第三方素材与译文遵循各自授权（见 [数据与隐私边界](LOCALIZATION_POLICY.md)）。感谢 `miyako4828`、`Zoophyte`、`Irsar` 以及历年共同参与本地化协作、分享校对经验与平台实践的伙伴们；感谢 `流风` 协助审阅仓库并提出改进建议。

本仓对外部开源项目的专项方案与工具**仅保留来源链接与导读，不搬运源码或专论正文**：

- [SorceryFontHook](https://github.com/psychommuhalo/SorceryFontHook)：Inkle/Ink 复杂动态模板句、屈折槽位与字体 SDF Hook 思路参考。
- [Paratranz-Agent](https://github.com/RandyLuaW/Paratranz-Agent)：面向 ParaTranz 的可视化 WebUI 与全流程自动化工具参考，按需选用。

<details>
<summary>交流角落</summary>

独立游戏交流群「独立游戏来」（QQ 群：`333577734`），平时聊独立游戏为主，偶尔也带点游戏本地化话题。
</details>
