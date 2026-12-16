# ParaTranz 浏览器侧增强脚本

日期：2026-10-12

ParaTranz 网页编辑器可通过 Tampermonkey（油猴）脚本增强。本仓登记两个已知来源，均非本仓自研，属第三方工具副本/指针；功能与许可各归原作者。

## 1. ParaTranz-AI（HCPTangHY，本地副本）

- 本地副本：`02_Localization_Resources/paratranz/para插件.md`（文件名是 .md，内容实为 Tampermonkey userscript，v1.7.8，许可 WTFPL）。
- 功能面：编辑页文本替换与 AI 翻译扩展（依赖自配 AI 接口）。
- 上游分发：https://greasyfork.org/ 脚本编号 535945（文件头 @downloadURL 所指）。
- 使用：内容粘贴进 Tampermonkey 新建脚本即可；别把任何 AI 接口 key 提交进仓库。

## 2. ParaTranz-tools（AshoreFall，上游指针）

- 上游：https://github.com/AshoreFall/ParaTranz-tools（安装链接见其 README 的 dist/paratranz-review-shortcuts.user.js）。
- 功能面：编辑器校对体验增强——插件页签收纳与管理、疑问分组、保存并审核/检查按钮拆分、术语悬浮注释、标点半角锁定、首尾空格差异检查、分页记忆。
- 与本仓空格纪律的关系：其「空格检查」检出首尾空格差异是**英文分词习惯**视角；CJK 项目是否去空格按 `02_Localization_Resources/workflow/references/GODOT_LOCALIZATION_RULES_ZH.md` §8 的运行时邻接判据决定，不要照插件提示机械改。
- 审核/检查按钮需要项目所有者或管理员权限，只作用于当前词条，与本仓 API 写侧授权口径互不替代。

## 边界

两个脚本都只在浏览器内操作 ParaTranz 网页；线上写入授权口径不变（根 `AGENTS.md` must-ask），装脚本不等于授权任何自动写入。
