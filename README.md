# LocaLaization｜本地化来

把一个游戏从「不知道文字在哪」做成能安装、能卸载、能随版本更新的本地化补丁。你提供合法取得的本地副本、目标语言和验收要求，AI Agent 按当前阶段选工具；术语争议、授权和发布由人决定。

## 第一次用，复制给 AI

在能读写本地文件的 AI 编辑器里打开本仓库，发送：

> 请先读 AGENTS.md。我想把一款游戏翻译成中文。请告诉我还缺哪些信息，只读检查我指定的副本，给出引擎证据、文本和字体位置，以及用一条文本验证提取与回填的办法。先离线操作，不要改安装目录。

可以先准备游戏版本、平台、目标语言和一个看得到原文的画面。不要把密钥、游戏整包或未获授权的文本发到聊天里。

## 五分钟离线体验

安装 Python 3（建议 3.11 或更新），在仓库根目录打开 PowerShell。下面使用虚构样例，无需账号、网络或游戏：

```powershell
python .\tools\mt\inspect_pz_snapshot.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json
python .\tools\mt\extract_style_samples.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --out .\work_demo\style_extract_prompt.md
python .\tools\mt\build_web_packs.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --style-guide .\examples\sample_style_guide.md --out-dir .\work_demo\packs
```

1. 看终端中哪些文件已校、哪些还在等待翻译，留意换行和标点异常。
2. 打开 `work_demo/style_extract_prompt.md`，对照[示例指南](examples/sample_style_guide.md)看如何归纳文风。
3. 打开 `work_demo/packs/` 里的提示词，查看本批词条、术语和约束。到这里仅完成切包，没有调用模型或写入平台。

实际项目要先用自己的已校样本锁定指南。接着按[翻译与质检卡](skills/s3-ai-translate-and-qa.md)使用离线工作台或已获准的 API，比较前后译文。

## 从哪里继续

| 手头的目标 | 入口 |
|---|---|
| 找出游戏文本、保留变量和标签、验证写回 | [接入与提取](skills/s1-s2-inspect-and-extract.md) · [引擎排雷卡](knowledge/README.md) |
| 让多人协作的译文保持同一套术语、声线和格式 | [AI 试校](skills/s3-ai-translate-and-qa.md) · [ParaTranz 同步](skills/s3-s4-paratranz-sync.md) |
| 查缺字和截断、做可回滚补丁、适配更新 | [实机与发布](skills/s5-s6-font-test-release.md) |
| 处理漫画的授权、识字、嵌字和复核 | [漫画排雷卡](knowledge/comics-localization.md) |

[工具索引](tools/INDEX.md)只列通用工具。遇到游戏特有格式，可让 AI 参考[范例](recipes/README.md)编写小脚本，在副本上验证后再用。

一个项目直接用[建档模板](templates/PROJECT_ONBOARDING_TEMPLATE.md)。同时维护两个以上项目时，再按[多项目工作区](skills/multi-project-workspace.md)隔离分支和素材，共用一份工具。

## 许可

[MIT](LICENSE) 适用于本仓原创文档、脚本和虚构样例。第三方游戏、漫画、字体、插件及译文的使用与分发另看各自授权；见[数据边界](LOCALIZATION_POLICY.md)。
