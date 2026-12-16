# LocaLaization｜本地化来（游戏与漫画本地化全量工作流）

> **LocaLaization（「本地化来」，`local` + `lai`）**是一套经过多款高文本量叙事游戏（Unity / Godot / Ren'Py / 二进制引擎）与漫画项目实战打磨的**本地化 monorepo 共享工作流与工具集**。  
> 它将六阶段生产脊柱、AI 辅助翻译与定点试校防跑偏套件、ParaTranz API 安全护栏、引擎避坑手册、发布校验与多项目 worktree 治理沉淀为一套开箱可复用的开源骨架。

> **小白一键上手**：克隆或解压后，用任意支持本地工作区的 AI IDE（如 WorkBuddy、Trae、CodeBuddy、Qoder、Cursor 等，电脑装好 Python 3 即可）打开本目录，直接发送：  
> `请先阅读根目录的 README.md 和 AGENTS.md。我想用项目内的工具来做游戏本地化，请告诉我需要给你提供什么，以及第一步怎么开始。`  
> （注意：如需连接 ParaTranz，只在本机环境变量设置 `PARATRANZ_TOKEN`，**切勿将 Key 直接发进聊天框**。）

## 核心设计理念

1. **共享层与项目内容物理隔离（活读单主副本）**：`main` 只承载共享工作流、脚本、规则手册与模板；具体游戏/漫画内容驻留在各自的 `codex/<slug>` 分支与持久 worktree 中，活读主工位共享层（经环境变量 `LOCALIZATION_MAIN_ROOT` 定位），互不污染。
2. **脚本做结构校验与切片，AI 做受控翻译，人做术语拍板与实机验收**：不靠口头提醒防漏译和吞标签，用确定性 QA 硬门禁 + 独立第二道门兜底。
3. **可恢复优先，高风险动作显式门禁**：能靠 Git 回退或脚本重算的本地动作连续推进；ParaTranz 线上写入、真机安装、公开发布与版权判断强制先预演（`-DryRun`）并获人工确认。
4. **全工具离线可测、零密钥入库**：所有凭据（如 `PARATRANZ_TOKEN`）仅从本机环境变量读取，随仓附带完整离线守卫单测。

---

## 仓库全貌

| 分区 | 内容 | 推荐入口 |
|---|---|---|
| 根级合同与模板 | Agent 入口、数据与 Git 边界、新项目建档模板、生命周期词汇表 | `AGENTS.md`、`LOCALIZATION_POLICY.md`、`PROJECT_ONBOARDING_TEMPLATE.md` |
| `02_Localization_Resources/workflow/` | 六阶段生产脊柱（S1–S6）、控制面脚本、自治/成本/worktree/发布/经验协议、轮子登记库与离线单测 | `02_Localization_Resources/workflow/README.md`、`LOCALIZATION_WORKFLOW_USER_GUIDE_ZH.md`、`TOOLS_REGISTRY.md` |
| `…/workflow/references/` | **实战避坑手册**：Unity（TMP 字体注入/UnityPy/零本体打包/MT 门禁）、Godot（PCK/ink/GDC/字节码）、Ren'Py（字体闸门/自动补字/双语镜像）、AI 翻译与试点方法论、协作个案 | `UNITY_LOCALIZATION_RULES_ZH.md`、`GODOT_LOCALIZATION_RULES_ZH.md`、`RENPY_LOCALIZATION_RULES_ZH.md`、`AI_MT_PIPELINE_ZH.md` |
| `…/workflow/tools/` | **跨项目工具族**：通用 AI/MT 与离线网页协作工作台（`mt/`）、Godot 工具族（17 件）、Ren'Py 工具族（6 件工具及离线单测，含嵌入式提取、绿皮键回填与打包闸门）、长路径本地资产治理（`local_asset_governance.py`）、后台窗口无打扰抓图（`capture_window.py`） | `TOOLS_REGISTRY.md`、`tools/mt/README.md`、`tools/godot/README.md`、`tools/renpy/README.md` |
| `02_Localization_Resources/paratranz/` | ParaTranz 通用 API 工具箱（17 个读/写 action，含 `UpdateFileTranslation`、干跑护栏与写前预检）、操作清单、API 速查与离线单测 | `02_Localization_Resources/paratranz/tools/README.md`、`docs/PARATRANZ_OPERATION_CHECKLIST.md` |
| `02_Localization_Resources/release/` | 发布补丁包构建、结构校验、SHA-256 生成、Steam 商店信息抓取与离线单测 | `02_Localization_Resources/release/README.md` |
| `02_Localization_Resources/git/` | 提交前密钥安全扫描、worktree 上下文校验 | `02_Localization_Resources/git/README.md` |
| `02_Localization_Resources/comics/` | 漫画本地化授权边界、OCR / 嵌字 / QA 流程与 CSV 模板 | `02_Localization_Resources/comics/README.md` |
| `03_Release_Packages/templates/` | 发布公告、社区说明、补丁 `PATCH_INFO`、反馈 QA 与索引模板 | `03_Release_Packages/README.md` |
| `examples/` | 脱敏虚构奇幻 RPG 样例（词条 + 术语 + 风格指南模板），5 分钟跑通 AI 翻译与 QA 闭环 | `examples/sample_strings.json` |

