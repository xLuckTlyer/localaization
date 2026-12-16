# Unity（Mono）汉化规则与风险参考

核对日期：2026-10-15

本文件整理 Unity 游戏（实证：Unity 2019.4.40f1 + TextMeshPro 2.1、Mono 脚本后端、BepInEx 运行时插件路线）中文化补丁制作中的工程规则，并附 SampleUnity2019 工作流（2026-10）中的实证结论。它是通用参考；具体项目仍以各游戏目录 README、勘察/实验报告和用户决策为准。

项目侧完整证据在 `codex/sample-unity-2019` 分支 `SampleUnity2019/docs/` 与 `SampleUnity2019/workflow/EXPERIENCE_LOG.md`（10 段「值得共享」），本文只引结论与仓库相对路径，不复制任何游戏原文/译文。各节末注明来源。

## 1. TMP CJK 字体注入全攻略

### 1.1 OS 动态字体路线必然失败（先证伪，别再试）

- 在 Unity 2019.4.40f1 + TMP 2.1 的 Mono 游戏里，`Font.CreateDynamicFontFromOSFont(...)` + `TMP_FontAsset.CreateFontAsset(...)` 这条路**必然失败**，报 `Unable to load font face … Make sure "Include Font Data" is enabled`。
- 根因（Mono.Cecil 反编译证实）：TMP 2.1 的 `TryAddCharacterInternal` 每次取字形都会调 `FontEngine.LoadFontFace(sourceFontFile, pointSize)`，该重载要求 `UnityEngine.Font` 携带**真实字体数据**；OS 动态字体没有字体数据 → 换任何系统字体都同样失败。
- 因此排查方向不是「换字体」，而是**绕过 `UnityEngine.Font`**。

### 1.2 可行路线：直读字体文件 + 反射建静态 SDF 资产

1. `FontEngine.LoadFontFace(<ttf/ttc 绝对路径>, size, 0)` 直接加载字体文件 face（不经过 `Font`）。
2. 逐字 `FontEngine.TryGetGlyphIndex` 取字形索引，**反射**调 internal 的 `FontEngine.TryAddGlyphToTexture` 把 SDF 渲进**自建 Alpha8 图集**。
3. `ScriptableObject.CreateInstance<TMP_FontAsset>()` + 反射灌入 `faceInfo`/`glyph`/`character`/`lookup`/`usedRect` 等字段，并把 `atlasPopulationMode` 设为 **Static**——只有 Static 才能让 TMP 不再回头去加载字体源（Dynamic 会重走 1.1 的死路）。
4. 材质：克隆游戏自带的 SDF Material，只换 `_MainTex` 为我方图集，描边/阴影等预设即沿用原厂观感。

### 1.3 字集必须显式包含通用标点平面

- 只框 CJK 统一表意文字区段（0x4E00–0x9FFF）会**静默丢弃**中文排版必需的 `— … · 「」` 等字符（落在 **0x2000–0x206F 通用标点区**），以及 `0x00B7`（间隔号），渲成缺字。
- 本作口径：**字集 = GB2312 一级字表（3755，通用规范汉字表一级超集）∪ 译文全集去重字 ∪ 通用标点/全角符号**，去重后 4002 字；2048² Alpha8 图集 4 张、48pt 采样可完整容纳（`missingOrFailed=0`）。
- 生成器与码位范围固化在 `tools/font-injection/gen_charset.py`；每轮改译文后重跑字集。

### 1.4 每字墨迹分辨率：图集参数应按「每字有效墨迹 px」定，不按「装得下」定

- 4015 字字集在 4×2048² 图集以 48pt 采样，**实机发糊**：每字有效墨迹仅约 32px，远低于笔画密集汉字的可读阈值。
- 修复参数：采样 **88pt** + padding **10（≥11% 采样）** + **3×4096²** 图集 → 每字墨迹 ≈88px（显存约 50MB Alpha8）后清晰。判据是「每字墨迹像素」而不是「图集总容量」。

### 1.5 材质「物理口径 vs 风格量」鉴别法（最高危，误判即自伤）

TMP 克隆材质上同时存在两类参数，**必须区别对待**：

| 类别 | 参数 | 口径 |
|---|---|---|
| 物理口径 | `_GradientScale`、`_TextureWidth`、`_TextureHeight` | 必须与**我方替换图集的真实尺寸/padding**一致，且所有材质同值；`_GradientScale == atlasPadding + 1`（TMP 运行时生效的图集 padding 直接来自材质，不是 font asset 的 `m_AtlasPadding`；两者不一致本身就让边缘发虚）。**只有这三项写入。** |
| 风格量 | `_ScaleRatioA`、`_FaceDilate`、`_Outline*` | 随原厂预设各异（越低越粗/带描边），是开发者调好的观感。**一律只读保留，绝不校准。** |

