"""Project-scoped task dependencies and cycle checks (specs/046)."""

import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session

from researchos.errors import ApiError, not_found
from researchos.models import Task, TaskDependency
from researchos.schemas import TaskRefOut


def lock_graph(db: Session, project_id: uuid.UUID) -> None:
    """Serialize changes to this project's edges, even when two writers target different tasks."""
    db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"task-graph:{project_id}", 0)))
    )


def references(db: Session, tasks: Sequence[Task]) -> dict[uuid.UUID, list[TaskRefOut]]:
    if not tasks:
        return {}
    rows = db.execute(
        select(TaskDependency.task_id, Task.id, Task.title, Task.status)
        .join(
            Task,
            (Task.id == TaskDependency.prerequisite_id)
            & (Task.project_id == TaskDependency.project_id),
        )
        .where(TaskDependency.task_id.in_(task.id for task in tasks))
        .order_by(Task.title, Task.id)
    )
    result: dict[uuid.UUID, list[TaskRefOut]] = defaultdict(list)
    for task_id, prerequisite_id, title, status in rows:
        result[task_id].append(TaskRefOut(id=prerequisite_id, title=title, status=status))
    return result


def replace(db: Session, task: Task, dependency_ids: list[uuid.UUID]) -> bool:
    """Replace an authorized task's edges. The caller holds the project's graph lock."""
    edge = TaskDependency
    wanted = set(dependency_ids)
    previous = set(
        db.scalars(
            select(edge.prerequisite_id).where(
                edge.project_id == task.project_id, edge.task_id == task.id
            )
        )
    )
    if previous == wanted:
        return False
    if task.id in wanted:
        raise ApiError(422, "task_dependency_cycle", "a task cannot depend on itself")
    known = set(
        db.scalars(
            select(Task.id).where(Task.project_id == task.project_id, Task.id.in_(wanted))
        )
    )
    if known != wanted:
        raise not_found("task")

    reachable = (
        select(edge.prerequisite_id)
        .where(edge.project_id == task.project_id, edge.task_id.in_(wanted))
        .cte("reachable_prerequisites", recursive=True)
    )
    reachable = reachable.union(
        select(edge.prerequisite_id)
        .join(reachable, edge.task_id == reachable.c.prerequisite_id)
        .where(edge.project_id == task.project_id)
    )
    if db.scalar(select(reachable.c.prerequisite_id).where(reachable.c.prerequisite_id == task.id)):
        raise ApiError(422, "task_dependency_cycle", "the task dependencies would form a cycle")

    removed = previous - wanted
    if removed:
        db.execute(
            delete(edge).where(
                edge.project_id == task.project_id,
                edge.task_id == task.id,
                edge.prerequisite_id.in_(removed),
            )
        )
    added = wanted - previous
    if added:
        db.execute(
            insert(edge),
            [
                {"project_id": task.project_id, "task_id": task.id, "prerequisite_id": node}
                for node in sorted(added)
            ],
        )
    return True


def update_dependents_for_removal(db: Session, task: Task) -> None:
    """Invalidate edits that were started before the deletion removed their prerequisites."""
    dependent_ids = select(TaskDependency.task_id).where(
        TaskDependency.project_id == task.project_id,
        TaskDependency.prerequisite_id == task.id,
    )
    db.execute(
        update(Task)
        .where(Task.project_id == task.project_id, Task.id.in_(dependent_ids))
        .values(version=Task.version + 1, updated_at=func.now())
    )
