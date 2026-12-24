# Godot 4 与 Ink：从资源到可验证的译文

**禁止直接裸跑，尤其不能把安装目录传给写入脚本。** 本例面向 Godot 4.4–4.7 系列与 Ink 运行时 JSON 的一种常见布局：[pck_tool.py](pck_tool.py) 自动识别 Windows PE 内嵌 PCK（v3/v4）与独立 `.pck`（v2/v3/v4，流式拆包回拼），[godot_res.py](godot_res.py) 与 [gdc_replace_strings.py](gdc_replace_strings.py) 同时支持 Godot 4.4 `.gdc` v100（`5×u32` 头）与 4.5+ v101+（`4×u32` 头）。先确认版本、导入插件、压缩方式和资源类型；不匹配时先适配解析器。仅处理自己有权修改的未加密资源。

使用独立工作区，保留全部脚本的同目录关系。建议 Python 3.11 以上，Zstd 资源需 `zstandard`，字体脚本需 `fontTools`。相对路径从运行目录计算。示例用 `work/unpacked` 保存只读解包结果，`work/extracted` 保存提取结果，`work/corpus` 保存语料，`work/build_zh/tree` 为完整解包树的可写副本。报告放在树外。

## 换游戏先改什么

| 脚本 | 要核对和改写的内容 |
| --- | --- |
| [pck_tool.py](pck_tool.py)、[godot_res.py](godot_res.py) | `pck_tool.py` 自动识别 PE 内嵌（v3/v4）与独立 `.pck`（v2/v3/v4，流式原子写盘，支持 `--alignment` 与 `--allow-extra`）；`godot_res.py` 解析库无命令行，支持 `.gdc` v100（Godot 4.4 `5×u32`）与 v101+（Godot 4.5+ `4×u32`）。复用前仍需核对包位置、头版本、对齐、相对偏移、资源容器与 Variant 版本。 |
| `dump_gdc_strings.py`、`extract_translation.py` | `--unpacked`、`--out`、`localization/localization.<语言>.translation`、`--locales`（示例 `en` 在首列）、构词前后缀和 `--intersection-min`。示例下限 1 只适合小样，不是发布标准。 |
| `recover_unkeyed.py` | `--gdre` 指向可读 `.gd` 目录；`LOCALES` 必须匹配 CSV 列序。重写 `GENERIC_PREFIXES`、`FAMILY_ROOTS`、`TARGETED`、`ROOMS` 和 `gen_families` 中的编号范围、枚举、模板。它会更新提取目录，先备份。 |
| `classify_gdc_strings.py`、[gdc_replace_strings.py](gdc_replace_strings.py) | 按游戏重写 `SKILL_ITEM`、`LOCALE_CODE`、`DEV_ONLY_FILE`、日志与标签规则。人工排除内部键。`gdc_replace_strings.py` 兼容 `.gdc` v100/v101+ 双版本；替换表前两列为 `string`、`zh`，可追加 `note`、`file`，第四列是相对路径模式，留空会影响全树。 |
| `audit_string_keys.py` | 改 `CREW`（中文显示名、英文内部名）、`EXTERNAL_NAME_ARGS`、`GD_NAME_VARS`、`NAMEISH`、`IDENT_PREFIXES`、`INTERNAL_PREFIXES`、`BENIGN_RULES`，同步改查表函数名、反向映射和 `ink_crosscheck` 节点、标志与变量规则。 |
| `extract_ink.py`、`ink_corpus.py`、`repack_ink.py` | 导入目录、`.res` 的 `json` 属性、压缩块大小与等级、`--ink` 和输出目录。`Main.ink.json` 是示例文件名。 |
| `apply_ink_zh.py`、`audit_ink_spaces.py`、`apply_revise.py` | 统一 `--src-ink`、`--ink`、工作 JSON 名、`find_ink_res` 匹配式、语料与批次名。核对 `--tree`、`--build-dir` 或 `--build`、`--staging`、`--step`、`--report`。`--root` 仅影响修订报告路径。额外标题默认关闭；改好键名和新旧值后才用 `--extra-help-title`。 |
| `prepare_fonts.py`、`check_font_coverage.py` | 按字体授权、集合面 `--face-index`、字重和码点范围选字。重写 `--ttf`、`--font-pattern`、`--csv`、`--ink`、`--hardcoded-map` 与额外替换表 `--extra-hardcoded`，检查实际载入的字体。 |
| `ecfg_edit.py` | 用 `dump`、`get` 查证设置键和值类型。仅在确有需要时用 `set`、`del`，显式传新 `--out`。 |

## 如何逐步验证

1. **先做无改动往返。** 对原件（`.exe` 或独立 `.pck`）用 `pck_tool.py check`，再 `unpack`；检查清单中每项大小与 MD5。将副本 `repack` 到新文件并再次 `check`、解包比对（独立 `.pck` 默认继承原包头版本、对齐值与物理排布顺序，无改动往返可逐字节一致）。新资源必须登记在 `_manifest.json`，未列文件默认报错（仅显式 `--allow-extra` 放行）。PE 内嵌模式核对末段布局和容量后才考虑 `--grow`。
2. **分开提取。** 先导出 GDC 常量，再提取翻译表，检查报告的语言结构、键来源和未识别槽位。用调用处证明动态键，不能仅凭哈希命中翻译。提取 Ink 后对未改的原文运行 `repack_ink.py roundtrip --template <原资源> --json <提取文件> --out <新资源>`；字节不一致时停止。
3. **确认翻译边界。** `ink_corpus.py` 生成的 `narrative_en.jsonl` 只翻译 `narrative` 和 `choice`。保留 ID 和路径，按从 1 开始的连续编号写入 `mt/narr_batch_1_zh.jsonl` 等文件，每行含 `id` 和 `zh`，覆盖全部目标。保留控制串清单和 `^` 前缀规则。用 `audit_string_keys.py --root <源码目录> --ink <运行时JSON>` 逐项处理 `fix`、`watch`。
4. **仅在副本回填。** 用 `apply_ink_zh.py` 后要求 `all_ok` 为真，译文路径匹配且控制串无差异。用 `audit_ink_spaces.py` 检查插值空格，人工复查 `manual`。硬编码替换检查 `all_diffs_ok`、未命中项和残留项，特别比对同值不同义的位置。
5. **按需修订。** `apply_revise.py` 的 `mt/revise_{csv,ink,hardcoded}_zh.tsv` 依次以 `key`、`id`、`string` 开头，另两列均为 `old_zh`、`new_zh`。指定单个 `--step`，旧值不符先查差异。CSV 步骤需自行准备 `localization_full_zh.csv`（`keys,en,zh`）及 `godot_proj/localization` 目录；示例把中文写入 `en` 列，须按语言方案修改并用对应引擎重新导入。
6. **检查成品。** 字体报告中确认 `missing_printable` 为空，并比对嵌入字体和源字体。对新包再次检查、解包回读，实机查看菜单、变量插值、分支、读档与长句排版。静态报告不能证明游戏可正常游玩。

## 离线回归单测

以下离线单测在临时目录构造合成样本，不依赖实际游戏文件，可直接校验 [test_pck_tool.py](test_pck_tool.py)（独立 `.pck` v2 与 PE 内嵌 v4 拆包/回拼/扩段）与 [test_gdc_v100.py](test_gdc_v100.py)（`.gdc` v100 `5×u32` 与 v101 `4×u32` 读写、回填与结构校验）：

```text
python -B test_pck_tool.py
python -B test_gdc_v100.py
```
