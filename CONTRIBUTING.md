# 参与贡献指南

欢迎通过 Issue 或 Pull Request 完善「本地化来」（LocaLaization）！

## 欢迎哪些贡献

- **引擎排雷卡（`knowledge/`）**：补充实测验证过的引擎踩坑与解法，沿用统一四段式结构（`适用条件` → `已知死路` → `造轮子做法` → `通关断言`）。
- **通用工具改进（`tools/`）**：修复边界缺陷、完善测试覆盖、保持 MT 产线与构建自检纯 Python 3 标准库零依赖。
- **参考范例与模板（`recipes/`、`templates/`、`examples/`）**：补充清晰脱敏的引擎适配范例、发布模板或离线体验样例。

## 提交红线

1. **严禁提交商业或受保护资产**：不含任何商业游戏原文件/文本/完整导出、未授权商业字体、截图原图或客户资料（详见 [数据与隐私边界](LOCALIZATION_POLICY.md)）。
2. **严禁提交真实凭据或本机路径**：Token / API Key 只从环境变量读取；脚本、测试与文档中不留个人绝对路径。
3. **保持编码与索引同步**：
   - 含中文的 `.ps1` 脚本必须使用 **UTF-8 with BOM + CRLF**（兼容 Windows PowerShell 5.1）。
   - `.bat` 启动器必须为 **纯 ASCII + CRLF**。
   - 在 `tools/` 新增可执行脚本时，请同步登记至 [tools/INDEX.md](tools/INDEX.md)。
4. **外部仓库内容只引来源**：本仓正文仅收录原创或亲手实测验证过的通用经验与工具；如需推荐其他开源项目的专项方法或脚本，请只附上游链接与简短导读，勿搬运对方代码副本或将他人专论正文直接并入本仓。

## 提交前本地自测

在仓库根目录执行以下两条命令，确认全部离线测试与密钥检查通过：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\git\Test-GitSafety.ps1
```

测试完全离线运行，不需要网络、游戏本体或任何密钥。
