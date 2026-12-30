# Unity Mono：从可见文本到 TMP 字形

先选一处可复现的菜单和一段密集中文，确认生成文本的方法、最终控件和字体。先改一个位置，再扩大到整表、整套材质。以下反射接口以 Unity 2019.4 + TMP 2.1 为例；更换 TMP 版本要重新核对签名，IL2CPP 不套用 Mono 的方法定位方式。

## 1. 场景翻完，菜单还夹着原文

- **适用条件**：场景、共享资产或语言表里找不到某个实际显示的标题、按钮或提示。
- **已知死路**：只扫场景会漏掉托管程序集里的硬编码文案；从 `#US` 字符串堆按长度筛选又会混入资源名、比较键和日志。
- **造轮子做法**：将序列化字段、语言表与 IL 的 `ldstr` 使用点分开登记。跟到调用参数，例如按钮工厂实际接收标签的那个参数。记录程序集、方法、指令位置、原文、用途和同一字符串的其他引用。显示与逻辑共用时只改显示端；按版本和原值定位，避免按全文替换。
- **通关断言**：每个可见位置能回溯到一个写入点；从改后资产或程序集读回，目标参数为译文，同值的资源名、条件与日志未变。按原路径重新打开菜单，标题和动态创建的按钮都能显示。

## 2. UnityPy 读出的引用或列表错位

- **适用条件**：Unity 2019.4 序列化对象依赖生成的类型树，`PPtr` 集体偏移或部分 `MonoBehaviour` 无法解码。
- **已知死路**：启用原生快速读取器并漏掉 `m_Enabled` 的对齐，后续引用可能差 3 字节。生成器还可能把 `List<string>` 写成单个 `string`。强行保存错误的树会连带破坏其他字段。
- **造轮子做法**：先做只读定位。对前一种情况尝试 `read_typetree_boost=None`，给 `m_Enabled` 补 `kAlignBytes`；对后一种情况按对象边界、字符串长度和字节偏移核对列表。裸串扫描只提供候选，不能确认结构的对象原样保留。先无修改读写，再只改一个字段。
- **通关断言**：无修改往返时逐对象字节一致；单点改写后只有目标对象变化，未解析对象也逐字节不变。重载后目标值、引用和相邻列表项都正确。

## 3. 本地 StringTable 与旧版动态字体

- **适用条件**：使用 Addressables 的本地 UnityFS 包，或界面实际走 `UnityEngine.Font` 动态栅格化。两项可独立判断。
- **已知死路**：用文本或数组下标作表键会错行；把旧版 Font 当 TMP 会白做图集。其他游戏能同名替包，并不能证明本作也不校验内容。
- **造轮子做法**：用 `(m_Name, m_TableData[].m_Id)` 定位，保留 64 位整数精度，从 `SharedTableData` 取可读键名，只写 `m_Localized`。确认目录、缓存与校验策略允许后才同名替换本地包。对实际引用旧版 Font 的控件，替换对应字体数据为允许分发的中文字源；混用 TMP 的面板另查下节。
- **通关断言**：表名、条目 ID 和非目标语言不变，重启后从预期包取到译文。分别检查旧版和 TMP 控件，不能用一种控件正常推断另一种正常。

## 4. TMP 报无法加载字体面

- **适用条件**：`Font.CreateDynamicFontFromOSFont` 得到的字体交给 TMP 后报 `Unable to load font face` 或要求包含字体数据。
- **已知死路**：此版本动态加字会调用 `FontEngine.LoadFontFace(sourceFontFile, pointSize)`。系统动态 Font 没携带所需数据，换系统字体名无效；建好图集又设为 Dynamic 也会重走这条路径。
- **造轮子做法**：直接用 `FontEngine.LoadFontFace(path, size, faceIndex)` 打开字体文件，核对 TTC 的面索引。逐码点 `TryGetGlyphIndex`，反射调用对应版本的 `TryAddGlyphToTexture`，将 SDF 写入自建 Alpha8 图集。用 `ScriptableObject.CreateInstance<TMP_FontAsset>()` 创建资产，填入 faceInfo、字形表、字符表、查找表、图集页索引及已用矩形，设置 `atlasPopulationMode = Static`。将找不到字形与图集装不下分开报告。
- **通关断言**：目标码点都能由字符表查到有效字形、页和矩形；跨页显示时也不再请求动态加载字体面。字源不可用时记录原因、保留原显示路径，不把降级当作验收通过。

