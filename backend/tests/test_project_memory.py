"""Project memories and decisions (specs/brain-project-memory-decisions.md M1-M8, D1-D9).

Real PostgreSQL, real HTTP; no mocks.
"""

import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import defusedxml.ElementTree as ET
import pytest
from sqlalchemy import create_engine, inspect, text

from researchos.db import get_engine
from tests.conftest import (
    BACKEND_DIR,
    SERVER_URL,
    Account,
    _database_url,
    _recreate,
    add_member,
    sign_up,
)
from tests.test_ask import ask, parsed_paper, reply_with, sent_prompt


def api(project_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project_id}{suffix}"


def memory_url(project_id: str, suffix: str = "") -> str:
    return api(project_id, f"/memories{suffix}")


def decision_url(project_id: str, suffix: str = "") -> str:
    return api(project_id, f"/decisions{suffix}")


def when(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def make_memory(
    account: Account, project_id: str, title: str = "Memory", **fields
) -> dict:
    body = {"kind": "fact", "title": title, "body": "remembered explicitly", **fields}
    response = account.client.post(memory_url(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def make_decision(
    account: Account, project_id: str, title: str = "Decision", **fields
) -> dict:
    body = {
        "title": title,
        "decision": "use the smaller model",
        "rationale": "it fits the phone budget",
        "alternatives": "the larger model",
        **fields,
    }
    response = account.client.post(decision_url(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(api(project_id, "")).json()
    done = account.client.patch(
        api(project_id, ""),
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


# --- M1, M5, D1: roles, archive and deletion ---------------------------------------------------


def test_m1_memory_roles_archive_and_delete(owner: Account):
    project = owner.new_project()["id"]
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    item = make_memory(member, project, "member wrote this")
    assert viewer.client.get(memory_url(project)).status_code == 200
    assert outsider.client.get(memory_url(project)).status_code == 404
    body = {"kind": "fact", "title": "x", "body": "y"}
    assert viewer.client.post(memory_url(project), json=body).status_code == 403
    assert outsider.client.post(memory_url(project), json=body).status_code == 404

    patch = {"expected_version": item["version"], "body": "edited by a peer"}
    assert viewer.client.patch(memory_url(project, f"/{item['id']}"), json=patch).status_code == 403
    changed = owner.client.patch(memory_url(project, f"/{item['id']}"), json=patch)
    assert changed.status_code == 200, changed.text
    assert changed.json()["updated_by"] == owner.user["id"]
    assert viewer.client.delete(memory_url(project, f"/{item['id']}")).status_code == 403
    assert member.client.delete(memory_url(project, f"/{item['id']}")).status_code == 204
    assert owner.client.get(memory_url(project)).json()["items"] == []

    again = make_memory(owner, project, "archive me")
    archive(owner, project)
    listed = owner.client.get(memory_url(project))
    assert listed.status_code == 200
    assert [(i["editable"], i["deletable"]) for i in listed.json()["items"]] == [(False, False)]
    for response in (
        owner.client.post(memory_url(project), json=body),
        owner.client.patch(
            memory_url(project, f"/{again['id']}"), json={"expected_version": 1, "title": "y"}
        ),
        owner.client.delete(memory_url(project, f"/{again['id']}")),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "project_archived"


def test_d1_decision_roles_archive_and_delete(owner: Account):
    project = owner.new_project()["id"]
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    item = make_decision(member, project)
    assert viewer.client.get(decision_url(project)).status_code == 200
    assert outsider.client.get(decision_url(project)).status_code == 404
    body = {"title": "x", "decision": "y"}
    assert viewer.client.post(decision_url(project), json=body).status_code == 403
    patch = {"expected_version": 1, "title": "peer edited"}
    item_url = decision_url(project, f"/{item['id']}")
    assert viewer.client.patch(item_url, json=patch).status_code == 403
    assert owner.client.patch(item_url, json=patch).status_code == 200
    assert viewer.client.delete(decision_url(project, f"/{item['id']}")).status_code == 403
    assert member.client.delete(decision_url(project, f"/{item['id']}")).status_code == 204

    again = make_decision(owner, project, "keep for archive")
    archive(owner, project)
    listed = owner.client.get(decision_url(project))
    assert listed.status_code == 200
    assert [(i["editable"], i["deletable"]) for i in listed.json()["items"]] == [(False, False)]
    for response in (
        owner.client.post(decision_url(project), json=body),
        owner.client.patch(
            decision_url(project, f"/{again['id']}"),
            json={"expected_version": 1, "title": "no"},
        ),
        owner.client.delete(decision_url(project, f"/{again['id']}")),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "project_archived"


# --- M2, D2: validation, bounds and hostile text -------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "opinion", "title": "t", "body": "b"},
        {"kind": "fact", "title": "", "body": "b"},
        {"kind": "fact", "title": "   ", "body": "b"},
        {"kind": "fact", "title": "t" * 201, "body": "b"},
        {"kind": "fact", "title": "t\x00", "body": "b"},
        {"kind": "fact", "title": "t", "body": ""},
        {"kind": "fact", "title": "t", "body": "b" * 5001},
        {"kind": "fact", "title": "t", "body": "b\x07"},
        {"kind": "fact", "title": "t", "body": "b", "created_by": "x"},
        {"kind": "fact", "title": "t", "body": "b", "version": 9},
        {"kind": "fact", "title": "t", "body": "b", "editable": True},
        {"kind": "fact", "title": "t", "body": "b", "source_refs": "paper"},
        {
            "kind": "fact",
            "title": "t",
            "body": "b",
            "source_refs": [{"object_type": "paper", "object_id": str(uuid.uuid4())}] * 21,
        },
        {
            "kind": "fact",
            "title": "t",
            "body": "b",
            "source_refs": [{"object_type": "planet", "object_id": str(uuid.uuid4())}],
        },
        {
            "kind": "fact",
            "title": "t",
            "body": "b",
            "source_refs": [{"object_type": "paper", "object_id": "not-a-uuid"}],
        },
        {
            "kind": "fact",
            "title": "t",
            "body": "b",
            "source_refs": [
                {"object_type": "paper", "object_id": str(uuid.uuid4()), "label": "l" * 201}
            ],
        },
        {"kind": "fact", "title": "t", "body": "b", "sources": []},
    ],
)
def test_m2_memory_invalid_bodies_are_refused(owner: Account, body):
    project = owner.new_project()["id"]
    response = owner.client.post(memory_url(project), json=body)
    assert response.status_code == 422, response.text
    assert owner.client.get(memory_url(project)).json()["items"] == []


def test_m2_memory_bounds_text_and_hostile_values_are_kept_verbatim(owner: Account):
    project = owner.new_project()["id"]
    hostile = '<img src=x onerror=alert(1)> & "quotes"'
    item = make_memory(owner, project, "t" * 200, body=hostile, source_refs=[
        {"object_type": "paper", "object_id": str(uuid.uuid4()), "label": "source"}
    ])
    assert item["title"] == "t" * 200
    assert item["body"] == hostile
    assert len(item["source_refs"]) == 1
    longest = make_memory(owner, project, "long", body="b" * 5000)
    assert len(longest["body"]) == 5000


@pytest.mark.parametrize(
    "body",
    [
        {"title": "", "decision": "d"},
        {"title": "t" * 201, "decision": "d"},
        {"title": "t", "decision": ""},
        {"title": "t", "decision": "d" * 5001},
        {"title": "t", "decision": "d", "rationale": "r" * 5001},
        {"title": "t", "decision": "d", "alternatives": "a" * 5001},
        {"title": "t", "decision": "d", "status": "maybe"},
        {"title": "t", "decision": "d", "decided_at": "2030-01-01T00:00:00"},
        {"title": "t", "decision": "d", "review_at": "2030-01-01T00:00:00"},
        {"title": "t", "decision": "d", "decided_at": "2101-01-01T00:00:00Z"},
        {"title": "t", "decision": "d", "created_by": "x"},
        {"title": "t", "decision": "d", "version": 2},
        {"decision": "d"},
        {"title": "t"},
    ],
)
def test_d2_decision_invalid_bodies_are_refused(owner: Account, body):
    project = owner.new_project()["id"]
    response = owner.client.post(decision_url(project), json=body)
    assert response.status_code == 422, response.text
    assert owner.client.get(decision_url(project)).json()["items"] == []


def test_d2_decision_bounds_and_default_decided_at(owner: Account):
    project = owner.new_project()["id"]
    hostile = '<script>alert("x")</script>'
    item = make_decision(
        owner,
        project,
        "t" * 200,
        decision="d" * 5000,
        rationale=hostile,
        alternatives="r" * 5000,
    )
    assert item["decision"] == "d" * 5000
    assert item["rationale"] == hostile
    decided = datetime.fromisoformat(item["decided_at"])
    assert decided.utcoffset() == timedelta(0)
    assert abs((datetime.now(UTC) - decided).total_seconds()) < 60


# --- M3, D8: UTC instants -----------------------------------------------------------------------


def test_m3_memory_times_are_utc(owner: Account):
    project = owner.new_project()["id"]
    item = make_memory(owner, project)
    for name in ("created_at", "updated_at"):
        parsed = datetime.fromisoformat(item[name])
        assert parsed.utcoffset() == timedelta(0)
    with get_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT created_at FROM project_memories WHERE id = :i"), {"i": item["id"]}
        ).scalar_one()
    assert stored.tzinfo is not None and stored.utcoffset() == timedelta(0)


def test_d8_decision_instants_keep_the_same_moment(owner: Account):
    project = owner.new_project()["id"]
    east = make_decision(owner, project, "east", decided_at="2030-06-01T09:30:00+08:00",
                         review_at="2030-06-02T09:30:00+08:00")
    utc = make_decision(owner, project, "utc", decided_at="2030-06-01T01:30:00Z",
                        review_at="2030-06-02T01:30:00Z")
    assert east["decided_at"] == utc["decided_at"]
    assert east["review_at"] == utc["review_at"]
    for name in ("decided_at", "review_at", "created_at", "updated_at"):
        assert datetime.fromisoformat(east[name]).utcoffset() == timedelta(0)
    with get_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT decided_at, review_at FROM decisions WHERE id = :i"),
            {"i": east["id"]},
        ).one()
    assert stored[0] == datetime(2030, 6, 1, 1, 30, tzinfo=UTC)
    assert stored[1] == datetime(2030, 6, 2, 1, 30, tzinfo=UTC)


# --- M4, D4: optimistic concurrency and explicit review -----------------------------------------


def test_m4_memory_editing_is_versioned_partial_and_idempotent(owner: Account):
    project = owner.new_project()["id"]
    item = make_memory(owner, project, "orig", kind="fact", body="first")
    url = memory_url(project, f"/{item['id']}")

    stale = owner.client.patch(url, json={"expected_version": 5, "title": "x"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == 1

    moved = owner.client.patch(
        url, json={"expected_version": 1, "kind": "constraint", "title": "renamed"}
    ).json()
    assert moved["kind"] == "constraint" and moved["title"] == "renamed"
    assert moved["body"] == "first" and moved["version"] == 2

    cleared = owner.client.patch(
        url,
        json={
            "expected_version": 2,
            "source_refs": [{"object_type": "task", "object_id": str(uuid.uuid4())}],
        },
    ).json()
    assert len(cleared["source_refs"]) == 1 and cleared["version"] == 3
    empty = owner.client.patch(url, json={"expected_version": 3, "source_refs": []}).json()
    assert empty["source_refs"] == [] and empty["version"] == 4

    same = owner.client.patch(url, json={"expected_version": 4, "title": "renamed"}).json()
    assert same["version"] == 4

    for bad in (
        {"title": None},
        {"body": None},
        {"kind": None},
        {"source_refs": None},
        {"title": ""},
        {"unknown": "x"},
    ):
        response = owner.client.patch(url, json={"expected_version": 4, **bad})
        assert response.status_code == 422, bad


def test_d4_review_is_an_explicit_versioned_patch(owner: Account):
    project = owner.new_project()["id"]
    item = make_decision(owner, project, "revisit me", review_at=when(days=-1))
    url = decision_url(project, f"/{item['id']}")
    assert owner.client.get(decision_url(project, "/reminders")).json()["items"][0][
        "id"
    ] == item["id"]

    stale = owner.client.patch(url, json={"expected_version": 9, "review_at": None})
    assert stale.status_code == 409

    reviewed = owner.client.patch(
        url, json={"expected_version": 1, "review_at": None, "status": "open"}
    ).json()
    assert reviewed["review_at"] is None and reviewed["version"] == 2
    assert reviewed["due"] is False
    assert owner.client.get(decision_url(project, "/reminders")).json()["items"] == []

    moved = owner.client.patch(
        url, json={"expected_version": 2, "review_at": when(days=10), "status": "revisit"}
    ).json()
    assert moved["review_at"] is not None and moved["status"] == "revisit"
    assert moved["version"] == 3


# --- M6, D3, D5: context and reminder windows ---------------------------------------------------


def test_m6_memory_context_is_ordered_bounded_and_scoped(owner: Account):
    project, other = owner.new_project()["id"], owner.new_project("Other")["id"]
    a = make_memory(owner, project, "context", kind="context")
    b = make_memory(owner, project, "fact", kind="fact")
    c = make_memory(owner, project, "preference", kind="preference")
    d = make_memory(owner, project, "constraint", kind="constraint")
    make_memory(owner, other, "foreign", kind="constraint")

    page = owner.client.get(memory_url(project, "/context?limit=3")).json()
    assert page["limit"] == 3 and page["total"] == 4
    assert [i["id"] for i in page["items"]] == [d["id"], c["id"], b["id"]]
    assert a["id"] not in [i["id"] for i in page["items"]]

    full = owner.client.get(memory_url(project, "/context")).json()
    assert [i["kind"] for i in full["items"]] == ["constraint", "preference", "fact", "context"]
    assert owner.client.get(memory_url(project, "/context?limit=0")).status_code == 422
    assert owner.client.get(memory_url(project, "/context?limit=51")).status_code == 422

    assert owner.client.delete(memory_url(project, f"/{d['id']}")).status_code == 204
    after = owner.client.get(memory_url(project, "/context")).json()
    assert d["id"] not in [i["id"] for i in after["items"]]
    assert after["total"] == 3


def test_d3_reminder_window_is_inclusive_and_filters_by_status(owner: Account):
    project = owner.new_project()["id"]
    past = make_decision(owner, project, "past", review_at=when(days=-2))
    soon = make_decision(owner, project, "soon", review_at=when(days=10))
    later = make_decision(owner, project, "later", review_at=when(days=91))
    none = make_decision(owner, project, "no review")
    superseded = make_decision(
        owner, project, "superseded", review_at=when(days=1), status="superseded"
    )
    revisit = make_decision(
        owner, project, "revisit", review_at=when(days=20), status="revisit"
    )

    page = owner.client.get(decision_url(project, "/reminders?horizon_days=30")).json()
    ids = [i["id"] for i in page["items"]]
    assert ids == [past["id"], soon["id"], revisit["id"]]  # review_at ascending
    assert [i["due"] for i in page["items"]] == [True, False, False]
    assert page["total"] == 3 and page["horizon_days"] == 30
    assert datetime.fromisoformat(page["now"]).utcoffset() == timedelta(0)
    assert {later["id"], none["id"], superseded["id"]}.isdisjoint(ids)

    # horizon 0 includes anything at or before "now" and excludes even a near future review.
    near = make_decision(owner, project, "near", review_at=when(hours=1))
    zero = owner.client.get(decision_url(project, "/reminders?horizon_days=0")).json()
    zero_ids = [i["id"] for i in zero["items"]]
    assert past["id"] in zero_ids and near["id"] not in zero_ids
    assert zero["items"][0]["due"] is True

    assert owner.client.get(decision_url(project, "/reminders?horizon_days=366")).status_code == 422
    assert owner.client.get(decision_url(project, "/reminders?horizon_days=-1")).status_code == 422
    assert owner.client.get(decision_url(project, "/reminders?limit=101")).status_code == 422


def test_d5_workspace_reminders_are_read_only_and_skip_archived_projects(owner: Account):
    live = owner.new_project("Live")["id"]
    old = owner.new_project("Old")["id"]
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    item = make_decision(owner, live, "live review", review_at=when(days=2))
    make_decision(owner, old, "archived review", review_at=when(days=1))
    archive(owner, old)
    make_decision(outsider, outsider.new_project("Foreign")["id"], review_at=when(days=1))

    url = f"/api/v1/workspaces/{owner.workspace_id}/reminders"
    assert viewer.client.get(url).status_code == 200
    assert outsider.client.get(url).status_code == 404
    page = viewer.client.get(url).json()
    assert [i["id"] for i in page["items"]] == [item["id"]]
    assert page["items"][0]["project_name"] == "Live"
    assert page["items"][0]["project_id"] == live
    assert page["total"] == 1

    empty_user = sign_up()
    empty = empty_user.client.get(
        f"/api/v1/workspaces/{empty_user.workspace_id}/reminders"
    )
    assert empty.status_code == 200 and empty.json()["items"] == []


# --- M5, M7, D6: deletion and isolation ---------------------------------------------------------


def test_m7_d6_entries_never_cross_project_or_workspace(owner: Account):
    mine, theirs = owner.new_project()["id"], owner.new_project("Other")["id"]
    outsider = sign_up()
    foreign_project = outsider.new_project("Foreign")["id"]

    mine_memory = make_memory(owner, mine, "mine")
    theirs_memory = make_memory(owner, theirs, "theirs")
    mine_decision = make_decision(owner, mine, "mine")
    theirs_decision = make_decision(owner, theirs, "theirs")
    foreign_memory = make_memory(outsider, foreign_project, "foreign")
    make_decision(outsider, foreign_project, "foreign")

    assert [i["id"] for i in owner.client.get(memory_url(mine)).json()["items"]] == [
        mine_memory["id"]
    ]
    assert [i["id"] for i in owner.client.get(decision_url(mine)).json()["items"]] == [
        mine_decision["id"]
    ]
    assert owner.client.get(memory_url(mine, "/context")).json()["total"] == 1
    assert owner.client.get(decision_url(mine, "/reminders")).json()["items"] == []

    assert owner.client.patch(
        memory_url(mine, f"/{theirs_memory['id']}"), json={"expected_version": 1, "title": "x"}
    ).status_code == 404
    assert owner.client.delete(memory_url(mine, f"/{theirs_memory['id']}")).status_code == 404
    assert owner.client.patch(
        decision_url(mine, f"/{theirs_decision['id']}"), json={"expected_version": 1, "title": "x"}
    ).status_code == 404
    assert owner.client.delete(decision_url(mine, f"/{theirs_decision['id']}")).status_code == 404
    assert owner.client.get(memory_url(foreign_project)).status_code == 404
    assert owner.client.get(decision_url(foreign_project)).status_code == 404
    assert foreign_memory["title"] == "foreign"


def test_m5_deleted_memory_is_gone_everywhere(owner: Account):
    project = owner.new_project()["id"]
    item = make_memory(owner, project)
    url = memory_url(project, f"/{item['id']}")
    assert owner.client.delete(url).status_code == 204
    assert owner.client.delete(url).status_code == 404
    assert owner.client.patch(url, json={"expected_version": 1, "title": "x"}).status_code == 404
    assert owner.client.get(memory_url(project)).json()["items"] == []
    assert owner.client.get(memory_url(project, "/context")).json()["items"] == []


# --- M8, D7: events hold field names only -------------------------------------------------------


def test_m8_memory_events_name_fields_and_hold_no_words(owner: Account):
    project = owner.new_project()["id"]
    item = make_memory(
        owner, project, "SECRET-TITLE", kind="preference", body="SECRET-BODY"
    )
    url = memory_url(project, f"/{item['id']}")
    owner.client.patch(url, json={"expected_version": 1, "body": "SECRET-NEW"})
    owner.client.delete(url)
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, object_type, payload FROM research_events "
                "WHERE event_type LIKE 'memory.%' ORDER BY created_at"
            )
        ).all()
    assert [(r[0], r[1]) for r in rows] == [
        ("memory.create", "memory"),
        ("memory.update", "memory"),
        ("memory.delete", "memory"),
    ]
    assert rows[0][2] == {"changed": ["kind", "title", "body"]}
    assert rows[1][2] == {"changed": ["body"]}
    assert rows[2][2] == {}
    assert "SECRET" not in str(rows)


def test_d7_decision_events_name_fields_and_hold_no_words(owner: Account):
    project = owner.new_project()["id"]
    item = make_decision(owner, project, "SECRET-TITLE", decision="SECRET-DECISION")
    url = decision_url(project, f"/{item['id']}")
    owner.client.patch(url, json={"expected_version": 1, "review_at": when(days=3)})
    owner.client.patch(url, json={"expected_version": 2, "review_at": None})
    owner.client.delete(url)
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, object_type, payload FROM research_events "
                "WHERE event_type LIKE 'decision.%' ORDER BY created_at"
            )
        ).all()
    assert [(r[0], r[1]) for r in rows] == [
        ("decision.create", "decision"),
        ("decision.update", "decision"),
        ("decision.update", "decision"),
        ("decision.delete", "decision"),
    ]
    assert rows[0][2] == {
        "changed": ["title", "decision", "rationale", "alternatives"]
    }
    assert rows[1][2] == {"changed": ["review_at"]}
    assert rows[2][2] == {"changed": ["review_at"]}
    assert rows[3][2] == {}
    assert "SECRET" not in str(rows)


# --- D9: migration round trip --------------------------------------------------------------------


# --- BRAIN-07: project memory reaches prompts, bounded and project-scoped -----------------------


def test_brain07_project_memory_reaches_answers_scoped_and_newest_first(owner, model_api):
    project = owner.new_project("Mine")["id"]
    other = owner.new_project("Other")["id"]
    parsed_paper(owner, project, "alpha")
    fact = make_memory(owner, project, "Our dataset", kind="fact", body="MIMIC subset")
    constraint = make_memory(
        owner, project, "No external data", kind="constraint", body="privacy"
    )
    decision = make_decision(owner, project, "Use the small model")
    make_memory(owner, other, "Foreign fact", kind="fact", body="foreign-body")
    make_decision(owner, other, "Foreign decision")

    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])
    assert ask(owner, project, "Which dataset?").status_code == 200
    content = sent_prompt(model_api)
    root = ET.fromstring(f"<root>{content}</root>")
    block = root.find("project_memory")
    assert block is not None
    joined = "".join(block.itertext())
    for label in (
        f"[project-memory:{fact['id']}] fact",
        f"[project-memory:{constraint['id']}] constraint",
        f"[project-memory:{decision['id']}] decision",
    ):
        assert label in joined
    assert "MIMIC subset" in joined and "privacy" in joined
    assert "Foreign fact" not in joined and "foreign-body" not in joined

    # Newest first: the decision was written last.
    lines = joined.strip("\n").split("\n")
    decision_line = next(i for i, line in enumerate(lines) if decision["id"] in line)
    fact_line = next(i for i, line in enumerate(lines) if fact["id"] in line)
    assert decision_line < fact_line


