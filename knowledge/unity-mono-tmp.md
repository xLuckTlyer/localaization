# Unity Mono：从可见文本到 TMP 字形

先选可复现菜单与密集中文，追清生成方法、控件与字体，单点验证后再扩量。以下反射接口以 Unity 2019.4 + TMP 2.1 为例；换版重核签名，IL2CPP 不适用 Mono 方式。

## 1. 场景翻完，菜单还夹着原文

- **适用条件**：场景、共享资产或语言表里找不到可见标题、按钮或提示。
- **已知死路**：只扫资产/关键字会漏 C# 运行时覆写（静态文本已译仍被 `set_text(...)` 顶掉）；只勾部分字面量漏公共弹窗/选项入口的其他调用方或残留死日志项；按长度筛 `#US` 堆混入资源名与键；ASCII 清洗正则（`[^a-zA-Z0-9 .-]`）用于存档/角色名会剥空中文致重名互覆（须按调用方定向处置，勿全局放宽）。
- **造轮子做法**：S5 前跑 [scan_mono_il.py](../tools/unity/scan_mono_il.py) `scan`（配 `--loc-method` / `--loc-keys-file` / `--scene-census`）对 `Assembly-CSharp.dll` 全类型（含嵌套类、协程、Lambda）做 `ldstr`→UI 汇点污点扫描与 100% 会计核平，用 `callers` 查清公共入口全部上游，用 `disasm` 核对 IL（见[说明](../tools/unity/README.md)）。分列序列化字段、语言表与 `ldstr`，共用串只改显示端。
- **通关断言**：可见文本可回溯写入点；读回目标参数为译文，资源名、逻辑键与日志不变；重开菜单标题和动态按钮均正常显示。

## 2. UnityPy 读出的引用或列表错位

- **适用条件**：Unity 2019.4 类型树致 `PPtr` 偏移或部分 `MonoBehaviour` 解码失败。
- **已知死路**：快速读取器漏 `m_Enabled` 对齐会错 3 字节；生成器可能把 `List<string>` 写成单个 `string`，强存破坏邻项。
- **造轮子做法**：先只读定位：试 `read_typetree_boost=None` 并给 `m_Enabled` 补 `kAlignBytes`；按对象边界、长度和偏移核对列表，裸串只作候选，结构不明原样保留，先无改往返再单改字段。
- **通关断言**：无改往返逐对象字节一致；单改仅目标变化、未解析对象不变；重载后目标值、引用和邻项正确。

## 3. 本地 StringTable 与旧版动态字体

- **适用条件**：Addressables 本地 UnityFS 包，或界面走 `UnityEngine.Font` 动态栅格化（两项独立判断）。
- **已知死路**：按文本或下标作键会错行；旧版 Font 无需 TMP 图集；他作同名替包不代表本作免校验。
- **造轮子做法**：按 `(m_Name, m_TableData[].m_Id)` 定位（保 int64 精度），从 `SharedTableData` 取键名，只写 `m_Localized`；核清目录、缓存与校验策略再替包。旧版 Font 控件替换为合规中文字源，混用 TMP 面板另查下节。
- **通关断言**：表名、ID 与非目标语言不变，重启取到预期译文；旧版与 TMP 控件分验。

## 4. TMP 报无法加载字体面

- **适用条件**：`Font.CreateDynamicFontFromOSFont` 交 TMP 报 `Unable to load font face`。
- **已知死路**：动态加字走 `FontEngine.LoadFontFace(sourceFontFile, pointSize)`，系统 Font 缺内嵌数据，换名或建图后设 Dynamic 仍失效。
- **造轮子做法**：直调 `FontEngine.LoadFontFace(path, size, faceIndex)`（核 TTC 面号），逐码点 `TryGetGlyphIndex` 并反射 `TryAddGlyphToTexture` 写 Alpha8 SDF；用 `ScriptableObject.CreateInstance<TMP_FontAsset>()` 建资产填 faceInfo、字形/字符/查找表、页索引与已用矩形，设 `atlasPopulationMode = Static`，分报缺字与页满。
- **通关断言**：目标码点均可查到有效字形、页与矩形，跨页不再动态加载；字源失效记因并保留原路径，不以降级当作通过。

