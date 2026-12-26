# 跨引擎试玩截图与问题反馈伴侣（Playtest Companion · M1）

后台常驻的轻量化试玩反馈小工具（Windows，纯 Python 3 标准库 + `Pillow`，零额外第三方依赖）。
边玩游戏边随手记录排版断行、浮窗超界、缺字、翻译别扭或脚本报错，玩完一键交给 AI 批量排查。

---

## 1. 一分钟快速上手

在仓库根目录运行：

```powershell
# 1) 初始化并自检本机对照表（默认位于 local/playtest_companion.local.json，已忽略不入 Git）
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\utils\playtest_companion\Start-PlaytestCompanion.ps1 -InitConfig
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\utils\playtest_companion\Start-PlaytestCompanion.ps1 -CheckConfig

# 2) 无黑窗后台托盘启动（默认用 pythonw）
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\utils\playtest_companion\Start-PlaytestCompanion.ps1
```

### 常用启动参数

| 命令 / 参数 | 用途 |
|---|---|
| `Start-PlaytestCompanion.ps1` | 默认以 `pythonw` 静默后台启动并常驻右下角托盘（重复启动自动防双开） |
| `Start-PlaytestCompanion.ps1 -InstallStartup` | 将静默托盘快捷方式加入当前用户 Windows「启动」文件夹（零黑窗、无需管理员权限） |
| `Start-PlaytestCompanion.ps1 -UninstallStartup` | 移除开机自启快捷方式 |
| `Start-PlaytestCompanion.ps1 -Foreground` | 前台保留控制台窗口运行（排障看日志用） |
| `Start-PlaytestCompanion.ps1 -InitConfig` | 从 `config.example.json` 初始化本机对照表（不覆盖已有文件） |
| `Start-PlaytestCompanion.ps1 -CheckConfig` | 校验热键、解析各游戏反馈目录并执行 `git check-ignore` 安全检查 |
| `python .\tools\utils\playtest_companion\app.py --headless-selftest` | 无窗口快速自检核心链路（DPI/裁切/黑帧/热键/锁窗/日志/渲染/存储） |

---

## 2. 试玩期操作与快捷键一览

1. 正常打开游戏（推荐**窗口化**或**无边框全屏**），伴侣会自动识别对照表中的游戏并锁定其窗口句柄；**默认仅在目标游戏处于前台时接管 `Alt+Q`**（`hotkey_scope = "foreground_game"`），切去其它软件时毫秒级释放热键，绝不抢快捷键。
2. 看到问题时按下全局热键（默认 **`Alt+Q`**）：伴侣会**先定格游戏画面**（鼠标悬停浮窗不会消失）并同步抓取游戏日志末尾增量，再弹出编辑窗。
3. 直接画红框 / 写备注，按 **`Enter`** 秒存并自动切回游戏（右下角闪过 1.8 秒不抢焦点提示）；不想画直接按 `Enter` 也可只存干净原图；按错了按 **`Esc`** 无痕放弃。

| 场景 | 快捷键 / 操作 | 说明 |
|---|---|---|
| 触发抓图 | `Alt+Q`（可在对照表改键） | T0 定格客户区 + 采日志 + 弹编辑窗 |
| 画红框 / 箭头 / 画笔 | 鼠标左键直接在画布拖拽 | 无需先点画布获焦，弹窗即画 |
| 输入一句话备注 | 键盘直接输入 | 弹窗默认光标就在底部备注框 |
| 切换工具 | `Alt+1` 矩形 / `Alt+2` 箭头 / `Alt+3` 画笔 / `Alt+4` 文字 | 用 `Alt+数字` 防止中文输入时误触单字母 |
| 撤销 / 重做标注 | `Ctrl+Z` / `Ctrl+Y` | 刚操作画布或备注为空时优先撤销画布笔画 |
| 保存并切回游戏 | `Enter` | 写原图 + 条件写标注图 + 日志增量 + `issues.jsonl` + `INDEX.md` |
| 放弃本次抓图 | `Esc` | 丢弃内存截图、不写盘、切回游戏 |

右下角系统托盘图标（深蓝底 + 亮红取景框，若被折叠可点任务栏右下角 `^` 展开）右键菜单支持：查看锁定与热键状态、立即抓图、手动锁定/登记未登记窗口、打开今日反馈目录、打开/重载本机对照表、暂停/恢复监听与退出伴侣。

---

## 3. 本机对照表与落盘产物

首次运行会自动将 `config.example.json` 复制到 `local/playtest_companion.local.json`（已被 `.gitignore` 忽略，仅驻本机）。

核心字段：
- `hotkey`：全局热键（如 `Alt+Q`、`Ctrl+Shift+A`、`F10`）。
- `hotkey_scope`：默认 `"foreground_game"`（仅目标游戏前台生效）；可选 `"running_game"` 或 `"always"`。
- `games[].match`：`exe_names` 与 `title_contains`（均不区分大小写；同时填写时需同时满足，防浏览器网页抢锁）。
- `games[].feedback_root`：建议指向本机已被 `.gitignore` 忽略的项目工作目录（如 `./work_demo/playtest_feedback` 或独立盘目录，支持 `%APPDATA%` 等环境变量）。
- `games[].log_sources`：可选日志源列表（模板见 `config.example.json` 的 `_log_source_templates`，涵盖 Godot / Unity Player.log / BepInEx / Ren'Py）。

产物落盘在 `<feedback_root>/<YYYY-MM-DD>/`：
- `images/NNN_raw.png`（必写，干净客户区原图）
- `images/NNN_annotated.png`（仅画了标注时生成，原分辨率烧录）
- `logs/NNN_tail.log`（仅采到日志内容/增量时生成）
- `issues.jsonl`（权威结构化清单，schema v1，一行一条）
- `INDEX.md`（自动刷新速览表）

---

## 4. 玩完交给 AI 的三步标准排查流程

1. **纯文本初筛（零读图成本）**：先读 `issues.jsonl`、`INDEX.md` 及 `error_keyword_hits > 0` 的 `logs/*_tail.log`，按「纯文本/术语」「排版/超界」「缺字/字体」「脚本报错」归类。
2. **定向分批读图**：仅对需要看画面的条目读图；有 `annotated_image` 时**优先读标注图**快速定位，仅当标注遮挡笔画或需确认原文像素时再补读 `raw_image`。
3. **交付修复单**：按 `id` 逐条列出「现象 → 根因定位（译文键 / 字体 / UI 脚本）→ 修复方案或待确认取舍」，回流 S4/S5 修复与回归。

---

## 5. 常见问题与平台边界

- **截出全黑图并弹出顶部红条警告**：说明游戏处于独占全屏（Exclusive Fullscreen），`PrintWindow` 无法抓取 DWM 外呈现；在游戏设置中切为「窗口化」或「无边框全屏」即可。
- **按热键无反应**：若目标游戏以管理员权限（UAC）运行，Windows UIPI 会阻止普通权限伴侣接收全局热键；伴侣默认不强制提权，请改用托盘右键「立即抓图」。
- **提示「已拦截：目录未被 .gitignore 忽略」**：写入前会自动调用 `git check-ignore` 防止把截图与日志误入 Git；请将 `feedback_root` 指向被 `.gitignore` 忽略的本地目录或仓库外目录。
