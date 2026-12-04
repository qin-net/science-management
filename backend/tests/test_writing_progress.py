"""HOME-04: explicit immutable chapter states and workspace-scoped progress."""

from datetime import datetime

from sqlalchemy import event, text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import add_member
from tests.test_manuscripts import setup, upload
from tests.test_overview import archive, card, overview, url


def _manuscript(owner, project_id):
    base = f"/api/v1/projects/{project_id}/research-questions"
    response = owner.client.post(base, json={"question": "How do these results compare?"})
    assert response.status_code == 201, response.text
    return f"{base}/{response.json()['id']}/manuscript"


def _write(owner, path, *, expected_version=0, **fields):
    response = owner.client.put(
        path, json={"title": "Methods and results", "expected_version": expected_version, **fields}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_chapters_are_explicit_versioned_states_and_legacy_edits_reset_them(owner):
    project, question = setup(owner)
    path = f"{question}/manuscript"
    viewer = add_member(owner, "viewer")
    confirmed = {"title": "Methods", "status": "confirmed"}
    planned = {"title": "Results", "status": "planned"}

    for fields in (
        {"outline": "Outline only", "chapters": [confirmed]},
        {"draft": "Draft", "chapters": [confirmed, {"title": "methods", "status": "planned"}]},
        {"draft": "Draft", "chapters": [{"title": "Methods"}]},
    ):
        assert (
            owner.client.put(
                path, json={"title": "Draft", "expected_version": 0, **fields}
            ).status_code
            == 422
        )
    assert (
        viewer.client.put(
            path,
            json={
                "title": "Draft",
                "draft": "Methods",
                "expected_version": 0,
                "chapters": [confirmed],
            },
        ).status_code
        == 403
    )

    first = _write(owner, path, draft="Original", chapters=[confirmed, planned])
    assert first["chapters"] == [confirmed, planned]
    same = _write(owner, path, expected_version=1, draft="Original", title="Renamed")
    assert same["chapters"] == first["chapters"]
    edited = _write(owner, path, expected_version=2, draft="Revised")
    assert edited["chapters"] == [{**confirmed, "status": "planned"}, planned]
    assert viewer.client.get(f"{path}/versions/1").json()["chapters"] == first["chapters"]
    assert card(overview(viewer), project)["writing_progress"]["confirmed_chapters"] == 0

    explicit = _write(
        owner, path, expected_version=3, draft="Revised", chapters=[confirmed, planned]
    )
    assert explicit["chapters"] == [confirmed, planned]
    assert card(overview(viewer), project)["writing_progress"]["confirmed_chapters"] == 1


def test_overview_batches_current_manuscripts_citations_and_coverage(owner, outsider):
    project, question = setup(owner)
    empty_project = owner.new_project("Empty writing project")["id"]
    manuscript = f"{question}/manuscript"
    paper, version, block = upload(owner, project)
    _write(
        owner,
        manuscript,
        draft="Evidence [[cite:source]]",
        citations=[{"key": "source", "block_id": block["id"]}],
        chapters=[
            {"title": "Methods", "status": "confirmed"},
            {"title": "Results", "status": "planned"},
        ],
    )
    legacy = _write(owner, _manuscript(owner, project), outline="Untracked outline")
    assert legacy["chapters"] is None
    ambiguous = _write(owner, _manuscript(owner, project), draft="Unresolvable pointer")
    with get_engine().begin() as db:
        db.execute(
            text("UPDATE manuscripts SET latest_version = 5 WHERE id = :id"),
            {"id": ambiguous["manuscript_id"]},
        )

    foreign, foreign_question = setup(outsider)
    _write(
        outsider,
        f"{foreign_question}/manuscript",
        draft="Other workspace draft",
        chapters=[{"title": "Foreign chapter", "status": "confirmed"}],
    )
    viewer = add_member(owner, "viewer")

    statements = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        sql = statement.lower()
        if "manuscript_versions" in sql or ("paper_blocks" in sql and "content_hash" in sql):
            statements.append(sql)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        dashboard = overview(viewer)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(statements) == 2
    assert {item["id"] for item in dashboard["projects"]} == {project, empty_project}
    data = card(dashboard, project)["writing_progress"]
    assert datetime.fromisoformat(data["latest_saved_at"]) == datetime.fromisoformat(
        legacy["created_at"]
    )
    assert {key: value for key, value in data.items() if key != "latest_saved_at"} == {
        "manuscripts": 3,
        "outline_only": 1,
        "drafted": 1,
        "unknown": 1,
        "tracked_manuscripts": 1,
        "chapters": 2,
        "confirmed_chapters": 1,
        "current_citations": 1,
        "unchecked_citations": 0,
    }
    assert card(dashboard, empty_project)["writing_progress"]["manuscripts"] == 0
    assert card(overview(outsider), foreign)["writing_progress"]["manuscripts"] == 1
    assert outsider.client.get(url(owner)).status_code == 404

    assert owner.client.post(f"{paper}/versions/{version}/parse").status_code == 202
    assert Worker().run_once()
    archive(owner, project)
    archived = card(overview(viewer), project)["writing_progress"]
    assert archived["confirmed_chapters"] == 1
    assert archived["current_citations"] == 0 and archived["unchecked_citations"] == 1

    revoked = owner.client.delete(
        f"/api/v1/workspaces/{owner.workspace_id}/members/{viewer.user['id']}"
    )
    assert revoked.status_code == 204, revoked.text
    assert viewer.client.get(url(owner)).status_code == 404
