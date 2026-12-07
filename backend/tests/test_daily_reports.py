"""AI research daily report (specs/daily-report.md, D1-D10). Real PostgreSQL and the fake model."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta

from researchos.api import daily_reports
from researchos.db import session_factory
from researchos.models import ResearchEvent
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.test_ask import calls_in_db

DAY = date(2026, 11, 15)
AT = datetime(2026, 11, 15, 10, 30, tzinfo=UTC)
SUMMARY = {"summary": "今天推进了工作。", "sections": []}


def event(
    account: Account,
    project_id: str | None,
    *,
    at: datetime = AT,
    event_type: str = "task.created",
    object_type: str = "task",
    object_id: uuid.UUID | None = None,
    actor_id: str | None = None,
) -> str:
    """Append one event directly, so the timestamp is the one the test needs."""
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            ResearchEvent(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id) if project_id else None,
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                event_type=event_type,
                object_type=object_type,
                object_id=object_id or uuid.uuid4(),
                payload={},
                created_at=at,
            )
        )
        db.commit()
    return str(ident)


def fetch(account: Account, workspace_id: str | None = None, day: str = DAY.isoformat(), **params):
    return account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}/daily-report",
        params={"date": day, **params},
    )


def generated(
    model_api, summary: str = "今天推进了工作。", sections: list | None = None, **kw
):
    model_api.default = message_reply(
        text=json.dumps({"summary": summary, "sections": sections or []}), **kw
    )


def prompt(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["messages"][0]["content"]


def test_d1_roles_and_private_headers(owner: Account, outsider: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    event(owner, project)
    viewer = add_member(owner, "viewer")
    generated(model_api)

    response = fetch(viewer, owner.workspace_id)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert fetch(owner, owner.workspace_id).status_code == 200
    assert fetch(outsider, owner.workspace_id).status_code == 404
    assert len(model_api.calls) == 2  # the viewer and the owner both generated


def test_d2_only_this_workspace_and_day_are_aggregated(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    other = owner.new_project("Other")["id"]
    stranger = sign_up()
    foreign_project = stranger.new_project("Foreign")["id"]

    start = datetime(2026, 11, 15, tzinfo=UTC)
    inside = event(owner, project, event_type="task.created")
    before = event(owner, project, at=start - timedelta(microseconds=1))
    after = event(owner, project, at=start + timedelta(days=1))
    other_project = event(owner, other)
    other_workspace = event(stranger, foreign_project)
    no_project = event(owner, None, event_type="workspace.created", object_type="workspace")
    generated(model_api)

    data = fetch(owner).json()
    # The report is workspace-wide: other projects of the workspace belong to the day.
    assert {source["id"] for source in data["sources"]} == {inside, other_project}
    sent = prompt(model_api)
    assert inside in sent and other_project in sent
    for absent in (before, after, other_workspace, no_project):
        assert absent not in sent
    assert "Alpha" in sent and "Other" in sent and "Foreign" not in sent


def test_d3_source_events_carry_database_titles_and_utc_times(owner: Account, model_api):
    project = owner.new_project("Alpha")
    task = owner.client.post(
        f"/api/v1/projects/{project['id']}/tasks", json={"title": "Write the methods section"}
    ).json()
    ident = event(
        owner,
        project["id"],
        event_type="task.created",
        object_type="task",
        object_id=uuid.UUID(task["id"]),
        actor_id=owner.user["id"],
    )
    generated(model_api)

    data = fetch(owner).json()
    source = data["sources"][0]
    assert source["id"] == ident
    assert source["event_type"] == "task.created"
    assert source["label"] == "新建任务"
    assert source["title"] == "Write the methods section"
    assert source["project_id"] == project["id"]
    assert source["project_name"] == "Alpha"
    assert source["actor_name"] == owner.user["display_name"]
    assert source["object_type"] == "task" and source["object_id"] == task["id"]
    created = datetime.fromisoformat(source["created_at"].replace("Z", "+00:00"))
    assert created == AT and created.utcoffset() == timedelta(0)


def test_d3b_imported_and_cancelled_meetings_have_chinese_labels(owner: Account, model_api):
    project = owner.new_project("Meetings")["id"]
    imported = event(
        owner, project, event_type="meeting.imported", object_type="meeting"
    )
    cancelled = event(
        owner,
        project,
        at=AT + timedelta(minutes=1),
        event_type="meeting.cancelled",
        object_type="meeting",
    )
    generated(model_api)

    data = fetch(owner).json()
    labels = {source["event_type"]: source["label"] for source in data["sources"]}
    assert labels == {"meeting.imported": "导入组会", "meeting.cancelled": "取消组会"}
    assert [source["id"] for source in data["sources"]] == [imported, cancelled]


def test_d4_the_prompt_holds_only_server_events_and_the_date(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    first = event(owner, project, event_type="paper.imported", object_type="paper")
    second = event(owner, project, at=AT + timedelta(minutes=5), event_type="note.created")
    injected = str(uuid.uuid4())
    generated(model_api)

    data = fetch(owner, events=injected)
    assert data.status_code == 200
    sent = prompt(model_api)
    assert model_api.calls[0].body["system"].startswith(daily_reports.SYSTEM_PROMPT)
    assert "中文" in daily_reports.SYSTEM_PROMPT
    assert "Do not invent" in daily_reports.SYSTEM_PROMPT
    assert "<workspace name=" in sent and "Alpha" in sent
    assert f"<report_date>{DAY.isoformat()}</report_date>" in sent
    assert first in sent and second in sent and injected not in sent
    assert "导入文献" in sent and "新建笔记" in sent
    schema = model_api.calls[0].body["output_config"]["format"]["schema"]
    assert schema["required"] == ["summary", "sections"]
    assert data.json()["sources"][0]["id"] == first


def test_d5_invalid_source_ids_are_dropped_and_items_without_sources_disappear(
    owner: Account, model_api
):
    project = owner.new_project("Alpha")["id"]
    first = event(owner, project, event_type="task.created")
    second = event(owner, project, at=AT + timedelta(minutes=1), event_type="task.updated")
    unknown = str(uuid.uuid4())
    sections = [
        {
            "heading": "进展",
            "items": [
                {"text": "推进了任务。", "source_ids": [first, "not-a-uuid", first]},
                {"text": "编造的活动。", "source_ids": [unknown]},
                {"text": "   ", "source_ids": [first]},
            ],
        },
        {"heading": "空小节", "items": [{"text": "也没有来源。", "source_ids": []}]},
    ]
    model_api.queue_reply(
        message_reply(text=json.dumps({"summary": "摘要", "sections": sections}))
    )

    response = fetch(owner)
    assert response.status_code == 200, response.text
    data = response.json()
    report = data["report"]
    assert report["summary"] == "摘要"
    assert len(report["sections"]) == 1
    items = report["sections"][0]["items"]
    assert [item["source_ids"] for item in items] == [[first]]
    assert report["dropped_sources"] == 2
    assert report["dropped_items"] == 2
    assert "编造的活动" not in response.text and "也没有来源" not in response.text
    assert [source["id"] for source in data["sources"]] == [first, second]


def test_d5b_all_valid_sources_are_kept_and_an_empty_heading_stays_empty(
    owner: Account, model_api
):
    project = owner.new_project("Alpha")["id"]
    sources = [
        event(owner, project, at=AT + timedelta(minutes=index)) for index in range(9)
    ]
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "summary": "摘要",
                    "sections": [
                        {
                            "heading": "   ",
                            "items": [
                                {
                                    "text": "推进了多项任务。",
                                    "source_ids": [*sources, sources[0], "not-a-uuid"],
                                }
                            ],
                        }
                    ],
                }
            )
        )
    )

    report = fetch(owner).json()["report"]
    # The previous per-item cap silently dropped the ninth valid source; all are kept now.
    assert report["sections"][0]["items"][0]["source_ids"] == sources
    # The duplicate is de-duplicated, not dropped; only the invalid id is counted.
    assert report["dropped_sources"] == 1
    assert report["dropped_items"] == 0
    # An empty heading is preserved as an empty string instead of being invented.
    assert report["sections"][0]["heading"] == ""


def test_d6_an_empty_period_returns_no_events_and_never_calls_the_model(
    owner: Account, model_api, settings
):
    generated(model_api)
    response = fetch(owner)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "empty"
    assert data["report"] is None
    assert data["reason"] == "no_events"
    assert data["sources"] == [] and data["truncated"] is False
    assert model_api.calls == [] and calls_in_db() == []
    assert datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00")).utcoffset() == (
        timedelta(0)
    )

    # No model is configured: an empty day is still a successful, truthful answer.
    settings.set(anthropic_api_key="")
    again = fetch(owner)
    assert again.status_code == 200
    assert again.json()["status"] == "empty"
    assert model_api.calls == [] and calls_in_db() == []


def test_d7_a_missing_key_or_upstream_failure_follows_the_error_contract(
    owner: Account, model_api, settings
):
    project = owner.new_project("Alpha")["id"]
    event(owner, project)

    settings.set(anthropic_api_key="")
    missing = fetch(owner)
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []

    settings.set(anthropic_api_key="test-key-not-a-secret")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = fetch(owner)
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="not json"))
    bad = fetch(owner)
    assert bad.status_code == 502
    assert bad.json()["error"]["code"] == "model_bad_output"

    rows = calls_in_db()
    assert {(row["kind"], row["status"]) for row in rows} == {("summary", "failed")}
    assert sorted(row["error_class"] for row in rows) == ["bad_output", "http_500"]


def test_d8_too_many_events_are_truncated_and_marked(owner: Account, model_api, monkeypatch):
    project = owner.new_project("Alpha")["id"]
    first = event(owner, project, at=AT)
    second = event(owner, project, at=AT + timedelta(minutes=1))
    third = event(owner, project, at=AT + timedelta(minutes=2))
    monkeypatch.setattr(daily_reports, "EVENT_LIMIT", 2)
    generated(model_api)

    data = fetch(owner).json()
    assert data["truncated"] is True
    assert [source["id"] for source in data["sources"]] == [first, second]
    sent = prompt(model_api)
    assert first in sent and second in sent and third not in sent


def test_d9_dates_are_utc_and_bounded(owner: Account, model_api):
    malformed = fetch(owner, day="not-a-date")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"
    for raw in ("1969-12-31", "2100-01-01"):
        out = fetch(owner, day=raw)
        assert out.status_code == 422
        assert out.json()["error"]["code"] == "invalid_report_date"
    assert model_api.calls == [] and calls_in_db() == []


def test_d10_generated_at_and_ledger_are_utc_and_summary(owner: Account, model_api):
    project = owner.new_project("Alpha")["id"]
    event(owner, project, actor_id=owner.user["id"])
    model_api.queue_reply(
        message_reply(text=json.dumps(SUMMARY), input_tokens=9, output_tokens=4)
    )

    data = fetch(owner).json()
    generated_at = datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
    assert generated_at.utcoffset() == timedelta(0)
    assert data["date"] == DAY.isoformat()
    assert data["report"]["usage"] == {"input_tokens": 9, "output_tokens": 4}

    rows = calls_in_db()
    assert len(rows) == 1
    assert rows[0]["kind"] == "summary"
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["project_id"] is None
    assert rows[0]["workspace_id"] == uuid.UUID(owner.workspace_id)
    assert rows[0]["user_id"] == uuid.UUID(owner.user["id"])
    assert rows[0]["input_tokens"] == 9 and rows[0]["output_tokens"] == 4
