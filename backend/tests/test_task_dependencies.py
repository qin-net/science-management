"""Task dependency persistence, authorization and concurrent DAG edits."""

import threading
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from researchos.db import get_engine
from tests.conftest import add_member, sign_up
from tests.test_overview import archive, overview
from tests.test_tasks import api, error_code, listing, make, patch


@pytest.fixture
def project_id(owner):
    return owner.new_project()["id"]


def read_task(owner, project_id, task):
    return next(item for item in listing(owner, project_id)["items"] if item["id"] == task["id"])


def test_references_persist_in_the_board_and_home_with_latest_status(owner, project_id):
    prerequisite = make(owner, project_id, "Reproduce baseline")
    assert prerequisite["dependencies"] == []
    task = make(
        owner,
        project_id,
        "Compare results",
        priority="high",
        assignee_id=owner.user["id"],
        dependency_ids=[prerequisite["id"]] * 2,
    )
    [dependency] = task["dependencies"]
    assert dependency == {
        "id": prerequisite["id"], "title": "Reproduce baseline", "status": "todo"
    }
    assert overview(owner)["my_tasks"]["items"][0]["dependencies"] == [dependency]

    same = patch(owner, project_id, task, dependency_ids=[prerequisite["id"]])
    assert same.status_code == 200 and same.json()["version"] == task["version"]
    renamed = patch(owner, project_id, prerequisite, title="Verify baseline", status="done")
    assert renamed.status_code == 200
    [row] = read_task(owner, project_id, task)["dependencies"]
    assert row["title"] == "Verify baseline" and row["status"] == "done"
    reopened = patch(owner, project_id, renamed.json(), status="cancelled")
    assert reopened.status_code == 200
    assert overview(owner)["my_tasks"]["items"][0]["dependencies"][0]["status"] == "cancelled"

    cleared = patch(owner, project_id, task, dependency_ids=[])
    assert cleared.status_code == 200
    assert cleared.json()["dependencies"] == []
    assert cleared.json()["version"] == task["version"] + 1
    assert overview(owner)["my_tasks"]["items"][0]["dependencies"] == []


def test_self_indirect_cycles_foreign_ids_and_invalid_edits_are_atomic(owner, project_id):
    first = make(owner, project_id, "First")
    second = make(owner, project_id, "Second", dependency_ids=[first["id"]])
    third = make(owner, project_id, "Third", dependency_ids=[second["id"]])
    other = owner.new_project("Other project")["id"]
    foreign = make(owner, other, "Private destination")
    for impossible in (first["id"], second["id"], third["id"]):
        response = patch(owner, project_id, first, title="Do not save", dependency_ids=[impossible])
        assert response.status_code == 422 and error_code(response) == "task_dependency_cycle"
    for unknown in (foreign["id"], str(uuid.uuid4())):
        response = patch(owner, project_id, first, title="Do not save", dependency_ids=[unknown])
        assert response.status_code == 404
        assert "Private destination" not in response.text
    response = owner.client.post(
        api(project_id, "/tasks"),
        json={"title": "Do not create", "dependency_ids": [foreign["id"]]},
    )
    assert response.status_code == 404
    assert patch(owner, project_id, first, dependency_ids=None).status_code == 422
    assert listing(owner, project_id)["total"] == 3
    assert read_task(owner, project_id, first) == first

    with pytest.raises(IntegrityError), get_engine().begin() as conn:
        conn.execute(
            text("INSERT INTO task_dependencies VALUES (:project, :task, :prerequisite)"),
            {"project": project_id, "task": first["id"], "prerequisite": foreign["id"]},
        )


def test_concurrent_reverse_links_cannot_both_commit(owner, project_id):
    first = make(owner, project_id, "First")
    second = make(owner, project_id, "Second")
    barrier = threading.Barrier(2, timeout=10)
    outcomes = []

    def link(source, destination):
        barrier.wait()
        outcomes.append(patch(owner, project_id, source, dependency_ids=[destination["id"]]))

    threads = [
        threading.Thread(target=link, args=(first, second)),
        threading.Thread(target=link, args=(second, first)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(12)
        assert not thread.is_alive()
    assert sorted(response.status_code for response in outcomes) == [200, 422]
    failed = next(response for response in outcomes if response.status_code != 200)
    assert error_code(failed) == "task_dependency_cycle"
    assert sum(len(row["dependencies"]) for row in listing(owner, project_id)["items"]) == 1


def test_delete_version_invalidation_and_project_scoped_options(owner, project_id):
    target = make(owner, project_id, "Analysis 100%")
    waiting = make(owner, project_id, "Waiting", dependency_ids=[target["id"]])
    other = owner.new_project("Unrelated project")["id"]
    make(owner, other, "Unrelated 100%")
    viewer = add_member(owner, "viewer")
    stranger = sign_up()
    path = api(project_id, "/tasks/dependency-options")

    listed = viewer.client.get(path, params={"q": "100%"})
    assert listed.status_code == 200
    assert listed.json() == [{"id": target["id"], "title": target["title"], "status": "todo"}]
    assert viewer.client.get(path, params={"exclude_id": target["id"]}).json() == [
        {"id": waiting["id"], "title": "Waiting", "status": "todo"}
    ]
    assert stranger.client.get(path).status_code == 404
    assert read_task(viewer, project_id, waiting)["dependencies"]
    assert patch(viewer, project_id, waiting, dependency_ids=[]).status_code == 403

    result = owner.client.delete(api(project_id, "/tasks/" + target["id"]))
    assert result.status_code == 204
    left = read_task(owner, project_id, waiting)
    assert left["dependencies"] == [] and left["version"] == waiting["version"] + 1
    assert patch(owner, project_id, waiting, title="Stale").status_code == 409
    archive(owner, project_id)
    blocked = patch(owner, project_id, left, dependency_ids=[])
    assert blocked.status_code == 409 and error_code(blocked) == "project_archived"
    assert viewer.client.get(path).status_code == 200