- **鉴别法**：同一属性在多个原厂材质上取值各异、且与替换图集口径无关 → 默认是风格量，**不动**；只有「所有材质本应一致」的量才做校准。
- **警示：三段式塌陷事故链**（把风格量当漂移去纠错的连锁自伤）——① 先把克隆材质 `_ScaleRatioA` 强改到预设上限（变细）→ 用户看到「先粗后细塌陷」；② 再加每帧钉死该值 → 「一开始就细」；③ 为补偿再加全局 `_FaceDilate` → 「其他字边框过粗」。三轮「修复」全部是在破坏原生正确状态。收敛后写入面只剩 1.5 表的三个物理参数，塌陷/过粗一并消失。
- 曾有一条「`_ScaleRatioA == pad/(pad+1)`，构建时必须显式写入」的结论是**错误**的，已被项目经验日志正式订正（`_ScaleRatioA` 是风格参数，与物理口径无关）。

### 1.6 挂载与运行时兜底（一次性改资产无效）

- **TMP 会按需克隆材质**：`TMP_MaterialManager` 有 6 个创建材质的工厂方法，每次给新文本克隆一份，副本还会按需重建 → 任何「一次性改资产/改一次材质」都不够。
- 正确做法：Harmony **postfix 钩住这 6 个工厂方法**，在材质创建瞬间钉住 1.5 表的物理参数 + 换 `_MainTex`；另加**运行时兜底**（定时扫描新出现的 font asset/material 并补齐）。
- **三层 fallback 挂载**：`TMP_Settings.fallbackFontAssets` + 默认资产的 `fallbackFontAssetTable` + 对场景内每个 `TMP_Text` 实际使用的 font asset 逐一加 fallback；并定时扫描新出现的 font asset。
- **必须覆盖整套字体资产**，不是换一个：本作是 `sitka-small SDF_*` 系列 6 个 + 1 个 UbuntuMono + TMP 默认 LiberationSans。
- 字体文件**回退链**：`msyhbd → msyh → Dengb → … → 系统 CJK 字体名匹配`；全失败只记日志、**不崩**（缺字体是降级而非致命）。

### 1.7 断言与操作纪律

- **缺字形告警是判定字体是否生效最省事的断言源**：游戏日志会逐字打印「缺字形」记录（`was not found in the [<asset>] font asset … replaced by \u25A1`），生效判据 = 实机 Player.log 该类告警为 0 + 关键界面 OCR/截图可读。
- **改 BepInEx 插件前必须先关游戏**：游戏运行时 memory-map 了 `BepInEx\plugins\*.dll`，重编译会撞 `CS0016`（无法写入输出文件）。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/docs/M0_VERIFICATION_20261013.md`（§3）；`SampleUnity2019/docs/M2_FONT_INGAME_20261013.md`；`SampleUnity2019/docs/M2_UI_ASSEMBLY_20261013.md`（§11–§18）；`SampleUnity2019/tools/font-injection/SampleUnityCJK.cs`、`SampleUnity2019/tools/font-injection/gen_charset.py`；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。

## 2. UnityPy 读写 Unity 2019.4 序列化资产：typetree 双坑与往返可行性

用 UnityPy 读写 Unity 2019.4 的 level/sharedassets 等序列化资产时有两个已知坑：

- **原生 boost 读取器 + 生成 typetree 会让 PPtr 整体偏移 3 字节**。修法：读取时 `read_typetree_boost=None`（退出 boost 路径），并给 `m_Enabled` 补 `kAlignBytes` 对齐字节。
- **TypeTreeGeneratorAPI 会把 `List<string>` 误生成 `string`**（本作 25 个对象因此读取失败，含 9 个房间 SO）。修法：以「**裸字符串扫描 + 字节偏移**」兜底解析这类对象的字符串列表，不依赖生成 typetree。

正面结论（活动面）：**资产改写路线本身可靠**——读→写 32/32 对象逐字节一致；单改一个文本字段重打包后只有目标对象变化、原本不可读的对象逐字节不变，游戏可重载读出。据此，「原地改资产 + 重打包」可以只按最小差分交付，不必担心连带破坏。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/docs/M1_SCENE_UI_20261013.md`（§5）；`SampleUnity2019/tools/sceneui/10_dump_assets.py`、`SampleUnity2019/tools/sceneui/40_roundtrip_test.py`；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。

