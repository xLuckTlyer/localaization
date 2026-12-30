# Unity Mono IL 与反射探针

纯 Python 3 标准库实现；扫真实 `.dll` 时经 Windows PowerShell 调本地 `Mono.Cecil.dll`，也支持 `--from-raw` / `--metadata-json` 离线复跑。仅限 Unity **Mono**（`Managed/*.dll`），不适用 IL2CPP。

- **定位 `Mono.Cecil.dll`**：`--cecil` → `MONO_CECIL_DLL` → 目标 DLL 上级目录（含 `BepInEx/core/`）→ 脚本同级 / `tools/local_tools/`（或 `LOCALIZATION_LOCAL_TOOLS_ROOT`）→ NuGet 缓存（`NUGET_PACKAGES` 或 `~/.nuget/packages/mono.cecil`）。

```powershell
$managed = '<GameDir>\<Game>_Data\Managed'
$dll = "$managed\Assembly-CSharp.dll"

# 1. 全程序集 ldstr->UI 扫描、会计核平、场景覆写交叉检查与 ASCII 清洗告警
python -B .\tools\unity\scan_mono_il.py scan --dll "$dll" --loc-method "LocManager::GetText" --loc-keys-file "<loc.tsv>" --scene-census "<scene.json>" --out-json "<report.json>"

# 2. BepInEx/Harmony 反射契约第 1 层硬门禁（错误退码 2）
python -B .\tools\unity\scan_mono_il.py verify-plugin --managed-dir "$managed" --plugin-cs "<MyPlugin.cs>"

# 3. 反汇编与 UI 汇点调用方反查
python -B .\tools\unity\scan_mono_il.py disasm --dll "$dll" --pattern "DeckPanel.LoadDeck,SummaryPanel.Dequeue"
python -B .\tools\unity\scan_mono_il.py callers --dll "$dll" --pattern "PopupMenu::Show,OnSelectOption"
```

- **硬/软边界**：`verify-plugin` 为第 1 层硬门禁（退码 `2`），支持 `[HarmonyPatch]`（含 `nameof`/`MethodType.*`/拆分特性）、`PatchMethod(...)`、类级 `static readonly` 反射字段与 `AccessTools.(Declared)?Field/Property/Method`（含 `??` 回退链），`--managed-dir` 自动载入全部非 BCL DLL，对多态基类/接口 `.GetType()` 与未加载类型保守放行；`CCTOR_AWAKE_HAZARD`、`ascii_sanitizer_warnings` 与 `ui_candidates` 为第 2 层软告警（`scan` 仅配 `--baseline-manifest --fail-on-drift` 遇新 UI 串退码 `2`）。单测：`python -B .\tools\unity\test_unity_tools.py`。
