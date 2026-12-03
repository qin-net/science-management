"""Experiment memory (specs/brain-experiment-memory.md, M1-M10).

Real PostgreSQL and real HTTP; no mocks and no model calls. The records reuse the
`project_memories` rows from migration 0044, so every assertion also proves that no new table or
column was needed.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up

PRIVATE = "private, no-store"


def api(project_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project_id}{suffix}"


def memory_url(project_id: str, suffix: str = "") -> str:
    return api(project_id, f"/experiment-memories{suffix}")


def run_url(project_id: str) -> str:
    return api(project_id, "/experiment-runs")


def input_url(project_id: str) -> str:
    return api(project_id, "/experiment-input-versions")


def when(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def make_input(
    account: Account, project_id: str, kind: str, name: str = "data", version: str = "v1"
) -> dict:
    response = account.client.post(
        input_url(project_id),
        json={"kind": kind, "name": name, "version": version},
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_run(account: Account, project_id: str, title: str = "Run", **fields) -> dict:
    body = {
        "title": title,
        "commit": "a" * 40,
        "dataset_version": "dataset v1",
        "environment": "python 3.11",
        "seed": 7,
        "parameters": "lr=0.1",
        "result": "accuracy 0.9",
        "outcome": "completed",
        "metrics": [],
        **fields,
    }
    response = account.client.post(run_url(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def make_memory(
    account: Account, project_id: str, run_id: str, title: str = "Memory", **fields
) -> dict:
    body = {
        "category": "tried",
        "title": title,
        "body": "tried a smaller batch",
        "run_id": run_id,
        **fields,
    }
    response = account.client.post(memory_url(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(api(project_id, "")).json()
    done = account.client.patch(
        api(project_id, ""),
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


def age(memory_id: str, days: int) -> None:
    """Move the review clock into the past; there is no API for back-dating."""
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE project_memories SET updated_at = :at WHERE id = :i"),
            {"at": datetime.now(UTC) - timedelta(days=days), "i": memory_id},
        )


def error_code(response) -> str:
    return response.json()["error"]["code"]


# --- M1: roles, cross-project isolation and archived projects -----------------------------------


def test_m1_roles_isolation_and_archive(owner: Account):
    project, other = owner.new_project()["id"], owner.new_project("Other")["id"]
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()
    run = make_run(owner, project)
    other_run = make_run(owner, other)

    assert viewer.client.get(memory_url(project)).status_code == 200
    assert outsider.client.get(memory_url(project)).status_code == 404
    body = {"category": "tried", "title": "x", "body": "y", "run_id": run["id"]}
    assert viewer.client.post(memory_url(project), json=body).status_code == 403
    assert outsider.client.post(memory_url(project), json=body).status_code == 404

    item = make_memory(member, project, run["id"], "member wrote this")
    patch = {"expected_version": item["version"], "body": "edited by a peer"}
    url = memory_url(project, f"/{item['id']}")
    assert viewer.client.patch(url, json=patch).status_code == 403
    changed = owner.client.patch(url, json=patch)
    assert changed.status_code == 200, changed.text
    assert changed.json()["updated_by"] == owner.user["id"]
    assert viewer.client.delete(url).status_code == 403
    assert member.client.delete(url).status_code == 204

    # A run and a memory from another project never leak through this project's path.
    foreign = make_memory(owner, other, other_run["id"], "other project")
    assert owner.client.get(memory_url(project, f"/{foreign['id']}")).status_code == 404
    assert owner.client.patch(
        memory_url(project, f"/{foreign['id']}"),
        json={"expected_version": 1, "body": "x"},
    ).status_code == 404
    assert owner.client.delete(memory_url(project, f"/{foreign['id']}")).status_code == 404
    assert owner.client.get(memory_url(other)).json()["total"] == 1

    kept = make_memory(owner, project, run["id"], "readable after archive")
    archive(owner, project)
    listed = owner.client.get(memory_url(project))
    assert listed.status_code == 200
    assert [(i["editable"], i["deletable"]) for i in listed.json()["items"]] == [
        (False, False)
    ]
    for response in (
        owner.client.post(memory_url(project), json=body),
        owner.client.patch(
            memory_url(project, f"/{kept['id']}"),
            json={"expected_version": 1, "title": "no"},
        ),
        owner.client.post(memory_url(project, f"/{kept['id']}/review")),
        owner.client.delete(memory_url(project, f"/{kept['id']}")),
    ):
        assert response.status_code == 409
        assert error_code(response) == "project_archived"


# --- M2 / M10: validation, run identity and input versions --------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"category": "guess", "title": "t", "body": "b"},
        {"category": "tried", "title": "", "body": "b"},
        {"category": "tried", "title": "   ", "body": "b"},
        {"category": "tried", "title": "t" * 201, "body": "b"},
        {"category": "tried", "title": "t\x00", "body": "b"},
        {"category": "tried", "title": "t", "body": ""},
        {"category": "tried", "title": "t", "body": "b" * 5001},
        {"category": "tried", "title": "t", "body": "b\x07"},
        {"category": "tried", "title": "t", "body": "b", "run_id": "not-a-uuid"},
        {"category": "tried", "title": "t", "body": "b", "created_by": "x"},
        {"category": "tried", "title": "t", "body": "b", "version": 9},
        {"category": "tried", "title": "t", "body": "b", "links": "note"},
        {
            "category": "tried",
            "title": "t",
            "body": "b",
            "links": [
                {"object_type": "planet", "object_id": str(uuid.uuid4())}
            ],
        },
        {
            "category": "tried",
            "title": "t",
            "body": "b",
            "links": [
                {"object_type": "note", "object_id": str(uuid.uuid4())}
                for _ in range(16)
            ],
        },
    ],
)
def test_m2_invalid_bodies_are_refused(owner: Account, body):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    body = {**body, "run_id": body.get("run_id", run["id"])}
    response = owner.client.post(memory_url(project), json=body)
    assert response.status_code == 422, response.text
    assert owner.client.get(memory_url(project)).json()["items"] == []


def test_m2_missing_or_foreign_run_and_wrong_input_kind_are_404(owner: Account):
    project, other = owner.new_project()["id"], owner.new_project("Other")["id"]
    foreign_run = make_run(owner, other)
    dataset = make_input(owner, project, "dataset")
    environment = make_input(owner, project, "environment")
    body = {"category": "tried", "title": "t", "body": "b"}

    assert owner.client.post(memory_url(project), json=body).status_code == 422
    assert (
        owner.client.post(
            memory_url(project), json={**body, "run_id": str(uuid.uuid4())}
        ).status_code
        == 404
    )
    assert (
        owner.client.post(
            memory_url(project), json={**body, "run_id": foreign_run["id"]}
        ).status_code
        == 404
    )
    # A dataset id supplied as the environment (or vice versa) is not a valid version link.
    run = make_run(owner, project)
    assert (
        owner.client.post(
            memory_url(project),
            json={**body, "run_id": run["id"], "environment_input_id": dataset["id"]},
        ).status_code
        == 404
    )
    assert (
        owner.client.post(
            memory_url(project),
            json={**body, "run_id": run["id"], "dataset_input_id": environment["id"]},
        ).status_code
        == 404
    )


def test_m10_evidence_refs_are_resolved_from_the_same_project(owner: Account):
    project = owner.new_project()["id"]
    dataset = make_input(owner, project, "dataset", "corpus", "v3")
    environment = make_input(owner, project, "environment", "cuda", "12.1")
    run = make_run(owner, project, "baseline", dataset_input_id=dataset["id"])
    note_id = str(uuid.uuid4())
    item = make_memory(
        owner,
        project,
        run["id"],
        dataset_input_id=dataset["id"],
        environment_input_id=environment["id"],
        links=[{"object_type": "note", "object_id": note_id, "label": "实验笔记"}],
    )
    assert item["run"]["id"] == run["id"]
    assert item["run"]["title"] == "baseline"
    assert item["run"]["outcome"] == "completed"
    assert item["run"]["available"] is True
    assert item["dataset_input"]["id"] == dataset["id"]
    assert item["dataset_input"]["label"] == "corpus · v3"
    assert item["environment_input"]["label"] == "cuda · 12.1"
    assert item["links"] == [
        {"object_type": "note", "object_id": note_id, "label": "实验笔记"}
    ]

    second = make_run(owner, project, "candidate")
    moved = owner.client.patch(
        memory_url(project, f"/{item['id']}"),
        json={
            "expected_version": item["version"],
            "run_id": second["id"],
            "dataset_input_id": None,
            "links": [],
        },
    )
    assert moved.status_code == 200, moved.text
    moved = moved.json()
    assert moved["run"]["id"] == second["id"]
    assert moved["dataset_input"] is None and moved["environment_input"] is not None
    assert moved["links"] == []


def test_m2_bounds_and_hostile_text_are_kept_verbatim(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    hostile = '<img src=x onerror=alert(1)> & "quotes"'
    item = make_memory(owner, project, run["id"], "t" * 200, body=hostile)
    assert item["title"] == "t" * 200
    assert item["body"] == hostile
    longest = make_memory(owner, project, run["id"], "long", body="b" * 5000)
    assert len(longest["body"]) == 5000


# --- M3: UTC instants and private, no-store responses -------------------------------------------


def test_m3_utc_instants_and_cache_headers(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    created = owner.client.post(
        memory_url(project),
        json={"category": "outcome", "title": "utc", "body": "b", "run_id": run["id"]},
    )
    assert created.headers.get("cache-control") == PRIVATE
    item = created.json()
    for name in ("created_at", "updated_at", "last_confirmed_at"):
        parsed = datetime.fromisoformat(item[name])
        assert parsed.utcoffset() == timedelta(0)
    assert item["last_confirmed_at"] == item["updated_at"]

    for response in (
        owner.client.get(memory_url(project)),
        owner.client.get(memory_url(project, f"/{item['id']}")),
        owner.client.get(memory_url(project, "/reminders")),
        owner.client.patch(
            memory_url(project, f"/{item['id']}"),
            json={"expected_version": item["version"], "body": "changed"},
        ),
        owner.client.post(memory_url(project, f"/{item['id']}/review")),
    ):
        assert response.status_code in (200, 201), response.text
        assert response.headers.get("cache-control") == PRIVATE

    with get_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT created_at, updated_at FROM project_memories WHERE id = :i"),
            {"i": item["id"]},
        ).one()
    assert stored[0].tzinfo is not None and stored[0].utcoffset() == timedelta(0)
    assert stored[1].tzinfo is not None and stored[1].utcoffset() == timedelta(0)


# --- M4: optimistic concurrency, partial edits and the review clock ------------------------------


def test_m4_edits_are_versioned_partial_and_idempotent(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    item = make_memory(owner, project, run["id"], "orig", category="outcome", body="first")
    url = memory_url(project, f"/{item['id']}")

    stale = owner.client.patch(url, json={"expected_version": 5, "body": "x"})
    assert stale.status_code == 409 and error_code(stale) == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == 1

    moved = owner.client.patch(
        url, json={"expected_version": 1, "category": "lesson", "title": "renamed"}
    ).json()
    assert moved["category"] == "lesson" and moved["title"] == "renamed"
    assert moved["body"] == "first" and moved["version"] == 2

    same = owner.client.patch(
        url, json={"expected_version": 2, "title": "renamed"}
    ).json()
    assert same["version"] == 2

    for bad in (
        {"category": None},
        {"title": None},
        {"body": None},
        {"run_id": None},
        {"links": None},
        {"category": "guess"},
        {"unknown": "x"},
    ):
        response = owner.client.patch(url, json={"expected_version": 2, **bad})
        assert response.status_code == 422, bad

    reviewed = owner.client.post(memory_url(project, f"/{item['id']}/review"))
    assert reviewed.status_code == 200
    reviewed = reviewed.json()
    assert reviewed["version"] == 3
    assert reviewed["body"] == "first" and reviewed["title"] == "renamed"
    assert datetime.fromisoformat(reviewed["last_confirmed_at"]) > datetime.fromisoformat(
        moved["updated_at"]
    )


# --- M5: deletion, non-experiment rows and empty states -----------------------------------------


def test_m5_delete_and_empty_states(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    empty = owner.client.get(memory_url(project)).json()
    assert empty["items"] == [] and empty["total"] == 0
    assert empty["offset"] == 0 and empty["limit"] == 50
    empty_reminders = owner.client.get(memory_url(project, "/reminders")).json()
    assert empty_reminders["items"] == [] and empty_reminders["total"] == 0
    assert empty_reminders["stale_after_days"] == 180

    plain = owner.client.post(
        api(project, "/memories"),
        json={"kind": "fact", "title": "plain memory", "body": "not about a run"},
    )
    assert plain.status_code == 201
    assert owner.client.get(memory_url(project)).json()["total"] == 0
    assert (
        owner.client.get(memory_url(project, f"/{plain.json()['id']}")).status_code == 404
    )

    item = make_memory(owner, project, run["id"])
    url = memory_url(project, f"/{item['id']}")
    assert owner.client.delete(url).status_code == 204
    assert owner.client.delete(url).status_code == 404
    assert owner.client.get(url).status_code == 404
    assert owner.client.get(memory_url(project)).json()["items"] == []


# --- M6: long-term review reminders and missing runs ---------------------------------------------


def test_m6_reminders_are_bounded_sorted_and_inclusive(owner: Account):
    project, other = owner.new_project()["id"], owner.new_project("Other")["id"]
    run = make_run(owner, project)
    other_run = make_run(owner, other)
    old = make_memory(owner, project, run["id"], "old")
    boundary = make_memory(owner, project, run["id"], "boundary")
    middle = make_memory(owner, project, run["id"], "middle")
    recent = make_memory(owner, project, run["id"], "recent")
    foreign = make_memory(owner, other, other_run["id"], "foreign")
    age(old["id"], 400)
    age(boundary["id"], 180)
    age(middle["id"], 60)
    age(recent["id"], 1)
    age(foreign["id"], 400)

    page = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=180&limit=10")
    ).json()
    assert [i["id"] for i in page["items"]] == [old["id"], boundary["id"], middle["id"]]
    assert all(i["due"] is True for i in page["items"])
    assert page["total"] == 3 and page["stale_after_days"] == 180
    assert datetime.fromisoformat(page["now"]).utcoffset() == timedelta(0)
    assert recent["id"] not in [i["id"] for i in page["items"]]
    assert page["items"][0]["next_review_at"] < page["items"][1]["next_review_at"]

    narrow = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=30")
    ).json()
    assert [i["id"] for i in narrow["items"]] == [old["id"], boundary["id"], middle["id"]]
    wide = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=365")
    ).json()
    assert recent["id"] not in [i["id"] for i in wide["items"]]

    one = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=180&limit=1")
    ).json()
    assert [i["id"] for i in one["items"]] == [old["id"]] and one["total"] == 3

    for query in (
        "?stale_after_days=0",
        "?stale_after_days=3651",
        "?limit=0",
        "?limit=101",
    ):
        assert owner.client.get(memory_url(project, f"/reminders{query}")).status_code == 422

    reviewed = owner.client.post(memory_url(project, f"/{old['id']}/review"))
    assert reviewed.status_code == 200
    after = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=180")
    ).json()
    assert old["id"] not in [i["id"] for i in after["items"]]
    assert after["total"] == 2


def test_m6_missing_run_is_reported_not_fabricated(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project, "will disappear")
    item = make_memory(owner, project, run["id"], "kept after run loss")
    age(item["id"], 400)
    with get_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM experiment_runs WHERE id = :i"), {"i": run["id"]}
        )

    listed = owner.client.get(memory_url(project))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    survivor = listed.json()["items"][0]
    assert survivor["run"]["available"] is False
    assert survivor["run"]["title"] == "will disappear"
    assert survivor["run"]["outcome"] is None

    reminders = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=180")
    ).json()
    assert reminders["total"] == 1
    assert reminders["items"][0]["run"]["available"] is False
    assert reminders["items"][0]["due"] is True


# --- M7: archived project reads include reminders but no writes ---------------------------------


def test_m7_archived_project_reads_reminders_but_refuses_writes(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    item = make_memory(owner, project, run["id"])
    age(item["id"], 400)
    archive(owner, project)

    reminders = owner.client.get(
        memory_url(project, "/reminders?stale_after_days=180")
    )
    assert reminders.status_code == 200
    assert reminders.json()["items"][0]["editable"] is False
    assert reminders.json()["items"][0]["deletable"] is False
    assert owner.client.post(memory_url(project, f"/{item['id']}/review")).status_code == 409


# --- M8: events carry field names, never experiment text ----------------------------------------


def test_m8_events_hold_field_names_only(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    item = make_memory(
        owner, project, run["id"], "SECRET-TITLE", category="lesson", body="SECRET-BODY"
    )
    url = memory_url(project, f"/{item['id']}")
    owner.client.patch(
        url,
        json={
            "expected_version": 1,
            "body": "SECRET-NEW",
            "links": [{"object_type": "note", "object_id": str(uuid.uuid4())}],
        },
    )
    owner.client.post(memory_url(project, f"/{item['id']}/review"))
    owner.client.delete(url)
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, object_type, payload FROM research_events "
                "WHERE object_id = :i ORDER BY created_at"
            ),
            {"i": item["id"]},
        ).all()
    assert [(r[0], r[1]) for r in rows] == [
        ("memory.create", "memory"),
        ("memory.update", "memory"),
        ("memory.update", "memory"),
        ("memory.delete", "memory"),
    ]
    assert rows[0][2] == {
        "changed": ["category", "title", "body", "run_id"]
    }
    assert rows[1][2] == {"changed": ["body", "links"]}
    assert rows[2][2] == {"changed": ["reviewed"]}
    assert rows[3][2] == {}
    assert "SECRET" not in str(rows)


# --- M9: bounded lists and stable order ----------------------------------------------------------


def test_m9_lists_are_bounded_and_stable(owner: Account):
    project = owner.new_project()["id"]
    run = make_run(owner, project)
    ids = [make_memory(owner, project, run["id"], f"entry {n}")["id"] for n in range(5)]

    first = owner.client.get(memory_url(project, "?limit=2&offset=0")).json()
    assert first["total"] == 5 and first["limit"] == 2 and first["offset"] == 0
    assert len(first["items"]) == 2
    tail = owner.client.get(memory_url(project, "?limit=2&offset=4")).json()
    assert len(tail["items"]) == 1 and tail["items"][0]["id"] == ids[0]
    assert owner.client.get(memory_url(project, "?limit=0")).status_code == 422
    assert owner.client.get(memory_url(project, "?limit=101")).status_code == 422
    assert owner.client.get(memory_url(project, "?offset=-1")).status_code == 422
