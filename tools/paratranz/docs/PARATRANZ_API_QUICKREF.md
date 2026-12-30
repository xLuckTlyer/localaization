# ParaTranz API 速查

[命令示例](../tools/README.md) · [写入与回读清单](PARATRANZ_OPERATION_CHECKLIST.md)

下表使用脚本默认 API 根地址下的相对端点。`{id}` 为正整数项目 ID；`CreateProject` 和 `UploadImage` 无须项目 ID。需要认证时脚本从 `PARATRANZ_TOKEN` 生成 Bearer 请求头。不要将令牌传给不受信任的服务。

## 只读操作

| Action | GET 端点 | 认证与输出 |
| --- | --- | --- |
| Project | `/projects/{id}` | 可选认证（`-OptionalAuth`）；公开项目可匿名读，私密项目（`privacy=2`）需携带令牌，输出元数据、语言与统计 |
| Files | `/projects/{id}/files` | 可选认证（`-OptionalAuth`）；公开项目可匿名读，私密项目（`privacy=2`）需携带令牌，输出文件 ID、名称、计数 |
| Announcements | `/projects/{id}/announcements?page={page}&pageSize={pageSize}` | 可选认证（`-OptionalAuth`）；匿名只见公开公告，成员可能看到 `internal: true` |
| StringsPage | `/projects/{id}/strings?page={page}&pageSize={pageSize}` | 需认证；正数 `-FileId` 追加 `&file={fileId}`，仅取一页 |
| StringsAll | 同上，循环拉取，不按文件过滤 | 需认证，必须指定 `-OutDir` |
| Terms | `/projects/{id}/terms?page={page}&pageSize={pageSize}` | 需认证，可加 `-Text`、`-OrderBy` |
| Artifacts | `/projects/{id}/artifacts` | 需认证，查看导出信息 |
| DownloadArtifact | `/projects/{id}/artifacts/download` | 需认证，用 `-OutFile` 指定 ZIP，省略时写入当前目录 |

`Project`、`Files` 和 `Announcements` 均启用 `-OptionalAuth`：未设 `PARATRANZ_TOKEN` 时匿名读取公开项目；已设令牌时自动携带 Bearer 认证，兼容 `privacy=2` 私密项目（匿名访问返回 404）与成员内部公告。单页 JSON 可直接返回或用 `-OutFile` 保存。公告还支持 `-OutDir`，固定写入 `announcements.json`，同时给出时优先 `-OutFile`。网页词条直达 URL 契约：`https://paratranz.cn/projects/{id}/strings?id={stringId}`（可配合 `qa_check.py --audit-dir --pz-project-id` 生成）。

分页从 1 开始，默认请求 1000 条。以响应的 `results`、`page`、`pageSize`、`rowCount`、`pageCount` 为准；服务器可能降低每页上限。公告、术语和文件抽查均需自行逐页读取。不要把当前页长度当作总数。

`StringsAll` 分别写出原响应 `strings_response_page_0001.json`、当页数组 `strings_page_0001.json` 和汇总 `strings_all.json`，命令返回摘要。缺少总数和页数时，按实际页容量判断短页；未达到已报告的总数或页数就停止会报错。失败目录不得用于回填。

## 写操作

共同要求：先 `-DryRun -Force`，再由人确认具体对象和影响，最后才可移除 `-DryRun`。预演不发请求，不能验证远端权限、当前路径或解析结果。针对 5 项高危文件/术语写操作（`UploadFile`、`UpdateFileTranslation`、`DeleteFile`、`ImportTerms`、`DeleteTerm`），`-DryRun -Force` 额外输出绑定操作、项目、目标路径/ID、覆盖开关与文件 SHA-256 的 12 位 `confirmHash`；真实执行前脚本自动查询项目人数——**多人协作项目（`members > 1` 或人数未知）强制校验匹配的 `-ConfirmHash`**（防跳步或载荷漂移），单人项目（`members <= 1`）可省略但显式传错码仍拒；`UpdateString` 不受此限。