## 3. 全屏独占 UI 自动化：失焦即暂停，交互必须压进单一脚本进程

- **失焦即暂停**：Unity 玩家在**全屏独占**模式下，脚本一结束游戏就丢焦点 → 帧不再推进、日志不再增长、面板动画卡住；下一次点击落在暂停的画面上，看起来「点击无效」。
- 可靠做法：把「**抢前台 → 截图/OCR 定位 → 点击 → 等待 → 再抢前台 → 截图**」压进**同一个脚本进程内完成**，不跨脚本接力；`focuswatch`（前台窗口 + 日志字节/秒采样）用于确认游戏是否在推进。
- **启动参数可能被存档覆盖**：`-screen-fullscreen 0 -screen-width …` 这类启动参数会被游戏内存档设置覆盖（本作强制按存档设置 2560×1600 全屏，`SetWindowPos` 被引擎每帧驳回）→ 想窗口化只能改游戏内设置，不要指望去改启动参数。
- **截图/点击必须 DPI-aware**，否则得到的是缩放坐标系下的**假热区**。
- **无视觉能力时的替代**：WinRT OCR（行 + 像素 bbox）+ ASCII 亮度图代替「看图」；并以**逐条渲染文本日志**（本作 `Player.log` 打印面板名/卡牌标题/教程步骤）作为主断言源——文本面断言比 OCR 稳得多。
- **PrintWindow(PW_RENDERFULLCONTENT)** 抓被遮挡窗口的内容：与遮挡/前台无关，直接取窗口自身内容；桌面抓屏在全屏程序遮挡时拿到的是别人的画面。
- **PowerShell 5.1 把无 BOM 的 UTF-8 `.ps1` 按 ANSI 解码**（含中文的脚本会被解错）→ **随包分发**或含中文注释/字面量的 `.ps1` 必须存 UTF-8 **with BOM**（或退化为纯 ASCII 注释，见 `Test-GitSafety.ps1` 的同类修复）。
- 本机环境适配：目标机可能没有 `Get-FileHash`，哈希校验走 .NET `SHA256` 自实现（`tools/m0/hash.ps1`）。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/docs/M0_VERIFICATION_20261013.md`（§2.7、§4 C4/C13）；`SampleUnity2019/tools/m0/launch2.ps1`、`clicktext.ps1`、`act2.ps1`、`probe.ps1`、`focuswatch.ps1`、`ocr.ps1`、`hash.ps1`；`SampleUnity2019/tools/release/20_smoke_run.ps1`（PrintWindow 抓窗口内容）；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。

## 4. 玩家可见串普查盲区：只扫场景资产会漏 DLL 硬编码串

- 只扫场景资产（level/sharedassets 的 UI 对象）做「玩家可见串」普查，会**漏掉 DLL `#US` 堆里的硬编码字符串**（本作首页菜单标题类文本即如此），成品出现中英混排。
- 正确判据：以 **IL `ldstr` 使用点**普查——按「字符串被哪个方法以何形态使用」判定玩家可见性（本作按 `CreateButton` 标签实参形态判定），并留档使用点清单（本作 448 行 `local/ui_zh/dll_menu_census.csv`），而不是只把 DLL 字符串按字形/长度粗筛。
- 配套工具形态：`dump_dll_ldstr`（IL 使用点 dump）+ `patch_dll_strings`（`#US` 堆原地替换）+ `verify_dll_strings`（读回断言），三者配对使用。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/docs/M2_UI_ASSEMBLY_20261013.md`（§11–§12）；`SampleUnity2019/tools/m0/55_dump_dll_ldstr.ps1`、`57_patch_dll_strings.ps1`；`SampleUnity2019/tools/locale/30_build_dll_menu_census.py`、`35_verify_dll_strings.py`；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。

## 5. 「零本体」补丁打包形态

补丁**不含游戏本体**的可复用形态（四件套）：

1. **二进制改动一律走 xdelta3 差分**：官方 GPL-2 release（3.0.11），README 注明来源与许可；本作 9 个 Unity 二进制差分合计仅 0.14 MB，**补丁零原版字节**。
2. **散装文件直接覆盖**：外置 YAML 译文、替换图片等按相对路径覆盖。
3. **BepInEx 运行时新增**：MIT 许可可分发，作为「新增文件」而不是改动原文件。
4. **全量 manifest 哈希清单驱动安装器**：
   - 原版文件哈希不符即**中止且零改动**（防游戏更新后打坏，也天然拒绝重复安装）；
   - 改动前**全量备份**；
   - **卸载器对称还原**（按 manifest 反演）。

**冒烟双门禁**（两道都要过才算包可用）：① 纯净副本打完包后与参考副本**全树哈希一致**（验证「零原版字节 + 只新增/替换预期文件」）；② **实机启动目视**（首屏可读、无缺字形、无崩溃）。

构建器 `tools/release/10_build_patch.py` 可复跑，`20_smoke_run.ps1` 做实机冒烟与窗口抓图。随包分发的 `.ps1` 必须带 BOM（见 §3）。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/docs/M2_UI_ASSEMBLY_20261013.md`（§19）；`SampleUnity2019/tools/release/10_build_patch.py`、`20_smoke_run.ps1`、`install.ps1`、`uninstall.ps1`、`README.txt`；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。

