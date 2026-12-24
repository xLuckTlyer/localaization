# 发布、打包与构建自检工具（Release & Patch Kit）

在仓库根目录使用 Windows PowerShell 5.1（兼容 PowerShell 7+）。本目录提供覆盖式打包、数据驱动补丁套件（Patch Kit）、发布包静态校验、Steam 商店元数据抓取与开发者构建环境自检（[build_env/README.md](build_env/README.md)）。

## 补丁形态优先级阶梯（L1 > L2 > L3）

按从简到重依次降级，复杂拆包、字体构建与资源重打全部留在开发者本机：

1. **L1 `Overlay`（最优先）**：引擎支持外置覆盖加载（如 Ren'Py `game/tl/`、外置本地化目录）时，直接交付覆盖式 ZIP，玩家解压覆盖即可，零脚本零依赖。
2. **L2 `Sidecar`（次选）**：需投放外挂运行库/插件/字体或需要一键安装备份与卸载时，交付 `安装汉化.bat` / `卸载汉化.bat` + `tools/patch_manifest.json` + `payload/`，并保留直接复制 `payload/` 到游戏目录的免脚本退路。
3. **L3 `DiffInstaller`（兜底）**：仅当必须修改游戏大归档/主资源包（如 Unity `resources.assets`/`.bundle`、Godot `.pck`）且不得分发原版本体时使用；包内只含二进制差分载荷、原版/目标 SHA-256 清单、经核验的原生差分工具与一键安装/卸载器。

> **硬红线**：**玩家端严禁要求安装 Python、pip 或任何第三方开发工具**。安装器仅依赖 Windows 自带 PowerShell 5.1（兼容 PowerShell 7+）及随包核验的原生差分工具。

## 数据驱动 Patch Kit 打包（[New-PatchKitPackage.ps1](New-PatchKitPackage.ps1)）

按项目 `patch_spec.json`（格式见 [patch_spec.schema.json](patch_kit/patch_spec.schema.json)、示例见 [patch_spec.example.json](patch_kit/patch_spec.example.json)）构建 `Overlay` / `Sidecar` / `DiffInstaller` 补丁 ZIP 与 `.sha256`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\New-PatchKitPackage.ps1 -SpecPath .\release\patch_spec.json -OutFile .\dist\patch-zh-Hans-v1.zip
```

- **编码与原子发布**：流式计算 SHA-256；输出 UTF-8 文件名 ZIP；包内 `.ps1` 强制 UTF-8 BOM + CRLF，顶层 `.bat` 纯 ASCII + CRLF；按 `patchInfoPath` 复用或自动生成 `PATCH_INFO.txt`；先写临时 ZIP 并调用 [Test-ReleasePackage.ps1](Test-ReleasePackage.ps1) 校验，通过后才原子发布（覆盖已有文件或诊断用 `-SkipValidation` 均需 `-Force`）。
- **`DiffInstaller` 定位 `xdelta3` 的 4 级顺序**：`spec.diffToolPath` > `LOCALIZATION_XDELTA3_PATH` > `$env:LOCALIZATION_LOCAL_TOOLS_ROOT\xdelta3\xdelta3.exe` > `tools\local_tools\xdelta3\xdelta3.exe`。
- **随包安装/卸载器**（`patch_kit/` 模板）：经顶层 `.bat` 以 `powershell.exe -NoProfile -ExecutionPolicy Bypass` 调用（传 `-NonInteractive` 跳过 `pause`）；支持 4 级游戏目录定位（`-GameDir` → 就地/父目录 → Steam 注册表与 `libraryfolders.vdf` → 交互拖入）、零改动前置防呆退出码（`0` 成功/同版跳过、`2` 原版哈希不符、`3` 异版本冲突、`4` 游戏运行中、`5` 写权限/UAC 不足、`1` 其他错误）、两阶段原子写入、不覆盖既有原版备份、按 `zh_patch_installed.json` 对称卸载且绝不触碰存档。

## 简易覆盖式打包（[New-ReleasePackage.ps1](New-ReleasePackage.ps1)）

已有整理好的纯 `Overlay` 暂存目录（含按[补丁说明模板](../../templates/release/PATCH_INFO_TEMPLATE.txt)填写的根层 `PATCH_INFO.txt`）时，可直接打包：

```powershell
$roots = @('game')
$zip = '.\dist\patch-zh-Hans-v1.zip'
.\tools\release\New-ReleasePackage.ps1 -StageDir .\stage -OutFile $zip -AllowedRoots $roots
```

脚本仅压缩暂存目录内容（不带外层文件夹壳），输出目录应在暂存目录外，校验通过后写出 ZIP 与同名 `.sha256`。

## 发布包静态校验（[Test-ReleasePackage.ps1](Test-ReleasePackage.ps1)）

支持 `-PackageMode Overlay|Sidecar|DiffInstaller`（默认 `Overlay`）：

```powershell
# L1 Overlay
.\tools\release\Test-ReleasePackage.ps1 -PackagePath .\dist\patch-zh-Hans-v1.zip -AllowedRoots game
# L2 Sidecar / L3 DiffInstaller
.\tools\release\Test-ReleasePackage.ps1 -PackagePath .\dist\patch-zh-Hans-v1.zip -PackageMode DiffInstaller
```

- **通用门禁**：检查空包、根层 `PATCH_INFO.txt`、绝对路径/`..` 遍历、外层壳、重复路径与越界文件；全局硬门禁要求包内所有 `.ps1` 带 UTF-8 BOM（`EF BB BF`），禁止脚本/JSON 及文档残留本机硬编码路径。存档、缓存、日志、导出物及未声明运行库/资源包会产出警告。结构检查不能替代干净副本上的[试装并回滚](../../skills/s5-s6-font-test-release.md)。
- **`Sidecar` / `DiffInstaller` 门禁**：必含 `tools/patch_manifest.json`、`tools/install.ps1`、`tools/uninstall.ps1` 与根级 `.bat`；双向核对 `patch_manifest.json` ↔ `payload/`（无缺失/孤儿）、禁止重复 `targetRelPath`、流式校验 `payloadSha256`，含 `diff` 条目时核验 `tools/<diffTool>`。

## 开发者构建环境自检（[build_env/README.md](build_env/README.md)）

纯 Python 3 标准库 10 秒离线只读自检器（**仅开发者本机使用**），核验运行时、按引擎分组的 Python 构建依赖（[requirements-build.txt](build_env/requirements-build.txt)）及外部构建二进制 SHA-256（[tools_lock.json](build_env/tools_lock.json)，默认本地根 `.\tools\local_tools\`，不入 Git）：

```powershell
python -B .\tools\release\build_env\check_build_env.py
python -B .\tools\release\build_env\check_build_env.py --engine godot --strict
python -B .\tools\release\build_env\check_build_env.py --engine unity --local-tools-root .\tools\local_tools --json
```

退出码：`0` 通过、`1` `--strict` 下必选项缺失或版本不符、`2` 二进制 `hash_mismatch`（无论是否 `--strict` 均阻断）或配置解析失败。

## 抓取 Steam 商店元数据（[Get-SteamStoreInfo.ps1](Get-SteamStoreInfo.ps1)）

仅在允许联网时运行，将示例编号替换为实际 AppID；原始 JSON 与摘要保留在包外：

```powershell
.\tools\release\Get-SteamStoreInfo.ps1 -AppId 123456 -OutDir .\source_meta
```

## 离线回归测试

所有测试在系统临时目录隔离运行并自动清理：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\tests\Test-ReleaseTools.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\release\tests\Test-PatchKit.ps1
python -B .\tools\release\tests\test_check_build_env.py -v
```
