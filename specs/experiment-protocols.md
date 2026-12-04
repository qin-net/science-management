# 结构化实验协议与评价模板（LAB-04、LAB-05）

- 状态：进行中（远端验收待补）
- 需求映射：`LAB-04` 目标/变量/对照/指标/消融方案；`LAB-05` 配置、评价脚本、结果模板。
- 依赖：[032](./032-p2-experiment-runs.md)、[033](./033-p2-experiment-input-versions.md)、[036](./036-p2-experiment-metrics.md)、[experiment-statistics.md](./experiment-statistics.md)。

## 1. 问题、目标、范围

**问题**：实验运行、输入版本和已观测指标已经能登记，但「这次实验想回答什么、操纵什么变量、与谁对照、用什么数据划分和指标、怎么做消融」仍散落在文档里。不同成员按各自的划分和指标定义登记，事后无法判断两次结果是否可比；让平台执行用户脚本又会引入任意代码执行风险。

**目标**：为每个项目提供可版本化的结构化实验协议。协议必须完整描述目标、假设、自变量/因变量、对照、数据与划分、固定定义的指标、统计方法、随机种子、计算资源、停止条件和消融计划；内部不一致（划分比例不等于 100%、指标重名、使用未来信息等）必须被服务端拒绝并给出中文原因。协议一经保存即不可变，修改只能创建新版本。同时提供有界的训练配置 schema 和**固定评价模板**：只对用户提供的有限数值数组做白名单计算，返回可核对的数值和精确模板版本，明确标注这是模板自检，不是实验运行，也不持久化结果。

**范围内**

- 项目级实验协议：一个逻辑协议由「项目 + 名称」确定，版本号单调递增；列表与详情读取；创建第一版；以当前最新版本为预期并发版本创建新版本。
- 所有必填小节允许显式未知：`unknowns` 列出决定暂缓的小节；未列入且为空则拒绝。
- 固定评价模板：准确率、宏平均 F1、MSE、MAE、R²；模板定义、输入、输出列、单位、聚合方式全部固定，版本随响应返回。
- 训练配置 schema：优化器枚举、训练轮数、批大小、训练种子、数值超参数范围。
- 项目页实验协议面板：创建/校验/保存，编辑生成新版本并保留旧版本，样例数组模板自检，加载/错误/空/只读状态。
- 权限、归档只读、`private, no-store`、UTC 时间、审计事件。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 执行用户脚本、训练代码或读取仓库/数据集 URL | 本切片只做协议与固定模板自检；执行环境属于 LAB-09/LAB-12 |
| 把模板自检结果写成实验运行或指标 | 结果显式标记 `persisted=false`，不污染已登记实验；真实结果仍走 032/036 |
| 任意的自动评价函数或插件 | 只允许白名单模板，避免任意代码执行 |
| 删除或改写历史版本 | 版本不可变；需要更正时创建新版本 |
| 自动调参、超参搜索、结果图表 | 属于 LAB-13/LAB-14，本切片只校验范围和保存配置 |
| 新模型调用或网络请求 | 纯本地确定性计算 |

## 2. 用户场景与行为

### 2.1 权限与状态

| 操作 | viewer | member | admin / owner | 非成员 |
| --- | --- | --- | --- | --- |
| 读取协议列表/详情/模板定义 | ✓ | ✓ | ✓ | 404 |
| 创建协议第一版 | 403 | ✓ | ✓ | 404 |
| 创建新版本 | 403 | ✓ | ✓ | 404 |
| 运行样例模板自检 | ✓ | ✓ | ✓ | 404 |
| 归档项目读取 | ✓ | ✓ | ✓ | 404 |
| 归档项目写入 | 409 `project_archived` | 409 | 409 | 404 |

- 所有响应带 `Cache-Control: private, no-store`；未登录 401。
- 协议只按项目隔离；用另一个项目路径读取协议 ID 返回 404，不泄露存在性。
- 模板自检不写库、不写事件，因此 viewer 也可运行；它仍然要求登录和项目可见。

### 2.2 协议内容

必填小节：

1. `objective` 研究目标；`hypothesis` 可证伪假设。
2. `independent_variables`、`dependent_variables`、`controls`：自变量、因变量、对照/基线，各至少一项。
3. `dataset`：名称、划分说明、划分方法（`random`/`stratified`/`temporal`）、`future_free` 布尔、`ratios` 的 `train`/`validation`/`test` 百分比。
4. `metrics`：至少一项；每项固定 `name`、`definition`、`direction`（`higher_is_better` 或 `lower_is_better`）；名称不得重复（忽略大小写和首尾空白）。
5. `statistical_method`：统计方法说明。
6. `seeds`：至少一个整数随机种子。
7. `compute_resources`：计算资源说明。
8. `stopping_conditions`：至少一条停止条件。
9. `ablation_plan`：至少一项消融；每项 `name`、`change`、`expected_effect`。
10. `unknowns`：显式未知的小节键列表。

服务端内部一致性校验（全部返回 422，中文 `message`）：