def test_brain07_long_project_memory_truncates_on_line_boundaries(owner, model_api):
    project = owner.new_project()["id"]
    parsed_paper(owner, project, "alpha")
    added = [
        make_memory(owner, project, f"entry {index}", kind="fact", body="b" * 300)
        for index in range(10)
    ]
    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])

    assert ask(owner, project).status_code == 200
    content = sent_prompt(model_api)
    inner = content.split("<project_memory>", 1)[1].split("</project_memory>", 1)[0]
    lines = inner.strip("\n").split("\n")
    assert lines[-1] == "（已截断）"
    kept = lines[:-1]
    expected = {
        f"[project-memory:{item['id']}] fact: {item['title']} — {item['body']}" for item in added
    }
    assert 0 < len(kept) < len(added)
    assert set(kept) <= expected  # whole lines only, never a mid-line cut
    assert sum(len(line) for line in kept) + len(kept) - 1 <= 2000


def test_d9_migration_0044_roundtrip():
    test_db = "researchos_test_project_memory_migration"
    _recreate(SERVER_URL, test_db)
    url = _database_url(SERVER_URL, test_db)
    engine = create_engine(url)

    def alembic(*args):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env={**os.environ, "DATABASE_URL": url},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    tables = {"project_memories", "decisions"}
    try:
        alembic("upgrade", "0043")
        assert tables.isdisjoint(inspect(engine).get_table_names())
        alembic("upgrade", "0044")
        assert tables.issubset(inspect(engine).get_table_names())
        alembic("downgrade", "0043")
        assert tables.isdisjoint(inspect(engine).get_table_names())
        alembic("upgrade", "0044")
        assert tables.issubset(inspect(engine).get_table_names())
    finally:
        engine.dispose()
