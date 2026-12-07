"""Submission deadlines (specs/submission-deadline.md section 4, S1-S11). Real PostgreSQL."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up


def api(project_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project_id}/submissions{suffix}"


def when(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def make(account: Account, project_id: str, venue: str = "NeurIPS 2030", **fields) -> dict:
    body = {
        "venue": venue,
        "deadline_at": when(days=1),
        "timezone": "Asia/Shanghai",
        "date_source": "https://example.org/cfp",
        **fields,
    }
    response = account.client.post(api(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def overview(account: Account) -> dict:
    response = account.client.get(f"/api/v1/workspaces/{account.workspace_id}/overview")
    assert response.status_code == 200, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    done = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


# --- S1, S7: who may do what ------------------------------------------------------------------


def test_s1_roles(owner: Account):
    project = owner.new_project()["id"]
    viewer, member, other = (add_member(owner, r) for r in ("viewer", "member", "member"))
    outsider = sign_up()

    by_member = make(member, project, "member's deadline")
    assert viewer.client.get(api(project)).status_code == 200
    assert outsider.client.get(api(project)).status_code == 404
    body = {
        "venue": "x",
        "deadline_at": when(days=1),
        "timezone": "UTC",
        "date_source": "note",
    }
    assert viewer.client.post(api(project), json=body).status_code == 403
    assert outsider.client.post(api(project), json=body).status_code == 404

    patch = {"expected_version": by_member["version"], "venue": "renamed by a member"}
    assert viewer.client.patch(api(project, f"/{by_member['id']}"), json=patch).status_code == 403
    assert other.client.patch(api(project, f"/{by_member['id']}"), json=patch).status_code == 200

    assert viewer.client.delete(api(project, f"/{by_member['id']}")).status_code == 403
    # Any member may delete; it is not restricted to the creator.
    assert other.client.delete(api(project, f"/{by_member['id']}")).status_code == 204
    mine = make(member, project, "again")
    assert member.client.delete(api(project, f"/{mine['id']}")).status_code == 204


def test_s1_an_archived_project_is_readable_and_not_writable(owner: Account):
    project = owner.new_project()["id"]
    item = make(owner, project)
    archive(owner, project)
    listed = owner.client.get(api(project))
    assert listed.status_code == 200
    assert [(s["editable"], s["deletable"]) for s in listed.json()["items"]] == [(False, False)]
    body = {
        "venue": "x",
        "deadline_at": when(days=1),
        "timezone": "UTC",
        "date_source": "note",
    }
    for response in (
        owner.client.post(api(project), json=body),
        owner.client.patch(
            api(project, f"/{item['id']}"), json={"expected_version": 1, "venue": "y"}
        ),
        owner.client.delete(api(project, f"/{item['id']}")),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "project_archived"


def test_s7_a_submission_is_not_reachable_through_another_project(owner: Account):
    mine, theirs = owner.new_project()["id"], owner.new_project("Other")["id"]
    item = make(owner, theirs)
    assert owner.client.get(api(mine)).json()["items"] == []
    patch = {"expected_version": 1, "venue": "x"}
    assert owner.client.patch(api(mine, f"/{item['id']}"), json=patch).status_code == 404
    assert owner.client.delete(api(mine, f"/{item['id']}")).status_code == 404


# --- S2, S8, S3: validation and storage -------------------------------------------------------


VALID = {
    "venue": "ok",
    "deadline_at": "2030-01-01T09:00:00Z",
    "timezone": "UTC",
    "date_source": "note",
}


@pytest.mark.parametrize(
    "body",
    [
        {**VALID, "venue": ""},
        {**VALID, "venue": "   "},
        {**VALID, "venue": "x" * 201},
        {**VALID, "venue": "bad\x00"},
        {**VALID, "date_source": ""},
        {**VALID, "date_source": "   "},
        {**VALID, "date_source": "s" * 2001},
        {**VALID, "date_source": "a\x07b"},
        {**VALID, "deadline_at": "2030-01-01T09:00:00"},
        {**VALID, "deadline_at": "1999-12-31T23:00:00Z"},
        {**VALID, "deadline_at": "2101-01-01T00:00:00Z"},
        {**VALID, "timezone": "localtime"},
        {**VALID, "timezone": "posixrules"},
        {**VALID, "timezone": "posix/UTC"},
        {**VALID, "timezone": "right/UTC"},
        {**VALID, "timezone": "Not/AZone"},
        {**VALID, "timezone": ""},
        {**VALID, "verified_at": "2030-01-01T00:00:00"},
        {**VALID, "created_by": "x"},
        {**VALID, "version": 9},
        {**VALID, "seconds_until": 1},
        {**VALID, "past": True},
        {**VALID, "editable": True},
        {k: v for k, v in VALID.items() if k != "venue"},
        {k: v for k, v in VALID.items() if k != "deadline_at"},
        {k: v for k, v in VALID.items() if k != "timezone"},
        {k: v for k, v in VALID.items() if k != "date_source"},
    ],
)
def test_s2_invalid_bodies_are_refused(owner: Account, body):
    project = owner.new_project()["id"]
    response = owner.client.post(api(project), json=body)
    assert response.status_code == 422, response.text
    assert owner.client.get(api(project)).json()["items"] == []


def test_s2_limits_and_text_are_kept_verbatim(owner: Account):
    project = owner.new_project()["id"]
    venue = "v" * 200
    source = "s" * 2000
    assert make(owner, project, venue, date_source=source)["date_source"] == source
    hostile = '<img src=x onerror=alert(1)> & "quotes"'
    item = make(owner, project, hostile, date_source=hostile)
    assert item["venue"] == hostile and item["date_source"] == hostile


def test_s8_the_database_refuses_what_the_api_would(owner: Account):
    project = owner.new_project()
    base = {
        "w": project["workspace_id"], "p": project["id"], "u": owner.user["id"],
    }
    insert = (
        "INSERT INTO submission_deadlines (id, workspace_id, project_id, venue, deadline_at, "
        "timezone, date_source, verified_at, version, created_by, created_at, updated_at) "
        "VALUES (gen_random_uuid(), :w, :p, :venue, now(), 'UTC', :source, NULL, :version, "
        ":u, now(), now())"
    )
    for venue, source, version in (
        ("", "ok", 1),
        ("v" * 201, "ok", 1),
        ("ok", "", 1),
        ("ok", "s" * 2001, 1),
        ("ok", "ok", 0),
    ):
        with pytest.raises(IntegrityError), get_engine().begin() as conn:
            conn.execute(
                text(insert), {**base, "venue": venue, "source": source, "version": version}
            )


def test_s3_the_instant_is_kept_whatever_offset_it_was_sent_in(owner: Account):
    project = owner.new_project()["id"]
    a = make(owner, project, "east", deadline_at="2030-06-01T09:30:00+08:00")
    b = make(owner, project, "utc", deadline_at="2030-06-01T01:30:00Z")
    assert a["deadline_at"] == b["deadline_at"]
    parsed = datetime.fromisoformat(a["deadline_at"])
    assert parsed.utcoffset() == timedelta(0)
    with get_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT deadline_at FROM submission_deadlines WHERE id = :i"),
            {"i": a["id"]},
        ).scalar_one()
    assert stored == datetime(2030, 6, 1, 1, 30, tzinfo=UTC)
    listed = owner.client.get(api(project)).json()["items"]
    assert {s["id"] for s in listed} == {a["id"], b["id"]}


# --- S4, S5, S6: reading, editing, events ------------------------------------------------------


def test_s4_listing_is_newest_first_with_server_flags(owner: Account):
    project = owner.new_project()["id"]
    later = make(owner, project, "later", deadline_at=when(days=5))
    soon = make(owner, project, "soon", deadline_at=when(days=1))
    gone = make(owner, project, "past", deadline_at=when(days=-2))
    items = owner.client.get(api(project)).json()["items"]
    assert [s["id"] for s in items] == [later["id"], soon["id"], gone["id"]]
    assert [s["past"] for s in items] == [False, False, True]
    by_id = {s["id"]: s for s in items}
    assert abs(by_id[soon["id"]]["seconds_until"] - 86400) < 5
    assert abs(by_id[later["id"]]["seconds_until"] - 5 * 86400) < 5
    assert by_id[gone["id"]]["seconds_until"] == 0


def test_s5_editing_is_versioned_partial_and_idempotent(owner: Account):
    project = owner.new_project()["id"]
    item = make(owner, project, "orig", date_source="source one")
    url = api(project, f"/{item['id']}")

    stale = owner.client.patch(url, json={"expected_version": 5, "venue": "x"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == 1

    moved = owner.client.patch(url, json={"expected_version": 1, "venue": "renamed"}).json()
    assert moved["venue"] == "renamed" and moved["date_source"] == "source one"
    assert moved["version"] == 2 and moved["deadline_at"] == item["deadline_at"]

    verified = owner.client.patch(
        url, json={"expected_version": 2, "verified_at": when(hours=-1)}
    ).json()
    assert verified["verified_at"] is not None and verified["version"] == 3

    cleared = owner.client.patch(
        url, json={"expected_version": 3, "verified_at": None}
    ).json()
    assert cleared["verified_at"] is None and cleared["version"] == 4

    same = owner.client.patch(url, json={"expected_version": 4, "venue": "renamed"}).json()
    assert same["version"] == 4  # nothing changed, nothing recorded

    for bad in (
        {"venue": None},
        {"deadline_at": None},
        {"timezone": None},
        {"date_source": None},
        {"venue": ""},
        {"timezone": "localtime"},
        {"created_by": "x"},
    ):
        response = owner.client.patch(url, json={"expected_version": 4, **bad})
        assert response.status_code == 422, bad


def test_s6_events_name_fields_and_hold_no_words(owner: Account):
    project = owner.new_project()["id"]
    item = make(owner, project, "SECRET-VENUE", date_source="SECRET-SOURCE")
    url = api(project, f"/{item['id']}")
    owner.client.patch(url, json={"expected_version": 1, "venue": "SECRET-NEW"})
    owner.client.delete(url)
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, payload FROM research_events "
                "WHERE event_type LIKE 'submission.%' ORDER BY created_at"
            )
        ).all()
    assert [r[0] for r in rows] == [
        "submission.create",
        "submission.update",
        "submission.delete",
    ]
    assert rows[0][1] == {"changed": ["venue", "deadline_at", "timezone", "date_source"]}
    assert rows[1][1] == {"changed": ["venue"]}
    assert rows[2][1] == {}
    assert "SECRET" not in str(rows)


# --- S9-S11: the home page ---------------------------------------------------------------------


def test_s9_next_submission_is_the_earliest_that_has_not_passed(owner: Account):
    assert overview(owner)["next_submission"] is None
    project = owner.new_project("Live")["id"]
    old = owner.new_project("Old")["id"]
    stranger = sign_up()
    theirs = stranger.new_project()["id"]

    make(owner, project, "yesterday", deadline_at=when(days=-1))
    make(owner, project, "later", deadline_at=when(days=9))
    soon = make(owner, project, "soon", deadline_at=when(days=3, hours=2, minutes=30))
    make(owner, old, "archived but sooner", deadline_at=when(days=1))
    archive(owner, old)
    make(stranger, theirs, "foreign and sooner", deadline_at=when(hours=1))

    nxt = overview(owner)["next_submission"]
    assert nxt["id"] == soon["id"] and nxt["venue"] == "soon"
    assert nxt["project_name"] == "Live" and nxt["project_id"] == project
    assert nxt["timezone"] == "Asia/Shanghai"
    assert nxt["date_source"] == "https://example.org/cfp"
    assert nxt["verified_at"] is None
    expected = timedelta(days=3, hours=2, minutes=30).total_seconds()
    assert abs(nxt["seconds_until"] - expected) < 5
    assert datetime.fromisoformat(nxt["deadline_at"]).utcoffset() == timedelta(0)


def test_s9_ties_are_broken_by_creation_order(owner: Account):
    project = owner.new_project()["id"]
    same = when(days=2)
    first = make(owner, project, "first", deadline_at=same)
    make(owner, project, "second", deadline_at=same)
    assert overview(owner)["next_submission"]["id"] == first["id"]


def test_s9_deleting_the_next_one_moves_to_the_following(owner: Account):
    project = owner.new_project()["id"]
    a = make(owner, project, "a", deadline_at=when(days=1))
    b = make(owner, project, "b", deadline_at=when(days=2))
    assert overview(owner)["next_submission"]["id"] == a["id"]
    assert owner.client.delete(api(project, f"/{a['id']}")).status_code == 204
    assert overview(owner)["next_submission"]["id"] == b["id"]


def test_s10_a_viewer_sees_the_next_submission(owner: Account):
    project = owner.new_project()["id"]
    item = make(owner, project)
    viewer = add_member(owner, "viewer")
    assert overview(viewer)["next_submission"]["id"] == item["id"]


def test_s11_submission_events_stay_out_of_activity_categories(owner: Account):
    project = owner.new_project()["id"]  # project.created
    item = make(owner, project, "SECRET-VENUE")  # submission.create
    owner.client.patch(
        api(project, f"/{item['id']}"), json={"expected_version": 1, "venue": "n"}
    )
    owner.client.delete(api(project, f"/{item['id']}"))  # submission.update/delete
    data = overview(owner)
    today = data["activity"][-1]
    assert today["projects"] == 1 and today["meetings"] == 0
    assert today["total"] == (
        today["papers"] + today["notes"] + today["tasks"] + today["projects"] + today["meetings"]
    )
    assert [e["event_type"] for e in data["recent_events"][:3]] == [
        "submission.delete",
        "submission.update",
        "submission.create",
    ]
    assert "SECRET" not in str(data["recent_events"])


def test_s12_listing_pages_with_a_true_total(owner: Account):
    project = owner.new_project()["id"]
    for index in range(3):
        make(owner, project, f"Venue {index}", deadline_at=when(days=10 + index))

    everything = owner.client.get(api(project)).json()
    assert everything["total"] == 3 and len(everything["items"]) == 3

    # Deadlines sort newest first; offset 1 is the second-newest row, not a new total.
    page = owner.client.get(api(project, "?limit=1&offset=1")).json()
    assert page["total"] == 3
    assert [item["venue"] for item in page["items"]] == ["Venue 1"]

    for query in ("?limit=0", "?limit=201", "?offset=-1"):
        assert owner.client.get(api(project, query)).status_code == 422
