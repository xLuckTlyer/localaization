# Godot 汉化规则与风险参考

核对日期：2026-10-12

本文件整理 Godot 游戏（实证：Godot 4.7.2 官方发布模板、资源包以 PE 段内嵌、叙事用 ink）汉化补丁制作中的工程规则，并附 SampleGodot47 工作流中的实证结论。它是通用参考；具体项目仍以各游戏目录 README、勘察/实验报告和用户决策为准。

工具实现：本文提到的共享脚本统一在 `../tools/godot/`，入口参数与前置以 `../TOOLS_REGISTRY.md`「Godot 工具族」登记为准。项目侧完整证据（格式字段、实验记录、逐屏报告）在 `codex/sample-godot-47` 分支 `SampleGodot47 Terminal Panic/docs/` 与 `workflow/EXPERIENCE_LOG.md`（7 段「值得共享」），本文只引结论。

## 1. 引擎识别与资源包形态

- Godot 发布版 exe 字符串含 `Godot Engine v<version>.stable.official`；`project.binary`（ECFG）的 features 给渲染管线。Steam 集成常见 GodotSteam GDExtension 同目录 dll。
- 资源包 PCK 两种内嵌形态：PE 段（段表末段名 `pck`）或文件尾 overlay。定位机制统一：文件末 12 字节 = u64 pck_size + magic `GDPC`。**回填后文件尾部之后不得追加任何字节**。
- pack_format_version=4（Godot 4.x）目录在包尾：PCK 头（magic、版本、pack_flags、file_base、dir_offset）→ 数据区 → 目录（文件数 + 每项 [路径长][路径][对齐][偏移][大小][16B MD5][flags]）。pack_flags 的 0x01 位是加密标记，未置位即明文。
- 勘察期用目录内 MD5 逐文件校验（抽样到全量）确认解析正确、内容未加密，再进入提取。
- **repack 的文件集由 manifest 决定**：往 tree 里新增资源（如注入字体）前，必须先把 manifest 与 tree 对齐（重算 size/md5、新增文件按 index 追加、保持连续），否则新文件被静默漏打包。共享版 pck_tool（2026-10-12 起）对此硬报错、manifest 缺失回落时打 stderr 警告；SampleGodot47 用的项目原版无守卫，曾靠补做的对齐工具兜住（file_count 476→478）。
- 版本指纹：勘察报告的偏移/magic/exe 哈希即是「游戏更新检测器」——动手注入前先比对 Steam 原版 exe 哈希，更新即汉化失效，全套脚本须可重放。

SampleGodot47 实证：476 文件目录解析 + MD5 全对；GDRE Tools 2.7.1 对 pack_format_version=4 + 目录在包尾的兼容性未达标，自研解包/回填（pck_tool，约百行）兜底并全程使用。

## 2. 三条文本产线盘点法

Godot 游戏文本通常分三轨，缺一轨就中英混排：

| 产线 | 位置 | 格式 |
|---|---|---|
| (a) UI/系统翻译表 | `localization/localization.<lang>.translation` | OptimizedTranslation 二进制，字符串 smaz 压缩 |
| (b) 叙事/剧情 | `.godot/imported/*.ink.json-*.res`（ink 项目） | RSCC 头 + zstd 分块 → ink JSON |
| (c) 硬编码 | `.gdc` 脚本字符串常量池 | `GDSC` + zstd → token 表，字符串明文 |

盘点要点：

- **(a) 的 msgid 键名只以哈希/索引存在**，不存明文；键恢复上限 = 包内可佐证的字面片段数（包内字面佐证 + 前缀构词佐证 + 引擎哈希复算回读校验）。GDRE 对该格式文本化支持不全时照引擎源码自研读取器（godot_res.OptimizedTranslation）。
- **(b) 改文本节点后按同格式重压缩回写**；`/ev`、`VAR=`、`->` 等控制串勿动。
- **(c) 常量池是长度前缀+对齐的字符串表，可同索引位原地替换 + 整文件重压缩**，无需反编译整个脚本；但部分串参与逻辑比较，须先分类甄别（dump_gdc_strings → classify_gdc_strings）。
- 配置类明文：`project.binary`（ECFG，可读写，ecfg_edit）、`*.import`、成就 XML 等逐一过目——成就名可能由平台（Steam）渲染，不需游戏内汉化。
- 检查 `internationalization/locale/translations` 注册了哪些语言：官方多语言可能「翻译表在包里但没接线」，语言切换链路无法从打包数据证实时，最小实验 = 替换 en 为中文 → 启动看 UI。
- **零本地化设施项目（无 a/b 产线、全硬编码，2026-10-20 自 SampleGodot44 回流）**：文本面 = gdc 常量池 + `.scn` `_bundled` 属性池 + `.scn` **内部资源记录**（内嵌子资源 `name`、动画库 `_data` 键、动画 `resource_name`/`tracks/*` 值）——第三面不在 `_bundled` 里，抽取器只扫 `_bundled` 必漏，后果见 §7 字节码变体。`.scn` `_bundled` 内 names=节点/属性/类型名（脚本可按名查找，**不可替换**）、variants=属性值池（可替换）、嵌套字典**键**跳过；二进制资源字符串 = u32(字节数+1)+NUL **无对齐填充**（与 marshalls 四对齐不同，仅 PACKED_BYTE_ARRAY 走对齐），按 marshalls 口径实现会整体错位。

