# 通用工具索引

路径相对仓库根。Python 命令行工具用 `python 路径 --help`；PowerShell 用 `Get-Help 脚本路径 -Full` 或看同目录说明。Py = Python 3，PS = PowerShell 5.1。 

| 名称 | 路径 | 用途 | 依赖 |
|---|---|---|---|
| 快照盘点 | [tools/mt/inspect_pz_snapshot.py](mt/inspect_pz_snapshot.py) | 统计文件、阶段、换行与引号 | Py |
| 专名与声线 | [tools/mt/prescan_entities.py](mt/prescan_entities.py) | 筛选隐性定译和角色对白 | Py |
| 风格抽样 | [tools/mt/extract_style_samples.py](mt/extract_style_samples.py) | 生成已校样本和盲测清单 | Py |
| 切包 | [tools/mt/build_web_packs.py](mt/build_web_packs.py) | 按指南、术语与上下文生成翻译/试校/独立二审批次 | Py |
| 离线工作台 | [tools/mt/web_workbench.html](mt/web_workbench.html) | 逐包交换提示词、译文与独立二审结果 | 浏览器 |
| 批量翻译 | [tools/mt/run_mt_api.py](mt/run_mt_api.py) | 预演或提交翻译/二审批次、维护跨批台账 | Py；执行需模型服务 |
| 译文 QA | [tools/mt/qa_check.py](mt/qa_check.py) | 校验译文、标点、拼音/零汉字与换行，审计指南并汇总二审报告 | Py |
| 全库精检 | [tools/mt/style_lint.py](mt/style_lint.py) | 全语料检查角色禁词、译腔、错字异体与跨片专名漂移 | Py |
| 剧本审读 | [tools/mt/render_script.py](mt/render_script.py) | 导出纯中文剧本、富化多语核真补丁并按旧值守卫回写 | Py |
| ParaTranz | [tools/paratranz/tools/Invoke-Paratranz.ps1](paratranz/tools/Invoke-Paratranz.ps1) | 读取公告与快照（兼容私密项目），预演或执行授权更新 | PS；按接口需令牌 |
| 后台截图 | [tools/utils/capture_window.py](utils/capture_window.py) | 按标题抓取指定窗口 | Windows、Py、Pillow |
| Patch Kit 打包 | [tools/release/New-PatchKitPackage.ps1](release/New-PatchKitPackage.ps1) | 按 spec 构建 Overlay/Sidecar/DiffInstaller 零原版补丁包 | PS |
| Patch Kit 模板 | [tools/release/patch_kit/patch_spec.example.json](release/patch_kit/patch_spec.example.json) | 零原版补丁 spec 示例与一键安装/卸载模板套件 | PS |
| 构建环境自检 | [tools/release/build_env/check_build_env.py](release/build_env/check_build_env.py) | 开发者端 10 秒离线核验构建依赖与本地工具哈希 | Py |
| 打包 | [tools/release/New-ReleasePackage.ps1](release/New-ReleasePackage.ps1) | 从暂存目录生成覆盖式发布补丁包 | PS |
| 验包 | [tools/release/Test-ReleasePackage.ps1](release/Test-ReleasePackage.ps1) | 按 `-PackageMode` 核验 Overlay/Sidecar/DiffInstaller 包结构、BOM 与哈希 | PS |
| 商店资料 | [tools/release/Get-SteamStoreInfo.ps1](release/Get-SteamStoreInfo.ps1) | 获取 Steam 游戏资料 | PS、网络 |
| 提交安全 | [tools/git/Test-GitSafety.ps1](git/Test-GitSafety.ps1) | 检查暂存新增行中的疑似密钥 | PS、Git |
| 工作区核对 | [tools/git/Test-WorktreeContext.ps1](git/Test-WorktreeContext.ps1) | 核对分支、路径与工作区状态 | PS、Git |
