# 5 分钟离线体验样例（v1.8）

本目录提供虚构奇幻探索 RPG《荒原商路》的脱敏最小样例（[sample_strings.json](sample_strings.json)、[sample_terms.json](sample_terms.json)、[sample_style_guide.md](sample_style_guide.md)），无需游戏、ParaTranz 账号或联网即可在仓库根目录跑通 MT v1.8 核心闭环（临时产物落入已忽略的 `work_demo/`）：

```powershell
# 1. 只读盘点快照（各文件 × 阶段条数、英文照搬、换行与直引号）
python -B .\tools\mt\inspect_pz_snapshot.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json

# 2. 从已校成品（stage >= 5）抽样，生成风格指南提炼包与 .meta.json 盲测清单
python -B .\tools\mt\extract_style_samples.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --out .\work_demo\style_extract_prompt.md

# 3. 锁定风格指南后切批，动态注入命中术语并封签哈希
python -B .\tools\mt\build_web_packs.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --style-guide .\examples\sample_style_guide.md --out-dir .\work_demo\packs

# 4. v1.8 全库确定性风格精检（自动检出样例里的译腔与跨条术语漂移）
python -B .\tools\mt\style_lint.py --strings .\examples\sample_strings.json --terms .\examples\sample_terms.json --worldview non-cn --report .\work_demo\style_lint.json --render-md .\work_demo\style_lint.md

# 5. v1.8 导出零噪音纯中文剧本 + manifest（用于顺读审校与 enrich-patch 双语核真）
python -B .\tools\mt\render_script.py export --strings .\examples\sample_strings.json --out .\work_demo\review_script.md
```

完成后可双击打开离线工作台 [web_workbench.html](../tools/mt/web_workbench.html) 载入 `work_demo\packs\pack_001.json` 体验手工搬运与实时校验，或查看 `work_demo\style_lint.md`、`work_demo\review_script.md`；清理时直接删除 `work_demo\` 即可。完整五步流见 [S3 行动卡](../skills/s3-ai-translate-and-qa.md) 与 [MT 工具说明](../tools/mt/README.md)。
