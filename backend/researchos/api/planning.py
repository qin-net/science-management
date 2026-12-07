"""Deterministic goal decomposition and progress adjustments.

PROJ-06 turns an explicit goal into a proposal and never stores it. PROJ-07 derives read-only
adjustment suggestions from rows already in the database. Both endpoints are viewer-readable,
read one UTC clock per request, call no model and set ``Cache-Control: private, no-store``.
Applying anything is a separate explicit request through the existing task and milestone APIs.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased

from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import (
    OPEN_TASK_STATUSES,
    TASK_STATUSES,
    Milestone,
    MilestoneVersion,
    SubmissionDeadline,
    Task,
    TaskDependency,
    User,
    WorkspaceMember,
)
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["planning"])

# PROJ-06 limits. The target must be after today and no further than one year away; plans
# shorter than two weeks are reported as saturated because phases collapse onto few days.
HORIZON_DAYS = 365
MIN_PLAN_DAYS = 14

# PROJ-07 fixed rule values. Each is documented in specs/project-goal-planning.md and pinned
# by tests, so a suggestion never depends on a model judgement.
MILESTONE_EXTENSION_DAYS = 7
TASK_EXTENSION_DAYS = 3
WORKLOAD_HEAVY_OPEN = 5
EVIDENCE_LIMIT = 5
CATEGORY_CAP = 10
SUGGESTION_CAP = 20

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
KIND_ORDER = {
    "overdue_milestone": 0,
    "overdue_task": 1,
    "critical_path_task": 2,
    "slipping_target": 3,
    "workload_imbalance": 4,
}

GoalType = Literal["paper_submission", "thesis_chapter", "experiment_campaign"]


@dataclass(frozen=True)
class PhaseSpec:
    id: str
    title: str
    rationale_zh: str
    start_pct: int
    end_pct: int


@dataclass(frozen=True)
class MilestoneSpec:
    phase_id: str
    title: str
    criteria: str
    rationale_zh: str


@dataclass(frozen=True)
class TaskSpec:
    phase_id: str
    title: str
    priority: Literal["low", "normal", "high"]
    rationale_zh: str
    # Zero-based indexes into the same goal's task tuple; resolved to stable client ids.
    depends_on: tuple[int, ...] = ()


PHASES: dict[str, tuple[PhaseSpec, ...]] = {
    "paper_submission": (
        PhaseSpec(
            "scope",
            "范围与选题",
            "先锁定研究问题、贡献与相关工作，后续实验和写作才不会返工。",
            0,
            20,
        ),
        PhaseSpec(
            "method",
            "方法与实验",
            "用可复现的实验产出支撑论文主张；实验未稳定前不进入正式写作。",
            20,
            45,
        ),
        PhaseSpec(
            "write",
            "论文写作",
            "初稿与图表并行推进，图表依赖已完成的实验结果。",
            45,
            75,
        ),
        PhaseSpec(
            "revision",
            "修订与投稿",
            "内部审阅后再按目标会议要求提交，留出缓冲时间。",
            75,
            100,
        ),
    ),
    "thesis_chapter": (
        PhaseSpec(
            "outline",
            "提纲与文献",
            "先明确章节论证结构与引用，避免写作中途改变框架。",
            0,
            25,
        ),
        PhaseSpec(
            "draft",
            "初稿写作",
            "按提纲完成正文、图表与示例，形成可审阅的完整初稿。",
            25,
            65,
        ),
        PhaseSpec(
            "review",
            "审阅与修订",
            "根据导师反馈修订论证与格式，保留修改依据。",
            65,
            90,
        ),
        PhaseSpec(
            "finalize",
            "定稿与纳入",
            "完成交叉引用、术语和格式检查后纳入整篇论文。",
            90,
            100,
        ),
    ),
    "experiment_campaign": (
        PhaseSpec(
            "design",
            "方案与准备",
            "先确定假设、指标和数据版本，运行结果才可解释和复现。",
            0,
            25,
        ),
        PhaseSpec(
            "execute",
            "实验运行与采集",
            "按清单执行主实验并记录每批次产物，避免结果不可追溯。",
            25,
            65,
        ),
        PhaseSpec(
            "analysis",
            "分析与复核",
            "汇总指标做对比，并单独复核失败运行与复现条件。",
            65,
            85,
        ),
        PhaseSpec(
            "report",
            "复盘与交付",
            "输出实验报告与结论，明确未验证项和后续方向。",
            85,
            100,
        ),
    ),
}

MILESTONES: dict[str, tuple[MilestoneSpec, ...]] = {
    "paper_submission": (
        MilestoneSpec(
            "scope",
            "范围与问题定义完成",
            "研究问题、贡献与相关工作可以在一页内说清，范围不再变动。",
            "范围阶段结束时应能一句话说明论文要回答的问题。",
        ),
        MilestoneSpec(
            "method",
            "实验设计与数据准备完成",
            "实验设计、数据版本与评价指标已记录，可以开始正式运行。",
            "形成可复现的实验清单后，再投入写作时间。",
        ),
        MilestoneSpec(
            "write",
            "论文初稿完成",
            "正文、图表和附录齐全，作者内部可以完整通读。",
            "初稿完成是修订与投稿的前置条件。",
        ),
        MilestoneSpec(
            "revision",
            "投稿包提交完成",
            "按目标会议要求提交论文、图表、附录和声明。",
            "最后一个阶段止于目标日期，留出审阅缓冲。",
        ),
    ),
    "thesis_chapter": (
        MilestoneSpec(
            "outline",
            "章节提纲与引用就绪",
            "章节结构、论证顺序和引用清单已确认。",
            "提纲是初稿写作的固定输入。",
        ),
        MilestoneSpec(
            "draft",
            "章节初稿完成",
            "正文、图表与示例完整，导师可以进行实质审阅。",
            "初稿完成后再收集意见，避免边写边改。",
        ),
        MilestoneSpec(
            "review",
            "导师意见修订完成",
            "逐条处理导师意见并记录未采纳的理由。",
            "审阅阶段需要留出往返时间。",
        ),
        MilestoneSpec(
            "finalize",
            "定稿并纳入论文",
            "交叉引用、术语和格式检查通过，章节可并入全文。",
            "最后阶段止于目标日期。",
        ),
    ),
    "experiment_campaign": (
        MilestoneSpec(
            "design",
            "实验方案与数据准备完成",
            "假设、指标、数据版本和环境版本已记录。",
            "方案稳定后再运行，结果才可比较。",
        ),
        MilestoneSpec(
            "execute",
            "主实验批次执行完成",
            "计划内的运行已完成并登记产物与指标。",
            "运行清单是后续分析的唯一事实来源。",
        ),
        MilestoneSpec(
            "analysis",
            "分析与复核完成",
            "指标对比完成，失败运行与复现条件已单独说明。",
            "分析结论必须能追溯到已登记运行。",
        ),
        MilestoneSpec(
            "report",
            "实验报告交付完成",
            "报告包含结论、未验证项和后续建议。",
            "最后阶段止于目标日期。",
        ),
    ),
}

TASKS: dict[str, tuple[TaskSpec, ...]] = {
    "paper_submission": (
        TaskSpec("scope", "确定研究问题与贡献", "high", "没有清晰贡献，后续实验与写作会失去主线。"),
        TaskSpec(
            "scope", "整理相关工作与基线", "normal",
            "相关工作决定对比基线；应在实验前完成。", (0,),
        ),
        TaskSpec(
            "method", "完成实验设计与数据准备", "high",
            "数据版本与指标固定后，结果才可复现。", (1,),
        ),
        TaskSpec(
            "method", "运行核心实验并记录结果", "high",
            "论文主张依赖核心实验结果；需要如实登记运行。", (2,),
        ),
        TaskSpec(
            "write", "完成论文初稿主体", "high",
            "在实验结果稳定后开始写正文，减少返工。", (3,),
        ),
        TaskSpec(
            "write", "制作结果图表与附录", "normal",
            "图表与正文并行，但必须以已记录结果为准。", (4,),
        ),
        TaskSpec(
            "revision", "内部审阅与语言润色", "high",
            "提交前需要独立审阅，避免明显的论证与格式问题。", (4, 5),
        ),
        TaskSpec(
            "revision", "按目标会议要求投稿", "high",
            "最后一步按会议或期刊清单核对并提交。", (6,),
        ),
    ),
    "thesis_chapter": (
        TaskSpec("outline", "完成章节提纲", "high", "提纲决定章节论证顺序，是写作的固定输入。"),
        TaskSpec(
            "outline", "整理章节引用与文献笔记", "normal",
            "引用清单与提纲一起确认，避免写作时临时补文献。", (0,),
        ),
        TaskSpec(
            "draft", "完成章节初稿", "high",
            "按提纲完成可审阅的完整初稿。", (0, 1),
        ),
        TaskSpec(
            "draft", "补齐图表与示例", "normal",
            "图表和示例支撑章节论证，需与正文一致。", (0,),
        ),
        TaskSpec(
            "review", "根据导师意见修订", "high",
            "逐条处理导师意见，并记录未采纳的理由。", (2, 3),
        ),
        TaskSpec(
            "review", "检查术语与格式一致性", "normal",
            "统一术语、符号和引用格式，减少返工。", (2,),
        ),
        TaskSpec(
            "finalize", "完成定稿与交叉引用检查", "high",
            "确认章节编号、交叉引用和术语后纳入全文。", (4, 5),
        ),
    ),
    "experiment_campaign": (
        TaskSpec(
            "design", "明确假设与评价指标", "high",
            "没有可证伪假设和指标，运行结果无法解释。",
        ),
        TaskSpec(
            "design", "准备数据与环境版本", "high",
            "记录数据与环境版本，保证运行可复现。", (0,),
        ),
        TaskSpec(
            "execute", "执行主实验批次", "high",
            "按方案执行主实验，避免临时改变变量。", (1,),
        ),
        TaskSpec(
            "execute", "记录运行清单与产物", "normal",
            "每次运行登记产物与参数，分析才有依据。", (2,),
        ),
        TaskSpec(
            "analysis", "汇总指标并做对比分析", "high",
            "对比分析必须引用已登记运行，不能补造数据。", (2,),
        ),
        TaskSpec(
            "analysis", "复核失败运行与复现说明", "normal",
            "失败运行和复现条件要单独说明，不能静默忽略。", (3, 4),
        ),
        TaskSpec(
            "report", "输出实验报告与结论", "high",
            "报告说明已验证与未验证内容，供后续决策。", (4, 5),
        ),
    ),
}

DISCLAIMER_ZH = (
    "这是按固定规则生成的草案，不是承诺。确认前不会创建任何里程碑或任务；"
    "阶段日期只依据 UTC 今天与目标日期的自然日区间。"
)
PLAN_BASIS_ZH = (
    "阶段开始/结束日期 = UTC 今天 + floor((目标日期 - UTC 今天).days × 百分比 / 100)；"
    "最后一个阶段止于目标日期。任务和里程碑沿用所属阶段的结束日期。"
)
ADJUSTMENT_BASIS_ZH = (
    "建议只使用本项目现有任务、依赖、里程碑和投稿事实，并与首页使用相同的 UTC 日期口径；"
    "逾期 = 未完成且期限早于 UTC 今天。应用建议需要成员权限，且由用户逐条触发。"
)


# --- PROJ-06 request and response models ------------------------------------------------------


class GoalPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_type: GoalType
    target_date: date
    constraints: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("constraints")
    @classmethod
    def _constraints_ok(cls, values: list[str]) -> list[str]:
        cleaned = []
        for value in values:
            text = value.strip()
            if not text:
                raise ValueError("a constraint cannot be blank")
            if len(text) > 200:
                raise ValueError("each constraint is at most 200 characters")
            cleaned.append(text)
        return cleaned


class PlanPhase(BaseModel):
    id: str
    title: str
    rationale_zh: str
    start_date: date
    due_date: date


class PlanMilestone(BaseModel):
    client_id: str
    phase_id: str
    title: str
    criteria: str
    due_date: date
    rationale_zh: str


class PlanTask(BaseModel):
    client_id: str
    phase_id: str
    title: str
    priority: Literal["low", "normal", "high"]
    due_date: date
    dependency_client_ids: list[str]
    rationale_zh: str


class GoalPlanProposal(BaseModel):
    kind: Literal["proposal"]
    project_id: uuid.UUID
    project_name: str
    goal_type: GoalType
    target_date: date
    today: date
    generated_at: datetime
    horizon_days: int
    total_days: int
    saturated: bool
    saturation_reason_zh: str | None
    disclaimer_zh: str
    basis_zh: str
    constraints: list[str]
    phases: list[PlanPhase]
    milestones: list[PlanMilestone]
    tasks: list[PlanTask]


@router.post("/plan-proposals", response_model=GoalPlanProposal)
def propose_goal_plan(
    project_id: uuid.UUID,
    payload: GoalPlanRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GoalPlanProposal:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = "private, no-store"
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")

    generated_at = datetime.now(UTC)
    today = generated_at.date()
    target = payload.target_date
    if target <= today:
        raise ApiError(
            422,
            "goal_target_not_future",
            "the target date must be after today",
            {"today": today.isoformat()},
        )
    horizon_end = today + timedelta(days=HORIZON_DAYS)
    if target > horizon_end:
        raise ApiError(
            422,
            "goal_target_out_of_horizon",
            "the target date is beyond the allowed planning horizon",
            {
                "today": today.isoformat(),
                "horizon_days": HORIZON_DAYS,
                "latest_target_date": horizon_end.isoformat(),
            },
        )

    total_days = (target - today).days
    phases = _phases(payload.goal_type, today, total_days)
    due_by_phase = {phase.id: phase.due_date for phase in phases}
    milestones = _plan_milestones(payload.goal_type, due_by_phase)
    task_client_id = {
        index: f"task:{payload.goal_type}:{index + 1}"
        for index in range(len(TASKS[payload.goal_type]))
    }
    tasks = [
        PlanTask(
            client_id=task_client_id[index],
            phase_id=f"phase:{payload.goal_type}:{spec.phase_id}",
            title=spec.title,
            priority=spec.priority,
            due_date=due_by_phase[f"phase:{payload.goal_type}:{spec.phase_id}"],
            dependency_client_ids=[task_client_id[item] for item in spec.depends_on],
            rationale_zh=spec.rationale_zh,
        )
        for index, spec in enumerate(TASKS[payload.goal_type])
    ]
    saturated = total_days < MIN_PLAN_DAYS
    return GoalPlanProposal(
        kind="proposal",
        project_id=project.id,
        project_name=project.name,
        goal_type=payload.goal_type,
        target_date=target,
        today=today,
        generated_at=generated_at,
        horizon_days=HORIZON_DAYS,
        total_days=total_days,
        saturated=saturated,
        saturation_reason_zh=(
            f"目标日期距 UTC 今天只有 {total_days} 天，少于建议的 {MIN_PLAN_DAYS} 天；"
            "阶段会被压缩，多个事项可能落在同一天。这是草案，不是承诺。"
            if saturated
            else None
        ),
        disclaimer_zh=DISCLAIMER_ZH,
        basis_zh=PLAN_BASIS_ZH,
        constraints=payload.constraints,
        phases=phases,
        milestones=milestones,
        tasks=tasks,
    )


def _phases(goal_type: GoalType, today: date, total_days: int) -> list[PlanPhase]:
    return [
        PlanPhase(
            id=f"phase:{goal_type}:{spec.id}",
            title=spec.title,
            rationale_zh=spec.rationale_zh,
            start_date=today + timedelta(days=total_days * spec.start_pct // 100),
            due_date=today + timedelta(days=total_days * spec.end_pct // 100),
        )
        for spec in PHASES[goal_type]
    ]


def _plan_milestones(
    goal_type: GoalType, due_by_phase: dict[str, date]
) -> list[PlanMilestone]:
    return [
        PlanMilestone(
            client_id=f"ms:{goal_type}:{index + 1}",
            phase_id=f"phase:{goal_type}:{spec.phase_id}",
            title=spec.title,
            criteria=spec.criteria,
            due_date=due_by_phase[f"phase:{goal_type}:{spec.phase_id}"],
            rationale_zh=spec.rationale_zh,
        )
        for index, spec in enumerate(MILESTONES[goal_type])
    ]


# --- PROJ-07 response models ------------------------------------------------------------------


class AdjustmentProgressMilestones(BaseModel):
    accepted: int
    planned: int
    overdue: int


class AdjustmentProgress(BaseModel):
    completed_tasks: int
    eligible_tasks: int
    percent: int | None
    waiting_tasks: int
    overdue_tasks: int
    milestones: AdjustmentProgressMilestones
    empty_reason: Literal["no_tasks", "all_cancelled"] | None


class AdjustmentEvidence(BaseModel):
    object_type: Literal["task", "milestone", "submission", "user"]
    id: uuid.UUID
    name: str
    due_date: date | None = None
    status: str | None = None
    count: int | None = None


class AdjustmentChange(BaseModel):
    object_type: Literal["task", "milestone"]
    object_id: uuid.UUID
    expected_version: int
    due_date: date | None = None
    status: Literal["doing"] | None = None
    assignee_id: uuid.UUID | None = None


class AdjustmentSuggestion(BaseModel):
    id: str
    kind: Literal[
        "overdue_milestone",
        "overdue_task",
        "critical_path_task",
        "slipping_target",
        "workload_imbalance",
    ]
    severity: Literal["critical", "warning", "info"]
    title_zh: str
    rationale_zh: str
    evidence: list[AdjustmentEvidence]
    change: AdjustmentChange


class ProjectAdjustmentsBounds(BaseModel):
    """How much source material was read, and whether a capped read left rows out.

    Progress counts are SQL aggregates over every task and milestone, so they are complete.
    Suggestion categories are read with a ``CAP + 1`` probe and the final list is capped; the
    flags make that truncation explicit instead of silent.
    """

    tasks_scanned: int
    tasks_truncated: bool
    dependencies_scanned: int
    dependencies_truncated: bool
    milestones_scanned: int
    milestones_truncated: bool
    suggestions_scanned: int
    suggestions_truncated: bool


class ProjectAdjustments(BaseModel):
    project_id: uuid.UUID
    project_status: str
    read_only: bool
    generated_at: datetime
    today: date
    basis_zh: str
    suggestion_limit: int
    evidence_limit: int
    progress: AdjustmentProgress
    suggestions: list[AdjustmentSuggestion]
    suggestions_empty_reason: Literal["no_suggestions"] | None
    # Additive: clients that do not understand the bound can ignore it.
    bounds: ProjectAdjustmentsBounds


@dataclass
class _TaskRow:
    id: uuid.UUID
    title: str
    status: str
    due_date: date | None
    assignee_id: uuid.UUID | None
    version: int
    created_at: datetime


@dataclass
class _MilestoneRow:
    id: uuid.UUID
    title: str
    state: str
    due_date: date | None
    version: int


@router.get("/adjustment-suggestions", response_model=ProjectAdjustments)
def project_adjustments(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectAdjustments:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = "private, no-store"
    generated_at = datetime.now(UTC)
    today = generated_at.date()

    status_counts, overdue_count, waiting_count = _task_progress_counts(
        db, project.id, today
    )
    milestone_counts, overdue_milestone_count = _milestone_progress_counts(
        db, project.id, today
    )
    progress = _progress(
        status_counts,
        overdue_count,
        waiting_count,
        milestone_counts,
        overdue_milestone_count,
    )
    suggestions, suggestions_scanned, suggestions_truncated = _suggestions(
        db, project, today, generated_at
    )
    dependency_count = int(
        db.scalar(
            select(func.count())
            .select_from(TaskDependency)
            .where(TaskDependency.project_id == project.id)
        )
        or 0
    )
    return ProjectAdjustments(
        project_id=project.id,
        project_status=project.status,
        read_only=project.status != "active",
        generated_at=generated_at,
        today=today,
        basis_zh=ADJUSTMENT_BASIS_ZH,
        suggestion_limit=SUGGESTION_CAP,
        evidence_limit=EVIDENCE_LIMIT,
        progress=progress,
        suggestions=suggestions,
        suggestions_empty_reason=None if suggestions else "no_suggestions",
        bounds=ProjectAdjustmentsBounds(
            tasks_scanned=sum(status_counts.values()),
            # Counts are aggregated in SQL over every row, so they are never truncated.
            tasks_truncated=False,
            dependencies_scanned=dependency_count,
            dependencies_truncated=False,
            milestones_scanned=sum(milestone_counts.values()),
            milestones_truncated=False,
            suggestions_scanned=suggestions_scanned,
            suggestions_truncated=suggestions_truncated,
        ),
    )


def _task_progress_counts(
    db: Session, project_id: uuid.UUID, today: date
) -> tuple[dict[str, int], int, int]:
    """Status, overdue and waiting counts in one grouped SQL statement."""
    prerequisite = aliased(Task)
    has_unfinished_prerequisite = (
        select(TaskDependency.task_id)
        .join(
            prerequisite,
            and_(
                prerequisite.id == TaskDependency.prerequisite_id,
                prerequisite.project_id == TaskDependency.project_id,
            ),
        )
        .where(
            TaskDependency.project_id == project_id,
            TaskDependency.task_id == Task.id,
            prerequisite.status != "done",
        )
        .correlate(Task)
        .exists()
    )
    rows = db.execute(
        select(
            Task.status,
            func.count(),
            func.count().filter(
                Task.status.in_(OPEN_TASK_STATUSES),
                Task.due_date.is_not(None),
                Task.due_date < today,
            ),
            func.count().filter(
                Task.status.in_(OPEN_TASK_STATUSES), has_unfinished_prerequisite
            ),
        )
        .where(Task.project_id == project_id)
        .group_by(Task.status)
    ).all()

    counts = {status: 0 for status in TASK_STATUSES}
    overdue = waiting = 0
    for status, total, overdue_count, waiting_count in rows:
        counts[status] = int(total)
        overdue += int(overdue_count)
        waiting += int(waiting_count)
    return counts, overdue, waiting


def _milestone_progress_counts(
    db: Session, project_id: uuid.UUID, today: date
) -> tuple[dict[str, int], int]:
    """Current-version milestone counts and overdue count in one grouped statement."""
    rows = db.execute(
        select(
            MilestoneVersion.state,
            func.count(),
            func.count().filter(
                MilestoneVersion.state == "planned",
                MilestoneVersion.due_date.is_not(None),
                MilestoneVersion.due_date < today,
            ),
        )
        .select_from(Milestone)
        .join(
            MilestoneVersion,
            and_(
                MilestoneVersion.milestone_id == Milestone.id,
                MilestoneVersion.version == Milestone.current_version,
            ),
        )
        .where(Milestone.project_id == project_id)
        .group_by(MilestoneVersion.state)
    ).all()

    counts = {"planned": 0, "accepted": 0, "archived": 0}
    overdue = 0
    for state, total, overdue_count in rows:
        counts[state] = int(total)
        overdue += int(overdue_count)
    return counts, overdue


def _progress(
    counts: dict[str, int],
    overdue_count: int,
    waiting_count: int,
    milestone_counts: dict[str, int],
    overdue_milestone_count: int,
) -> AdjustmentProgress:
    open_count = sum(counts[status] for status in OPEN_TASK_STATUSES)
    done = counts["done"]
    eligible = done + open_count
    return AdjustmentProgress(
        completed_tasks=done,
        eligible_tasks=eligible,
        percent=done * 100 // eligible if eligible else None,
        waiting_tasks=waiting_count,
        overdue_tasks=overdue_count,
        milestones=AdjustmentProgressMilestones(
            accepted=milestone_counts["accepted"],
            planned=milestone_counts["planned"],
            overdue=overdue_milestone_count,
        ),
        empty_reason=(
            None if eligible else ("all_cancelled" if counts["cancelled"] else "no_tasks")
        ),
    )


def _task_row(row) -> _TaskRow:
    return _TaskRow(
        id=row.id,
        title=row.title,
        status=row.status,
        due_date=row.due_date,
        assignee_id=row.assignee_id,
        version=row.version,
        created_at=row.created_at,
    )


def _milestone_row(row) -> _MilestoneRow:
    return _MilestoneRow(
        id=row.id,
        title=row.title,
        state=row.state,
        due_date=row.due_date,
        version=row.version,
    )


def _overdue_milestone_rows(
    db: Session, project_id: uuid.UUID, today: date
) -> list[_MilestoneRow]:
    """Read at most ``CATEGORY_CAP + 1`` rows so overflow is visible without reading all."""
    rows = db.execute(
        select(
            Milestone.id,
            MilestoneVersion.title,
            MilestoneVersion.state,
            MilestoneVersion.due_date,
            MilestoneVersion.version,
        )
        .join(
            MilestoneVersion,
            and_(
                MilestoneVersion.milestone_id == Milestone.id,
                MilestoneVersion.version == Milestone.current_version,
            ),
        )
        .where(
            Milestone.project_id == project_id,
            MilestoneVersion.state == "planned",
            MilestoneVersion.due_date.is_not(None),
            MilestoneVersion.due_date < today,
        )
        .order_by(MilestoneVersion.due_date, Milestone.id)
        .limit(CATEGORY_CAP + 1)
    ).all()
    return [_milestone_row(row) for row in rows]


def _overdue_task_rows(
    db: Session, project_id: uuid.UUID, today: date
) -> list[_TaskRow]:
    rows = db.execute(
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.assignee_id,
            Task.version,
            Task.created_at,
        )
        .where(
            Task.project_id == project_id,
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.due_date.is_not(None),
            Task.due_date < today,
        )
        .order_by(Task.due_date, Task.id)
        .limit(CATEGORY_CAP + 1)
    ).all()
    return [_task_row(row) for row in rows]


def _blocked_prerequisite_rows(
    db: Session, project_id: uuid.UUID
) -> list[_TaskRow]:
    dependent = aliased(Task)
    has_open_dependent = (
        select(TaskDependency.task_id)
        .join(
            dependent,
            and_(
                dependent.id == TaskDependency.task_id,
                dependent.project_id == TaskDependency.project_id,
            ),
        )
        .where(
            TaskDependency.project_id == project_id,
            TaskDependency.prerequisite_id == Task.id,
            dependent.status.in_(OPEN_TASK_STATUSES),
        )
        .correlate(Task)
        .exists()
    )
    rows = db.execute(
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.assignee_id,
            Task.version,
            Task.created_at,
        )
        .where(
            Task.project_id == project_id,
            Task.status == "blocked",
            has_open_dependent,
        )
        .order_by(Task.due_date.is_(None), Task.due_date, Task.id)
        .limit(CATEGORY_CAP + 1)
    ).all()
    return [_task_row(row) for row in rows]


def _open_dependents(
    db: Session, project_id: uuid.UUID, prerequisite_id: uuid.UUID
) -> tuple[list[_TaskRow], int]:
    """Bounded evidence rows plus the complete count used in the rationale."""
    conditions = (
        TaskDependency.project_id == project_id,
        TaskDependency.prerequisite_id == prerequisite_id,
        Task.status.in_(OPEN_TASK_STATUSES),
    )
    rows = db.execute(
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.assignee_id,
            Task.version,
            Task.created_at,
        )
        .join(
            TaskDependency,
            and_(
                TaskDependency.task_id == Task.id,
                TaskDependency.project_id == Task.project_id,
            ),
        )
        .where(*conditions)
        .order_by(Task.due_date.is_(None), Task.due_date, Task.id)
        .limit(EVIDENCE_LIMIT)
    ).all()
    total = int(
        db.scalar(
            select(func.count())
            .select_from(TaskDependency)
            .join(
                Task,
                and_(
                    TaskDependency.task_id == Task.id,
                    TaskDependency.project_id == Task.project_id,
                ),
            )
            .where(*conditions)
        )
        or 0
    )
    return [_task_row(row) for row in rows], total


def _suggestions(
    db: Session,
    project,
    today: date,
    now: datetime,
) -> tuple[list[AdjustmentSuggestion], int, bool]:
    """Build bounded suggestions from bounded SQL reads.

    Every category probe reads one extra row, so ``truncated`` reflects a real overflow rather
    than guessing. The final list still uses the same severity/kind/id order and total cap.
    """
    suggestions: list[AdjustmentSuggestion] = []
    truncated = False

    overdue_milestones = _overdue_milestone_rows(db, project.id, today)
    if len(overdue_milestones) > CATEGORY_CAP:
        truncated = True
        overdue_milestones = overdue_milestones[:CATEGORY_CAP]
    for item in overdue_milestones:
        assert item.due_date is not None  # guaranteed by the filter above
        propose = today + timedelta(days=MILESTONE_EXTENSION_DAYS)
        overdue_days = (today - item.due_date).days
        suggestions.append(
            AdjustmentSuggestion(
                id=f"overdue_milestone:{item.id}",
                kind="overdue_milestone",
                severity="warning",
                title_zh=f"里程碑「{item.title}」已逾期",
                rationale_zh=(
                    f"待验收里程碑目标日期 {item.due_date.isoformat()} 早于 UTC 今天 "
                    f"{today.isoformat()} 共 {overdue_days} 天；建议改到 {propose.isoformat()}。"
                ),
                evidence=[
                    AdjustmentEvidence(
                        object_type="milestone",
                        id=item.id,
                        name=item.title,
                        due_date=item.due_date,
                        status=item.state,
                    )
                ],
                change=AdjustmentChange(
                    object_type="milestone",
                    object_id=item.id,
                    expected_version=item.version,
                    due_date=propose,
                ),
            )
        )

    overdue_tasks = _overdue_task_rows(db, project.id, today)
    if len(overdue_tasks) > CATEGORY_CAP:
        truncated = True
        overdue_tasks = overdue_tasks[:CATEGORY_CAP]
    for task in overdue_tasks:
        assert task.due_date is not None  # guaranteed by the filter above
        propose = today + timedelta(days=TASK_EXTENSION_DAYS)
        overdue_days = (today - task.due_date).days
        suggestions.append(
            AdjustmentSuggestion(
                id=f"overdue_task:{task.id}",
                kind="overdue_task",
                severity="warning",
                title_zh=f"任务「{task.title}」已逾期",
                rationale_zh=(
                    f"任务期限 {task.due_date.isoformat()} 早于 UTC 今天 "
                    f"{today.isoformat()} 共 {overdue_days} 天；建议改到 {propose.isoformat()}。"
                ),
                evidence=[
                    AdjustmentEvidence(
                        object_type="task",
                        id=task.id,
                        name=task.title,
                        due_date=task.due_date,
                        status=task.status,
                    )
                ],
                change=AdjustmentChange(
                    object_type="task",
                    object_id=task.id,
                    expected_version=task.version,
                    due_date=propose,
                ),
            )
        )

    blocked_prerequisites = _blocked_prerequisite_rows(db, project.id)
    if len(blocked_prerequisites) > CATEGORY_CAP:
        truncated = True
        blocked_prerequisites = blocked_prerequisites[:CATEGORY_CAP]
    for task in blocked_prerequisites:
        waiting, waiting_count = _open_dependents(db, project.id, task.id)
        suggestions.append(
            AdjustmentSuggestion(
                id=f"critical_path_task:{task.id}",
                kind="critical_path_task",
                severity="critical",
                title_zh=f"任务「{task.title}」正在阻塞后续任务",
                rationale_zh=(
                    f"该任务处于受阻状态，且有 {waiting_count} 个未完成后续任务依赖它；"
                    "建议解除受阻并改为进行中，再按实际情况补充说明。"
                ),
                evidence=[
                    AdjustmentEvidence(
                        object_type="task",
                        id=task.id,
                        name=task.title,
                        due_date=task.due_date,
                        status=task.status,
                    ),
                    *[
                        AdjustmentEvidence(
                            object_type="task",
                            id=item.id,
                            name=item.title,
                            due_date=item.due_date,
                            status=item.status,
                        )
                        for item in waiting[:EVIDENCE_LIMIT]
                    ],
                ],
                change=AdjustmentChange(
                    object_type="task",
                    object_id=task.id,
                    expected_version=task.version,
                    status="doing",
                ),
            )
        )

    suggestions.extend(_workload(db, project))
    suggestions.extend(_slipping(db, project, now))
    scanned = len(suggestions)
    if scanned > SUGGESTION_CAP:
        truncated = True
    suggestions.sort(
        key=lambda item: (
            SEVERITY_ORDER[item.severity],
            KIND_ORDER[item.kind],
            item.id,
        )
    )
    return suggestions[:SUGGESTION_CAP], scanned, truncated


def _workload(db: Session, project) -> list[AdjustmentSuggestion]:
    # Per-assignee aggregates are bounded by workspace membership, not by task count.
    heavy_row = db.execute(
        select(Task.assignee_id, func.count().label("open_count"))
        .where(
            Task.project_id == project.id,
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.assignee_id.is_not(None),
        )
        .group_by(Task.assignee_id)
        .order_by(func.count().desc(), Task.assignee_id)
        .limit(1)
    ).first()
    if heavy_row is None:
        return []
    heavy_id, heavy_count = heavy_row
    if heavy_id is None:  # defensively exclude unassigned work from workload imbalance
        return []
    heavy_count = int(heavy_count)
    if heavy_count < WORKLOAD_HEAVY_OPEN:
        return []
    # Only members who can be assigned work are candidates; a viewer stays read-only.
    members = {
        user_id: (display_name, role)
        for user_id, display_name, role in db.execute(
            select(WorkspaceMember.user_id, User.display_name, WorkspaceMember.role)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == project.workspace_id)
        ).all()
    }
    counts = {
        user_id: int(total)
        for user_id, total in db.execute(
            select(Task.assignee_id, func.count())
            .where(
                Task.project_id == project.id,
                Task.status.in_(OPEN_TASK_STATUSES),
                Task.assignee_id.is_not(None),
            )
            .group_by(Task.assignee_id)
        ).all()
    }
    candidates = [
        (user_id, counts.get(user_id, 0))
        for user_id, (_, role) in members.items()
        if user_id != heavy_id and role != "viewer" and counts.get(user_id, 0) < heavy_count
    ]
    if not candidates:
        return []
    candidate_id, candidate_count = sorted(
        candidates, key=lambda pair: (pair[1], members[pair[0]][0], str(pair[0]))
    )[0]
    heavy_task_row = db.execute(
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.assignee_id,
            Task.version,
            Task.created_at,
        )
        .where(
            Task.project_id == project.id,
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.assignee_id == heavy_id,
        )
        # Non-null due dates first, latest first; undated tasks last, then stable id.
        .order_by(Task.due_date.is_(None), Task.due_date.desc(), Task.id)
        .limit(1)
    ).first()
    if heavy_task_row is None:
        return []
    task = _task_row(heavy_task_row)
    heavy_name = members[heavy_id][0] if heavy_id in members else str(heavy_id)
    candidate_name = members[candidate_id][0]
    return [
        AdjustmentSuggestion(
            id=f"workload_imbalance:{heavy_id}:{task.id}",
            kind="workload_imbalance",
            severity="info",
            title_zh=f"「{heavy_name}」的任务负载偏高",
            rationale_zh=(
                f"「{heavy_name}」在本项目有 {heavy_count} 个未完成任务，"
                f"而「{candidate_name}」有 {candidate_count} 个；"
                f"建议把期限最晚的「{task.title}」改派给「{candidate_name}」。"
            ),
            evidence=[
                AdjustmentEvidence(
                    object_type="user", id=heavy_id, name=heavy_name, count=heavy_count
                ),
                AdjustmentEvidence(
                    object_type="user",
                    id=candidate_id,
                    name=candidate_name,
                    count=candidate_count,
                ),
                AdjustmentEvidence(
                    object_type="task",
                    id=task.id,
                    name=task.title,
                    due_date=task.due_date,
                    status=task.status,
                ),
            ],
            change=AdjustmentChange(
                object_type="task",
                object_id=task.id,
                expected_version=task.version,
                assignee_id=candidate_id,
            ),
        )
    ]


def _slipping(
    db: Session, project, now: datetime
) -> list[AdjustmentSuggestion]:
    submission = db.scalar(
        select(SubmissionDeadline)
        .where(
            SubmissionDeadline.project_id == project.id,
            SubmissionDeadline.deadline_at >= now,
        )
        .order_by(
            SubmissionDeadline.deadline_at,
            SubmissionDeadline.created_at,
            SubmissionDeadline.id,
        )
        .limit(1)
    )
    if submission is None:
        return []
    deadline_date = submission.deadline_at.astimezone(UTC).date()
    late_rows = db.execute(
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.assignee_id,
            Task.version,
            Task.created_at,
        )
        .where(
            Task.project_id == project.id,
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.due_date.is_not(None),
            Task.due_date > deadline_date,
        )
        # Latest due first; a stable id breaks ties, matching the previous reverse sort.
        .order_by(Task.due_date.desc(), Task.id.desc())
        .limit(EVIDENCE_LIMIT)
    ).all()
    late = [_task_row(row) for row in late_rows]
    if not late:
        return []
    task = late[0]
    assert task.due_date is not None  # guaranteed by the filter above
    return [
        AdjustmentSuggestion(
            id=f"slipping_target:{submission.id}:{task.id}",
            kind="slipping_target",
            severity="warning",
            title_zh=f"任务「{task.title}」晚于投稿目标",
            rationale_zh=(
                f"最近的投稿目标「{submission.venue}」截止日期为 "
                f"{deadline_date.isoformat()}（UTC），但任务期限为 "
                f"{task.due_date.isoformat()}，晚于目标日期；"
                f"建议把该任务期限改到 {deadline_date.isoformat()}。"
            ),
            evidence=[
                AdjustmentEvidence(
                    object_type="submission",
                    id=submission.id,
                    name=submission.venue,
                    due_date=deadline_date,
                ),
                *[
                    AdjustmentEvidence(
                        object_type="task",
                        id=item.id,
                        name=item.title,
                        due_date=item.due_date,
                        status=item.status,
                    )
                    for item in late[:EVIDENCE_LIMIT]
                ],
            ],
            change=AdjustmentChange(
                object_type="task",
                object_id=task.id,
                expected_version=task.version,
                due_date=deadline_date,
            ),
        )
    ]
