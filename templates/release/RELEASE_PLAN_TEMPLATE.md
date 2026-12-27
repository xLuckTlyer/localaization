# 《〈游戏名〉》发布计划

- 目标与范围：〈测试或正式、受众、平台、游戏构建号、补丁版本〉
- 补丁形态：〈L1 `Overlay` / L2 `Sidecar` / L3 `DiffInstaller`（说明选型依据；玩家端零 Python）〉
- 负责人、渠道与时间：〈公开署名、首发和备用渠道、时间〉
- 产物位置：〈补丁 ZIP、外置 `.sha256`、实机截图、上个可用版本〉

## 发布前

- [ ] 开发者端跑 `tools/release/build_env/check_build_env.py --engine <engine>` 核验构建工具与依赖。
- [ ] 核对新增、覆盖/差分与移除清单；确认字体许可（如 SIL OFL 1.1 全文、IPA 1.0 改名）与根层 [PATCH_INFO.txt](PATCH_INFO_TEMPLATE.txt)。
- [ ] 按[发布工具说明](../../tools/release/README.md)用 `New-PatchKitPackage.ps1`（或纯 Overlay 用 `New-ReleasePackage.ps1`）构建并通过 `Test-ReleasePackage.ps1 -PackageMode <mode>` 校验，逐项复核警告。
- [ ] 在另一份干净副本完成全新安装、旧版升级、启动读档（含旧存档）与对称卸载（确认不触碰存档且能逐字节还原），记录版本与截图。
- [ ] 填好[公告](ANNOUNCEMENT_POST_TEMPLATE.md)，从发布渠道回下载并核对 `.sha256`，试用反馈入口。

## 发布后

- 〈日期、负责人〉按[反馈表](FEEDBACK_AND_QA_TEMPLATE.md)复查阻断问题。
- 安装失败或资源误传时：〈撤包、通知、恢复步骤及复发条件〉。
