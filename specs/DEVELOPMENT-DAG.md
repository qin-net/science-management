# ResearchOS 子任务调度方案

上级路线图见 [开发文档第 16 节](../ResearchOS开发文档.md#16-开发分期与验收)。功能范围、阶段与验收状态由 [需求映射](REQUIREMENTS.md) 管理。调度入口为 [task-graph.toml](task-graph.toml)，当前仓库的历史规格和后续工作都可按功能 ID 查回。

## 决策

从两条交付线开始。一条补 P0 的阅读和引用缺口，一条推进 P1 的文献证据到研究方案、稿件和组会交付。第一轮给两个工作会话各发一个契约节点。协调会话负责复验 042、更新图和合并。P2 逐步从已登记的实验与指标接到稿件，P3 逐项立实验规格。

- 前置图是有向无环图。边表示下游运行确实需要的、已验收且已进入集成分支的能力或契约。权限、接口和已落库证据按能力引用。某功能整体仍「进行中」时，已经交付的能力可以单独作为前置。
- 冲突图是无向图。节点的文件白名单重叠或独占资源相同，就在两个节点间连边。迁移链、测试库和固定端口都用同一套排他规则。临时冲突随节点状态释放，功能依赖继续保留。
- `baseline` 引用已落地的能力与原规格证据。`queued` 具有逐文件写集、验收命令与验收标准。`draft` 记录远期顺序或缺少契约的子任务，冻结契约后调整到 `queued`。
- `touches` 是相对于仓库根的精确文件路径，包含新增、删除及重命名前后的路径。按 Windows 大小写不敏感比较。`resources` 声明独占资源。`needs` 声明当前执行环境须具备的能力。`verify` 保存工作目录和参数数组，`acceptance` 保存可交付的判定标准。
- `verify` 节点允许空写集。依赖外部环境的复验等待可用执行环境。只涉及规格的契约节点需要协调者按验收标准审阅，即使结构检查已通过也要保存审阅结果。

## 原型的使用与验收

从仓库根目录运行，原型使用 Python 3.11+ 标准库。

```powershell
python scripts/spec_graph.py --check
python scripts/spec_graph.py --slots 2
python scripts/spec_graph.py --layers
python scripts/spec_graph.py --node read.csl-contract
```

`--check` 核对开发文档功能 ID、需求映射和仓库中存在的编号规格，校验节点结构、前置引用和环，检查未完成需求是否有后续节点。默认 dry-run 按阶段、可解锁的后续节点数和 ID 排序，列出选中的互不冲突节点，以及前置未完成、缺环境、写集或资源冲突、并发额度排队的原因。`--done`、`--running`、`--capability` 是排期场景输入。原型可在无数据库、无工作分支的目录运行。

验收覆盖仓库功能和编号规格。孤立 spec ID 不会被推断成可启动节点。注入环、未知节点和非法路径应退出非零。已选节点两两无冲突，活动节点锁住共享资源，解除锁后可重新排入。只有显式提供相应执行环境的场景才列入 042 复验。

## 现在可发的任务

以下 8 个契约各写一份独立规格，可以同时认领。前两项分占 P0 与 P1 各一个工作会话。后续空出一个会话就能补入下一项。

| 节点 | 交付 | 文件白名单 |
| --- | --- | --- |
| `read.csl-contract` | CSL 格式化文本、样式、错误和样例 | `specs/read-csl-contract.md` |
| `analysis.eval-contract` | 文献 Agent 的离线评测、模型对照、预算和外发边界 | `specs/analysis-eval-contract.md` |
| `read.annotation-contract` | PDF 字符区间和坐标映射、换版和降级 | `specs/pdf-annotation-contract.md` |
| `read.structure-contract` | Docling 对照样本、结构提取和验收 | `specs/pdf-structure-contract.md` |
| `proj.dependencies-contract` | 项目任务依赖、环检测和里程碑 | `specs/task-dependencies-contract.md` |
| `writing.claim-contract` | 论文论断、矩阵单元格与原文版本映射 | `specs/claim-evidence-contract.md` |
| `delivery.gantt-contract` | 组会甘特图的日期快照与成果物 | `specs/meeting-gantt-contract.md` |
| `lab.runner-contract` | 固定实验复跑的输入、隔离、预算和验收 | `specs/lab-runner-contract.md` |

具备独立 Linux 或 CI 执行环境可加 `042.verify`。具备专用测试 PostgreSQL 可加 `proj.timeline-regression` 或 `eng.pytest-isolation`。三项在同一排他域中都占用 pytest 测试实例，图默认每次选择一项。042 已在当前 Git 历史实现，复验结果须对应候选 SHA。分配独立实例或独立 CI 容器后，由协调会话按实际资源隔离边界更新图。

```mermaid
flowchart LR
    A["CSL 导出契约"] --> B["CSL 后端"]
    A --> C["CSL 前端"]
    B --> D["真实下载验收"]
    C --> D
    E["文献 Agent 评测契约"] --> F["离线评测样例"]
    F --> G["文献、方案和周报回归"]
    B -.-|"共享 PostgreSQL 时互斥"| F
```

两份首发契约合并后，`read.csl-backend` 与 `read.csl-ui` 的写集独立。前者和 `analysis.eval-fixtures` 共用 pytest 资源，排在两个时间窗口。两条线都需要浏览器验收时，当前 `scripts/e2e.py` 的 3100、8100、8101 端口分属 Web、API 和控制服务，同机按单通道排队。

## 直接操作

1. **协调会话建立基线。** 先把本调度方案、清单和脚本作为同一提交留在主线，再运行下列 PowerShell 命令。第一条 dry-run 展示全部可派项，第二条选定两条首发线。

   ```powershell
   python scripts/spec_graph.py --slots 20
   python scripts/spec_graph.py --slots 2 --only read.csl-contract --only analysis.eval-contract
   python scripts/spec_graph.py --node read.csl-contract
   python scripts/spec_graph.py --node analysis.eval-contract
   git worktree add -b work/read-csl-contract data/worktrees/read-csl-contract HEAD
   git worktree add -b work/analysis-eval-contract data/worktrees/analysis-eval-contract HEAD
   ```

2. **开两个工作会话。** 在各自 worktree 中打开会话，将下列模板中的节点、原始规格和文件替换为对应信息。CSL 用 [006 §8](006-p0-citation-export.md#8-read-10-稳定且可编辑的-bibtex-引用键) 和 `specs/read-csl-contract.md`。文献 Agent 用 [037](037-p1-literature-agent-two-tools.md)、[交接清单](HANDOFF-037.md) 和 `specs/analysis-eval-contract.md`。

   > 认领节点 `<ID>`。根据给出的原规格和 `python scripts/spec_graph.py --node <ID>` 简报完成任务。只写简报中的文件白名单。按 acceptance 和 verify 完成验收，交回 commit SHA、修改文件、命令与实际结果、耗时及未验证项。遇到缺失契约或越界需求，反馈协调会话。

3. **协调会话维护认领。** 在主工作区的忽略目录 `data/task-state/nodes/<id>.json` 保存状态、owner、base SHA、工作分支、租约 ID、过期时间和资源。协调会话作为唯一写入者，认领时先复算前置和资源，再写临时记录并原子替换文件。工作会话每 15 分钟报告进展，协调者续租，默认 60 分钟过期。到期先标待回收并确认原会话和测试进程退出，再释放资源。返回的结果必须带当前租约 ID。后续如有多个协调者，再把状态检查、资源锁和写入放入同一事务。

4. **验收后放行。** 对每个节点在最新集成基线上重放，核对完整 diff、白名单及验收记录。用 `git diff --name-status --no-renames <base-sha>...<candidate-sha>` 同时看到重命名前后的路径。越界、前置契约变化或 rebase 冲突则退回原节点重做。候选分支上重跑受影响验收。可将互不依赖的候选放到同一集成批次，批次跑一次 `bash scripts/check.sh`，涉及浏览器的切片另跑对应 E2E。候选变更通过后再推进主线。记录集成 SHA、命令、退出码、日志和审阅结果，状态进入 `done`，下游才释放。

5. **按实际状态重算。** 首发两项合并后可以运行以下命令。工作仍在运行时传 `--running <ID>`，它在 dry-run 中继续占用写集、资源和槽位。

   ```powershell
   python scripts/spec_graph.py --slots 20 --done read.csl-contract --done analysis.eval-contract
   python scripts/spec_graph.py --slots 3 --capability linux-ci
   ```

## 提速与扩容

先测两批的交付时长、排队时长、验证耗时、冲突退回数和合并返工。空闲时可提前做就绪契约、测试样例和拆出后的独立面板，避免等待一整批完成。连续两批中两会话都在等待共享资源时，优先修资源冲突再加编写会话。需要三个工作会话时，先预留一个 P1 主线槽。

| 瓶颈 | 执行约定 |
| --- | --- |
| 同实例 pytest | 先使用单一资源锁。隔离节点验收后，按运行唯一标识分配主库、空库和迁移用库；同一实例上的并发实测通过后再拆锁。 |
| Alembic 迁移 | 给写迁移的节点声明独占 `alembic:head`。协调者分配唯一 revision 和当前 `down_revision`，合并前核对唯一 head、升降级路径和模型漂移。日期或时间戳只负责 ID 唯一性。 |
| 后端模型与 Schema | 当前 `models.py` 有 41 个类，`schemas.py` 有 815 行。实际需要并改同一文件时，先迁出受影响域，保留旧导入路径、同一个 Base 和 Alembic 注册契约。 |
| 前端页与共享类型 | 861 行热点是论文阅读器页面，项目页是 563 行。优先按实际冲突抽相关 panel，统一处理共享类型和样式的改动。 |
| 固定端口及假上游 | 同机一个浏览器验收通道。若排队成为主要耗时，再参数化三端口、构建目录、fixture、测试库和控制服务。 |

## 本轮验收记录

- `python scripts/spec_graph.py --check` 和 `python scripts/check_requirements.py` 通过。对应 152 个功能 ID、42 份编号规格、88 个节点、9 层。18 个节点引用历史证据，16 个节点有验收命令，54 个节点待进一步冻结与拆分。
- 基线 dry-run 派得出 8 个互不冲突的契约。模拟两份首发契约验收后，CSL 前后端一起就绪。把 CSL 后端标为运行，文献评测样例显示共享 PostgreSQL 冲突。释放该运行锁后，评测样例可派。
- 注入环、未知前置、目录穿越、漏规格、大小写写集冲突、共享库冲突和缺能力的 10 个检查场景通过。
- 本轮运行调度原型和需求检查。042 远程或 CI 复验按原规格留在队列中。
