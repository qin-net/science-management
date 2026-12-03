"""Milestone revision and dashboard contracts in the isolated PostgreSQL suite."""

import threading

from tests.conftest import add_member, sign_up
from tests.test_overview import archive, card, day, overview, task


def endpoint(project_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project_id}/milestones{suffix}"


def make(owner, project_id, title="Pilot accepted"):
    response = owner.client.post(endpoint(project_id), json={
        "title": title, "criteria": "Two signed runs reach 95%.", "due_date": "2027-02-10",
    })
    assert response.status_code == 201, response.text
    return response.json()


def transition(account, url, version, action, **fields):
    return account.client.post(url + "/transition", json={
        "expected_version": version, "action": action, **fields,
    })


def test_acceptance_criteria_history_and_home_events(owner):
    project = owner.new_project()["id"]
    create = endpoint(project)
    assert owner.client.post(create, json={"title": "Missing", "criteria": "  "}).status_code == 422
    first = make(owner, project)
    assert first["version"] == 1 and first["state"] == "planned"
    assert first["criteria"] == "Two signed runs reach 95%."
    url = f"{create}/{first['id']}"
    unchanged = owner.client.patch(url, json={"expected_version": 1, "title": first["title"]})
    assert unchanged.json()["version"] == 1

    assert transition(owner, url, 1, "accept").status_code == 422
    accepted = transition(owner, url, 1, "accept", verification="Reviewed both signed runs.")
    assert accepted.status_code == 200, accepted.text
    item = accepted.json()
    assert item["version"] == 2 and item["state"] == "accepted"
    assert item["verification"] == "Reviewed both signed runs."
    assert owner.client.patch(url, json={"expected_version": 2, "title": "No"}).status_code == 409
    assert transition(owner, url, 1, "reopen").json()["error"]["code"] == "version_conflict"
    reopened = transition(owner, url, 2, "reopen")
    assert reopened.status_code == 200
    assert reopened.json()["version"] == 3 and reopened.json()["verification"] is None
    revised = owner.client.patch(url, json={
        "expected_version": 3, "criteria": "Third signed run recorded.", "due_date": None,
    })
    assert revised.status_code == 200
    assert revised.json()["version"] == 4 and revised.json()["due_date"] is None

    viewer = add_member(owner, "viewer")
    original = viewer.client.get(url, params={"version": 2}).json()
    assert original["current_version"] == 4
    assert original["verification"] == item["verification"]
    assert original["criteria"] == first["criteria"]
    assert viewer.client.get(url, params={"version": 99}).status_code == 404
    assert transition(viewer, url, 4, "archive").status_code == 403

    origin = overview(viewer)["recent_events"]
    event = next(event for event in origin if event["event_type"] == "milestone.accept")
    assert event["project_id"] == project and event["milestone_id"] == first["id"]
    assert event["milestone_version"] == 2 and "Reviewed" not in str(event)

    assert transition(owner, url, 4, "archive").status_code == 200
    assert owner.client.get(create).json()["total"] == 0
    archived = owner.client.get(create, params={"included": "all"}).json()["items"]
    assert archived[0]["state"] == "archived"
    assert transition(owner, url, 5, "restore").json()["state"] == "planned"
    archive(owner, project)
    assert transition(owner, url, 6, "archive").json()["error"]["code"] == "project_archived"
    assert viewer.client.get(url, params={"version": 2}).status_code == 200


def test_other_projects_and_workspaces_cannot_resolve_milestone_history(owner):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    item = make(owner, project)
    wrong = endpoint(other, "/" + item["id"])
    assert owner.client.get(wrong, params={"version": 1}).status_code == 404
    patch = owner.client.patch(wrong, json={"expected_version": 1, "title": "Wrong"})
    assert patch.status_code == 404
    stranger = sign_up()
    assert stranger.client.get(endpoint(project, "/" + item["id"])).status_code == 404
    assert all(event["milestone_id"] is None for event in overview(stranger)["recent_events"])


def test_overview_counts_only_current_unarchived_milestones(owner):
    project = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")

    def progress(account=viewer):
        return card(overview(account), project)["progress"]

    assert progress()["milestones"] == {"accepted": 0, "planned": 0, "overdue": 0}
    task(owner, project)

    def create(title, due_date):
        response = owner.client.post(
            endpoint(project), json={"title": title, "criteria": "Verified", "due_date": due_date}
        )
        assert response.status_code == 201, response.text
        return endpoint(project, "/" + response.json()["id"])

    overdue = create("Past target", day(-1))
    today = create("Today", day(0))
    create("No target", None)
    assert transition(owner, today, 1, "archive").status_code == 200
    assert transition(owner, overdue, 1, "accept", verification="Recorded").status_code == 200

    state = progress()
    assert state["milestones"] == {"accepted": 1, "planned": 1, "overdue": 0}
    assert state["completed_tasks"] == 0 and state["eligible_tasks"] == 1
    assert transition(owner, overdue, 2, "reopen").status_code == 200
    assert transition(owner, today, 2, "restore").status_code == 200
    assert progress()["milestones"] == {"accepted": 0, "planned": 3, "overdue": 1}
    assert overview(sign_up())["projects"] == []

    archive(owner, project)
    assert progress() is None


def test_competing_updates_write_only_one_revision(owner):
    project = owner.new_project()["id"]
    item = make(owner, project)
    url = endpoint(project, "/" + item["id"])
    barrier = threading.Barrier(2, timeout=8)
    results = []

    def update(title):
        barrier.wait()
        results.append(owner.client.patch(url, json={"expected_version": 1, "title": title}))

    threads = [threading.Thread(target=update, args=(title,)) for title in ("Alpha", "Beta")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(12)
        assert not thread.is_alive()
    assert sorted(response.status_code for response in results) == [200, 409]
    assert owner.client.get(url).json()["version"] == 2
    assert owner.client.get(url, params={"version": 1}).json()["title"] == item["title"]
