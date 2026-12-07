"""Research DNA (specs/research-dna.md, EXTRA-04).

Seven explanatory activity indicators computed from stored workspace records. Each dimension
returns its definition, explicit integer formula, cap, bounded evidence IDs and a data-coverage
flag. Nothing here is an ability score, a ranking or model output: dimensions with no records
return `value = None`, never a fabricated zero, and there is no composite value.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import func, select, union
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from researchos import reading
from researchos.models import (
    AgentExecution,
    ArtifactVersion,
    ExperimentArtifact,
    ExperimentRun,
    LiteratureMatrixCell,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    Note,
    Paper,
    Project,
    ResearchEvent,
    ResearchPlan,
    ResearchPlanVersion,
    ResearchQuestion,
    Task,
    WeeklyReportVersion,
)
from researchos.schemas import (
    DnaDimension,
    DnaEvidence,
    DnaSelfAssessmentPolicy,
    DnaSummary,
    DnaWindow,
    ResearchDna,
)

CAP = 100
ACTIVITY_DAYS = 90
MAX_EVIDENCE_IDS = 50
# Bounded content scan: current manuscript drafts are read only up to this many rows.
MAX_WRITING_ROWS = 200

READING_TARGET = 20
EXPERIMENT_TARGET = 10
CODE_TARGET = 5
WRITING_TARGET = CAP
WRITING_VERSION_WEIGHT = 20
WRITING_WORD_UNIT = 10
EXPRESSION_TARGET = 10
MANAGEMENT_TARGET = 20
METHOD_TARGET = 10

DNA_KEYS = (
    "reading",
    "experiment",
    "code",
    "writing",
    "expression",
    "management",
    "method",
)

DimensionKey = Literal[
    "reading", "experiment", "code", "writing", "expression", "management", "method"
]
DimensionScope = Literal["user", "workspace"]
WindowBasis = Literal["current_pdfs", "current_manuscripts", "last_90_days"]

DISCLAIMER = (
    "Research DNA 的七个维度由本工作区真实记录按公开公式归一化为 0–100 的解释性活动指标。"
    "它不是能力判断，也不是能力评分、排名或模型判断；没有记录的维度不显示数值，也不参与任何综合分。"
)

SUMMARY_RULE = (
    "先逐个维度检查是否有真实记录，再只对有记录的维度应用固定公式；"
    "不使用模型，不计算综合分，不把自评并入指标。"
)

SELF_ASSESSMENT_NOTE = (
    "现有表没有可表示“自评”的受约束类型：project_memories.kind 仅允许 "
    "fact/context/preference/constraint。因此自评只在本次请求响应中校验并返回，"
    "不写入数据库、刷新后丢失，也不会并入任何计算指标。"
)

_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_LATIN = re.compile(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*")


def capped_value(raw: int, target: int) -> int:
    """Integer-only normalisation; target is always positive and the result is capped at 100."""
    if raw <= 0:
        return 0
    return min(CAP, raw * CAP // target)


def word_units(text: object) -> int:
    """Count CJK characters plus Latin/number runs, so Chinese drafts are not undercounted."""
    if not isinstance(text, str):
        return 0
    return len(_CJK.findall(text)) + len(_LATIN.findall(text))


def _scope(workspace_id: uuid.UUID, project_id: uuid.UUID | None):
    if project_id is None:
        return (Project.workspace_id == workspace_id, Project.status == "active")
    return (Project.workspace_id == workspace_id, Project.id == project_id)


def _window(basis: WindowBasis, since: datetime | None, until: datetime) -> DnaWindow:
    return DnaWindow(since=since, until=until, basis=basis)


def _count(db: Session, statement) -> int:
    return int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)


def _bounded_ids(db: Session, statement, column) -> tuple[list[uuid.UUID], bool]:
    rows = list(db.scalars(statement.order_by(column).limit(MAX_EVIDENCE_IDS + 1)))
    return rows[:MAX_EVIDENCE_IDS], len(rows) > MAX_EVIDENCE_IDS


def _evidence(
    key: str, label: str, count: int, ids: list[uuid.UUID] | None = None, truncated: bool = False
) -> DnaEvidence:
    return DnaEvidence(key=key, label=label, count=count, ids=ids or [], truncated=truncated)


def _dimension(
    *,
    key: DimensionKey,
    label: str,
    scope: DimensionScope,
    definition: str,
    formula: str,
    target: int,
    raw: int,
    window: DnaWindow,
    evidence: list[DnaEvidence],
    empty_reason: str,
) -> DnaDimension:
    measured = raw > 0
    return DnaDimension(
        key=key,
        label=label,
        scope=scope,
        definition=definition,
        formula=formula,
        cap=CAP,
        target=target,
        raw=raw,
        value=capped_value(raw, target) if measured else None,
        status="measured" if measured else "no_data",
        data_coverage=measured,
        empty_reason=None if measured else empty_reason,
        window=window,
        evidence=evidence,
    )


def compute(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
) -> ResearchDna:
    generated_at = datetime.now(UTC)
    since = generated_at - timedelta(days=ACTIVITY_DAYS)
    scope: Literal["workspace", "project"] = "project" if project_id is not None else "workspace"

    dimensions = [
        _reading(db, workspace_id, project_id, user_id, since, generated_at),
        _experiment(db, workspace_id, project_id, user_id, since, generated_at),
        _code(db, workspace_id, project_id, user_id, since, generated_at),
        _writing(db, workspace_id, project_id, user_id, since, generated_at),
        _expression(db, workspace_id, project_id, user_id, since, generated_at),
        _management(db, workspace_id, project_id, user_id, since, generated_at),
        _method(db, workspace_id, project_id, user_id, since, generated_at),
    ]

    measured = [item for item in dimensions if item.data_coverage]
    no_data = len(dimensions) - len(measured)
    if measured:
        values = "；".join(f"{item.label} {item.value}" for item in measured)
        headline = (
            f"共 {len(dimensions)} 个维度，{len(measured)} 个有记录，{no_data} 个无记录。"
            f"有记录：{values}。无记录维度不显示数值；本页不是能力判断。"
        )
    else:
        headline = (
            f"共 {len(dimensions)} 个维度，0 个有记录，{no_data} 个无记录。"
            "当前没有可用于计算的活动记录；本页不是能力判断。"
        )
    summary = DnaSummary(
        total=len(dimensions),
        measured=len(measured),
        no_data=no_data,
        headline=headline,
        rule=SUMMARY_RULE,
    )
    policy = DnaSelfAssessmentPolicy(
        persisted=False,
        range_min=0,
        range_max=5,
        note=SELF_ASSESSMENT_NOTE,
    )
    return ResearchDna(
        generated_at=generated_at,
        scope=scope,
        project_id=project_id,
        dimensions=dimensions,
        summary=summary,
        self_assessment=policy,
        disclaimer=DISCLAIMER,
    )


def _reading(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    current_pdfs = (
        db.scalar(
            select(func.count())
            .select_from(Paper)
            .join(Project, Project.id == Paper.project_id)
            .where(*scope, Paper.current_version_id.is_not(None))
        )
        or 0
    )
    latest = (
        select(ResearchEvent.object_id.label("version_id"), ResearchEvent.event_type)
        .ext(distinct_on(ResearchEvent.object_id))
        .where(
            ResearchEvent.workspace_id == workspace_id,
            ResearchEvent.actor_id == user_id,
            ResearchEvent.project_id.is_(None),
            ResearchEvent.object_type == "paper_version",
            ResearchEvent.event_type.in_((reading.MARKED, reading.CLEARED)),
        )
        .order_by(
            ResearchEvent.object_id,
            ResearchEvent.created_at.desc(),
            ResearchEvent.id.desc(),
        )
        .subquery()
    )
    read_q = (
        select(Paper.id.label("paper_id"))
        .join(latest, latest.c.version_id == Paper.current_version_id)
        .join(Project, Project.id == Paper.project_id)
        .where(
            *scope,
            Paper.current_version_id.is_not(None),
            latest.c.event_type == reading.MARKED,
        )
    )
    note_q = (
        select(Note.paper_id.label("paper_id"))
        .join(Paper, Paper.id == Note.paper_id)
        .join(Project, Project.id == Paper.project_id)
        .where(
            *scope,
            Note.author_id == user_id,
            Note.paper_id.is_not(None),
            Note.created_at >= since,
            Note.created_at <= until,
            Paper.current_version_id.is_not(None),
        )
        .distinct()
    )
    read_count = _count(db, read_q)
    note_count = _count(db, note_q)
    unioned = union(read_q, note_q).subquery()
    raw = int(db.scalar(select(func.count()).select_from(unioned)) or 0)
    read_ids, read_truncated = _bounded_ids(db, read_q, Paper.id)
    note_ids, note_truncated = _bounded_ids(db, note_q, Note.paper_id)
    return _dimension(
        key="reading",
        label="阅读",
        scope="user",
        definition=(
            "近 90 天你留下笔记或批注的当前 PDF，与你在当前 PDF 上标记读过的文献按论文去重；"
            "阅读标记是个人事件，不计入共享活动流。"
        ),
        formula=(
            "raw = 去重后的{已读当前 PDF}∪{近 90 天有笔记的当前 PDF}；"
            f"value = min({CAP}, raw × {CAP} ÷ {READING_TARGET})"
        ),
        target=READING_TARGET,
        raw=raw,
        window=_window("current_pdfs", since, until),
        evidence=[
            _evidence("read_current", "已读当前 PDF", read_count, read_ids, read_truncated),
            _evidence("noted_current", "有笔记的当前 PDF", note_count, note_ids, note_truncated),
            _evidence("current_pdfs", "当前 PDF（覆盖率参考）", current_pdfs),
        ],
        empty_reason="no_current_pdfs" if current_pdfs == 0 else "no_reading_or_notes",
    )


def _experiment(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    outcome = ExperimentRun.record["outcome"].astext
    filters = (
        *_scope(workspace_id, project_id),
        ExperimentRun.created_by == user_id,
        ExperimentRun.created_at >= since,
        ExperimentRun.created_at <= until,
    )
    rows = db.execute(
        select(outcome, func.count())
        .join(Project, Project.id == ExperimentRun.project_id)
        .where(*filters)
        .group_by(outcome)
    ).all()
    counts = {value: count for value, count in rows}
    completed = counts.get("completed", 0)
    failed = counts.get("failed", 0)
    # Pending rows are created by reruns before any result exists; they are not completed or
    # failed trials and must not inflate the activity value or its evidence ids (S4).
    raw = completed + failed
    ids, truncated = _bounded_ids(
        db,
        select(ExperimentRun.id)
        .join(Project, Project.id == ExperimentRun.project_id)
        .where(*filters, outcome.in_(("completed", "failed"))),
        ExperimentRun.id,
    )
    return _dimension(
        key="experiment",
        label="实验",
        scope="user",
        definition=(
            "近 90 天你在活跃项目中登记的实验运行数；completed 与 failed 都算记录，"
            "记录本身不代表实验能力或结果可靠。"
        ),
        formula=(
            "raw = completed 运行数 + failed 运行数；"
            f"value = min({CAP}, raw × {CAP} ÷ {EXPERIMENT_TARGET})"
        ),
        target=EXPERIMENT_TARGET,
        raw=raw,
        window=_window("last_90_days", since, until),
        evidence=[
            _evidence("completed_runs", "completed", completed),
            _evidence("failed_runs", "failed", failed),
            _evidence("experiment_runs", "登记的运行", raw, ids, truncated),
        ],
        empty_reason="no_experiment_runs",
    )


def _code(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    experiment_q = (
        select(ExperimentArtifact.id)
        .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
        .join(Project, Project.id == ExperimentRun.project_id)
        .where(
            *scope,
            ExperimentArtifact.created_by == user_id,
            ExperimentArtifact.created_at >= since,
            ExperimentArtifact.created_at <= until,
        )
    )
    agent_q = (
        select(ArtifactVersion.id)
        .join(AgentExecution, AgentExecution.id == ArtifactVersion.execution_id)
        .join(Project, Project.id == AgentExecution.project_id)
        .where(
            *scope,
            AgentExecution.created_by == user_id,
            ArtifactVersion.created_at >= since,
            ArtifactVersion.created_at <= until,
        )
    )
    experiment_count = _count(db, experiment_q)
    agent_count = _count(db, agent_q)
    experiment_ids, experiment_truncated = _bounded_ids(db, experiment_q, ExperimentArtifact.id)
    agent_ids, agent_truncated = _bounded_ids(db, agent_q, ArtifactVersion.id)
    raw = experiment_count + agent_count
    return _dimension(
        key="code",
        label="代码与产物",
        scope="user",
        definition=(
            "近 90 天你登记的实验附件与 Agent 产物版本。系统没有 GitHub/代码仓库接入，"
            "这里只统计可核对的产物线索，不代表代码质量或可运行性。"
        ),
        formula=(
            f"raw = 实验附件数 + Agent 产物版本数；value = min({CAP}, raw × {CAP} ÷ {CODE_TARGET})"
        ),
        target=CODE_TARGET,
        raw=raw,
        window=_window("last_90_days", since, until),
        evidence=[
            _evidence(
                "experiment_artifacts",
                "实验附件",
                experiment_count,
                experiment_ids,
                experiment_truncated,
            ),
            _evidence("agent_artifacts", "Agent 产物", agent_count, agent_ids, agent_truncated),
        ],
        empty_reason="no_code_or_artifacts",
    )


def _writing(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    base = (
        select(ManuscriptVersion.id)
        .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .join(Project, Project.id == ResearchQuestion.project_id)
    )
    version_q = base.where(
        *scope,
        ManuscriptVersion.created_by == user_id,
        ManuscriptVersion.created_at >= since,
        ManuscriptVersion.created_at <= until,
    )
    versions_saved = _count(db, version_q)
    version_ids, version_truncated = _bounded_ids(db, version_q, ManuscriptVersion.id)

    current_rows = db.execute(
        select(ManuscriptVersion.id, ManuscriptVersion.content)
        .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .join(Project, Project.id == ResearchQuestion.project_id)
        .where(
            *scope,
            ManuscriptVersion.created_by == user_id,
            ManuscriptVersion.version_no == Manuscript.latest_version,
        )
        .order_by(ManuscriptVersion.created_at.desc(), ManuscriptVersion.id)
        .limit(MAX_WRITING_ROWS + 1)
    ).all()
    content_truncated = len(current_rows) > MAX_WRITING_ROWS
    current_rows = current_rows[:MAX_WRITING_ROWS]
    words = 0
    current_ids: list[uuid.UUID] = []
    for version_id, content in current_rows:
        current_ids.append(version_id)
        words += word_units((content or {}).get("draft") if isinstance(content, dict) else "")
    raw = versions_saved * WRITING_VERSION_WEIGHT + words // WRITING_WORD_UNIT
    return _dimension(
        key="writing",
        label="写作",
        scope="user",
        definition=(
            "近 90 天你保存的稿件版本数，加上你当前稿件草稿的词数；"
            "中文按字、英文/数字按词计。字数不代表论文质量或完成度。"
        ),
        formula=(
            f"raw = 版本数 × {WRITING_VERSION_WEIGHT} + 草稿词数 ÷ "
            f"{WRITING_WORD_UNIT}（整数除法）；"
            f"value = min({CAP}, raw)"
        ),
        target=WRITING_TARGET,
        raw=raw,
        window=_window("current_manuscripts", since, until),
        evidence=[
            _evidence(
                "versions_saved", "保存的稿件版本", versions_saved, version_ids, version_truncated
            ),
            _evidence(
                "current_manuscripts",
                "当前稿件",
                len(current_rows),
                current_ids,
                content_truncated,
            ),
            _evidence("draft_word_units", "当前草稿词数", words),
        ],
        empty_reason="no_authored_manuscripts",
    )


def _expression(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    meeting_q = (
        select(Meeting.id)
        .join(Project, Project.id == Meeting.project_id)
        .where(
            *scope,
            Meeting.created_by == user_id,
            Meeting.created_at >= since,
            Meeting.created_at <= until,
        )
    )
    pptx_q = (
        select(ResearchEvent.object_id)
        .join(Project, Project.id == ResearchEvent.project_id)
        .where(
            *scope,
            ResearchEvent.actor_id == user_id,
            ResearchEvent.event_type == "meeting.pptx",
            ResearchEvent.created_at >= since,
            ResearchEvent.created_at <= until,
        )
    )
    report_q = (
        select(WeeklyReportVersion.id)
        .join(Project, Project.id == WeeklyReportVersion.project_id)
        .where(
            *scope,
            WeeklyReportVersion.created_by == user_id,
            WeeklyReportVersion.created_at >= since,
            WeeklyReportVersion.created_at <= until,
        )
    )
    meetings = _count(db, meeting_q)
    pptx = _count(db, pptx_q)
    reports = _count(db, report_q)
    meeting_ids, meeting_truncated = _bounded_ids(db, meeting_q, Meeting.id)
    pptx_ids, pptx_truncated = _bounded_ids(db, pptx_q, ResearchEvent.object_id)
    report_ids, report_truncated = _bounded_ids(db, report_q, WeeklyReportVersion.id)
    raw = meetings + pptx + reports
    return _dimension(
        key="expression",
        label="表达",
        scope="user",
        definition=(
            "近 90 天你登记的组会、生成组会 PPTX 的事件与保存的周报版本。"
            "系统没有演讲、录音或出勤记录，因此只统计这些有记录的表达行为。"
        ),
        formula=(
            "raw = 登记组会数 + 生成 PPTX 次数 + 保存周报版本数；"
            f"value = min({CAP}, raw × {CAP} ÷ {EXPRESSION_TARGET})"
        ),
        target=EXPRESSION_TARGET,
        raw=raw,
        window=_window("last_90_days", since, until),
        evidence=[
            _evidence("meetings_registered", "登记组会", meetings, meeting_ids, meeting_truncated),
            _evidence("meeting_pptx", "生成组会 PPTX", pptx, pptx_ids, pptx_truncated),
            _evidence("weekly_reports", "保存周报版本", reports, report_ids, report_truncated),
        ],
        empty_reason="no_meeting_or_report_records",
    )


def _management(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    managed_q = (
        select(Task.id)
        .join(Project, Project.id == Task.project_id)
        .where(
            *scope,
            Task.created_by == user_id,
            Task.status != "cancelled",
            Task.created_at >= since,
            Task.created_at <= until,
        )
    )
    completed_q = (
        select(Task.id)
        .join(Project, Project.id == Task.project_id)
        .where(
            *scope,
            Task.assignee_id == user_id,
            Task.status == "done",
            Task.completed_at.is_not(None),
            Task.completed_at >= since,
            Task.completed_at <= until,
        )
    )
    plan_q = (
        select(ResearchPlanVersion.id)
        .join(ResearchPlan, ResearchPlan.id == ResearchPlanVersion.plan_id)
        .join(ResearchQuestion, ResearchQuestion.id == ResearchPlan.question_id)
        .join(Project, Project.id == ResearchQuestion.project_id)
        .where(
            *scope,
            ResearchPlanVersion.created_by == user_id,
            ResearchPlanVersion.created_at >= since,
            ResearchPlanVersion.created_at <= until,
        )
    )
    managed = _count(db, managed_q)
    completed = _count(db, completed_q)
    plans = _count(db, plan_q)
    managed_ids, managed_truncated = _bounded_ids(db, managed_q, Task.id)
    completed_ids, completed_truncated = _bounded_ids(db, completed_q, Task.id)
    plan_ids, plan_truncated = _bounded_ids(db, plan_q, ResearchPlanVersion.id)
    raw = managed + plans
    return _dimension(
        key="management",
        label="管理",
        scope="user",
        definition=(
            "近 90 天你创建且未取消的任务，加上你保存的研究方案版本；"
            "分给你并已完成的任务只作为证据，不重复计入分子。"
        ),
        formula=(
            "raw = 管理的任务数 + 保存的研究方案版本数；"
            f"value = min({CAP}, raw × {CAP} ÷ {MANAGEMENT_TARGET})"
        ),
        target=MANAGEMENT_TARGET,
        raw=raw,
        window=_window("last_90_days", since, until),
        evidence=[
            _evidence("managed_tasks", "管理的任务", managed, managed_ids, managed_truncated),
            _evidence(
                "completed_tasks", "分给你并完成", completed, completed_ids, completed_truncated
            ),
            _evidence("plan_versions", "研究方案版本", plans, plan_ids, plan_truncated),
        ],
        empty_reason="no_managed_tasks_or_plans",
    )


def _method(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_id: uuid.UUID,
    since: datetime,
    until: datetime,
) -> DnaDimension:
    scope = _scope(workspace_id, project_id)
    cell_q = (
        select(LiteratureMatrixCell.paper_id)
        .join(Paper, Paper.id == LiteratureMatrixCell.paper_id)
        .join(Project, Project.id == Paper.project_id)
        .where(
            *scope,
            LiteratureMatrixCell.dimension == "method",
            func.length(func.btrim(LiteratureMatrixCell.text)) > 0,
        )
    )
    plan_q = (
        select(ResearchPlanVersion.id)
        .join(ResearchPlan, ResearchPlan.id == ResearchPlanVersion.plan_id)
        .join(ResearchQuestion, ResearchQuestion.id == ResearchPlan.question_id)
        .join(Project, Project.id == ResearchQuestion.project_id)
        .where(
            *scope,
            ResearchPlanVersion.created_by == user_id,
            ResearchPlanVersion.created_at >= since,
            ResearchPlanVersion.created_at <= until,
            func.coalesce(ResearchPlanVersion.content["method"].astext, "") != "",
        )
    )
    cells = _count(db, cell_q)
    plans = _count(db, plan_q)
    cell_ids, cell_truncated = _bounded_ids(db, cell_q, LiteratureMatrixCell.paper_id)
    plan_ids, plan_truncated = _bounded_ids(db, plan_q, ResearchPlanVersion.id)
    raw = cells + plans
    return _dimension(
        key="method",
        label="方法",
        scope="workspace",
        definition=(
            "项目文献矩阵中手工填写的固定“方法”列，加上你保存的研究方案方法段。"
            "矩阵单元格没有作者字段，因此这一维度按项目而非个人统计；只表示方法记录，不判断方法优劣。"
        ),
        formula=(
            "raw = 非空方法矩阵单元格数 + 你保存的非空方法方案版本数；"
            f"value = min({CAP}, raw × {CAP} ÷ {METHOD_TARGET})"
        ),
        target=METHOD_TARGET,
        raw=raw,
        window=_window("last_90_days", since, until),
        evidence=[
            _evidence("method_matrix_cells", "方法矩阵单元格", cells, cell_ids, cell_truncated),
            _evidence("method_plan_versions", "方法方案版本", plans, plan_ids, plan_truncated),
        ],
        empty_reason="no_method_records",
    )
