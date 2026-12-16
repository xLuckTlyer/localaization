# Canonical Local-Only Asset Root Protocol

日期：2026-07-13

本协议解决 linked worktree 中重型、二进制和可再生成本地数据被复制到每个 checkout，导致磁盘占用、重复处理和版本分叉的问题。它不把“内容完整”本身当成 Git 排除理由。

## 核心不变量

- Git tracked 代码按 worktree/分支隔离；local-only 数据属于项目，不属于分支。
- 每个项目同一时刻只登记一个 canonical data root。它可以位于用户管理的固定 本地资产盘项目 worktree 内，只要该 worktree 是项目长期入口且所有工具解析到同一物理根；不得放在可能随任务回收的 `<USER_HOME>\...`。
- 主 checkout、Codex worktree 和其它 IDE 必须访问同一个 canonical root；不得各自产生可长期保留的完整副本。
- `.gitignore` 只负责阻止提交，不提供同步。ignored 目录存在于某个 worktree，不代表其它 worktree 能看到它。
- 不做 C 到 Q、Q 到 C 的双向同步。兼容旧相对路径时使用项目路径适配、环境变量或经过验证的目录 junction；这些只是入口，不是第二份存储。

## 数据角色

canonical root 内按角色分开，项目可调整目录名，但不能混淆所有权：

- `source/`：不可变源素材或来源快照；只保留一份。
- `workspace/`：OCR、提取、译文表、映射、校正记录等当前事实源；只允许项目当前 owner 写入。
- `cache/`：可再生成缓存；不得作为唯一事实源。大缓存默认也放 本地资产盘。
- `output/`：当前可验收输出和候选产物；不在多个 worktree 各留一套“最新版”。
- `archive/`：只有明确保留价值、不能可靠再生成的历史证据才进入；不要把每轮生成物都归档。

Git 保存适合 diff、恢复和复用的轻量耐久事实，包括无具体限制的 OCR/原文文本、译文、术语、决定、revision、feedback、acceptance、manifest、schema、工具和状态。原图、图片型 OCR 证据、字体、模型、缓存、渲染、游戏资源、ParaTranz raw export 和发布包等重型、二进制或可再生成内容保持 ignored。凭据、个人信息、合同或明确分发限制始终优先于体积判断。

## 项目登记

每个项目必须在 `local_asset_roots.json` 中登记；注册表是项目 ID、定位器、角色、允许 writer、迁移状态和项目专属说明的机器可读事实源。Schema 由 `local_asset_roots.schema.json` 定义。其中 `roles` 自 2026-10-12 起只作写门禁元数据，不再限定资产盘点范围（见「资产盘点与比较」）。

项目 README/run state 至少引用该项目 ID，并可补充以下运行态字段：

```text
Canonical local-only root:
Root owner:
Access adapter: direct | env | config | junction
Allowed writers:
Local-only schema/version:
Migration state: unregistered | planned | migrating | canonical | drift-detected | observe-only
Last inventory/hash manifest: <inventory 产出清单路径 + 生成日期>
Inventory manifest (exclude list, root-relative, optional):
```

路径本身可以是机器本地信息；若不适合进入 Git，README 只记录环境变量/配置名和安全相对结构，绝对路径放在项目 local-only 配置中。任务恢复时必须先解析登记根，再运行会写 local-only 数据的工具。

## 资产盘点与比较

`local_asset_governance.py inventory --project <id> --output <file>` 对项目 canonical root 做**递归全量盘点**：不再把登记 `roles` 的名字当子目录筛选，root 下实际存在的文件一律入账（登记目录、未登记顶层目录和根级散文件同等计算）。`roles` 只用于写门禁判定，不限定盘点范围。

清单（schema_version=1）每个文件条目：

- `path`：相对 canonical root 的 POSIX 路径；`top_dir`：路径首段（根级散文件即其文件名）。
- `bytes` / `mtime_ns`：字节数与纳秒级修改时间。
- `sha256`：内容哈希；文件大于 32 MiB（`hash_max_bytes` = 32 × 1024 × 1024）时为 `null`，只列不哈希。

`summary` 字段：

- `file_count`；`top_dirs`（每个顶层目录的 `files` / `bytes` 汇总）。
- `declared_roles_missing`：登记了 `roles` 但盘上不存在的目录名。
- `unregistered_top_dirs`：盘上存在但未登记 `roles` 的顶层目录（含根级散文件）。
- `hash_max_bytes`；`excluded_patterns`。

漂移因此从静默变为显式：README 只登记了一半实物目录、或登记目录已被搬走，都会在 `declared_roles_missing` / `unregistered_top_dirs` 中直接暴露，不需要靠人工比对目录列表发现。

排除清单：项目登记的可选字段 `inventory_manifest`（root 相对路径）指向 `{"exclude": ["<fnmatch glob>", ...]}`；命中的相对路径不入账。声明了但清单文件缺失或结构非法时直接报错（响亮失败），不静默放行。

响亮失败：canonical root 不存在、不可用或不是目录时，`inventory` 报错并以退出码 2 结束（旧行为是静默返回空清单）；`preflight` 同样先拒绝，因此 root 缺失的项目无法用“空清单”掩盖。输出路径必须写在 canonical root 内。