## 3. 翻译表（产线 a）规则

- **字符串压缩是 smaz，不是 FastLZ**（4.7 实测勘误）；UTF-8 汉字无压缩收益，全量中文 .translation 体积可涨约 +18.6%——内嵌 PCK 零余量（slack=0）时需扩 PE 段回填。
- **只替换 en.translation 是最稳注入面**：零代码改动；要双语才新增 zh.translation + 补 project.binary 注册 + 改语言选单。
- CSV → .translation 用 headless 编辑器 `--import` 编译，产物落在 CSV 同目录；编译工程里把中文值放在 locale 头声明的那一列（产物名与包内布局对齐即可）。
- **运行时拼接键不在常量池**：`VERB_%s`/`DUTY_%d` 这类键由代码拼出，静态导表看不到。回收法 = 反编译枚举候选词族 + 复算引擎 `get_message` 的两级哈希逐个试探（recover_unkeyed；本作 163 个无键槽位回收 153 个）。候选词族（房间表、定向键清单）是逐项目数据，须按目标项目重枚举。

## 4. 输入适配（终端/命令解析类游戏）

- **先看解析器是否吃 `tr()`**：若命令解析用 `tr(VERB_X)` 的翻译结果做逗号别名列表匹配（如 CommandRouter._build_verb_map），则**翻译表里给动词键填中文别名即零代码获得中文命令输入**，英文别名保留在别名列表里做兜底。房间/物品/任务参数同理。
- 解析器不吃 tr() 的参数（硬编码等值比较），只能改代码层，见 §6 的安全边界。
- Godot 4.7 的 LineEdit 原生支持中文 IME（引擎层 WM_CHAR/IME 处理），无需项目设置或代码；唯一硬条件是有 CJK 字形的字体。
- **切词按半角空格**：命令解析与补全以 ASCII 空格分词，全角空格（U+3000）会导致解析/补全失效——提示文本与文档里的命令示例勿用全角空格；必要时代码侧做归一化。补全显示还有别名长度阈值（如 `length()>1` 过滤），单字中文别名可匹配但不进补全列表。
- 提示一致性修订方向：**中文别名为主 + 原英文括注**（如「查看 `[target]`（LOOK/EXAMINE）」），既不破坏逗号别名解析，又保留英文兜底。

## 5. 字体

- 包内无字体时，默认主题经 `allow_system_fallback` 回退系统 CJK 字体，Windows 上无豆腐块——**开发期可用，发布级不可依赖**（目标机器字体环境不可控）。
- 发布级自带字体：选可再分发许可（OFL 等）字源，子集化（GB2312 全集 + ASCII + CJK 标点 + 全角 + 制表/几何符号）+ 可变轴静态实例化（prepare_fonts）；内嵌 PCK 零余量时扩 PE 段（pck_tool `--grow`）已验证可启动。
- **子集缺字优先「换译淘汰」而不是扩集**：缺字全项目仅个位数出现时，换常用同义字（换入字须已在子集 cmap 内）→ 全量复扫 0 残留，零字体工程。缺字多或落在 UI 高频件时再评估扩集。
- 覆盖复核直读包内 RSCC `.fontdata` 的 `data` 属性（== 源 .ttf 逐字节）取 cmap，与终版全量中文码点集比对（控制符 Cc/Cf 白名单单列），报告 0 缺口才算闭环（check_font_coverage）。
- **字体入包最小集只有两项**：`fonts/<name>.ttf.import` + `.godot/imported/<name>.fontdata`；源 `.ttf` 与 `.remap` 不随包——运行时由 ResourceFormatImporter 读 `.import` 的 `[remap] path` 转发（与包内既有导入资源同布局）。挂接经 `project.binary` 的 `gui/theme/custom_font`（ecfg_edit 写入，未改动记录原样搬运保持最小差分）。
- **许可合规**：补丁 exe 内只有 `.fontdata` 二进制、不含任何许可文本——按 OFL 发布必须随附 OFL 1.1 正文 + 版权/归属声明；「免费商用」不等于可再分发（逐字源核对）；Windows 系统字体（`C:\Windows\Fonts`）许可仅授予本机使用，不可再分发，只能当本地实验夹具。