---

## 5 分钟快速开始

### 1. 运行全套离线自测（不联网、无需任何密钥）

```powershell
# ParaTranz 离线守卫单测
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\paratranz\tests\Test-ParatranzTool.ps1

# 工作流控制面与活读化单测
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\tests\Test-WorkflowControl.ps1

# 本地资产根与 Windows 长路径预算单测
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\workflow\tests\Test-LocalAssetGovernance.ps1

# 发布打包校验工具单测
powershell -NoProfile -ExecutionPolicy Bypass -File .\02_Localization_Resources\release\tests\Test-ReleaseTools.ps1

# Ren'Py 嵌入式文案与绿皮键离线单测
python .\02_Localization_Resources\workflow\tools\renpy\test_renpy_tools.py -v
# AI/MT 协作套件离线单测
python .\02_Localization_Resources\workflow\tools\mt\test_mt_tools.py
```

### 2. 用自带脱敏样例跑通「AI 风格提炼 → 动态术语切批 → 网页端协作 → 本地 QA」

```powershell
# ⓪ 只读盘点快照健康度（文件×stage、换行/直引号与完整事件候选）
python .\02_Localization_Resources\workflow\tools\mt\inspect_pz_snapshot.py `
  --strings .\examples\sample_strings.json `
  --terms .\examples\sample_terms.json

# ① 从已校对成品（stage >= 5）抽样，生成“风格指南提炼包”与 .meta.json 盲测清单
python .\02_Localization_Resources\workflow\tools\mt\extract_style_samples.py `
  --strings .\examples\sample_strings.json `
  --terms .\examples\sample_terms.json `
  --out .\work_demo\style_extract_prompt.md

# ② 对未校对条目切批 + 动态注入本批命中术语 + 估算 Token
python .\02_Localization_Resources\workflow\tools\mt\build_web_packs.py `
  --strings .\examples\sample_strings.json `
  --terms .\examples\sample_terms.json `
  --style-guide .\examples\sample_style_guide.md `
  --out-dir .\work_demo\packs

# ③ 双击打开离线工作台配合 Gemini / ChatGPT 网页端往返搬运并实时校验：
#    02_Localization_Resources/workflow/tools/mt/web_workbench.html

# ④ 运行本地确定性 QA 硬门禁（可加 --export-pz 导出 ParaTranz 待校对初稿）
python .\02_Localization_Resources\workflow\tools\mt\qa_check.py `
  --packs-dir .\work_demo\packs `
  --trans-dir .\work_demo\out `
  --strict-newline `
  --compare-baseline `
  --audit-guide .\examples\sample_style_guide.md `
  --render-diff .\work_demo\diff_report.md `
  --report .\work_demo\qa_report.json
```

### 3. 配置环境变量接入你的本地项目与 ParaTranz

```powershell
# 指向本共享仓库的本地路径（供独立项目 worktree 活读）
$env:LOCALIZATION_MAIN_ROOT = (Get-Location).Path

# 仅在需要访问 ParaTranz 时设置个人 Token（切勿写入任何文件）
$env:PARATRANZ_TOKEN = "<你的个人 ParaTranz Token>"
```

更多使用方式请阅读：
- 普通使用者入门指南：[02_Localization_Resources/workflow/LOCALIZATION_WORKFLOW_USER_GUIDE_ZH.md](02_Localization_Resources/workflow/LOCALIZATION_WORKFLOW_USER_GUIDE_ZH.md)
- AI 接管与协作入口：[AGENTS.md](AGENTS.md)
- 数据与隐私边界：[LOCALIZATION_POLICY.md](LOCALIZATION_POLICY.md)

---

## 开源许可说明

本仓库采用 **[MIT License](LICENSE)** 开源。本许可仅适用于本仓库中的工作流文档、原创脚本与脱敏虚构样例，**不包含任何第三方商业游戏文本、素材、字体或外部链接工具的授权**。
