# Presenton 自托管集成：生成、轮询与可编辑 PPTX 归档（MEET-03 / AUDIT-04）

## 1. 问题、目标与范围

现有组会 PPTX 由浏览器 PptxGenJS 离线生成，服务端只校验/归档成员上传的附件；Presenton
只核对过版本与许可证，未接入。本切片实现真实的 Presenton HTTP 客户端：提交 ResearchOS
幻灯片内容（JSON 或 Markdown），轮询异步任务，下载可编辑 PPTX，用现有 OOXML 读取器校验
页数后私有存储并提供下载。

### 目标

- `POST /api/v1/projects/{id}/presentations/generate`：校验内容、调用 Presenton、轮询、
  下载、校验、存库，返回 SHA-256、大小、页数和私有下载地址。
- `GET /presentations`、`GET /presentations/{id}`、`GET /presentations/{id}/file`：
  沿用项目权限；viewer 可读，外部用户 404，归档项目写 409。
- 未配置（空 `PRESENTON_BASE_URL`）→ 503 `presenton_unavailable`，绝不伪造成功。
- 上游失败/超时/非 PPTX → 502 明确错误且不存产物；认证失败与临时 5xx 有区分。

### 非目标

- 不自研幻灯片编辑器；不保证 Presenton 的视觉、字体和中文溢出（需桌面验收）。
- 不替换五种离线主题（MEET-06/AUDIT-04 的 PptxGenJS 验收保持不变）。
- 不在 API 进程渲染 PPTX；不自动改写既有周报归档 ZIP。

### 需求映射

| ID | 范围 |
| --- | --- |
| MEET-03 | 从 ResearchOS 内容生成组会 PPTX 的可选 Presenton 路径 |
| AUDIT-04 | 生成产物可由现有 OOXML/PPTX 管线校验与下载 |

## 2. 行为

1. 成员提交 `slides`（标题+正文）或 `markdown`，可选 `n_slides/template/language`。
2. 服务端生成 Markdown 内容，计算 `source_sha256`，调用 Presenton generate。
3. 按配置间隔轮询状态；临时 5xx/连接失败按 `PRESENTON_MAX_RETRIES` 重试；完成时若返回
   `download_url` 则下载，否则使用配置的下载路径。
4. 下载必须为 `PK` zip 且通过 `meeting_ppt.parse_presentation`（至少一页），否则 502。
5. 成功产物写入 `generated_presentations`（字节、SHA-256、大小、页数、模板、语言、
   来源哈希），下载响应 `private, no-store` + attachment。
6. 上游报告 failed 时 502 `presenton_generation_failed`，数据库不新增行。

## 3. 端点与配置

默认按 Presenton v3 自托管 API（路径可按部署版本覆盖）：

| 方法 | 默认路径 | 请求/响应 |
| --- | --- | --- |
| POST | `/api/v1/presentation/generate` | `{content,n_slides,language,template,export_as:"pptx"}` → `presentation_id` |
| GET | `/api/v1/presentation/{presentation_id}` | `{status, download_url}` |
| GET | `/api/v1/presentation/{presentation_id}/download` | PPTX 字节 |

认证：配置 key 时发送 `Authorization: Bearer <PRESENTON_API_KEY>`。下载 URL 若是绝对地址，
必须与 `PRESENTON_BASE_URL` 同源，防止 SSRF。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `PRESENTON_BASE_URL` | 空 | 空即 503 |
| `PRESENTON_API_KEY` | 空 | SecretStr，仅环境变量 |
| `PRESENTON_GENERATE_PATH` | `/api/v1/presentation/generate` | 可按版本覆盖 |
| `PRESENTON_STATUS_PATH` | `/api/v1/presentation/{presentation_id}` | 支持 `{presentation_id}` |
| `PRESENTON_DOWNLOAD_PATH` | `/api/v1/presentation/{presentation_id}/download` | 无 `download_url` 时 |
| `PRESENTON_TIMEOUT_SECONDS` | 30（≤120） | 单次 HTTP |
| `PRESENTON_POLL_SECONDS` | 2（0.05–30） | 轮询间隔 |
| `PRESENTON_MAX_WAIT_SECONDS` | 180（≤900） | 总等待 |
| `PRESENTON_MAX_RETRIES` | 3（0–10） | 临时错误重试 |
| `PRESENTON_MAX_DOWNLOAD_BYTES` | 50 MiB | 下载上限 |
| `PRESENTON_DEFAULT_SLIDES` | 8 | 未传 `n_slides` 且无 slides 时 |
| `PRESENTON_LANGUAGE` / `PRESENTON_TEMPLATE` | `Chinese` / `general` | 默认 |