## 5. 汉字装得下，标点缺失或笔画发糊

- **适用条件**：图集生成成功，但破折号/引号变方框，或小字号密集笔画粘连。
- **已知死路**：只取 `U+4E00–U+9FFF` 漏符号；只看单页字数看不出真实墨迹像素。
- **造轮子做法**：取 GB2312 一级 3755 字、终版译文码点、`U+2000–U+206F`、`U+00B7`、含「」的 CJK 标点与全角符号并集，每轮改译重算。按实际字形矩形与字号试排（如 88 pt、padding 10、3×4096² Alpha8，基础纹理 `48 MiB`），依实测墨迹与预算调整。
- **通关断言**：`missingOrFailed = 0`，`— … · 「」` 与生僻字可见；最小字号与多档缩放下验密笔画、描边与裁切。

## 6. 材质克隆后字重变化、边缘发虚

- **适用条件**：换 SDF 图集后切面板、换预设或重建文本时字重突变或发糊。
- **已知死路**：只改 `m_AtlasPadding` 不保证材质一致；统一或每帧强写字重/描边会抹掉控件差异。
- **造轮子做法**：克隆原材质将 `_MainTex` 指对应页，数值只校准下表三项（留边取真实值），保留 `_ScaleRatioA`、`_FaceDilate`、`_Outline*` 与阴影；未知参数先比原厂多预设。

  | 材质属性 | 写入值 |
  | --- | --- |
  | `_GradientScale` | `atlasPadding + 1`（如 padding=10 写 11） |
  | `_TextureWidth` / `_TextureHeight` | 当前页实际像素宽 / 高 |

- **通关断言**：逐页核对原克隆与副本，纹理、尺寸、留边相符且原风格保留，切面板与缩放不再突变。

## 7. 进入下一场景又缺字

- **适用条件**：部分场景、延迟创建的 `TMP_Text` 或备用字体漏用新字形。
- **已知死路**：默认字体挂一次回退覆盖不了专用字体与运行时生成材质。
- **造轮子做法**：在 `TMP_Settings.fallbackFontAssets`、默认资产 `fallbackFontAssetTable` 与各控件实有字体上去重挂载并防环；按版本枚举 `TMP_MaterialManager` 材质工厂（TMP 2.1 核 6 处），Harmony postfix 仅处理目标图集返回材质；定期补查新资产，换插件前退出游戏。
- **通关断言**：冷启动、跨场景与开关弹窗后，`Player.log` 缺字/方框告警为零，拉丁样式未误换。
- **内置多套 CJK 回退顺位（TC 压 SC）与 Unity 2021+ 外部字体/贴图**：内置 `NotoSansSC`/`NotoSansTC` 时查 `fallbackFontAssets`/`fallbackFontAssetTable` 顺位，TC 压 SC 会致标点居中浮高，可由插件将 SC 置 TC 前、对动态 TC 调 `ClearFontAssetData(true)` 并刷新活动 `TMP_Text`。Unity 2021+ 可用 `TMP_FontAsset.CreateFontAsset(new Font(ttfPath), ...)` 动态载入开源 `.ttf`（Regular + Medium，拉丁沿用主字体）并挂热键（如 `F8`）实机对比；重描边白字材质（`_OutlineWidth=0.30~0.44`）令外部动态字发灰发黑时，对齐采样并复用完整 `TextMeshPro/Distance Field` Shader，挂 `TMP_MaterialManager.GetFallbackMaterial` Postfix 仅收细动态回退副本描边并微膨 `_FaceDilate`；热切 `ForceMeshUpdate` 后同步刷新弧形字组件，`OnGUI` 提示条用 `Font.CreateDynamicFontFromOSFont` 防空框。Addressables 含字贴图可挂加载回调运行时替换，零改原 `.bundle`。
- **TMP 自动撑高对白框生命周期与 CJK 避头尾截断/空行陷阱**：① **失活队列 Hook 绕过**：若游戏先在 `active=False` 隐藏队列填字、出队 `SetParent` 时才激活，防截断钩子只挂填字处且带 `if (!t.gameObject.activeInHierarchy) return;` 会提前退出失效，须挂激活/出队切点，池化面板回收时清托管 `LayoutElement` 高度防脏高度串框；② **`Truncate` + CJK 避头尾吞字与底部空行**：TMP `CalculatePreferredValues()` 与 `GenerateTextMesh()` 在 CJK 避头尾（行首 `…`、行尾 `”`）及全角引号宽度上可差 1 行——低估遇 `TextOverflowModes.Truncate` 吞末行/末尾标点，高估或粗暴加行高留空行，自动撑高面板宜改 `Overflow` 并按实测渲染行高经 `LayoutElement` 贴合，以实机试玩核验。
- **S5 严禁全局刷新热键掩盖生命周期缺陷**：伴侣插件的全局刷新/字体热切键（如 `F8`）可能事后救活漏勾的动态面板；凡涉动态/池化面板钩子，S5 须在不按刷新热键的自然游玩路径下独立抽验。

