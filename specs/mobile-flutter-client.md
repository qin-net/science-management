# Flutter Android 客户端（Web → APK）

- 状态：进行中（代码完成，`flutter analyze` 与 `flutter test` 通过；未打包 APK）
- 需求映射：`PROJ-01`、`READ-01`、`HOME-01`、`WRITE-05`；界面与交互对齐 `web/` 现有 Next.js 客户端。
- 目标平台：Android（Flutter 3.38 / Dart 3.10）；本轮只完成代码与静态验收，不执行 APK 打包。

## 1. 问题、目标与范围

**问题**：现有 ResearchOS 只有 Next.js Web 客户端，移动端无法直接安装使用。需要用 Flutter 提供可安装的 Android 客户端，复用同一套后端 API、权限和真实状态，不能另起一套数据或伪造成功。

**目标**：

- 新增 `mobile/researchos_mobile/` Flutter 工程，包含登录/注册、工作区、首页概览、项目列表与项目详情、文献导入/检索、阅读器、任务、笔记、组会、稿件、PaperAgent、成员/设置等核心流程。
- 直接调用 `http(s)://<后端>/api/v1`；服务端地址可在登录页和设置页修改；开发默认 `http://10.0.2.2:8000`（Android 模拟器访问宿主机）。
- 复用后端 Cookie 会话：登录后保存 `Set-Cookie` 中的 `ros_session`，后续请求携带 `Cookie`；退出或 401 时清除。
- 所有列表与详情展示真实 API 数据；加载、空、错误、无权限、归档只读状态必须显式呈现。
- viewer 不得看到写操作入口；归档项目只读；请求失败显示服务端 `error.code/request_id` 的可读说明。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 复制或改写后端 | 复用现有 `/api/v1` 契约 |
| 原生 PDF 画布/字符框高亮、Monaco、React Flow、3D 星图 | 这些依赖 Web 专有能力；本轮保留解析文本块阅读，重交互页面留在 Web |
| DOCX/PDF 二进制稿件导出 | 后端只提供 `docx/pdf/tex`；移动端本轮只做可预览复制的 `tex`，二进制导出留在 Web |
| 离线缓存与后台同步 | 需要新的冲突/同步协议，本轮不做 |
| 打包 APK 或签名 | 用户明确要求先只完成代码 |
| 新的数据库迁移或 API | 客户端只消费已验收接口 |

## 2. 用户场景与行为

1. **登录/注册**：输入服务器地址、邮箱、密码；成功后进入首页；注册需显示名称和至少 10 位密码；失败显示 `invalid_credentials` 等真实错误。
2. **首页**：列出当前账号的工作区；可切换工作区；展示概览统计、下次组会、最近事件、提醒和项目卡片；member+ 可新建项目；viewer 隐藏新建。
3. **项目详情**：概览、文献、任务、笔记、组会、稿件、PaperAgent、成员与设置以标签页呈现；归档项目顶部显示只读标识并禁用写操作。
4. **文献**：分页列出项目文献、解析状态与版本；上传 PDF（`POST .../papers?filename=`，`application/pdf`）；按 DOI/arXiv 导入；通过后端检索并按 DOI/arXiv 导入结果；打开阅读器。
5. **阅读器**：展示文献元数据、版本、解析任务状态；分页读取解析文本块；可选页面问答、贡献总结、中英翻译；写笔记。问答/总结失败必须显示真实错误，不生成占位答案。
6. **任务/笔记**：分页列表；member+ 新建、编辑状态/负责人、删除；负责人必须来自工作区成员；viewer 只读。
7. **组会/稿件**：组会分页、新建与改期（发送绝对时刻 `starts_at`，避免设备时区与组会时区不一致时平移）；稿件列表、版本、导出后端支持的 LaTeX 源码（`format=tex`）；DOCX/PDF 二进制导出与富文本协同编辑留在 Web。
8. **PaperAgent**：显示配置状态；列出模板、运行、输出和实验；启动运行可带问题、模板、输出模式、入口配置和 base64 附件；可暂停、查看输出/实验。所有状态来自外部服务。
9. **设置**：修改服务器地址、查看当前账号、通知偏好、退出登录；修改地址后要求重新登录。

