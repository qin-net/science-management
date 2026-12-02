# 041 PDF 与解析图像的 S3 对象存储

## 1. 需求
READ-01 支持私有 S3 对象存储。开发模式保留本地实现。上传校验、解析任务、版本读取和导出权限沿用现有流程。

## 2. 流程
上传在本地校验大小、格式和 SHA-256，随后以既有版本键写入对象桶。浏览器通过已认证的应用接口读文件，单段 Range 返回 206，无效边界返回 416。Worker 分块下载到隔离的临时目录，验证大小与哈希后交给现有解析器。对象不存在时返回 410，存储不可用时返回 503。派生图像也存入同桶，沿用版本和解析任务归属。

## 3. 配置与恢复
本地为默认模式。部署可启用 STORAGE_BACKEND=s3，通过 STORAGE_S3_BUCKET、STORAGE_S3_REGION 和可选 STORAGE_S3_ENDPOINT 配置，身份使用 AWS SDK 的标准凭证链。应用层保留访问控制。存储准备检查验证临时空间和桶内写权限。API 与 Worker 使用一致的存储配置。删除文献时在事务内排队清理其 PDF 和派生对象，失败按退避时间重试。

## 4. 验收
- O1 私有桶中的 PDF 完成上传、解析、下载和 Range 读取，旧版本可读。
- O2 viewer 可读，跨项目拒绝，未认证请求不会取桶内容，桶拒绝匿名。
- O3 缺失对象、网关不可用与删除清理的重试可重复验证。
- O4 已有本地存储复制后核对尺寸、哈希和当前图像引用，默认本地测试通过。
- O5 开发机验收期间代理和代理运营系统保持运行，临时停机容器按原 ID 恢复。
- O6 在私有测试桶模式下，从浏览器上传并渲染 PDF，使用真实 Web 入口请求区间并核对 206、Content-Range 与 PDF 文件头。换版、裁图和带出处问答沿用浏览器用例复验。

## 5. 依赖与实施
复用 Boto3，可选安装。开发使用校验过的 VersityGW 二进制，仅绑定环回。先补存储策略与清理迁移，再接通应用和校验命令。迁移以当前 0032 为父版本。

## 6. 验收证据

运行浏览器验收需先安装 Web 依赖、Playwright Chromium 和后端的 `s3` 可选依赖。从仓库根目录执行以下命令。验收脚本会创建独立 PostgreSQL 数据目录、私有测试桶和临时凭证。

```bash
E2E_VERSITYGW=/path/to/versitygw backend/.venv/bin/python scripts/e2e.py reader.spec.ts ask.spec.ts --workers=1
```

### 新开发机验收（2026-12-02 至 12-03）

VersityGW v1.11.0 使用 POSIX 后端与环回端口。Linux amd64 包的 SHA-256 为 `93210fa3fb055ef27a9d5910cba97d6eb8b5a409bbe59fb824ecc4a55242e9d3`，与官方发布清单一致。测试使用独立临时桶和生成的测试凭证。[官方发布](https://github.com/versity/versitygw/releases/tag/v1.11.0)

- `TEST_VERSITYGW=… .venv/bin/python -m pytest -q tests/test_s3_storage.py tests/test_foundation.py::test_models_and_migrations_do_not_drift`。2 passed。覆盖签名、匿名拒绝、viewer、跨项目、206/416、旧版读取、图像产物、410/503、迁移校验正反例与清理重试。
- `.venv/bin/python -m pytest -q tests/test_import.py tests/test_figures.py tests/test_parsing.py`。43 passed、1 skipped。该次缺少公开论文样本。补入 SHA-256 为 `bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697` 的公开论文后，独立工作树与新库中运行 `tests/test_parsing.py::test_c1_real_paper`，1 passed。Ruff 与 mypy（64 个源文件）同时通过。
- `jar-app-container` 和 `es-tmd` 的冷备份与 Elasticsearch 数据卷通过 SHA-256 校验。测试时两个容器均已按原 ID 恢复。代理和运营容器保留原实例，`simpleplane-update.service` 重启计数为 0。
- Chromium 26 passed。新开发机运行 Next.js 生产构建、API、解析 Worker 和独立私有测试桶。真实论文上传、PDF.js 渲染与重载通过。通过 Web 入口请求 `bytes=0-4`，收到 206、正确的 `Content-Range` 和 `%PDF-`。版本切换、旧版引用跳转、图表裁图、跨项目访问、过期会话与带出处问答通过。问答用例使用本地测试模型。验收发现图表与问答面板共享组件键会重复显示图表，修复后通过原用例。
- 全量后端在 300–368 MiB 限额下触及进程内存上限，尚无全量通过结果。

## 7. 部署与已有数据

使用 `uv sync --directory backend --frozen --extra s3` 安装存储依赖。先创建私有桶，然后设置 `STORAGE_BACKEND=s3`、`STORAGE_S3_BUCKET` 和对应区域。外部部署使用 HTTPS。API 和 Worker 使用相同的桶、身份和端点。授权范围包括 `ws/*` 的 GetObject、PutObject、DeleteObject，以及该前缀的 ListBucket。准备检查还需 `health/*` 的 PutObject 与 DeleteObject。

切换已有本地部署时，先暂停研究工作台的写入和解析。保持原有对象键，将 `STORAGE_DIR/ws` 的内容复制到目标桶的 `ws/`。在运行迁移前配置数据库和目标桶，执行 `backend/.venv/bin/python scripts/check_s3_migration.py`。校验脚本比较每个数据库引用的 PDF 尺寸、SHA-256 和图像字节，发现差异时退出 1 并标出版本 ID。校验成功后切换 API 与 Worker 的存储模式。保留原本地目录用于验证和回退。更换 S3 桶之前排空旧桶的清理队列。`STORAGE_DIR` 继续用于临时文件。

存储清理出现暂时错误时，Worker 在 30 秒后重试。文献已从数据库删除时，尚待清理的对象无法通过应用接口读取。上传成功后数据库提交失败会尝试立即清理对象，双重故障可能留下孤立键，可依据源数据库引用核查。零散或多段 Range 可由服务器以完整对象响应。