## 6. 代码层补丁（C-lite）

- **GDRE 反编译 → 改 .gd → 回编 .gdc 双向可用**：回编产物与原件 token 流区逐字节相同，差异仅行号列元数据（TOKENIZER_VERSION、常量/标识符计数全等）。GDRE 字节码版本按 .gdc 头 tokenizer_version 选（如 101 → 4.5.0-stable）；命令行须在 cmd.exe 下调用、不能通配符展开。
- C-lite 边界 = **只改文案与常量池字符串**；改逻辑/新增符号超出已验证范围。
- 常量池同索引替换（gdc_replace_strings）幂等可复跑；加 file glob 作用域可只改单文件，范围外保留项记入报告。
- **输入参数中文化的安全边界**：只对整串等值/字典键匹配安全（`RECIPES.has()`、`target == "me"`）；`contains(...)` 子串匹配**勿动**——既破坏英文兜底，且同一常量常被多路径复用。
- **替换/普查类工具的映射键是「tree 现值」**（old_zh），不是原包英文原值：多轮修订后 tree 已是中文，普查源若直接用未修订的原包，会把整批已改项误判「未改/缺失」。任何「还差哪些没改」的审计都必须以当前 tree 为基准。
- 子串匹配还有一个反方向地雷：`tr(role).contains(query)` 这类匹配在角色词中文化后会误命中（玩家显示名「副舰长」被查询词「舰长」抢先命中）——修法是「精确优先」两段匹配（先 key/role/tr(role)/tr(character_name) 精确相等，再回落子串）。

## 7. 「展示文本当钥匙」模式类（静默断链，最高危）

把显示文本翻成中文后，凡把显示串**再加工成程序钥匙**的代码路径全部静默失效，无任何报错：

1. 拼标识：`"talk_" + name`、`"affinity_" + name` 拼 ink 节点/变量名；
2. 当映射表键：以英文姓名/显示名为键的字典（含 `match name:`——与字典键同族）；
3. 等值/子串比较：`character_name == "..."`、`has(name)`；
4. 文本手术：对显示串做 `replace`/`trim_prefix` 反推标识；
5. split 取片段当 id（如按空格取英文姓氏）。

外加 gd↔ink 边界契约：ink 外部函数传英文名而 gd 以中文为键、gd 写中文名进变量而 ink 用英文比较——**gd 侧扫描看不到这族，ink 侧反向核对不可省**。

- 修法不是逐处打补丁：**一处定义唯一「显示名 ↔ 英文内部 id」映射 + 派生助手**（放有 `class_name` 的核心 Resource，静态调用免实例接线），所有派生/查表/身份判据统一过映射。
- 固化为可重跑静态审计（audit_string_keys：C1 动态拼标识 / C2 显示字面量比较含 match / C3 文本手术 / C4 名字片段当键 / C5 gd↔ink 标识契约闭合），迁移后 `fix` 必须归零；判定三档（修/良性/观察）逐条留痕。配置块（名表、前缀族、契约登记）是逐项目数据，按目标项目反编译产物重校准。
- 良性反例：双向 tr() 模糊匹配（同时对原文与译文做 contains）是有意的兜底，不判待修。

**字节码项目变体（无源码、只能二进制替换，2026-10-20 自 SampleGodot44 回流）**：拿不到工程源码、改不了代码路径时，§7 的修法退化为「**同一英文串在所有查找面全站一致替换**」——任何一面残留英文即键面错位（运行时已翻中文键查英文注册表 → 查空即崩，无报错）。查找面有四层，缺一即埋雷：① gdc 常量池（注册表与匹配逻辑）；② `.scn` `_bundled` 属性池值；③ `.scn` **内部资源记录**（`[Resource] name` 如内嵌 BuffRes、`[AnimationLibrary] _data` 字典键、`[Animation] resource_name`）——语料抽取只盯 ② 必漏 ③；④ `[Animation] tracks/N/keys` 字符串值可能是 0 秒给 Label.text 赋值的**显示串**（如 GAME OVER）。白名单反例：资源类型提示/类名常量（如 `ResourceLoader.load(PATH, "Stats")` 的 `"Stats"`）**不可翻**，翻则坏档。执行判据：以翻译映射表为准绳做**双向残留扫描**（映射内英文串在四面任一残留即失败），落成打包前强制闸门（参考实现 `codex/sample-godot-44` 分支 `tools/consistency_check.py`，三轮实机热修后全绿）。