角色规则：workspace owner/admin/member 为可写；viewer 只读；非成员由后端返回 404；归档项目写请求由后端返回 409。

## 3. 数据与接口

### 3.1 传输与认证

- Base URL 由用户在登录页输入，保存到 `SharedPreferences`；请求路径统一 `/api/v1`。
- `POST /api/v1/auth/login` 与 `/auth/register` 返回 200/201 并 `Set-Cookie: ros_session=...; HttpOnly; SameSite=Lax`。客户端只保存 Cookie 对，不解析用户密码。
- 每个请求带 `Accept: application/json`；有 Cookie 时带 `Cookie: ros_session=...`。不发送 `Origin`，因此后端 CSRF 守卫放行。
- 401 `not_authenticated`/`session_expired` 统一清除本地会话并回到登录页。

### 3.2 核心端点

| 领域 | 端点 |
| --- | --- |
| 认证 | `POST /auth/login`、`POST /auth/register`、`GET /auth/me`、`POST /auth/logout` |
| 工作区 | `GET /workspaces`、`GET /workspaces/{id}/projects`、`GET /workspaces/{id}/overview`、`GET /workspaces/{id}/members` |
| 项目 | `GET/PATCH /projects/{id}`、`POST /workspaces/{id}/projects` |
| 文献 | `GET /projects/{id}/papers?limit=`、`POST /projects/{id}/papers?filename=`、`POST /projects/{id}/papers/import`、`POST /projects/{id}/papers/search`、`GET /projects/{id}/papers/{paperId}`、`POST .../versions/{versionId}/parse`、`GET .../versions/{versionId}/blocks`、`POST .../versions/{versionId}/ask`、`POST /projects/{id}/papers/{paperId}/summary` |
| 任务/笔记 | `GET/POST /projects/{id}/tasks`、`PATCH/DELETE /projects/{id}/tasks/{taskId}`、`GET /projects/{id}/tasks/dependency-options`、`GET/POST /projects/{id}/notes`、`PATCH/DELETE /projects/{id}/notes/{noteId}` |
| 组会/稿件 | `GET/POST /projects/{id}/meetings`、`PATCH /projects/{id}/meetings/{meetingId}`、`POST .../meetings/{meetingId}/cancel`；`GET /projects/{id}/research-questions`、`GET/PUT .../research-questions/{questionId}/manuscript`、版本导出 `GET .../manuscript/versions/{versionNo}/export` |
| PaperAgent | `GET .../paperagent/status`、`GET .../paperagent/templates`、`GET/POST .../paperagent/runs`、`GET /runs/{id}`、`GET /runs/{id}/outputs`、`/experiments`、`POST /runs/{id}/pause`、`POST /runs/{id}/import` |
| 事件/通知 | `GET /projects/{id}/events?limit=`、`GET /notifications`、`POST /notifications/{id}/read`、`POST /notifications/read-all`、`GET/PUT /notifications/preferences` |

响应结构以 `web/src/lib/types.ts` 和后端 `schemas.py` 为准；客户端不猜测字段，缺失字段按空值展示。

### 3.3 Android 配置

- `AndroidManifest.xml` 增加 `INTERNET` 权限；为本地 HTTP 开发允许 cleartext（发布环境应使用 HTTPS）。
- 应用名 `ResearchOS`；包名 `com.researchos.researchos_mobile`。
- 文件上传使用 `file_picker`，仅允许单个 PDF/附件；上传前做大小与类型提示，最终限制以后端为准。

## 4. 可复现验收标准