`compare --source-inventory --target-inventory` 逐相对路径分类：

- `identical`：双方都有 `sha256` 且相同。
- `conflict`：双方都有 `sha256` 但不同；或任一方无 `sha256`（文件超过哈希上限）而 `bytes` 不同。
- `source-only` / `target-only`：仅一方存在。
- `large-unverified`：双方都无 `sha256`（均超过 32 MiB）且 `bytes` 相同——哈希无法判定是否同一内容，属“未验证”，需人工复核或另行抽样哈希，不得当作 `identical`。

Windows 长路径：`inventory` 的目录遍历、stat、SHA-256 读取与清单写入统一使用 extended-length path（`\\?\`，UNC 用 `\\?\UNC\`；幂等，非 Windows 不变），因此 canonical root 以下超过 MAX_PATH（260）的既有文件仍可入账，不需要开启系统 LongPathsEnabled（既有决策：暂不开）。遍历不依赖会在超长路径退化的 `Path.resolve()`/`os.path.lexists()`，命中 reparse point 立即报告 root 相对路径；OSError 同样携带路径。根逃逸与 reparse 拒绝语义保持不变。

路径预算测量：`path-budget --project <id> [--budget 240] [--max-path 260] [--limit 50]` 是只读命令，复用 `preflight(read)` 的根解析与 `inventory_manifest` 排除清单，全量统计 root 相对文件的绝对路径长度。输出 `max_absolute_length`/`max_path_entry`/`over_budget_count`/`over_max_path_count`/`over_budget`（超限样例与 `truncated`）/`oversized_segments`（目录段超过 40 字符的样例）/`excluded_patterns`；`--limit` 只截断样例，计数仍为全量。预算或 MAX_PATH 超限是报告结果，命令不改文件、不隐式失败（退出码仍为 0）；由项目据此决定拍平或改名。

## 写入门禁

任何工具准备生成 OCR、提取、译文、构建、截图或其它 ignored 产物前，必须判断目标路径：

1. 已解析 canonical root，且项目登记状态为 `canonical`；或正在执行已授权迁移。
2. 目标不位于 Codex C 盘 worktree 内，除非它是指向 canonical root 的已验证 adapter。
3. 当前任务是该项目 local-only 数据的允许写入者；其它 worktree 只能读，避免并发覆盖。
4. 输出不会创建另一份“权威最新版”。临时文件应可清理，并明确不是事实源。

无法满足时，允许继续只读、tracked 代码编辑和迁移计划生成，但暂停新的重型 local-only 输出。不要通过“先写 C 盘，之后再同步”绕过门禁。

## 迁移规则

迁移不是普通复制。先生成相对路径、字节数、时间、SHA-256 和数据角色清单（即 `inventory` 的全根盘点产物，见「资产盘点与比较」），再分类：

- `identical`：哈希相同，只保留 canonical root 中一份。
- `source-only` / `target-only`：判断是否为唯一事实、仍需使用或可再生成。
- `conflict`：同一相对路径哈希不同；必须指定 winner 或合并规则，不按时间戳盲目覆盖。
- `large-unverified`：双方都超过 32 MiB 而无 SHA-256 且字节数相同；未验证，需人工复核，不得按 `identical` 处理。
- `regenerable-stale`：旧缓存/旧渲染/可重复生成物，验证当前产物后删除，不转存成无期限 archive。
- `unique-evidence`：确有追溯价值且不能再生成，移入 canonical archive 并写明保留理由。

批量复制、移动、覆盖、删除或创建 junction 前，向用户提交一次聚合审批：来源、目标、文件数/字节、冲突策略、保留/删除项、回滚方式。审批后一次完成；不要逐目录重复申请。

迁移完成条件：

1. canonical root 清单和关键哈希验证通过。
2. 所有活跃 worktree 的工具解析到同一物理根。
3. 从至少一个非主 checkout 完成只读/小型写入烟测。
4. 旧副本已按授权删除，或明确标记为待删除且禁止继续写入。
5. README/run state 更新为 `canonical`，不再把旧路径列为可用工作源。

## Worktree 与分支

- worktree 切换、分支同步或任务重启不得改变 canonical root。
- 分支 schema 不兼容时，在 canonical root 内做显式版本迁移或只读兼容，不复制整套数据给分支。
- 共享层成果（adapter/schema/tool）经 workflow event 与独立共享提交进入 `main`；项目分支不合并、不搬运 local-only 数据。
- 退役 worktree 前检查是否仍有普通目录形式的 local-only 文件；有则先迁移，不能只看 `git status` 干净。

## 定位器例外

固定、用户管理的长期项目 worktree 可以作为 canonical root 的定位器，只要该 worktree 不是可回收的 Codex 临时 checkout，且所有活跃工具解析到同一个物理根。项目专属路径、分支和旧路径回滚信息只登记在注册表或项目运行态中，不写入本协议。

本协议不要求把所有项目放进同一个物理目录。要求的是：同一项目只有一个权威根，并且所有 worktree 访问同一份数据。
