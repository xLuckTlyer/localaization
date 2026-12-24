# 开发者构建环境锁清单与离线自检（`build_env`）

返回 [发布与打包工具总览](../README.md)。本目录统一锁定**开发者侧本地化构建/打包依赖**，并提供纯 Python 3 标准库实现的 10 秒离线只读自检器。

## 核心隔离原则

1. **开发者端与玩家端隔离**：[requirements-build.txt](requirements-build.txt) 与 [tools_lock.json](tools_lock.json) **仅用于开发者本机**的提取、字体处理、回填与打包；**玩家端严禁要求安装 Python、pip 或任何开发工具**。
2. **纯文本产线零依赖**：[tools/mt/README.md](../../mt/README.md) 对应脚本与本目录的 [check_build_env.py](check_build_env.py) 均仅依赖 Python 3 标准库。
3. **只读自检、二进制不入库**：`check_build_env.py` 绝不执行 `pip install`、不联网、不写磁盘；外部可执行文件与压缩包统一放本地 `tools/local_tools/`（`.exe`/`.dll`/`.zip`/`.pck` 已由根 `.gitignore` 忽略，严禁提交进 Git）。

## 目录文件

| 文件 | 用途 |
|---|---|
| [tools_lock.json](tools_lock.json) | 外部构建工具版本、许可、官方源、默认相对路径、环境变量名与核验 SHA-256 锁清单 |
| [requirements-build.txt](requirements-build.txt) | 按 `# [engine:...]` 分组的开发者端 Python 构建包及 PEP 440 版本区间约束 |
| [check_build_env.py](check_build_env.py) | 离线只读自检器（纯标准库，支持 Python 3.9+，建议 3.10+） |

## `tools/local_tools/` 放置约定与定位优先级

默认本地根目录为仓库下的 `tools/local_tools/`（不入 Git）：

```text
tools/local_tools/
├── xdelta3/xdelta3.exe          # L3 零本体二进制差分打包（按需）
├── gdre/gdre_tools.exe          # Godot 4 资源/字节码提取（同目录保留 gdre_tools.pck）
└── bepinex/BepInEx_win_x64.zip  # Unity Mono 注入干净母包
```

外部工具定位顺序：
1. **单工具环境变量**：`LOCALIZATION_XDELTA3_PATH`、`LOCALIZATION_GDRE_PATH`、`LOCALIZATION_BEPINEX5_ZIP`。
2. **`local_tools` 根目录 + `default_relpath`**：根目录优先级为 `--local-tools-root` > `LOCALIZATION_LOCAL_TOOLS_ROOT` > 默认 `<repo_root>/tools/local_tools`。
3. **系统 `PATH`**（`shutil.which`，仅限配置了 `path_candidates` 的可执行文件）。

## 常用自检命令

```powershell
# 全量只读自检（中文摘要）
python -B .\tools\release\build_env\check_build_env.py

# 按引擎过滤（all | common | unity | godot | renpy）与严格门禁
python -B .\tools\release\build_env\check_build_env.py --engine godot
python -B .\tools\release\build_env\check_build_env.py --engine unity --strict

# 输出纯 JSON 或指定自定义 local_tools 目录
python -B .\tools\release\build_env\check_build_env.py --engine godot --json
python -B .\tools\release\build_env\check_build_env.py --local-tools-root .\tools\local_tools --strict
```

### 退出码契约

| 退出码 | 含义 |
|---|---|
| `0` | 通过（非 `--strict` 下未安放工具或缺失包仅提示并返回 `0`） |
| `1` | `--strict` 下所选引擎的必选工具缺失、Python 必选包缺失或版本不符 |
| `2` | **完整性或配置错误**：已定位工具的 SHA-256 与锁清单不符（`hash_mismatch`，无论是否 `--strict` 均报 `ERROR` 并返回 `2`），或清单解析失败 |

## 开发者端 Python 依赖按需安装

```powershell
# 安装全部开发者构建依赖（仅开发者本机）
pip install -r .\tools\release\build_env\requirements-build.txt

# 按引擎单独安装示例（Godot）
pip install "fonttools>=4.50.0,<5.0.0" "zstandard>=0.22.0,<1.0.0"
```

## `tools_lock.json` 维护规范

1. 从 `official_url` 获取干净官方包后，在本地只读计算哈希：`Get-FileHash -Algorithm SHA256 .\path\to\tool.exe`。
2. 将 64 位小写十六进制哈希写入 `expected_sha256` 并置 `sha256_status` 为 `"verified"`；尚未实测核验的占位条目严禁编造哈希，须设为 `null` 与 `"unpinned"`。
3. 本目录所有文件禁止写入机器专属绝对路径，严禁提交二进制文件。