| 编号 | Given/When/Then | 检查 |
| --- | --- | --- |
| M1 | 未登录打开应用 → 显示服务器地址与登录表单；错误凭据 → 显示服务端错误，不进入首页 | `flutter test` 登录页用例 |
| M2 | 登录成功 → 保存 Cookie；重启应用 → 调用 `/auth/me` 恢复会话；401 → 清除并回登录 | 会话单元测试 + 手工 |
| M3 | 首页加载失败 → 显示错误码/重试；空工作区 → 空状态；viewer → 无新建入口 | widget/手工 |
| M4 | 项目详情切换八个标签；归档项目写按钮禁用 | 手工 + 代码审查 |
| M5 | 文献列表分页、上传 PDF、DOI/arXiv 导入、检索导入均调用真实端点 | 手工（后端可用时） |
| M6 | 阅读器加载版本/文本块；问答/总结失败显示真实错误，不插入占位文本 | 手工 |
| M7 | 任务/笔记创建、更新、删除遵守角色与归档限制 | 手工 |
| M8 | 组会/稿件列表与导出调用真实端点 | 手工 |
| M9 | PaperAgent 未配置/不可达/运行中/完成均显示对应状态；启动透传模板、模式、setup | 手工（mock 或线上） |
| M10 | 设置修改服务器地址后会话失效并要求重新登录 | 单元测试 + 手工 |

静态验收命令：

```bash
cd mobile/researchos_mobile
flutter analyze
flutter test
```

本轮不运行 `flutter build apk`。

## 5. 技术决策与风险

- **D-1 原生 Flutter，不嵌 WebView**：核心流程用 Material 3 原生组件；PDF 画布、Monaco、React Flow 等 Web 专有能力明确留在 Web 端，避免“假完成”。
- **D-2 Cookie 会话复用**：不改后端鉴权；Cookie 存于 `SharedPreferences`，属于本机私有存储。高风险环境应改用 Android Keystore，本轮记录为后续项。
- **D-3 无新依赖后端**：客户端只消费现有接口，后端零改动；接口失败按 `error.code` 翻译为中文说明。
- **风险**：Android 明文 HTTP 仅用于开发；生产必须配置 HTTPS。移动网络下长列表与模型请求可能超时，页面必须提供重试。PDF 原图定位和协同编辑不在本轮范围。

## 6. 实施计划与完成定义

DAG（写集互不重叠）：

1. `mobile.core`：工程、主题、API 客户端、会话、模型、通用组件、登录与导航壳。
2. 依赖 core 后并行：
   - `mobile.home`：首页、项目列表、项目概览。
   - `mobile.read`：文献列表/检索/导入、阅读器。
   - `mobile.tasks`：任务与笔记。
   - `mobile.delivery`：组会与稿件。
   - `mobile.agent`：PaperAgent 面板。
   - `mobile.settings`：设置、成员与通知偏好。
3. `mobile.integration`：路由接线、`flutter analyze`、`flutter test`、修复编译问题。

完成定义：上述文件全部落地；`flutter analyze` 无错误；`flutter test` 通过；README 记录运行方式、默认地址、未完成项；需求表与任务图同步。

## 7. 验收记录（2026-12-07）

在 `E:\HUAWEIAIGC\mobile\researchos_mobile` 实际执行：

```text
$ flutter analyze
Analyzing researchos_mobile...
No issues found! (ran in 1.5s)

$ flutter test
00:01 +23: All tests passed!
```

- 23 项测试：16 项模型/权限解析、3 项登录页 widget（表单/校验/注册切换）、2 项服务器地址切换与规范化、2 项错误码与服务地址单元测试。
- 集成修复：file_picker 13.5 已移除 `FilePicker.platform.pickFiles`/`FilePickerResult`，PDF 上传改用 `FilePicker.pickFile` + `PlatformFile.readAsBytes()`。
- 契约审查后修复：写权限改由 `capabilities` 的 `edit`/`run`/`manage` 判定；检索与解析按 `run` 单独放行；稿件导出改用后端接受的 `format=tex`；组会编辑改发 `starts_at` 绝对时刻；归档/改名通过回调同步到父页面；401 弹出所有已入栈页面；并补齐 `mounted` 检查与 PaperAgent 参数上限校验。
- 代码落地：`lib/features/` 下 auth/shell/home/projects/literature/reader/writing/paperagent/settings 共约 11k 行，直接调用规格第 3.2 节端点。
- **未执行**：`flutter build apk`（用户明确要求本轮不打包）；未在模拟器/真机上连接真实后端做手工 M5–M9；未做原生 PDF 画布、Monaco、React Flow/3D 星图。因此上述手工项仍待后续验收，不能记为已完成。