## 5. 汉字装得下，标点缺失或笔画发糊

- **适用条件**：图集生成成功，但破折号、引号变方框，或小字号下密集笔画粘连。
- **已知死路**：只取 `U+4E00–U+9FFF` 会漏掉符号。只看一页装了多少字，也看不出每字真正占了多少墨迹像素。
- **造轮子做法**：字集取常用字底表（如 GB2312 一级 3755 字）、终版译文去重码点和排版符号的并集。显式纳入通用标点 `U+2000–U+206F`、`U+00B7`、含「」的 CJK 标点及全角符号。每轮改译后重算。按实际字形矩形和目标字号选采样、留边和分页；约四千字可从 88 pt、padding 10、3 张 4096² Alpha8 试排，基础纹理占 `3 × 4096² × 1 B = 48 MiB`，不含副本和额外层级。以实测墨迹和设备预算调整。
- **通关断言**：`missingOrFailed = 0`，`— … · 「」` 与终版生僻字实际可见；在最小正文字号、不同缩放下检查密笔画、描边和裁切，记录实际页数与占用。

## 6. 材质克隆后字重变化、边缘发虚

- **适用条件**：已替换 SDF 图集，首次显示正常，换面板、换预设或重建文本后变细、变粗或发糊。
- **已知死路**：只改字体资产的 `m_AtlasPadding` 不能保证材质一致。把原厂预设的字重、描边参数统一，或每帧强写，会抹掉不同控件的设计差异。
- **造轮子做法**：克隆原 SDF 材质，`_MainTex` 指向对应图集页。数值参数只校准下面三项；留边取生成该页时的真实值。保留各预设的 `_ScaleRatioA`、`_FaceDilate`、`_Outline*` 和阴影设置。未知参数先对比多个原厂预设，再查其是否确由图集决定。

  | 材质属性 | 应写入的值 |
  | --- | --- |
  | `_GradientScale` | `atlasPadding + 1`，如 padding 为 10 时写 11 |
  | `_TextureWidth` | 当前页实际像素宽度 |
  | `_TextureHeight` | 当前页实际像素高度 |

- **通关断言**：逐页检查原克隆及后续副本，纹理、尺寸、留边三者相符；同页各预设的三项数值一致，风格参数各自保留。切换面板和缩放后不再发生字重突变。

## 7. 进入下一场景又缺字

- **适用条件**：部分场景、延迟创建的 `TMP_Text` 或备用字体没有使用新字形。
- **已知死路**：只给默认字体挂一次回退，覆盖不了控件专用字体和运行时生成的材质。
- **造轮子做法**：依次检查 `TMP_Settings.fallbackFontAssets`、默认资产的 `fallbackFontAssetTable`、每个控件实际使用的字体资产，去重挂载并避免循环。按目标版本枚举 `TMP_MaterialManager` 的材质工厂（TMP 2.1 可核对六处），用 Harmony postfix 只处理目标图集的返回材质。定期补查新增资产和副本，不逐帧改风格。更换插件前先退出游戏以释放文件。
- **通关断言**：冷启动、跨场景、首次打开弹窗和重复打开后，`Player.log` 中目标字形缺失及方框替代告警均为零。实际截图中文字可读，原字体的拉丁字符和样式未被误换。
- **内置多套 CJK 动态字体回退顺位（TC 压 SC）与 Unity 2021+ 运行时外部字体/贴图**：即使游戏已内置 `NotoSansSC` 与 `NotoSansTC` 动态 `TMP_FontAsset`，仍须核对 `TMP_Settings.fallbackFontAssets` 与各主字体 `fallbackFontAssetTable` 顺序；若 TC 排在 SC 前，简繁共用字与标点会被截胡致港台居中浮高，可用轻量运行时插件将 SC 调至 TC 前、对动态 TC 调 `ClearFontAssetData(true)` 并刷新活动 `TMP_Text` 根治。Unity 2021+ 支持 `TMP_FontAsset.CreateFontAsset(new Font(ttfPath), ...)` 直接动态加载经校准/修绕向的外部开源 `.ttf`（可配正文 Regular + 粗体 Medium 双字重，拉丁沿用原主字体），并可在伴侣插件内挂热键（如 `F8`）实时循环切换「原版英文 → 内置字体 → 各候选字体」供 S5 实机对比；若原版粗描边白字材质（`_OutlineWidth=0.30~0.44`）令外部动态中文字发灰发黑，须对齐原生采样并复用完整版 `TextMeshPro/Distance Field` Shader，同时挂 `TMP_MaterialManager.GetFallbackMaterial` Postfix 仅收细动态回退副本描边并微膨 `_FaceDilate`；热切 `ForceMeshUpdate` 后同步刷新弧形文字组件（如 `TextCurver`），`OnGUI` 提示条须用 `Font.CreateDynamicFontFromOSFont` 避免空框。Addressables 含字贴图可挂游戏资源加载入口（如 Addressables 加载回调）运行时从 Mod 目录替换，零改原 `.bundle`。

