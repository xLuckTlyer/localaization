# Ren’Py：嵌入式文案、双语目录和字体

**禁止直接裸跑。** 先用有权修改的可读 `.rpy` 副本适配脚本，不在安装目录或唯一存档上试验。扫描、回填、检查脚本须同目录。建议 Python 3.11 以上；三个核心脚本及其测试只用标准库，字体脚本另需 `fontTools`，像素合成和样张需 Pillow。

## 换游戏先改什么

- **路径与语言**：`--game-dir` 为只读源目录；`--tl-dir` 指向单一语言；`--out-dir` 是新的补丁目录；`--stage` 是合并完源码、翻译和资源的测试目录。位置表、译文和报告另存。检查 `--exclude-glob`，扫描默认排除 `tl/` 与 `**/sample.rpy`，被排除文件里的比较也不会成为判断依据。
- **逻辑名表**：核对扫描器识别的调用名、比较方法 `_METHODS`、资源后缀 `_RESOURCE`、标记 `_MARKUP` 和检查器的 `_CONTROLS`。逐项登记角色名、状态枚举、字典键、分支条件和自定义标签。相同英文在不同位置可能需要不同处理，不可按原文整批替换。
- **双语显示**：修改 `--src-lang`、`--lang`、`DEFAULT_NO_APPEND`、`DECOR_OPEN`、`DECOR_CLOSE`、`CN_BTN_RE` 和 `BILINGUAL_BTN`，核对设置页按钮文本与回调。`--no-append` 按文件名追加纯中文例外。`--extra-strings` 可重复传入相对 `game` 的树外脚本，仅提取其 strings 块；若同一文件已定义 `translate <lang> strings:`，会自动跳过其中已有的目标语言 `old` 键（0 条新增时跳过写出并清理同名旧文件），防止双语重键。
- **字体**：列出游戏实际用到的每个字体及授权。重定 `CHAR_RANGES`、`EXTRA_CHARS`、字源优先级、字重、`SAMPLE_TEXT` 和像素格尺寸。不要把示例字符集当成游戏的完整字符集。

## 从扫描到检查

以下为适配后的参数示例。设 `game` 是只读输入，`patch` 是空输出，`stage/game` 是另建的合并副本；所有 JSON 用 UTF-8。每条命令单独审阅执行。

```text
python rpy_embedded_scan.py --game-dir game --tl-dir game/tl/zh --out-positions positions.json --out-pz draft.json --report scan.json
```

位置表保留每处 ID、相对路径、字节范围、原文和比较证据。默认导出的草稿只含未覆盖的安全项；确需人工裁决时再加 `--include-risky-in-pz`。把译文另存为 `translated.json`，可用原数组格式或 `{"位置ID":"译文"}`。保留插值、标签、控制符与转义。

`decisions.json` 按真实位置 ID 指定 `KEEP_EN`（保留）、`SAFE_DISPLAY`（仅此显示位置）或 `MUST_PAIR`（同步可唯一定位的同值比较）。没有风险项时可省略 `--decisions`。动态查表、作用域不明或涉及旧存档的键应保留，只改显示层。

```text
python rpy_source_patcher.py --game-dir game --positions positions.json --translations translated.json --decisions decisions.json --dry-run --report preview.json
python rpy_source_patcher.py --game-dir game --positions positions.json --translations translated.json --decisions decisions.json --apply --out-dir patch --report patch.json
```

先检查预演报告，存在冲突、位置漂移或未配对比较时停止，重新扫描后再裁决。正式写入用同一批输入，只有改动文件会输出。逐文件检查差异，不能把 `--allow-partial` 的排查结果当作完整补丁。把已审核文件和最终翻译目录合并到测试副本后再检查：

```text
python rpy_patch_gate.py --stage stage/game --orig-game-dir game --positions positions.json --decisions decisions.json --report gate.json --fail-on-error
python font_coverage_gate.py --game-root stage/game --font fonts/body.ttf fonts/ui.ttf --report fonts.json --fail-on-gap
```

要求退出码为零。复查同语言重复 `old`、缺失原文、插值、标签、格式符、编译残留及比较分支。长英文残留、短译文等警告要结合上下文判断。字体检查包含注释；逐字确认缺口后，才考虑换译或补字。

## 可选步骤与验证

- `font_supplement.py --target <目标TTF> --source <字源> --chars <缺字文本> --out <新TTF>` 只适用于目标含 `glyf` 的字体。`--chars` 可读纯文本或 JSON 数组；不要直接传整份检查报告。按需加 `--bitmap-json`、`--pixel-grid` 和 `--proof`，审查基线、字重、笔画，换入副本后重跑字体检查。
- [build_bilingual_tl.py](build_bilingual_tl.py) `--stage-game stage/game --out bilingual-output --src-lang zh --lang bilingual` 生成独立镜像。核对 `selfcheck.json`、逐文件条数、跳过项、标签和 `screens.rpy.diff`；按钮锚点未匹配时需手工接入。单行双引号以外的写法、直接写入源码的中文、树外翻译和未复制的资源都需另查。
- 用 `python -B test_renpy_tools.py -v`（见 [test_renpy_tools.py](test_renpy_tools.py)）跑离线回归，覆盖定位、成对修改、全树检查、双语 `--extra-strings` 重键守卫及字体覆盖/补字单测。每次合并后再用匹配版本的 SDK 做脚本检查，在隔离副本中切换语言，走通知、菜单、条件分支和读档路径，核对字体及长文本换行。
