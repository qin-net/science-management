"""Paper submission/publication outcomes (WRITE-16, specs/project-outcomes.md section 4).

Real PostgreSQL. The DOI connector is a module-level seam: the default must stay empty and
make no request, so the local fake literature upstream is only used to prove silence.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from researchos.api import outcomes as outcomes_api
from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up


def api(project_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project_id}/outcomes{suffix}"


def with_manuscript(owner: Account, name: str = "Outcome lab") -> tuple[dict, dict]:
    project = owner.new_project(name)
    qbase = f"/api/v1/projects/{project['id']}/research-questions"
    question = owner.client.post(qbase, json={"question": "Which final draft?"})
    assert question.status_code == 201, question.text
    question_url = f"{qbase}/{question.json()['id']}"
    saved = owner.client.put(
        f"{question_url}/manuscript",
        json={
            "title": "Final draft",
            "outline": "Outline",
            "draft": "The final text.",
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    return project, saved.json()


def make(account: Account, project_id: str, **fields) -> dict:
    body = {"title": "Paper A", "venue": "NeurIPS 2030", "stage": "draft", **fields}
    response = account.client.post(api(project_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def transition(
    account: Account,
    project_id: str,
    item: dict,
    stage: str,
    **fields,
) -> dict:
    body = {"expected_version": item["version"], "stage": stage, **fields}
    return account.client.post(api(project_id, f"/{item['id']}/transitions"), json=body)


def patch(account: Account, project_id: str, item: dict, **fields):
    body = {"expected_version": item["version"], **fields}
    return account.client.patch(api(project_id, f"/{item['id']}"), json=body)


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def events(object_id: str) -> list[dict]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, payload FROM research_events "
                "WHERE object_id = :id ORDER BY created_at, id"
            ),
            {"id": uuid.UUID(object_id)},
        ).mappings()
        return [dict(row) for row in rows]


def insert_outcome(**over) -> None:
    values = {
        "id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "title": "ok",
        "venue": "ok",
        "stage": "draft",
        "notes": "",
        "doi": None,
        "manuscript_version_id": None,
        "version": 1,
        "created_by": uuid.uuid4(),
        "updated_by": uuid.uuid4(),
    }
    values.update(over)
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO project_outcomes "
                "(id, workspace_id, project_id, title, venue, stage, notes, doi,"
                " manuscript_version_id, version, created_by, updated_by, created_at,"
                " updated_at) "
                "VALUES (:id, :workspace_id, :project_id, :title, :venue, :stage, :notes,"
                " :doi, :manuscript_version_id, :version, :created_by, :updated_by,"
                " now(), now())"
            ),
            values,
        )


# --- S1, S8: roles, archived projects and cross-project paths ---------------------------------


def test_s1_roles_and_archived(owner: Account):
    project, _ = with_manuscript(owner)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    item = make(member, project["id"], stage="draft")
    assert viewer.client.get(api(project["id"])).status_code == 200
    assert outsider.client.get(api(project["id"])).status_code == 404
    assert outsider.client.post(
        api(project["id"]), json={"title": "x", "venue": "y"}
    ).status_code == 404

    body = {"title": "x", "venue": "y"}
    assert viewer.client.post(api(project["id"]), json=body).status_code == 403
    assert viewer.client.patch(
        api(project["id"], f"/{item['id']}"),
        json={"expected_version": item["version"], "title": "z"},
    ).status_code == 403
    assert viewer.client.post(
        api(project["id"], f"/{item['id']}/transitions"),
        json={"expected_version": item["version"], "stage": "submitted"},
    ).status_code == 403

    edited = patch(member, project["id"], item, title="Renamed")
    assert edited.status_code == 200, edited.text
    moved = transition(
        member,
        project["id"],
        edited.json(),
        "submitted",
        submitted_on="2030-01-01",
    )
    assert moved.status_code == 200, moved.text

    archive(owner, project["id"])
    listed = owner.client.get(api(project["id"]))
    assert listed.status_code == 200
    assert [row["editable"] for row in listed.json()["items"]] == [False]
    stale = owner.client.get(api(project["id"])).json()["items"][0]
    for response in (
        owner.client.post(api(project["id"]), json=body),
        owner.client.patch(
            api(project["id"], f"/{stale['id']}"),
            json={"expected_version": stale["version"], "title": "z"},
        ),
        owner.client.post(
            api(project["id"], f"/{stale['id']}/transitions"),
            json={"expected_version": stale["version"], "stage": "under_review"},
        ),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "project_archived"


def test_s8_cross_project_path_is_404(owner: Account):
    mine = owner.new_project("Mine")["id"]
    theirs, _ = with_manuscript(owner, "Theirs")
    item = make(owner, theirs["id"])
    assert owner.client.get(api(mine)).json()["items"] == []
    assert owner.client.get(api(mine, f"/{item['id']}")).status_code == 404
    assert owner.client.patch(
        api(mine, f"/{item['id']}"),
        json={"expected_version": 1, "title": "x"},
    ).status_code == 404
    assert owner.client.post(
        api(mine, f"/{item['id']}/transitions"),
        json={"expected_version": 1, "stage": "submitted"},
    ).status_code == 404


# --- S2, S3: transitions and immutable history ------------------------------------------------


ALLOWED_EDGES = [
    ("draft", "submitted", {"submitted_on": "2030-01-01"}),
    ("draft", "withdrawn", {}),
    ("submitted", "under_review", {"submitted_on": "2030-01-01"}),
    ("submitted", "revision", {"submitted_on": "2030-01-01", "revised_on": "2030-02-01"}),
    ("submitted", "accepted", {"submitted_on": "2030-01-01", "accepted_on": "2030-03-01"}),
    ("submitted", "withdrawn", {"submitted_on": "2030-01-01"}),
    ("under_review", "revision", {"submitted_on": "2030-01-01", "revised_on": "2030-02-01"}),
    ("under_review", "accepted", {"submitted_on": "2030-01-01", "accepted_on": "2030-03-01"}),
    ("under_review", "withdrawn", {"submitted_on": "2030-01-01"}),
    ("revision", "submitted", {"submitted_on": "2030-01-01"}),
    ("revision", "accepted", {
        "submitted_on": "2030-01-01",
        "revised_on": "2030-02-01",
        "accepted_on": "2030-03-01",
    }),
    ("revision", "withdrawn", {
        "submitted_on": "2030-01-01",
        "revised_on": "2030-02-01",
    }),
    ("accepted", "published", {
        "submitted_on": "2030-01-01",
        "accepted_on": "2030-03-01",
        "published_on": "2030-04-01",
    }),
    ("accepted", "withdrawn", {"submitted_on": "2030-01-01", "accepted_on": "2030-03-01"}),
]


def make_at_stage(owner: Account, project_id: str, manuscript: dict, stage: str) -> dict:
    if stage == "draft":
        return make(owner, project_id)
    item = make(owner, project_id, stage="submitted", submitted_on="2030-01-01")
    if stage == "submitted":
        return item
    if stage == "under_review":
        response = transition(owner, project_id, item, "under_review")
    elif stage == "revision":
        response = transition(owner, project_id, item, "revision", revised_on="2030-02-01")
    elif stage == "accepted":
        response = transition(
            owner,
            project_id,
            item,
            "accepted",
            accepted_on="2030-03-01",
            manuscript_version_id=manuscript["id"],
        )
    else:
        raise AssertionError(stage)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("start", "target", "fields"), ALLOWED_EDGES)
def test_s2_every_allowed_edge_appends_history(owner: Account, start, target, fields):
    project, manuscript = with_manuscript(owner)
    item = make_at_stage(owner, project["id"], manuscript, start)
    if target in {"accepted", "published"}:
        fields = {**fields, "manuscript_version_id": manuscript["id"]}
    before = item["history"]
    response = transition(owner, project["id"], item, target, **fields)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["stage"] == target
    assert updated["version"] == item["version"] + 1
    assert len(updated["history"]) == len(before) + 1
    assert updated["history"][-1]["from_stage"] == start
    assert updated["history"][-1]["to_stage"] == target
    assert updated["history"][-1]["actor_id"] == owner.user["id"]
    created = updated["history"][-1]["created_at"]
    assert created.endswith("Z") or "+00:00" in created
    assert [row["id"] for row in updated["history"][:-1]] == [row["id"] for row in before]
    assert [row["to_stage"] for row in updated["history"][:-1]] == [
        row["to_stage"] for row in before
    ]


def test_s2_rejected_transitions_do_not_change_history(owner: Account):
    project, _ = with_manuscript(owner)
    item = make(owner, project["id"])
    rejected = [
        ("draft", "accepted"),
        ("draft", "under_review"),
        ("draft", "published"),
        ("draft", "withdrawned"),
        ("draft", "draft"),
    ]
    for _, target in rejected:
        response = transition(owner, project["id"], item, target)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] in {"invalid_transition", "validation_error"}
        assert response.json()["error"]["details"].get("from_stage", "draft") == "draft"
    current = owner.client.get(api(project["id"], f"/{item['id']}")).json()
    assert current["stage"] == "draft"
    assert current["version"] == item["version"]
    assert len(current["history"]) == 1

    submitted = transition(
        owner, project["id"], item, "submitted", submitted_on="2030-01-01"
    ).json()
    withdrawn = transition(owner, project["id"], submitted, "withdrawn", reason="No longer pursued")
    assert withdrawn.status_code == 200
    ended = withdrawn.json()
    for target in ("submitted", "draft", "published"):
        response = transition(owner, project["id"], ended, target)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_transition"


def test_s3_history_is_append_only_with_actor_and_utc(owner: Account):
    project, manuscript = with_manuscript(owner)
    other = add_member(owner, "member")
    item = make(owner, project["id"], stage="submitted", submitted_on="2030-01-01")
    revision = transition(
        owner, project["id"], item, "revision", revised_on="2030-02-01", reason="Major revision"
    )
    assert revision.status_code == 200, revision.text
    accepted = transition(
        other,
        project["id"],
        revision.json(),
        "accepted",
        accepted_on="2030-03-01",
        manuscript_version_id=manuscript["id"],
        reason="Final version accepted",
    )
    assert accepted.status_code == 200, accepted.text
    history = accepted.json()["history"]
    assert [(row["from_stage"], row["to_stage"]) for row in history] == [
        (None, "submitted"),
        ("submitted", "revision"),
        ("revision", "accepted"),
    ]
    assert [row["actor_id"] for row in history] == [
        owner.user["id"],
        owner.user["id"],
        other.user["id"],
    ]
    assert history[1]["reason"] == "Major revision"
    assert history[2]["actor_name"] == "Tester"
    for row in history:
        assert row["created_at"].endswith("Z") or "+00:00" in row["created_at"]

    # There is no route that rewrites a history row, and unknown client fields are rejected.
    for method, path in (
        ("patch", api(project["id"], f"/{item['id']}")),
        ("post", api(project["id"], f"/{item['id']}/transitions")),
    ):
        response = getattr(owner.client, method)(
            path,
            json={
                "expected_version": accepted.json()["version"],
                "stage": "accepted",
                "history": [],
            },
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


# --- S4, S5: required fields and manuscript references ----------------------------------------


def test_s4_required_fields_per_stage(owner: Account):
    project, manuscript = with_manuscript(owner)

    missing = owner.client.post(
        api(project["id"]),
        json={"title": "x", "venue": "y", "stage": "submitted"},
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["details"]["missing"] == ["submitted_on"]

    item = make(owner, project["id"], stage="submitted", submitted_on="2030-01-01")
    assert (
        transition(owner, project["id"], item, "revision").json()["error"]["details"]["missing"]
        == ["revised_on"]
    )
    revision = transition(
        owner, project["id"], item, "revision", revised_on="2030-02-01"
    ).json()
    accepted_missing = transition(
        owner, project["id"], revision, "accepted", accepted_on="2030-03-01"
    )
    assert accepted_missing.status_code == 422
    assert accepted_missing.json()["error"]["details"]["missing"] == ["manuscript_version_id"]
    accepted = transition(
        owner,
        project["id"],
        revision,
        "accepted",
        accepted_on="2030-03-01",
        manuscript_version_id=manuscript["id"],
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["manuscript"]["version_no"] == 1
    assert accepted.json()["manuscript"]["question_id"]
    published_missing = transition(owner, project["id"], accepted.json(), "published")
    assert published_missing.status_code == 422
    assert published_missing.json()["error"]["details"]["missing"] == ["published_on"]
    published = transition(
        owner, project["id"], accepted.json(), "published", published_on="2030-04-01"
    )
    assert published.status_code == 200, published.text
    assert published.json()["doi"] is None
    assert published.json()["doi_status"] == "not_registered"


def test_s4_dates_must_be_in_order(owner: Account):
    project, _ = with_manuscript(owner)
    response = owner.client.post(
        api(project["id"]),
        json={
            "title": "x",
            "venue": "y",
            "stage": "submitted",
            "submitted_on": "2030-03-01",
            "revised_on": "2030-01-01",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_date_order"


def test_s5_manuscript_version_must_belong_to_the_project(owner: Account):
    project, _ = with_manuscript(owner, "Mine")
    _, theirs = with_manuscript(owner, "Theirs")
    cross = owner.client.post(
        api(project["id"]), json={"title": "x", "venue": "y", "manuscript_version_id": theirs["id"]}
    )
    assert cross.status_code == 422
    assert cross.json()["error"]["code"] == "invalid_manuscript_version"
    unknown = owner.client.post(
        api(project["id"]),
        json={"title": "x", "venue": "y", "manuscript_version_id": str(uuid.uuid4())},
    )
    assert unknown.status_code == 422
    item = make(owner, project["id"], stage="submitted", submitted_on="2030-01-01")
    response = transition(
        owner,
        project["id"],
        item,
        "accepted",
        accepted_on="2030-02-01",
        manuscript_version_id=theirs["id"],
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_manuscript_version"


# --- S6: DOI, URL and field bounds ------------------------------------------------------------


def test_s6_doi_and_url_validation(owner: Account):
    project, _ = with_manuscript(owner)
    invalid = [
        {"doi": "not-a-doi"},
        {"doi": "10.123/abc"},
        {"code_url": "http://example.org/code"},
        {"code_url": "ftp://example.org/code"},
        {"code_url": "javascript:alert(1)"},
        {"code_url": "https://user:pass@example.org/code"},
        {"code_url": "https://" + "a" * 500},
        {"data_url": "data:text/plain,hello"},
        {"title": "x" * 201},
        {"venue": "x" * 201},
        {"notes": "x" * 2001},
    ]
    for fields in invalid:
        response = owner.client.post(
            api(project["id"]), json={"title": "ok", "venue": "ok", **fields}
        )
        assert response.status_code == 422, fields
        assert response.json()["error"]["code"] in {"validation_error", "invalid_doi"}

    valid = make(
        owner,
        project["id"],
        doi="https://doi.org/10.1234/ABC",
        code_url="https://example.org/code",
        data_url="https://example.org/data",
        notes="line one\nline two\tend",
        title="x" * 200,
        venue="y" * 200,
    )
    assert valid["doi"] == "10.1234/abc"
    assert valid["code_url"] == "https://example.org/code"
    assert valid["doi_status"] == "unverified"

    too_long_reason = transition(
        owner,
        project["id"],
        make(owner, project["id"], stage="submitted", submitted_on="2030-01-01"),
        "revision",
        revised_on="2030-02-01",
        reason="r" * 1001,
    )
    assert too_long_reason.status_code == 422


# --- S7: optimistic concurrency ---------------------------------------------------------------


def test_s7_version_conflict(owner: Account):
    project, _ = with_manuscript(owner)
    item = make(owner, project["id"], stage="submitted", submitted_on="2030-01-01")
    first = patch(owner, project["id"], item, title="First rename")
    assert first.status_code == 200
    stale = owner.client.patch(
        api(project["id"], f"/{item['id']}"),
        json={"expected_version": item["version"], "title": "Stale rename"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == first.json()["version"]
    stale_move = transition(owner, project["id"], item, "under_review")
    assert stale_move.status_code == 409
    assert stale_move.json()["error"]["details"]["current_version"] == first.json()["version"]
    current = owner.client.get(api(project["id"], f"/{item['id']}")).json()
    assert current["title"] == "First rename"


# --- S8: filters and bounds -------------------------------------------------------------------


def test_s8_stage_filter_and_bounds(owner: Account):
    project, _ = with_manuscript(owner)
    draft = make(owner, project["id"], title="draft one")
    submitted = make(
        owner, project["id"], title="submitted one", stage="submitted", submitted_on="2030-01-01"
    )
    filtered = owner.client.get(api(project["id"]), params={"stage": "submitted"})
    assert filtered.status_code == 200
    assert [row["id"] for row in filtered.json()["items"]] == [submitted["id"]]
    assert owner.client.get(api(project["id"]), params={"stage": "nope"}).status_code == 422
    all_rows = owner.client.get(api(project["id"])).json()
    assert all_rows["total"] == 2
    assert {row["id"] for row in all_rows["items"]} == {draft["id"], submitted["id"]}
    assert owner.client.get(api(project["id"])).headers["cache-control"] == "private, no-store"


# --- S9: DOI verification seam ----------------------------------------------------------------


def test_s9_doi_verification_is_unverified_and_silent_by_default(owner: Account, upstream):
    project, _ = with_manuscript(owner)
    no_doi = make(owner, project["id"])
    response = owner.client.get(api(project["id"], f"/{no_doi['id']}/doi-verification"))
    assert response.status_code == 200
    assert response.json()["status"] == "not_registered"

    with_doi = make(owner, project["id"], doi="10.1234/example")
    response = owner.client.get(api(project["id"], f"/{with_doi['id']}/doi-verification"))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unverified"
    assert body["metadata"] is None
    assert "未核验" in body["message"]
    assert not any(log for log in upstream.seen.values())


def test_s9_injected_connector_must_repeat_the_doi(owner: Account, monkeypatch):
    project, _ = with_manuscript(owner)
    item = make(owner, project["id"], doi="10.1234/example")
    monkeypatch.setattr(
        outcomes_api,
        "doi_lookup",
        lambda doi: {
            "doi": doi.upper(),
            "title": "A verified title",
            "container_title": "Journal of Tests",
            "publisher": "Test Press",
            "issued": "2030",
            "invented_field": "never forwarded",
        },
    )
    verified = owner.client.get(api(project["id"], f"/{item['id']}/doi-verification")).json()
    assert verified["status"] == "verified"
    assert verified["source"] == "crossref"
    assert verified["metadata"] == {
        "title": "A verified title",
        "container_title": "Journal of Tests",
        "publisher": "Test Press",
        "issued": "2030",
    }

    monkeypatch.setattr(
        outcomes_api,
        "doi_lookup",
        lambda doi: {"doi": "10.1234/other", "title": "Wrong paper"},
    )
    mismatch = owner.client.get(api(project["id"], f"/{item['id']}/doi-verification")).json()
    assert mismatch["status"] == "unverified"
    assert mismatch["metadata"] is None

    def broken(doi):
        raise RuntimeError("no network")

    monkeypatch.setattr(outcomes_api, "doi_lookup", broken)
    failed = owner.client.get(api(project["id"], f"/{item['id']}/doi-verification")).json()
    assert failed["status"] == "unverified"


# --- S10: events ------------------------------------------------------------------------------


def test_s10_events_carry_only_stages_and_field_names(owner: Account):
    project, _ = with_manuscript(owner)
    item = make(
        owner,
        project["id"],
        title="Secret title",
        notes="Secret notes",
        doi="10.1234/secret",
        code_url="https://example.org/secret",
        stage="submitted",
        submitted_on="2030-01-01",
    )
    moved = transition(
        owner, project["id"], item, "revision", revised_on="2030-02-01", reason="Secret reason"
    ).json()
    patch(owner, project["id"], moved, notes="Still secret").raise_for_status()
    rows = events(item["id"])
    assert [row["event_type"] for row in rows] == [
        "outcome.created",
        "outcome.transitioned",
        "outcome.updated",
    ]
    flattened = " ".join(str(row["payload"]) for row in rows)
    secrets = ("Secret title", "Secret notes", "10.1234/secret", "example.org", "Secret reason")
    for secret in secrets:
        assert secret not in flattened
    assert rows[1]["payload"]["from_stage"] == "submitted"
    assert rows[1]["payload"]["to_stage"] == "revision"
    assert "revised_on" in rows[1]["payload"]["changed"]


# --- S11: the database rejects bad rows -------------------------------------------------------


def test_s11_database_constraints(owner: Account):
    project, _ = with_manuscript(owner)
    base = {
        "workspace_id": uuid.UUID(project["workspace_id"]),
        "project_id": uuid.UUID(project["id"]),
        "created_by": uuid.UUID(owner.user["id"]),
        "updated_by": uuid.UUID(owner.user["id"]),
    }
    for bad in (
        {"stage": "rejected"},
        {"title": ""},
        {"title": "x" * 201},
        {"venue": ""},
        {"version": 0},
        {"doi": "not-a-doi"},
        {"manuscript_version_id": uuid.uuid4()},
    ):
        with pytest.raises(IntegrityError):
            insert_outcome(**base, **bad)