## 8. CJK 排版（照抄英文标点习惯是错的）

- **碎片拼接首尾空格**：英文靠空格分词，`"You've still got " + {var} + " outstanding."` 这类片段机翻常保留首尾空格，中文成品句出现可见空隙。判据按**运行时数组邻接**（前一项 `/ev` = 紧跟变量插值、后一项 `ev` = 紧随变量插值），不按字符串形状猜；必须逐条**重组验证**（按 path 把容器分支拼成成品句）。相邻变量全为中文取值时才可一律去空格；纯 `" "` 分隔件（非变量邻接）不动。
- **人名前缀式闲聊**：代码恒带 `NAME:` 前缀时，英文前缀=姓、正文=名不冲突，中文全名×2 穿帮。判据 = 正文以 `{first_name}`/`{name}` 开头；正文中段署名不动。
- **枚举连接符**：`", ".join(...) + " and "` 这类硬编码英文标点换「、/ 和」（两名「A 和 B」/多名「A、B 和 C」）。
- **CJK 折行模式**：英文靠空格分词折行（引擎默认 `AUTOWRAP_WORD_SMART`，实测 RichTextLabel 默认=3、Label 默认=0），中文无空格可断，成品出现「短行+顶格行」交替——正文类控件须显式设 `AUTOWRAP_ARBITRARY`（C-lite 常量池即可改）。
- 工具：audit_ink_spaces（审计 + 修订行生成 + 重组验证三用，可重跑）；风格指南 errata 同步固化。

## 9. 多 agent 机翻纪律

- 术语表 + 风格指南先行，再分批并行（本作 10 批）。
- **机械校验 > 人工抽查**：占位符守恒、BBCode 标签守恒、首尾空格、id 守恒，全部脚本化出报告。
- 同一输出文件可能被失败重试的同名 agent 双写——**验收按内容裁定，不按交付顺序**。

## 10. 验证与取证

- **实机逐屏识图查漏不可替代**：静态盘点漏掉过显示层拼接洞（`DK-` 甲板前缀、房间 id 未 tr），只有逐屏看才发现。
- **门禁不可达文本的渲染直证**：被 demo 门禁/后期条件挡住的剧情句，把整句**原样输入终端看日志回显**即可直证整句字形渲染，无需造前置游戏状态。无代码引用的「死键」同理走回显口径（打包值==表值由自校验保证）。
- **取证截图**：PrintWindow + PostMessage 不抢焦点；`PW_RENDERFULLCONTENT` 只出客户区；屏幕抓屏在桌面被其它全屏程序遮挡时拿到的是别人的画面。非客户区（窗口标题栏）改用窗口尺寸 DC + `PrintWindow(hwnd, dc, 0)` 出整窗帧（DWM 渲染真实标题栏；Godot 不处理 WM_PRINT，该帧客户区是占位填充），客户区同刻另存 `PW_RENDERFULLCONTENT` 件，两件并列陈述、不做像素合成，并以 `GetWindowTextW` 断言标题字符串。
- 保存/触发类验收先读门禁（如「保存」要求身处特定房间），否则试跑会误判为功能失效。
- 修订流水线（apply_revise）以 old 值断言幂等，**整表重跑第二次必然停手**；后续单条修订的正确姿势 = 主修订表追加 1 行留档 + 另建只含该行的 `--corpus` 目录跑 `--step csv`，并按需 `--no-extra-help-title`（默认附加项会对已改键断言旧值而中断）。
- **自校验必须从补丁 exe 内部回读**（重解包内 .translation/.fontdata/ink 与 tree 逐项比对），不是只对中间产物点头；每轮重建出一份自校验报告，逐里程碑累积断言组。
- **冒烟前置纪律**：先备份再动用户态——`settings.cfg`（固定 `fullscreen=false`）与存档先备份、收尾还原；首屏无障碍提示框会吞掉开场投键（`accessibility_asked` 是否保留决定有无该框，投键序列必须与框的实际存在性匹配，否则按键混入输入行把「继续」判无效）；失败试跑轮的截图移入 `_invalid_*` 目录、不算证据。
- **存档 output_log 是文本级证据**：本作把会话日志回写进存档 JSON，可逐字节比对——对 CRT 扫描线/特效截图是决定性辅证（精确比对，不依赖 OCR 识图）；验收截图无法逐字确认的场合优先找这类文本面。
- **「游戏内生效」用判定链证明，不靠肉眼一张图**：① 反编译全量检索确认游戏代码无字体族覆盖（UI 全走默认主题）；② headless MainLoop 探针读 `ThemeDB` 默认字体名 + 逐字符 advance（等宽判定 ASCII:汉字=1:2）；③ **单一变量对照构建**——同 tree 仅删一个 ECFG 键 repack 出对照 exe，两包目录逐条 md5 比对确认唯一变量，同屏像素 MAD 对比（对照自测噪声≈0，注入 vs 对照差异全落在文字行）。该键是画面唯一变量 ⇒ 生效成立。

