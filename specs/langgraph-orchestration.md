# LangGraph 文献 Agent 编排

状态：完成（AUDIT-02 第一切片）。关联 [037](037-p1-literature-agent-two-tools.md)、[020](020-p1-literature-analysis.md) 和 [analysis-eval-contract](analysis-eval-contract.md)。目标是用真实 `langgraph` 库替换手写的单步状态机，作为现有文献分析 Agent 的编排引擎，同时保持公开 API、数据库调用账本、权限、预算、外发围栏和引用校验不变。

## 问题、目标与范围

- 问题：`literature_analysis.advance` 用一段手写控制流串起本地检索、模型决策、公开搜索、证据写入和终态处理，节点边界和执行路径不可见，也难以复用 LangGraph 的图语义与后续检查点能力。
- 目标：把一次 `advance` 建模为编译后的 `StateGraph`，节点与条件边真实存在于图中；API、持久化行、事件、`model_calls` 账本和错误语义不变。
- 范围：只迁移文献分析流的单轮推进。问答总结（specs/007/008）、PaperQA2 适配、其他 Agent 流程和后台调度器保持原样。
- 非目标：不引入 LangGraph 检查点、持久化 state 或托管平台；不改变迁移、表结构、响应字段、额度算法或公开搜索策略。

## 用户场景与行为

`POST /projects/{id}/agent-executions/analysis/{execution_id}/advance` 和自动 worker 都调用同一个 `literature_analysis.advance`；内部改由图执行，外部行为不变：

1. `search_local`：按检查点重读已授权块，只检索项目当前解析版本，计算本轮是否允许继续本地补查、是否允许一次显式公开搜索，并构造模型输入。
2. `decide`：在同一事务内预留一次模型调用并提交，再走既有 `model.call` 网关；返回后重新加锁，只有 `call_id` 匹配且运行仍为 `running` 时才采用结果。
3. 条件边：模型要求 `external_search` 时进入 `search_public`；否则进入 `draft`；失败、取消或越权时直接 `finalize`。
4. `draft`：校验决策结构、查询与来源编号；本地补查记录 `search_requested`，`insufficient` 直接成功结束，非法决策失败结束。
5. `validate_evidence`：仅在报告路径执行，逐条调用 `record_evidence`，把每个来源编号映射到当前解析的项目内块，再发布产物；`ApiError` 映射为 `source_changed` / `publication_rejected`。
6. `search_public`：先做唯一一次外发预留（复用共享搜索额度），提交预留与模型结算后才发起 Crossref；迟到结果仍按运行状态和截止时间围栏丢弃。
7. `finalize`：结算模型调用并提交，返回既有检查点对象。

权限、作者校验、步骤预算、模式冲突、过期预留和取消路径仍在图入口前按原顺序执行。事件新增 `node` 字段，用于从既有事件账本证明图路径；不新增事件种类或响应字段。

## 数据、接口与依赖

- 表、迁移和响应模型不变：`agent_executions`、`analysis_checkpoints`、`model_calls`、`research_evidence`、`artifact_versions`。
- `model_calls` 账本不变：仍按一次模型轮次一条记录，状态与 token 字段语义不变。
- `backend/pyproject.toml` 新增可选依赖 `langgraph = ["langgraph>=0.2"]`；`uv.lock` 锁定 `langgraph` 及其依赖。部署未安装该 extra 时，`build_graph()` 给出明确 `RuntimeError`，核心应用仍可导入，只有该分析流程不可用。
- 图使用真实 `langgraph.graph.StateGraph` 构建并 `.compile()`；进程内缓存同一编译图，请求上下文放在 state 中。

## 验收标准

1. 端点使用假模型和假上游推进一次含本地补查与公开搜索的运行，持久化事件顺序为 `decide` → `draft(search_requested)` → `decide` → `search_public(external_reserved/external_finished)`；Crossref 只收到用户显式关键词。
2. 模型不要求公开搜索时，即使运行已显式授权关键词，也不进入 `search_public`，Crossref 请求数为零。
3. 报告引用只能来自当前项目的当前解析块；产物只包含通过 `record_evidence` 校验的证据编号。
4. A2/A3/A6/A7 语义保持：本地补查、无依据不足、无授权不外发、每次运行最多一次 HTTP 尝试、取消与过期围栏。
5. 直接编译并调用图可完成一轮，不经过 HTTP 层。

## 技术决策与风险

- 选择 `literature_analysis` 而不是 `api/ask.py` 作为首个迁移目标：前者同时具备本地 PDF 检索、显式 Crossref 外发、证据校验和不足结论，最符合 Spec 037；问答总结流没有公开搜索分支。
- 单次 `advance` 是一轮模型交互，因此图不跨越 HTTP 请求；多轮推进仍由检查点和显式 `advance` 驱动。这样不会改变客户端合同和取消语义。
- 模型结算、检查点预留和公开搜索预留的事务边界保持原样；`search_public` 内部先提交再发网络请求，避免进程崩溃后重复外发。
- 风险：LangGraph 版本升级可能改变编译图 API；测试固定 `CompiledStateGraph` 类型并用真实图运行。图状态包含请求期数据库对象，仅进程内使用，未启用持久检查点。

## 实施计划与完成定义

先抽取 `draft` / `validate_evidence` 纯辅助函数，再接入 `search_local → decide → (draft|search_public|finalize) → validate_evidence → finalize` 的条件图，最后补端点路径测试、直接调用图测试和规格证据。完成定义为上述验收标准全部有本地自动化证据。

## 验收证据

2026-12-04，在分支 `local/oss-langgraph`、隔离 PostgreSQL、假模型和假 Crossref 上：

- `uv sync --extra dev --extra langgraph`：成功，锁定 `langgraph==1.2.25`，编译图为 `langgraph.graph.state.CompiledStateGraph`。
- `RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider tests/test_literature_analysis.py tests/test_analysis_eval.py tests/test_langgraph_orchestration.py`：33 通过。既有 18 个文献分析用例和 12 个 A1–A8 回放用例保持通过；新增 3 个编排用例覆盖本地检索→条件公开搜索的节点账本、模型不请求时零外发、以及直接编译/调用图并校验证据。
- `uv run python -c "from researchos.main import app; print(type(app).__name__)"`：输出 `FastAPI`，应用可导入。
- `ruff check researchos/literature_analysis.py tests/test_langgraph_orchestration.py`：通过。