## 8. 译文完整，格式或实机判定仍出错

- **适用条件**：含 SmartFormat、Yarn、TMP 富文本，或全屏独占下点击无法推进。
- **已知死路**：只比较标记种类会漏掉两个 `<br>` 变一个。失焦暂停或坐标缩放也会让未打开的面板看起来像翻译失败。
- **造轮子做法**：独立从回写产物复算 `{...}`、`[...]`、`<...>` 多重集合，单列 `<br>` 和 `\n` 次数；Yarn 中仅放开已确认用于展示的引号属性值。纯格式串和按键名可保持原文。交互时在同一进程内完成聚焦、按实际 DPI 定位、点击、等待、重新聚焦和截图，以日志确认面板已切换。
- **零抢前台后台取证边界**：`PrintWindow` 后台抓图虽不抢前台，但 Unity 默认 `Application.runInBackground = false`（失焦停帧）且原生输入/热键依赖焦点，纯外部脚本无法失焦切界面。若项目已有运行时插件，仅可在开发验收态于插件内设 `Application.runInBackground = true` 并由代码触发 UI/切字，配合 `PrintWindow` 实现零抢前台取证（正式发布须关闭或隔离）。
- **通关断言**：逐项标记的内容和次数一致，动态分支均能替换，截图与日志对应同一界面状态。未推进的画面不计为通过。

## 9. 离线编译插件版本退化，或无界面启动未触发加载

- **适用条件**：用 Roslyn `csc.dll` 离线编译 BepInEx 插件，或无界面快速验插件加载。
- **已知死路**：直接用 `csc.dll` 会丢 csproj 自动生成的 `AssemblyInfo`，使版本退化为 `0.0.0.0`；`-batchmode -nographics` 下 Unity 只到 BepInEx 预加载、不触发插件 Chainloader。
- **造轮子做法**：显式编入 `AssemblyInfo.cs` 并核验 `AssemblyName.Version`；引用 DLL 按目标 `Managed/` 实有文件选取（勿假定均带 `netstandard.dll`）。写 Harmony/反射钩子前先直接反射核验 `Managed/*.dll` 精确方法签名，首跑后即查 `BepInEx\LogOutput.log` 有无 `[Warning: HarmonyX]` 防钩子静默失效；静态构造 `.cctor()` 依赖未加载数据表的类须延迟至数据加载 Postfix 挂载，避免 `Awake()` 触发 `TypeInitializationException`。安装本地 Mod 至 Windows 文档目录时统一查 `[Environment]::GetFolderPath('MyDocuments')`，勿硬编码默认用户文档路径（可能已重定向至其他盘符）；跨 Shell 校验哈希统一用纯 .NET `SHA256.Create()` 防 `Get-FileHash` 受 `PSModulePath` 影响，卸载器同步清理插件自生调试日志。插件真实加载验收须正常启动至主菜单核对日志。
- **通关断言**：DLL `AssemblyName.Version` 正确，主菜单日志确认 Chainloader 已加载插件。
