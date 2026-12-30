# 通用工具索引

路径相对仓库根。Python 命令行工具用 `python 路径 --help`；PowerShell 用 `Get-Help 脚本路径 -Full` 或看同目录说明。Py = Python 3，PS = PowerShell 5.1。 

| 名称 | 路径 | 用途 | 依赖 |
|---|---|---|---|
| 快照盘点 | [tools/mt/inspect_pz_snapshot.py](mt/inspect_pz_snapshot.py) | 统计文件、阶段、真/转义换行、疑似技术 ID、术语自检与事件候选 | Py |
| 专名与声线 | [tools/mt/prescan_entities.py](mt/prescan_entities.py) | 筛选隐性定译和角色对白 | Py |
| 风格抽样 | [tools/mt/extract_style_samples.py](mt/extract_style_samples.py) | 生成已校样本和盲测清单（低 stage 可 `--fallback-stage` 现状采样） | Py |
| 切包 | [tools/mt/build_web_packs.py](mt/build_web_packs.py) | 生成翻译/试校/二审批次（含 `context` 膨胀提醒、`--omit-context`、`\|\|<id>\|\|` 分组） | Py |
| 离线工作台 | [tools/mt/web_workbench.html](mt/web_workbench.html) | 逐包交换提示词、译文与独立二审结果（支持可选 `consistency` 档） | 浏览器 |
| 批量翻译 | [tools/mt/run_mt_api.py](mt/run_mt_api.py) | 预演或提交翻译/二审批次（透传标签/字节约束、二审拦硬异常）、维护跨批台账 | Py；执行需模型服务 |
| 译文 QA | [tools/mt/qa_check.py](mt/qa_check.py) | 校验译文/标点/拼音/零宽/括号变量/字节上限/成对标签/术语与换行；二审支持硬异常门禁、分卡、BOM CSV/标点分表、直达链接与补丁导出 | Py |
| 全库精检 | [tools/mt/style_lint.py](mt/style_lint.py) | 全语料检查角色禁词、译腔、错字、虚词叠字、异体与跨片专名漂移 | Py |
| 剧本审读 | [tools/mt/render_script.py](mt/render_script.py) | 导出纯中文剧本、富化多语核真补丁并按旧值与盲读双语核真硬锁回写 | Py |
| ParaTranz | [tools/paratranz/tools/Invoke-Paratranz.ps1](paratranz/tools/Invoke-Paratranz.ps1) | 读取公告与快照（兼容私密项目），预演吐 12 位确认码，多人高危写强制 `-ConfirmHash` | PS；按接口需令牌 |
| 字体体检 | [tools/utils/audit_font_metrics.py](utils/audit_font_metrics.py) | 只读体检垂直度量、CJK/拉丁视觉中线、拉丁 `H` 基线漂移、居中标点、TTF 绕向与许可 | Py、fontTools |
| 字体校准 | [tools/utils/calibrate_font.py](utils/calibrate_font.py) | 按需校准字面缩放、基线偏移、`hhea`/`OS/2` 行高与 TTF 绕向修复（`--fix-winding` 清失效 hinting） | Py、fontTools |
| 字体实机画廊 | [tools/utils/build_font_gallery.py](utils/build_font_gallery.py) | 生成跨引擎离线字体对照画廊与硬门禁（原版首位/同源依据/等分辨率/硬伤阻断；支持手机 1:1 特写轮播） | Py（裁切按需 Pillow） |
| 后台截图 | [tools/utils/capture_window.py](utils/capture_window.py) | 按标题/句柄抓取指定窗口客户区（含 DPI 裁切与黑帧检测） | Windows、Py、Pillow |
| 试玩反馈伴侣 | [tools/utils/playtest_companion/README.md](utils/playtest_companion/README.md) | 跨引擎 S5 后台托盘伴侣：`Alt+Q` 定格画红框/写备注、采日志增量与 `issues.jsonl` 落盘 | Windows、Py、Pillow |
| Unity Mono 探针 | [tools/unity/scan_mono_il.py](unity/scan_mono_il.py) | Unity Mono `ldstr`→UI 扫描、场景覆写交叉检查、`disasm`/`callers` 与 Harmony 反射硬门禁（详参[说明](unity/README.md)） | Py；实扫需 Mono.Cecil |
| Patch Kit 打包 | [tools/release/New-PatchKitPackage.ps1](release/New-PatchKitPackage.ps1) | 按 spec 构建 Overlay/Sidecar/DiffInstaller 零原版补丁包 | PS |
| Patch Kit 模板 | [tools/release/patch_kit/patch_spec.example.json](release/patch_kit/patch_spec.example.json) | 零原版补丁 spec 示例与一键安装/卸载模板套件 | PS |
| 构建环境自检 | [tools/release/build_env/check_build_env.py](release/build_env/check_build_env.py) | 开发者端 10 秒离线核验构建依赖与本地工具哈希 | Py |
| 打包 | [tools/release/New-ReleasePackage.ps1](release/New-ReleasePackage.ps1) | 从暂存目录生成覆盖式发布补丁包 | PS |
| 验包 | [tools/release/Test-ReleasePackage.ps1](release/Test-ReleasePackage.ps1) | 按 `-PackageMode` 核验 Overlay/Sidecar/DiffInstaller 包结构、BOM 与哈希 | PS |
| 商店资料 | [tools/release/Get-SteamStoreInfo.ps1](release/Get-SteamStoreInfo.ps1) | 获取 Steam 游戏资料 | PS、网络 |
| 提交安全 | [tools/git/Test-GitSafety.ps1](git/Test-GitSafety.ps1) | 检查暂存新增行中的疑似密钥 | PS、Git |
| 工作区核对 | [tools/git/Test-WorktreeContext.ps1](git/Test-WorktreeContext.ps1) | 核对分支、路径与工作区状态 | PS、Git |