## 8. 译文完整，格式或实机判定仍出错

- **适用条件**：含 SmartFormat、Yarn、TMP 富文本，或全屏独占点击无法推进。
- **已知死路**：只比标记种类会漏两个 `<br>` 变一个；失焦暂停或 DPI 缩放会误判。
- **造轮子做法**：从回写产物复算 `{...}`/`[...]`/`<...>` 多重集合并单计 `<br>`/`\n`；Yarn 仅放开展示用引号属性值，纯格式串和按键名留原文。同进程聚焦、按实际 DPI 定位点击、等待再聚焦截图，以日志确认切换。
- **零抢前台后台取证边界**：Unity 默认 `Application.runInBackground = false`（失焦停帧）且原生输入依赖焦点，纯外部脚本无法失焦切界面；仅在开发验收态可于运行时插件设 `runInBackground = true` 并代码触发 UI/切字，配 `PrintWindow` 后台取证（发布须关闭）。
- **通关断言**：标记内容与次数一致，动态分支可替换，截图与日志同状态；停帧不算通过。

## 9. 离线编译插件版本退化，或无界面启动未触发加载

- **适用条件**：Roslyn `csc.dll` 离线编 BepInEx 插件，或 `-batchmode` 验加载。
- **已知死路**：直调 `csc.dll` 丢 `AssemblyInfo` 使版本退化为 `0.0.0.0`；`-batchmode -nographics` 不触发插件 Chainloader。
- **造轮子做法**：显式编入 `AssemblyInfo.cs` 核 `AssemblyName.Version`，引用按 `Managed/` 实有 DLL 选（勿假定带 `netstandard.dll`）。写/改 Harmony 钩子后必跑 [scan_mono_il.py](../tools/unity/scan_mono_il.py) `verify-plugin --managed-dir <Managed> --plugin-cs <Plugin.cs>`（第 1 层硬门禁，退码 `2`），拦缺失类型/成员、重载歧义与 `?.GetValue` 下静默 `null` 字段拼错，首跑仍查 `BepInEx\LogOutput.log` 有无 `[Warning: HarmonyX]`；`.cctor()` 依赖未加载数据表的类须延迟至数据加载 Postfix 挂载，防 `Awake()` 抛 `TypeInitializationException`。Mod 文档目录查 `[Environment]::GetFolderPath('MyDocuments')`；跨 Shell 哈希用纯 .NET `SHA256.Create()`，卸载清理插件调试日志。真实加载须正常启动至主菜单核日志。
- **通关断言**：`AssemblyName.Version` 正确，主菜单日志确认 Chainloader 已加载插件。
