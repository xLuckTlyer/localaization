# Comics Localization Resources

本目录放漫画翻译通用流程、模板和小型清单格式。它服务于各漫画项目所属分支 worktree 的根级 `<ComicSlug>/` 项目目录（如 `SampleComic/`），不存放完整漫画原图、导出图、客户文件或字体文件。数据边界见根 `LOCALIZATION_POLICY.md`；漫画项目可更严格（例如全部页面与文本 local-only），须在项目 README 记录。

## Files

- `COMIC_PROJECT_TEMPLATE.md`：新漫画项目 README 模板。
- `AUTHORIZATION_AND_RECORDS.md`：授权模式、留档和敏感资料边界。
- `OCR_WORKFLOW.md`：多语言 OCR、原文留档和人工复核流程。
- `LETTERING_WORKFLOW.md`：清字、嵌字、艺术字回填和导出流程。
- `QA_CHECKLIST.md`：翻译、校对、版面和交付检查清单。
- `templates/page_text.template.csv`：逐页逐框文本表。
- `templates/glossary.template.csv`：术语和角色口吻表。
- `templates/lettering_spec.template.csv`：嵌字与艺术字规格表。
- `templates/delivery_manifest.template.csv`：候选/交付文件清单。

## Rule Of Thumb

Git 里放“能帮助未来复现决策的轻量证据”，本地留“原始素材、商业资料、客户资料、图像成品和大文件”。