请求体上限：slides ≤60，单个正文 ≤8000，总内容 ≤200000 字符；NUL 拒绝。

## 4. 验收标准

| 编号 | Given/When/Then | 证据 |
| --- | --- | --- |
| P1 | 真实 `httpx` 调假 Presenton：断言 Bearer 头、请求体形状、一次 503 重试、两次状态轮询、下载。 | `test_presenton.py::test_presenton_client_sends_shape_retries_polls_and_downloads` |
| P2 | API 生成成功：存库、SHA/大小/页数正确、viewer 可列表和下载、外部 404、归档写 409。 | `test_presenton_generate_stores_private_pptx_and_serves_it_to_readers` |
| P3 | 未配置：`presenton.client` 为 None，生成 503 `presenton_unavailable`。 | `test_presenton_unconfigured_is_explicit_503` |
| P4 | 上游 failed：502，列表为空，绝不写成功行。 | `test_presenton_failed_generation_is_not_stored` |
| P5 | 下载非 PPTX：502 `presenton_invalid_pptx`，不存行。 | `test_presenton_rejects_non_pptx_download` |
| P6 | 错误 API key：`presenton_auth_failed`。 | `test_presenton_bad_api_key_is_reported` |

## 5. 技术决策与风险

- 异步轮询是 Presenton 的文档化模型；同步阻塞 await 会隐藏长任务失败。
- 产物存储复用成果包的私有附件约定（PostgreSQL 字节 + SHA-256 + attachment），并用现有
  `meeting_ppt` OOXML 读取器验证可编辑性；不重写 026 的离线模板链路。
- 端点路径可配置，因为不同 Presenton 版本可能使用 `/api/v1/ppt/...` 或不同下载字段。
- Presenton 依赖外部 LLM（OpenAI/Ollama）和渲染器，约 1.5–2.5G RSS，超过宿主 1130M
  窗口，必须可选启动，测试只用假服务。

## 6. 部署与运行手册

```bash
export PRESENTON_API_KEY="$(openssl rand -hex 24)"
export PRESENTON_LLM_API_KEY="sk-..."          # 或设置 PRESENTON_OLLAMA_URL
docker compose -f docker-compose.presenton.yml --profile presenton up -d
# .env
PRESENTON_BASE_URL=http://127.0.0.1:5000
PRESENTON_API_KEY=...
# 如部署版本不同：覆盖 PRESENTON_GENERATE_PATH / STATUS_PATH / DOWNLOAD_PATH
```

验证：`curl -H "Authorization: Bearer $PRESENTON_API_KEY" "$BASE/api/v1/templates"`（若该版本
提供模板列表）；或调用本 API 生成并下载。测试窗口不启动 compose，只跑本地假服务。

## 7. 验证记录

- `uv run pytest -q tests/test_presenton.py` → `6 passed`（真实 `httpx`，127.0.0.1 假
  Presenton HTTP 服务；PPTX 为本地构造的合法 OOXML）。
- 组合回归（Notebook + PPT 导入 + 成果包归档 + 三个新集成）→ `33 passed`（另含模型/迁移漂移检查为 34 passed）。
- 未启动真实 Presenton，未在 PowerPoint/LibreOffice 目视验收中文、字体和溢出；实际
  Presenton 版本路径需按部署覆盖并复验。