## 6. 产线方法论两条

### 6.1 机翻门禁的四类缺陷与「独立第二道门」

子 Agent 机翻产线（prompt 包注入术语切片 + 角色声音卡、QA 门禁逐包验收）在真实负载下连曝四类门禁缺陷，**每一类都是被不同机制抓到的**：

| # | 缺陷 | 发现机制 | 修复口径 |
|---|---|---|---|
| ① | 术语表**括号内容**被切成假别名（`X(Locked)` → 把括注当别名） | 抽样轮校审 | 括号内容不入别名 |
| ② | **大小写不敏感**匹配把小写普通词判成房间/角色硬术语，工人为过门禁被迫塞词、扭曲译文 | 全量轮**工人上报** | 大写开头别名按大小写敏感匹配 |
| ③ | 主译**子串**要求误伤修饰形态（全名/机构后缀被逼成别扭形态） | 同上 | 机构/称谓后缀接受 ≥2 字词干（主译前缀命中即可） |
| ④ | Python `Counter` 遍历只产**键**导致标记计数恒为 1，`<BR>` 2→1 丢失漏过主门禁 | 下游转换器的**独立实现**结构 QA | 计数取 Counter **值**，不求键数 |

方法论教训（可泛化）：

- **质检门禁自身必须在真实负载下验证**——缺陷注入自测只覆盖你想到的情形。
- **永远保留一道独立实现的下游门禁**（不同代码路径复算同一不变量），主门禁与它不共享实现。
- **给工人留「上报疑似门禁误伤」的正式汇报通道**：被门禁逼出的扭曲段只能靠「同形词扫描 + 工人汇报」枚举后人工回改，**门禁自身无法回溯发现**。

### 6.2 子 Agent 上下文被供应商内容审查击毙后的「磁盘交接收官」

- 子 Agent 深度分析游戏文本/反编译代码时，累积上下文可能触发上游输入审查（如 `400 data_inspection_failed`），且**唤醒重试会反复失败**（同一份上下文每次唤醒都被重检）。
- 有效恢复 = **放弃复活原会话**，派全新收官 Agent 只读**磁盘产物**续跑——前提是工人全程**纪律性落盘**（反编译源码/工具/日志/证据/备份都在盘上；本作收官者 13 分钟即完成报告与恢复）。
- 调度侧纪律：**唤醒失败两次即切换磁盘交接**，不再重试；给高风险内容任务的工人预先下「持续落盘」要求。

### 6.3 变种：子 Agent 模型配额耗尽（429）的角色切换恢复（2026-10-22 SampleUnity2022 实证）

- 批量翻译中子 Agent 默认模型（token-plan 月度配额）返回 `429 insufficient_quota`，重置周期以**月**计，等待不可行。
- `task` 工具的 `model` 参数仅 seance 代理接受；可行切换路径 = 改 `cfg://modelRoles` 的 `task` 角色到有额度的模型（会话级即可），**杀掉在跑工人按新角色整体重派**（派生 ID 带 `-2` 后缀）。
- 中断批次衔接：部分写入的输出文件**先过 QA 门验证完整性**（本例 2 个"失败"工人的文件实际完整可用）；缺译部分按 uid 差集生成 `<批名>b` 续译批，合流时零冲突。
- 配额报错会先到、工人死亡滞后：看到 429 应立即停止派新工，等全部在跑工人落定再盘点。

来源：SampleUnity2019 项目（2026-10）。证据：`SampleUnity2019/tools/mt/qa_check.py`、`SampleUnity2019/tools/mt/mt_common.py`（`_split_aliases`/`text_has_alias`）；`SampleUnity2019/docs/S2_GLOSSARY_SEED_ZH.md`（§10 回冲裁决）；`SampleUnity2019/docs/M1_LOCALE_HOOK_20261013.md`（磁盘交接收官产物）；`SampleUnity2019/workflow/EXPERIENCE_LOG.md`。§6.3 来源：SampleUnity2022 项目（2026-10-22），证据：`codex/sample-unity-2022` 分支 `SampleUnity2022/state/run_state.md`、`SampleUnity2022/workflow/EXPERIENCE_LOG.md`。

