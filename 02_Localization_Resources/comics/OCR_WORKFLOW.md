# Comics OCR Workflow

目标：把漫画页面里的文字转成可校对、可翻译、可回填的结构化文本，同时保留页面、框坐标、阅读顺序和人工复核痕迹。

## Recommended Pipeline

1. Intake
   - 确认授权模式、页数、源语言、目标语言。
   - 统一页码命名，例如 `ch001_p001`。
   - 保留原图只在本地，不提交 Git。

2. Preprocess
   - 必要时做旋转、裁边、灰度化、放大、去噪。
   - 条漫按屏幕段或面板段切分，但要保留原页/原长图索引。

3. Detect Text Regions
   - 识别气泡、旁白、招牌、拟声词、艺术字。
   - 每个文本块分配稳定 `block_id`，例如 `ch001_p003_b012`。

4. OCR
   - 多语言项目记录 OCR 语言组合。
   - 记录引擎、模型版本、置信度、原始输出。
   - 日文漫画、竖排文字、手写体和拟声词必须人工复核。

5. Reading Order
   - 按阅读方向整理 `order_index`。
   - 复杂分镜可手动覆盖阅读顺序。

6. Text Table
   - 输出到 `templates/page_text.template.csv` 格式。
   - 原文、修正原文、译文、校对状态分列，避免覆盖历史。

7. Review
   - 低置信度、空框、疑似乱码、竖排、跨气泡文本进入人工检查。
   - 每页至少做一次“原图对照 OCR 表”的抽查。

## Engine Notes

可按项目组合使用：

- PaddleOCR：适合多语言、批量识别、坐标化输出。
- Tesseract/OCRmyPDF：适合 PDF、扫描文档和可搜索文本层。
- manga-ocr：适合日文漫画文本补充识别，但不应跳过人工校对。
- 在线视觉模型：适合复杂气泡、手写体、艺术字解释；工作项目必须先确认客户是否允许。

## Text Block Types

建议使用以下类型：

- `dialogue`
- `narration`
- `thought`
- `sfx`
- `sign`
- `ui`
- `title`
- `credits`
- `unknown`

## Status Values

建议文本块状态：

- `ocr_raw`
- `ocr_reviewed`
- `translated`
- `proofread`
- `lettered`
- `page_checked`
- `final`
- `blocked`

## Quality Gates

进入翻译前：

- 页码完整。
- 每个有文字区域都有 `block_id`。
- 阅读顺序已检查。
- OCR 低置信度项已标记。
- 原文修正列不为空，或明确标记为无需修正。

进入回填前：

- 译文列已完成。
- 校对状态至少到 `proofread`。
- 字体/字号/气泡风格要求已记录。
- 拟声词和艺术字已决定“翻译、保留、旁注或重绘”。
