# S5–S6：补字、实机测试与补丁发布

适用时机：已有能装入游戏的译文，准备验证显示效果、发测试包或跟进游戏更新。先固定游戏构建号、语言、译文版本和干净副本，保存原文件及存档。以下命令在仓库根目录执行。

## S5：先留原版画面，再查字库与中文显示

先在原版截取有代表性的菜单、正文和弹窗。换字后用同一场景、分辨率和界面缩放并排比较字面大小、行距、基线和留白。缺少原版画面时注明未对照，不能用字库检查代替。

1. 从最终显示文本提取字符：去除控制标签，展开可能的变量值，补上人名、数字、标点、按键提示和动态组合。分别记录菜单、正文、字幕等实际使用的字体、字重和回退顺序。
2. 按各字体的使用场景，将所需字符与主字体及回退字体字符映射表的并集求差。记录缺字、Unicode 码位、原句和位置。位图字体或静态图集要核对实际打包的字形；源字体含字不代表图集已收录。
3. 优先配获授权回退字体；静态字体加缺字后沿原参数重建图集，动态字体确认包内可加载。严核许可：「免费商用」≠可修改/随补丁再分发，优先 SIL OFL 1.1 并随包附全文（IPA 1.0 衍生改制须改名）。换字前后用[字体度量体检](../tools/utils/audit_font_metrics.py)核对原主字体与中文字体的 `hhea` 行高跨度、基线、拉丁 `H` 与汉字字面高度比、港台居中标点及 **TTF 轮廓绕向反转**（必要时用[字体校准](../tools/utils/calibrate_font.py)微调或 `--fix-winding` 翻转绕向并清空失效 hinting，并按需调整字体族名避免冲突）；**度量与 `cmap=0` 只作防爆护栏，不替代实机目视定稿**。
4. 构建前可选在开发者端跑 [构建环境自检](../tools/release/build_env/check_build_env.py)（详参[说明](../tools/release/build_env/README.md)）10 秒离线核依赖与工具哈希。术语改名须从原版干净树全量重建（禁旧树叠增量补丁），闸门严禁 `gate | tail && ...` 管道吞退出码。脚本按 `max_chars`/`.left(N)` 截断文本时，CJK 须按显示宽度（全角≈2、半角≈1）折算上限，固定框与居中大字建议前置检测超框与孤字寡妇行。
5. 在干净副本上装入改动，冷启动检查语言切换、菜单、长句换行、弹窗、存读档、数字与生僻字。至少比较常用分辨率和低分辨率，检查方框、错字形、截断、按钮遮挡和原语言回退。记录复现位置；字库齐全仍缺字时，检查控件实际绑定字体、富文本样式与缓存；若旧存档槽位在切中文后仍显英文默认名，先核查是否因游戏将首次生成的默认名持久化写入存档（切勿擅自覆盖玩家自定义槽名）。

### 后台抓图冒烟与试玩反馈伴侣

Windows 上使用装有 Pillow 的 Python 3。单次抓图让目标窗口保持可见未最小化，用[抓图工具](../tools/utils/capture_window.py)保存窗口画面；连续试玩排查排版、缺字与报错时，可用[试玩反馈伴侣](../tools/utils/playtest_companion/README.md)（后台托盘常驻，默认仅目标游戏前台响应 `Alt+Q` 定格画红框/备注并自动采样游戏日志增量、落盘至本地已忽略目录的 `issues.jsonl`）。

```powershell
python .\tools\utils\capture_window.py --title "游戏窗口标题" --out .\menu.png --max-width 0
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\utils\playtest_companion\Start-PlaytestCompanion.ps1
```

`--max-width 0` 保留原尺寸，便于看字形。退出码 2 表示找不到窗口，3 表示抓取失败。返回 0 仍须打开图片确认场景、版本和文字；若黑屏、旧帧或空白，改用窗口模式或无边框全屏并手动核对。按场景记录切换前后画面，遮去账号、通知等信息。截图不能代替点击选项、读档和重启测试。

## S6：用同一个候选包试装和发布

1. 按零原版补丁阶梯 **L1 `Overlay` > L2 `Sidecar` > L3 `DiffInstaller`** 选型：支持外置覆盖出 `Overlay`；需运行库或一键备份卸载出 `Sidecar`（留手拷 `payload/` 退路）；仅改主归档且不得发本体时用 `DiffInstaller`。拆包重打全留开发机，**玩家端零 Python**。
2. 填[发布计划](../templates/release/RELEASE_PLAN_TEMPLATE.md)与根层 `PATCH_INFO.txt`（参考[模板](../templates/release/PATCH_INFO_TEMPLATE.txt)，排本体/存档/导出/日志；`Sidecar`/`DiffInstaller` 须写明下载后解除锁定再解压与卸载/验完整退路）。
3. 数据驱动补丁用 [New-PatchKitPackage.ps1](../tools/release/New-PatchKitPackage.ps1)（内置 `Test-ReleasePackage.ps1 -PackageMode` 校验）生成 ZIP 与外置 `.sha256`；纯 `Overlay` 暂存目录按[打包说明](../tools/release/README.md)用 `New-ReleasePackage.ps1`。勿把最终哈希写回包内。
4. 在另一份干净副本按说明安装最终包，重复 S5，确认新开局和旧存档均可用。另测从上版升级与卸载回滚（确认不触碰存档且能还原干净副本）。安装、启动、存档或回滚有阻断问题时停止发布。
5. 填写[公告](../templates/release/ANNOUNCEMENT_POST_TEMPLATE.md)，发布已试装的原包与校验值。回下载核对哈希，保留上一可用版本，按[反馈表](../templates/release/FEEDBACK_AND_QA_TEMPLATE.md)复现并记录修复。

## 游戏更新后只迁移可确认的差异

- 保留旧版原文、已审译文和新版原文。按稳定键和上下文比对：键与原文未变可沿用；同键改文需复审；新增待译；删除项退出构建。改键、同文多义和拆并句逐条核对。
- 从新版原始资源重新生成补丁，避免把旧整包覆盖到新版。检查占位符、控制符、术语和新增字符，更新字体与增删文件清单。先回归受影响场景，再重复试装、升级、卸载和哈希校验。
- 每次改包递增补丁版本，记录适配构建、修复条目及已知限制，更新公告和校验值。