| Action | 方法与端点 | 必要输入及限制 |
| --- | --- | --- |
| CreateProject | `POST /projects` | `-PayloadFile`，建项 JSON |
| UpdateProject | `PUT /projects/{id}` | `-PayloadFile`，只放拟变更字段 |
| UploadImage | `POST /images` | `-FilePath`，图片表单部件带实际 MIME 类型 |
| UploadFile | `POST /projects/{id}/files` | `-FilePath`；`-RemotePath` 仅为目录，省略即根目录 |
| UpdateFileTranslation | `POST /projects/{id}/files/{fileId}/translation` | `-FileId -ExpectedRemotePath -FilePath`，JSON 文件和表单字段 `force` |
| DeleteFile | `DELETE /projects/{id}/files/{fileId}` | `-FileId -ExpectedRemotePath`，连同文件内词条删除 |
| UpdateString | `PUT /projects/{id}/strings/{stringId}` | `-StringId`，至少指定 `-Translation`、`-Stage` 之一 |
| CreateTerm | `POST /projects/{id}/terms` | `-PayloadFile`，单条术语 JSON |
| ImportTerms | `PUT /projects/{id}/terms` | `-FilePath`，JSON 或 CSV；核对 `inserted`、`updated` |
| DeleteTerm | `DELETE /projects/{id}/terms/{termId}` | `-TermId`，先核对术语和变体 |

### 文件和词条

- `UploadFile` 只新增文件。远端目录加本地文件名构成最终路径；同路径返回 `File exists`，不会追加、合并或覆盖。更新译文和删除文件前脚本会按当前文件列表检查 ID 唯一、路径大小写一致。
- `UpdateFileTranslation` 可提交仅含变更行的 JSON 数组，例如 `[{"key":"menu.continue","original":"Continue","translation":"继续"}]`。回读时也要核对未列入的词条。区分字面量 `\n` 与真实换行。
- `-Force` 是执行开关，`-ForceOverwrite` 才把表单 `force=false` 改为 `true`。**双向强置 `stage=1` 陷阱**：`UpdateFileTranslation` 即使在 `force=false` 下，仍会把更新的非空译文强制置为 `stage=1`——既会把 `uid=null, stage=3` 的已校对条目降为 `stage=1`，也会忽略载荷中显式写入的 `"stage": 0` 强升为 `stage=1`（与新建文件 `POST /files` 保留逐条 `stage` 的行为相反）。`-ForceOverwrite` 还会改写已校对乃至锁定的 `stage=9` 条目。受保护条目必须在客户端过滤排除出局部数组，并在批写前以单文件金丝雀回读验证。
- 单条更新只接受 `-Stage` 为 0、1、2、3、5，拒绝 `-Status`；脚本仅将显式传入的 `-Translation` / `-Stage` 写入请求体，仅改阶段不会误发空译文清空线上文本（确需清空再显式传 `-Translation ''`）。新建导入文件（`POST /files`）时，非空译文省略阶段记为 1；显式 `"stage": 0` 可保留预填译文但计为未翻译，2 可能标为争议。以本次回读为准。
- 共译建议评论流（参考端点，尚未封装为脚本 Action）：`GET /comments?project={id}&type=text&tid={stringId}` 读取词条评论，`POST /comments`（JSON 体 `{"project": id, "type": "text", "tid": stringId, "content": "..."}`）发表审校建议；实测 `POST /comments` 对目标词条的 `translation`、`stage`、`uid`、`updatedAt` 与 `version` 零副作用，适合对他人已编辑或争议词条留建议（发表前先 `GET` 去重，写入仍需人工确认）。
- 空原文或仅含标记的词条可能被隐藏。按文件比对 `total`、`hidden` 和实际可见数。`context` 的 HTML 转义和标签大小写可能变化；应逐项核对，不能因此忽略原文或译文差异。

### 项目和术语

- 建项按网页表单准备 `name`、`desc`、`logo`、`game`、`license`、`source`、`dest`、`privacy` 和 `extra`。游戏键来自 `GET /config/games`，未收录时用 `other`。设置只提交变更字段，例如 `extra.reviewMode`；勿整份回传项目响应。
- 图片支持 JPG、JPEG、PNG、GIF、WebP、BMP。预演只核对路径和大小，真实上传检查扩展名。将响应 `url` 用作 `logo` 需单独执行 `UpdateProject`。
- 术语字段包括 `term`、`translation`、`pos`、`variants`、`note`、`caseSensitive`。CSV 表头可能随语言变化，优先 JSON。重复导入可能产生重复条目，改术语不会同步改正文。
