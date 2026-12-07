"""Research Copilot (EXTRA-01, specs/extra-copilot.md). Real PostgreSQL and the fake model.

These tests prove the read-only contract: who may ask, which real rows reach the model,
how citations are validated, and how empty/unknown/failed answers are handled. No conversation
is stored, so every request is checked on its own.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import defusedxml.ElementTree as ET

from researchos.db import session_factory
from researchos.models import Meeting, Note, Paper, Project, ResearchEvent, Task
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.test_ask import add_project_memory, add_user_memory, calls_in_db

AT = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


def _uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)


def seed(
    account: Account,
    project_id: str,
    kind: str,
    *,
    title: str,
    at: datetime = AT,
    body: str = "一段真实的记录。",
    event_type: str = "task.created",
    paper_id: uuid.UUID | None = None,
) -> str:
    """Insert one real row directly so the tests control titles, order and timestamps."""
    ident = uuid.uuid4()
    project = _uuid(project_id)
    workspace = _uuid(account.workspace_id)
    author = _uuid(account.user["id"])
    with session_factory()() as db:
        if kind == "paper":
            db.add(
                Paper(
                    id=ident,
                    workspace_id=workspace,
                    project_id=project,
                    title=title,
                    authors=["Ada Lovelace", "Alan Turing"],
                    year=2025,
                    venue="ICML",
                    abstract=body,
                    created_by=author,
                )
            )
        elif kind == "task":
            db.add(
                Task(
                    id=ident,
                    workspace_id=workspace,
                    project_id=project,
                    title=title,
                    description=body,
                    status="todo",
                    priority="high",
                    created_by=author,
                    due_date=AT.date() + timedelta(days=3),
                )
            )
        elif kind == "note":
            db.add(
                Note(
                    id=ident,
                    workspace_id=workspace,
                    project_id=project,
                    paper_id=paper_id,
                    author_id=author,
                    body=body,
                )
            )
        elif kind == "meeting":
            db.add(
                Meeting(
                    id=ident,
                    workspace_id=workspace,
                    project_id=project,
                    title=title,
                    starts_at=at,
                    location="Room 3",
                    duration_minutes=60,
                    created_by=author,
                )
            )
        elif kind == "event":
            db.add(
                ResearchEvent(
                    id=ident,
                    workspace_id=workspace,
                    project_id=project,
                    actor_id=author,
                    event_type=event_type,
                    object_type="task",
                    object_id=uuid.uuid4(),
                    payload={},
                    created_at=at,
                )
            )
        else:
            raise AssertionError(f"unknown kind {kind}")
        db.commit()
    return str(ident)


def seed_project(account: Account, name: str) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            Project(
                id=ident,
                workspace_id=_uuid(account.workspace_id),
                name=name,
                goal="",
                created_by=_uuid(account.user["id"]),
            )
        )
        db.commit()
    return str(ident)


def ask(account: Account, workspace_id: str | None = None, **body):
    workspace = workspace_id or account.workspace_id
    body.setdefault("question", "项目现在需要做什么？")
    return account.client.post(f"/api/v1/workspaces/{workspace}/copilot", json=body)


def reply(model_api, segments: list[dict], answerable: bool = True, **usage) -> None:
    model_api.queue_reply(
        message_reply(
            text=json.dumps({"answerable": answerable, "segments": segments}), **usage
        )
    )


def prompt(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["messages"][0]["content"]


def test_c1_viewers_and_members_read_outsiders_404(owner: Account, outsider: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    seed(owner, project, "task", title="Write the methods section")
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    foreign_project = outsider.new_project("Foreign")["id"]
    reply(model_api, [], answerable=False)
    reply(model_api, [], answerable=False)

    assert ask(viewer).status_code == 200
    assert ask(member).status_code == 200
    assert ask(outsider, owner.workspace_id).status_code == 404
    assert ask(owner, project_id=foreign_project).status_code == 404
    assert ask(owner, project_id=str(uuid.uuid4())).status_code == 404
    assert len(model_api.calls) == 2


def test_c2_context_is_workspace_and_project_isolated(owner: Account, model_api):
    first = owner.new_project("Alpha")["id"]
    second = owner.new_project("Beta")["id"]
    stranger = sign_up()
    foreign = stranger.new_project("Foreign")["id"]
    seed(owner, first, "task", title="Alpha task")
    seed(owner, second, "task", title="Beta task")
    seed(stranger, foreign, "task", title="Foreign task")
    reply(model_api, [], answerable=False)

    workspace = ask(owner)
    assert workspace.status_code == 200, workspace.text
    sent = prompt(model_api)
    assert "Alpha task" in sent and "Beta task" in sent
    assert "Foreign task" not in sent
    assert workspace.json()["scope"]["project_id"] is None

    reply(model_api, [], answerable=False)
    narrowed = ask(owner, project_id=first)
    assert narrowed.status_code == 200, narrowed.text
    sent = prompt(model_api, 1)
    assert "Alpha task" in sent and "Beta task" not in sent
    assert narrowed.json()["scope"]["project_id"] == first


def test_c3_all_six_read_only_tools_feed_the_prompt(owner: Account, model_api):
    project = owner.new_project("Alpha")
    paper = seed(owner, project["id"], "paper", title="Marker paper", body="Paper abstract.")
    task = seed(owner, project["id"], "task", title="Finish analysis", body="Run the ablations.")
    note = seed(
        owner, project["id"], "note", title="note", body="A note body.", paper_id=_uuid(paper)
    )
    meeting = seed(owner, project["id"], "meeting", title="Weekly lab meeting")
    event = seed(owner, project["id"], "event", title="event", event_type="paper.parsed")
    reply(
        model_api,
        [
            {"text": "有依据。", "source_ids": [project["id"], paper, task, note, meeting]},
            {"text": "还有一条。", "source_ids": [event]},
        ],
    )

    response = ask(owner)
    assert response.status_code == 200, response.text
    sent = prompt(model_api)
    for ident in (project["id"], paper, task, note, meeting, event):
        assert ident in sent
    for text in (
        "Alpha",
        "Marker paper",
        "Finish analysis",
        "A note body.",
        "Weekly lab meeting",
        "解析成功",
    ):
        assert text in sent

    data = response.json()
    assert [tool["name"] for tool in data["tools"]] == [
        "projects",
        "papers",
        "tasks",
        "notes",
        "meetings",
        "events",
    ]
    assert all(tool["count"] >= 1 for tool in data["tools"])
    evidence = [item for segment in data["segments"] for item in segment["evidence"]]
    assert len(evidence) == 6
    routes = {item["route"] for item in evidence}
    assert f"/projects/{project['id']}" in routes
    assert f"/projects/{project['id']}/papers/{paper}" in routes
    assert f"/projects/{project['id']}#tasks" in routes
    assert f"/projects/{project['id']}/papers/{paper}" in routes
    assert f"/projects/{project['id']}#project-meetings" in routes
    assert f"/projects/{project['id']}" in routes
    assert {item["kind"] for item in evidence} == {
        "project",
        "paper",
        "task",
        "note",
        "meeting",
        "event",
    }


def test_c4_invalid_citations_are_dropped_and_real_evidence_is_returned(
    owner: Account, model_api
):
    project = owner.new_project("Alpha")["id"]
    task = seed(owner, project, "task", title="Real task")
    unknown = str(uuid.uuid4())
    reply(
        model_api,
        [
            {"text": "引用真实任务。", "source_ids": [task, task, "not-a-uuid", unknown]},
            {"text": "没有有效出处。", "source_ids": [unknown]},
        ],
    )

    response = ask(owner)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["dropped_citations"] == 3
    first, second = data["segments"]
    assert first["supported"] is True and len(first["evidence"]) == 1
    item = first["evidence"][0]
    assert item["kind"] == "task"
    assert item["id"] == task
    assert item["title"] == "Real task"
    assert item["project_name"] == "Alpha"
    assert item["detail"].startswith("状态：待办")
    assert item["route"].endswith("#tasks")
    assert second["supported"] is False and second["evidence"] == []


def test_c5_empty_workspace_returns_no_context_without_a_model_call(
    owner: Account, model_api, settings
):
    settings.set(anthropic_api_key="")
    response = ask(owner)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "empty"
    assert data["reason"] == "no_context"
    assert data["answerable"] is False
    assert data["segments"] == []
    assert data["model"] is None and data["usage"] is None
    assert all(tool["count"] == 0 for tool in data["tools"])
    assert model_api.calls == [] and calls_in_db() == []


def test_c6_model_errors_map_and_failed_calls_are_recorded(
    owner: Account, model_api, settings
):
    project = owner.new_project("Alpha")["id"]
    seed(owner, project, "task", title="A task")

    settings.set(anthropic_api_key="")
    missing = ask(owner)
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []

    settings.set(anthropic_api_key="test-key-not-a-secret")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = ask(owner)
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="not json"))
    bad = ask(owner)
    assert bad.status_code == 502
    assert bad.json()["error"]["code"] == "model_bad_output"

    rows = calls_in_db()
    assert len(rows) == 2
    assert {row["status"] for row in rows} == {"failed"}
    assert sorted(row["error_class"] for row in rows) == ["bad_output", "http_500"]


def test_c7_ledger_kind_is_ask_with_scope_and_usage(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    task = seed(owner, project, "task", title="A task")
    reply(model_api, [{"text": "有依据。", "source_ids": [task]}], input_tokens=9, output_tokens=4)

    response = ask(owner, project_id=project)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["usage"] == {"input_tokens": 9, "output_tokens": 4}
    assert data["scope"]["project_id"] == project
    assert data["scope"]["project_name"] == "Alpha"

    rows = calls_in_db()
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "ask"
    assert row["status"] == "succeeded"
    assert row["workspace_id"] == _uuid(owner.workspace_id)
    assert row["project_id"] == _uuid(project)
    assert row["user_id"] == _uuid(owner.user["id"])
    assert row["input_tokens"] == 9 and row["output_tokens"] == 4


def test_c8_response_is_utc_private_and_uncached(owner: Account, model_api):
    empty = ask(owner)
    assert empty.status_code == 200
    assert empty.headers["cache-control"] == "private, no-store"
    empty_at = datetime.fromisoformat(empty.json()["generated_at"].replace("Z", "+00:00"))
    assert empty_at.utcoffset() == timedelta(0)

    project = owner.new_project("Alpha")["id"]
    task = seed(owner, project, "task", title="A task")
    reply(model_api, [{"text": "有依据。", "source_ids": [task]}])
    done = ask(owner)
    assert done.status_code == 200
    assert done.headers["cache-control"] == "private, no-store"
    generated_at = datetime.fromisoformat(done.json()["generated_at"].replace("Z", "+00:00"))
    assert generated_at.utcoffset() == timedelta(0)
    assert done.json()["status"] == "completed"


def test_c9_history_and_context_are_bounded(owner: Account, model_api, settings):
    project = owner.new_project("Alpha")["id"]
    seed(owner, project, "task", title="A task")

    too_many = ask(
        owner,
        history=[{"question": "q", "answer": "a"} for _ in range(9)],
    )
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "validation_error"

    long_history = ask(
        owner,
        history=[{"question": "q" * 2000, "answer": "a" * 4000} for _ in range(8)],
    )
    assert long_history.status_code == 422
    assert long_history.json()["error"]["code"] == "copilot_history_too_long"
    assert model_api.calls == [] and calls_in_db() == []

    reply(model_api, [], answerable=False)
    short = [
        {"question": f"question {index}", "answer": f"answer {index}"} for index in range(8)
    ]
    ok = ask(owner, history=short)
    assert ok.status_code == 200, ok.text
    sent = prompt(model_api)
    assert "<conversation>" in sent
    assert sent.count("<turn>") == 8
    assert "question 0" in sent and "question 7" in sent

    settings.set(model_context_chars=10)
    too_small = ask(owner)
    assert too_small.status_code == 422
    assert too_small.json()["error"]["code"] == "copilot_context_too_large"

    # Per-tool limits alone mark truncation without exceeding the budget.
    settings.set(model_context_chars=120000)
    for index in range(21):
        seed_project(owner, f"Bulk project {index}")
    reply(model_api, [], answerable=False)
    limited = ask(owner)
    assert limited.status_code == 200, limited.text
    data = limited.json()
    projects_tool = next(tool for tool in data["tools"] if tool["name"] == "projects")
    assert projects_tool["count"] == 20
    assert projects_tool["truncated"] is True
    assert data["truncated"] is True
    assert len([line for line in prompt(model_api, 1).split("<source ") if line]) >= 20


def test_c10_unknown_answers_are_empty_not_invented(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    seed(owner, project, "task", title="A task")

    blank = ask(owner, question="   ")
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "copilot_empty_question"
    assert model_api.calls == []

    reply(model_api, [], answerable=False)
    unknown = ask(owner, question="不存在的项目叫什么？")
    assert unknown.status_code == 200, unknown.text
    data = unknown.json()
    assert data["status"] == "completed"
    assert data["answerable"] is False
    assert data["segments"] == []
    assert data["dropped_citations"] == 0


def test_brain07_copilot_prompt_carries_user_and_project_memory(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    task = seed(owner, project, "task", title="A real task")
    memory = add_user_memory(owner, "lightweight vision models")
    project_memory = add_project_memory(
        owner, project, "Small model", kind="constraint", body="phone budget"
    )
    reply(model_api, [{"text": "有依据。", "source_ids": [task]}])

    response = ask(owner, project_id=project)
    assert response.status_code == 200, response.text
    sent = prompt(model_api)
    root = ET.fromstring(f"<root>{sent}</root>")
    assert root.find("user_memories") is not None and root.find("project_memory") is not None
    assert f"[memory:{memory['id']}]" in sent
    assert f"[project-memory:{project_memory['id']}] constraint" in sent
    assert "lightweight vision models" in sent and "phone budget" in sent
    assert "saved context, not evidence" in model_api.calls[0].body["system"]

    # Memories never become citable: evidence is rebuilt from the real <source> rows only.
    evidence = response.json()["segments"][0]["evidence"]
    assert [item["id"] for item in evidence] == [task]
    assert {item["kind"] for item in evidence} == {"task"}


def test_brain07_copilot_without_project_scope_omits_project_memory(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    seed(owner, project, "task", title="A real task")
    add_user_memory(owner, "workspace-wide preference", "preference")
    add_project_memory(owner, project, "Small model", kind="constraint", body="phone budget")
    reply(model_api, [], answerable=False)

    response = ask(owner)
    assert response.status_code == 200, response.text
    sent = prompt(model_api)
    assert "<user_memories>" in sent and "<project_memory>" not in sent
    assert "workspace-wide preference" in sent and "phone budget" not in sent