| 条件 | 示例消息 |
| --- | --- |
| 必填小节为空且未列入 `unknowns` | `研究目标不能为空；若尚未确定，请在 unknowns 中声明 objective。` |
| `train + validation + test` 不为 100%（容差 1e-6） | `数据划分比例之和必须为 100%，当前为 95%。` |
| 指标名称重复 | `指标名称重复：Accuracy。` |
| 消融名称重复 | `消融名称重复：w/o augmentation。` |
| `dataset.future_free` 为 false | `数据划分必须保证不使用未来信息（future_free 必须为 true）。` |
| 超参数范围下界大于上界 | `超参数 hidden_size 的最小值不能大于最大值。` |
| 超参数名称重复 | `超参数名称重复：learning_rate。` |
| 空字符串或只有空白 | 对应小节的中文消息 |
| 已填写的小节同时列入 `unknowns` | `已填写的小节不能标记为未知：hypothesis。` |
| `name` 为空/重复 | `协议名称不能为空。` / 409 `protocol_exists` |

所有文本字段有长度上限（目标/假设 2000 字，指标定义 1000 字，列表 30 项等），所有输入有界。

### 2.3 版本与并发

- `POST /projects/{id}/experiment-protocols` 创建逻辑协议和 `version_no=1`。
- `POST /projects/{id}/experiment-protocols/{protocol_id}/versions` 请求体必须带 `expected_version`。它等于当前 `latest_version` 时创建 `version_no+1`；不等时返回 409 `version_conflict` 与 `details.current_version`。
- 逻辑协议名称在项目内唯一；重复创建返回 409 `protocol_exists`。
- 每个版本保存创建者、UTC 创建时间和规范化后的完整内容；不提供更新/删除接口。
- 创建与加版本各写一条 `ResearchEvent`（`experiment_protocol.create`、`experiment_protocol.version`），与数据在同一事务。

### 2.4 固定评价模板与样例自检

模板（`template_version` 固定为 `1.0.0`）：

| id | 输入 | 计算 | 结果列/单位/聚合 |
| --- | --- | --- | --- |
| `accuracy` | `y_true`、`y_pred` 等长数值数组 | 相等元素数 / n | `accuracy`，比例，`mean` |
| `macro_f1` | 同上，元素视为类别标签 | 对真实/预测标签并集的每个类别计算 F1，再取宏平均；分母为 0 时该类 F1 为 0 | `macro_f1`，比例，`mean` |
| `mse` | 等长数值数组 | `mean((y-yhat)^2)` | `mse`，平方单位，`mean` |
| `mae` | 等长数值数组 | `mean(|y-yhat|)` | `mae`，原单位，`mean` |
| `r2` | 等长数值数组 | `1 - SS_res/SS_tot`；`SS_tot=0` 时值返回 `null` 并带说明，绝不返回 NaN | `r2`，无量纲，`identity` |

`POST /projects/{id}/experiment-protocols/evaluate`：

```json
{"template_id": "accuracy", "y_true": [1, 0, 1, 1], "y_pred": [1, 0, 0, 1]}
```

返回 `template_id`、`template_version`、`definition`、`metrics`（每项 `name`/`label`/`value`/`unit`）、`result_template`、`note`、`template_check=true`、`persisted=false`。客户端不能把该响应当成实验运行。

输入约束：两个数组各 1–1000 个元素，长度一致，全部为有限数（拒绝 NaN/±Inf），绝对值不超过 `1e100`。空数组、超长、长度不一致、非有限值均返回 422 与中文原因。没有随机性，相同输入总是得到相同输出。

`GET /projects/{id}/experiment-protocols/evaluation-templates` 返回同样的固定定义，供界面展示「指标定义固定」。

### 2.5 前端面板

项目页新增「实验协议」面板：

- 加载中显示「加载中」；读取失败显示统一错误与重试；没有协议时显示空状态。
- 列表显示协议名称、最新版本、模板和创建时间；选择协议后显示版本历史（旧版本内容可回查）。
- 表单覆盖上述全部小节；指标、消融和超参数可增删行。勾选「显式未知」可把小节标为未定。
- 「保存为第一版」或「保存为新版本」；保存失败保留用户输入并显示中文错误。成功后刷新列表并显示新版本，旧版本仍在历史里。
- 样例自检区：选择固定模板，输入两个逗号分隔的数值数组，显示计算值、模板版本和「这是模板自检，不是实验运行；结果未保存」。
- viewer 与归档项目为只读：显示协议和历史，不显示可提交表单。
- 所有数值来自服务端响应或用户输入，不生成占位结果。

## 3. 数据与接口

### 3.1 迁移与模型

迁移 `0045_experiment_protocols.py`，`down_revision="0044"`，保持单链。

`experiment_protocols`：

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `project_id` | UUID | FK projects，非空 |
| `name` | varchar(200) | 非空；`(project_id, name)` 唯一 |
| `latest_version` | integer | `>= 1` |
| `created_by` | UUID | FK users |
| `created_at` / `updated_at` | timestamptz | 非空 |

`experiment_protocol_versions`：

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `protocol_id` | UUID | FK experiment_protocols，`ON DELETE CASCADE` |
| `version_no` | integer | `>= 1`；`(protocol_id, version_no)` 唯一 |
| `created_by` | UUID | FK users |
| `created_at` | timestamptz | 非空 |
| `content` | JSONB | 非空，规范化后的协议 |