## 7. 变体：legacy Font + Addressables StringTable 直替路线（Unity 2022.3，SampleUnity2022 实证）

- **legacy `UnityEngine.Font`（非 TMP）换字**：游戏 UI 若用 legacy Font（动态栅格化），替换 `resources.assets` 中字体资产的字体数据为可再分发 CJK 字体（SampleUnity2022 实证 ChillRoundM/Zen Maru Gothic，SIL OFL 1.1）即全 CJK 覆盖，**不需要 §1 的 TMP SDF 图集路线**。判据：勘察时 `resources.assets` 里 Font 对象数量为个位数、无 TMP_FontAsset。
- **Addressables 本地化 bundle 直替**：`StreamingAssets/aa/catalog.json` 对本地 bundle **不校验内容哈希**，同名文件（`localization-string-tables-english(en)_assets_all.bundle`）整体替换即生效，catalog/settings/link.xml 均不必动。
- **提取/回写**：UnityPy 直读未压缩 UnityFS；StringTable = MonoBehaviour typetree，键 = `m_Name`(表名) + `m_TableData[].m_Id`(int64)，译文写 `m_Localized`；key 名在 SharedTableData 资产。UnityPy 保存产物被运行时接受（文件体积会变大，属正常序列化差异）。
- **QA 门禁形态**（多重集合比对，可泛化）：SmartFormat `{...}`、Yarn `[...]`、Febucci/TMP `<...>`、`<br>` 数、`\n` 数五项；两个已证豁免：① Yarn 标记内引号属性值是显示文案（如 `[select m="him" f="her"/]` 代词），剥离引号值后比对结构；② 按键名/纯格式串（`Caps Lock`、`{0} {1}`）允许无中文/与原文相同。
- 参考实现（项目适配器，可拷贝改造）：`codex/sample-unity-2022` 分支 `SampleUnity2022/tools/`（extract_tables/make_batches/qa_lint/writeback_bundle 四件套）。

## 8. 已知边界与反例

- 本文 TMP/UnityPy/BepInEx 细节实证于 Unity 2019.4.40f1 + TMP 2.1 + Mono；其它 Unity 版本、IL2CPP 后端、加密资产包须重新勘察（TMP 版本差异会改变 §1 的 internal 方法与工厂方法集合）。
- §1.5 的鉴别法只对「同属性在原厂材质间取值各异」的情况成立；若某属性在所有原厂材质上一致，它可能是物理量，须用图集口径复核后再决定是否写入。
- §4 的 IL `ldstr` 使用点判据是逐项目数据（判定形态绑定具体工厂方法），复用时须按目标项目重校准。
- §6.1 的「独立第二道门」不能替代人工回改：它只能抓结构性不变量（标记/计数/占位符），抓不到语义扭曲。

## 9. 证据指针

- 项目经验日志（10 段「值得共享」全文）：`codex/sample-unity-2019` 分支 `SampleUnity2019/workflow/EXPERIENCE_LOG.md`
- 勘察与环境：`SampleUnity2019/docs/S1_RECON_20261012.md`、`SampleUnity2019/docs/M0_VERIFICATION_20261013.md`
- 资产/场景与 DLL：`SampleUnity2019/docs/M1_SCENE_UI_20261013.md`、`SampleUnity2019/docs/M1_IMAGE_CENSUS_20261013.md`、`SampleUnity2019/docs/M2_UI_ASSEMBLY_20261013.md`
- 字体：`SampleUnity2019/docs/M2_FONT_INGAME_20261013.md`、`SampleUnity2019/tools/font-injection/`
- 翻译产线与 ParaTranz：`SampleUnity2019/docs/S2_GLOSSARY_SEED_ZH.md`、`SampleUnity2019/docs/M2_MT_PLAN_20261013.md`、`SampleUnity2019/docs/M2_PZ_IMPORT_20261013.md`、`SampleUnity2019/tools/mt/`、`SampleUnity2019/tools/pz/`
- 打包与发布：`SampleUnity2019/docs/M2_UI_ASSEMBLY_20261013.md`（§19）、`SampleUnity2019/tools/release/`
- 生图通道：`SampleUnity2019/tools/imagegen/README.md`、`SampleUnity2019/tools/imagegen/sub2api_client.py`
- 关联 workflow events：WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change / WEV-example-unity-shared-change（均 game-sample-unity-2019）