## 11. 已知边界与反例

- 本文 PCK/GDSC/ECFG/smaz 细节实证于 Godot 4.7.2 官方模板；其它版本/加密包/overlay 形态须重新勘察。**已知版本差**：Godot 4.4.x `.gdc` TOKENIZER_VERSION=100 的 token buffer 头部为 **5 个 u32**（多一个 UNUSED=0 字段，数据在偏移 20），共享 `godot_res.decode_gdc` 按 4 字段解码会整体错位——需 v100 修正版解码（参考 `codex/sample-godot-44` 分支 `tools/run_gdc_tools.py`/`consistency_check.py` 内联实现；标识符按 0xB6 异或解码不变）。standalone PCK（exe 外置 .pck，fmt_ver=2）解包/重建链在 SampleGodot44 实测 no-op 逐字节一致（`tools/repack_pck.py`）。
- tr() 别名输入适配只适用于解析器走 tr() 的游戏；硬编码比较/正则解析另判。
- 换译淘汰只在「缺字少且换入字已在 cmap」时占优。
- 双向 tr() 模糊匹配是良性兜底，审计勿误杀（§7）。

## 12. 证据指针

- 项目经验日志（7 段「值得共享」全文）：`codex/sample-godot-47` 分支 `SampleGodot47 Terminal Panic/workflow/EXPERIENCE_LOG.md`
- 勘察与格式：`…/docs/S1_RECON_20261010.md`（PCK/PE 布局、产线清单、风险）、`…/docs/S2_EXTRACTION_NOTES.md`、`…/docs/S2_EXPERIMENT_REPORT.md`、`…/docs/S2_HARDCODED_NOTES.md`
- 输入适配与装配：`…/docs/S3_INPUT_ADAPTATION.md`、`…/docs/S3_ASSEMBLY_NOTES.md`、`…/docs/S3_SMOKE_REPORT.md`、`…/docs/S3_STYLE_GUIDE_ZH.md`
- 构建/修洞/排版：`…/docs/S4_BUILD_REPORT.md`（§S4.1 字体、§S4.2 修订与取证、§S4.4 展示文本当钥匙、§S4.5 CJK 排版）、`…/docs/FONTS.md`
- SampleGodot44（Godot 4.4.1 零本地化设施、字节码替换路线，2026-10-19/20 回流）：`codex/sample-godot-44` 分支 `SampleGodot44/workflow/EXPERIENCE_LOG.md`（4 段「值得共享」）、`…/notes/RECON_20261019.md`（勘察）、`…/notes/M0_VERIFICATION_20261019.md`（二进制字符串格式/替换产线/字体注入）、`…/notes/M2_HOTFIX_20261020.md`（名称键四层查找面三轮热修 + 一致性闸门）、`…/notes/FONT_CANDIDATES_20261019.md`（CJK 字体实机对比）
- 关联 workflow events：WEV-20261010-godot-embedded-pck-pipeline / WEV-20261010-godot-input-adaptation-and-mt / WEV-20261010-gdre-recompile-clite-patching / WEV-20261010-font-subset-charfix / WEV-20261010-revise-pipeline-and-evidence / WEV-20261011-cjk-punctuation-ink / WEV-20261011-display-string-as-key（均 game-framework-zero）；WEV-20261019-scn-binary-string-format / WEV-20261019-cjk-font-checklist / WEV-20261020-name-key-consistency-gate（均 game-die-for-the-lich）