### 3.2 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/projects/{project_id}/experiment-protocols?limit=&offset=` | 分页列表，按 `created_at`/`id` 固定排序 |
| GET | `/api/v1/projects/{project_id}/experiment-protocols/evaluation-templates` | 固定模板定义 |
| POST | `/api/v1/projects/{project_id}/experiment-protocols/evaluate` | 样例数组自检，不落库 |
| GET | `/api/v1/projects/{project_id}/experiment-protocols/{protocol_id}` | 详情，含最近 50 个版本 |
| POST | `/api/v1/projects/{project_id}/experiment-protocols` | 创建第一版 |
| POST | `/api/v1/projects/{project_id}/experiment-protocols/{protocol_id}/versions` | 创建新版本 |

响应一律 `private, no-store`。`POST` 返回创建后的详情（含版本历史）。

### 3.3 训练配置 schema

```json
{
  "optimizer": "adamw",
  "epochs": 30,
  "batch_size": 32,
  "seed": 42,
  "hyperparameters": [
    {"name": "learning_rate", "minimum": 0.00001, "maximum": 0.01, "step": 0.00001}
  ]
}
```

- `optimizer ∈ {sgd, adam, adamw, rmsprop}`；
- `epochs` 1–100000，`batch_size` 1–1000000，`seed` 0–2147483647；
- 超参数最多 50 个，名称唯一，`minimum <= maximum`，`step > 0`（可选）；所有数值有限且有界。

## 4. 验收标准

- Given 活跃项目 member，When 提交完整协议，Then 201、返回 v1、列表与详情可读、事件写入。
- Given 缺少目标且未声明未知，When 保存，Then 422 中文消息。
- Given 划分比例 70/20/15，When 保存，Then 422 且消息含「100%」。
- Given 两个同名指标（忽略大小写），Then 422 且消息含重复名称。
- Given `future_free=false`，Then 422。
- Given 已存在 v1，When 用旧 `expected_version` 创建新版本，Then 409 `version_conflict` 且 `current_version` 正确。
- Given 正确 `expected_version`，Then 创建 v2，v1 内容不变。
- Given viewer，Then 可读列表/详情与运行自检，创建/加版本 403。
- Given 非成员或另一项目路径，Then 404。
- Given 归档项目，Then 读取 200，写入 409 `project_archived`。
- Given accuracy 样例 `[1,0,1,1]` / `[1,0,0,1]`，Then 返回 0.75；macro-F1、MSE、MAE、R² 与手算一致。
- Given 空数组、1001 个值、长度不一致、NaN 或 Inf，Then 422 中文消息。
- Given `SS_tot=0`，Then R² 的 `value` 为 null 且不含 NaN。
- 所有时间返回 UTC；响应无其他项目数据。

## 5. 技术决策与风险

- **两个表而非一个版本化 JSON 大表**：逻辑协议与不可变版本分离，列表不必读大 JSON，版本唯一约束由数据库保证。
- **白名单模板**：评价只允许五个纯函数，不接受代码、表达式或插件；不引入 NumPy，避免额外依赖和平台差异。
- **中文语义校验在服务层**：Pydantic 只做类型与边界；跨字段一致性由 `experiment_protocols.validate_content` 抛出带中文消息的 `ApiError(422, "invalid_protocol")`。
- **未知显式声明**：允许科研早期协议保留空白，但必须勾选未知，避免「忘了填」被当成「确定为空」。
- **不写自检结果**：模板自检没有版本、项目或运行绑定，写入会制造假实验记录。
- **风险**：模板自检只证明输入和公式可用，不证明真实实验可复现；界面和响应都明确标注。未来若需要更多指标，必须新增模板 id 与版本，不改旧定义。

## 6. 实施计划与完成定义

1. 迁移 0045 与模型（追加到 `models.py` 末尾）。
2. `researchos/experiment_protocols.py`：模板、语义校验、数值计算。
3. `schemas.py`：协议、版本、配置、模板请求/响应模型。
4. `api/experiment_protocols.py` 与 `main.py` 注册路由。
5. 后端 pytest：权限、归档、隔离、校验、版本/409、模板正确性、非法数组、UTC、事件。
6. 前端类型、`ExperimentProtocols.tsx`、项目页最小导入、Playwright 用例。
7. 规格、README、REQUIREMENTS 更新；静态检查后提交。

完成定义：上述验收项有测试覆盖；`compileall`、`check_requirements.py`、`npx tsc --noEmit` 通过；本地不执行 pytest/Playwright，远端验收待补。

## 7. 验收证据

本地静态检查与用例已写入，待远端执行：

- `python -m compileall backend/researchos backend/migrations backend/tests/test_experiment_protocols.py`：通过。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- `cd web && npx tsc --noEmit`：通过（无输出）。
- 后端 `backend/tests/test_experiment_protocols.py`、前端 `web/e2e/experiment-protocols.spec.ts`（远端待执行）。
- 未在本地运行 pytest 或 Playwright；未连接真实数据库、模型或网络。
