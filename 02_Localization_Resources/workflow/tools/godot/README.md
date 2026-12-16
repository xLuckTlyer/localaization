# Godot 工具族（tools/godot/）

来源：SampleGodot47 项目（`codex/sample-godot-47` 分支 `SampleGodot47 Terminal Panic/tools/`，另 `check_font_coverage.py` 原在 `local/build_zh/`），2026-10-12 经验回流晋升共享层。除 `check_font_coverage.py` 的模块搜索路径与默认值改为相对 cwd 外，全部与原项目版逐字节一致。

规则/风险背景读 `../../references/GODOT_LOCALIZATION_RULES_ZH.md`；登记与入口示例以 `../../TOOLS_REGISTRY.md`「Godot 工具族」为准。

## 通用性说明（复用前必读）

- 实证环境：Godot 4.7.2 官方模板 + ink（inkVersion 21）。其它版本先重勘察格式字段。
- 多数脚本 argparse 默认值指向 `local/...` 相对路径（SampleGodot47 项目布局），复用时**显式传参覆盖**；默认文件名（如 `Advaris_Main.ink.json`）同理。
- 逐工具校准项：
  - `pck_tool.py`：repack 以 manifest 决定文件集；新增资源（字体等）入 tree 前必须先把 manifest 与 tree 对齐（重算 size/md5、新增文件按 index 追加、保持连续）。**共享版 2026-10-12 起**对「indir 内不在打包清单的文件」硬报错、manifest 缺失回落原 exe 顺序时打 stderr 警告（SampleGodot47 曾因静默回落险漏字体文件）；项目分支上的原版无此守卫，何时回合同步由项目任务决定。
  - `audit_string_keys.py`：文件头配置块（CREW 名表、EXTERNAL_NAME_ARGS、IDENT_PREFIXES/INTERNAL_PREFIXES、BENIGN_RULES）是本作实例，按目标项目反编译产物重校准；C1–C5 审计引擎通用。
  - `recover_unkeyed.py`：`LOCALES`、`ROOMS`、`TARGETED`（F2/F10 候选族）是本作数据，按目标项目重枚举；哈希复算 `Matcher` 与候选枚举框架通用。
  - `prepare_fonts.py`：`SC_FACE_INDEX=2` 对应 Noto Sans Mono CJK TTC 的面序号，换字源重定；需 `fontTools`。
  - `check_font_coverage.py`：默认字体名（NotoSansMonoCJKsc）与三源口径（.translation / ink / 修订 TSV）按 SampleGodot47 布局；需 `fontTools`。
  - `apply_revise.py`：默认启用 `--extra-help-title` 附加项（本作 HELP_LOC_TITLE 习惯），单条修订用 `--no-extra-help-title`。
- 依赖闭包：`godot_res.py` 是解析库（无 CLI）；`repack_ink.py`、`extract_*`、`dump_*`、`classify_*`、`gdc_replace_strings.py`、`recover_unkeyed.py`、`ecfg_edit.py`、`apply_*`、`audit_ink_spaces.py` 依赖它；`apply_ink_zh.py` 另依赖 `repack_ink.py`；`apply_revise.py` 另依赖 `repack_ink.py` + `apply_ink_zh.py`；`audit_ink_spaces.py` 另依赖 `apply_ink_zh.py`；`pck_tool.py`、`prepare_fonts.py` 无内部依赖。

## 明确未收入（留在项目侧）

- `fix_ink_name_contract.py`、`assemble_zh.py`：含本作人名映射/构建布局，游戏专属。
- `grab_title.py`（local）：屏幕抓取法已被「窗口尺寸 DC + PrintWindow 整窗帧」口径取代（见参考文档 §10），不晋升。
