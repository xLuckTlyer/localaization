# Ren'Py 工具族

2026-10-23 自 `codex/sample-renpy` 分支回流（SampleRenPy 试点:r11 测试包实战验证，证据见该项目 `game/release_work_next/generated/pilot_20261023/` 与 `patch_r11_20261023/build_report_ZH.md`)。三件套均为单文件、Python 3、仅 `font_supplement.py`/`font_coverage_gate.py` 依赖 fontTools。

## font_coverage_gate.py —— 构建期字体覆盖闸门

扫描「最终用字 × 随包字体 cmap」，任一缺口即构建失败。比人眼和试玩可靠：SampleRenPy r10 实测三字体缺 35+16 字，其中「饜」三者全缺、对白必出豆腐，此前无人发现。

```powershell
python font_coverage_gate.py --stage <stage\game> --fonts <ttf/otf 路径...> --report gap_report.json [--fail-on-gap]
```

- 用字集默认扫描 stage 下全部 `.rpy` 的 old/new 字符串与 displayable 文本；控制符与 ASCII 白名单单列。
- `--fail-on-gap`：有缺口 exit 1，接打包链前置闸门。
- 顺带价值：缺字清单常反向抓出**术语误译**(SampleRenPy 孤例「鸨子」实为 harpies=鹰身女妖，全库 100+ 处统一译法的唯一例外）。查缺口时先看词，不要急着补字。

## font_supplement.py —— 字体自动补字

从字源字体向目标字体注入缺失字形（glyph 级合并，改 cmap/glyf/name，幂等）。

```powershell
# 从字源抽取（同族/同风格字源）
python font_supplement.py --target <munro.ttf> --source <fusion-pixel-12px-monospaced-zh_hans.ttf> --chars-file missing.json --out <out.ttf>

# 部件拼装位图注入（像素字体无字源时的最后手段)
python font_supplement.py --target <munro.ttf> --bitmap-json composed_glyphs_bitmaps.json --out <out.ttf>
```

**处置优先级（SampleRenPy 用户定调，必须按序评估）:**

1. **换译** —— 生僻字先评估词语境/可替换性/术语一致性；能换译不做字（饜食→饭食、箭鏃→箭头）。
2. **同风格抽取** —— 目标字体的官方全量版/同族字源（Fusion Pixel 官方全量、Noto 补思源 Lite),零失真。
3. **部件拼装** —— 用字体自家既有字的部件按原字笔画密度重组（瘙=疒+蚤、辘=车+鹿、鸨=奄+鸟）,12×12 像素级逐格校验 diff=0，混排难辨真假。
4. **算法光栅化 ≫ 禁用** —— 跨字体渲染合成质量不可控（SampleRenPy 6 字用户验收 5 不合格全部弃用），只作应急草稿。

坑位校准：

- **可变字体当字源**：默认实例可能不是 Regular(NotoSansSC-VF 默认 Thin100)，工具按目标 OS/2.usWeightClass 自动固定实例；换字源时复查。
- **官方全量与上游镜像都可能缺 GB2312 二级字**(Fusion Pixel 官方与 Ark Pixel 均缺 瘙/辘/鸨 等 6 字），抽取后必须再跑闸门验证。
- `--bitmap-json` 位图格式:12×12 网格、内容区 x0-10 y1-11，见 SampleRenPy `generated/pilot_20261023/fonts/proof/composed_glyphs_bitmaps.json`。
- 字源许可:Noto/思源/Fusion Pixel 均 OFL，随包须附许可文本。

## build_bilingual_tl.py —— tl 双语镜像树生成器

把 `tl/chinese` 机械镜像成 `tl/bilingual`:`new` = 中文 + `\n{size=-6}{color=#9c8f81}英文{/color}{/size}`(python/style 块原样镜像）。配合设置页加 `Language("bilingual")` 按钮，零运行时 hack 即得全引擎游戏内双语对照。

```powershell
python build_bilingual_tl.py --tl-dir <stage\game\tl> --source chinese --target bilingual --ui-files screens.rpy,common.rpy,options.rpy
```

- 幂等，两跑逐字节一致；源 tl 更新后重跑即可。
- `--ui-files` 列出的文件生成**纯中文块**（不追加英文）——设置/标题/引擎 UI 挂英文会挤压版式，且缺块会回落英文。散布在 tl 树外的 UI 映射（如 `00_zh_default_language.rpy` 的三条语言名标签）须手工补纯中文 bilingual 块。
- 已知边界：不经 tl 机制的源码替换（codex/overlay 类）字符串在双语态仍纯中文（SampleRenPy 占 29.4%),v1 可接受，v2 再评估显示层过滤。
- 源 tl 标签不配平的单元原样保留并计数报告（既有缺陷不放大）。

## 校准项（换项目时必查）

| 项 | 说明 |
|---|---|
| 字体清单 | 随包字体逐个进 `--fonts`，漏一个就是漏一个语言的渲染面 |
| 像素字模格式 | 12×12/内容区 x0-10 y1-11 是 Fusion Pixel 规格，换字体按其实际 em/像素格重定 |
| 双语弱化样式 | `{size=-6}{color=#9c8f81}` 是 SampleRenPy 棕褐 UI 调，换项目按主题色重选 |
| UI 排除清单 | 按目标项目实际 screens/common/options 文件名调整 |
