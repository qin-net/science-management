"""Records carry bounded provenance and never execute user input."""

from tests.conftest import add_member


def test_record_and_read_externally_completed_run(owner, outsider):
    project = owner.new_project()
    other = owner.new_project()
    viewer = add_member(owner, "viewer")
    pid = project["id"]
    path = f"/api/v1/projects/{pid}/experiment-runs"
    data = {
        "title": "Run one",
        "commit": "A" * 40,
        "dataset_version": "v1",
        "environment": "Python",
        "seed": 0,
        "parameters": "batch=4",
        "result": "Failed baseline comparison",
        "outcome": "failed",
    }
    assert viewer.client.post(path, json=data).status_code == 403
    assert outsider.client.get(path).status_code == 404
    assert owner.client.post(path, json={**data, "commit": "short"}).status_code == 422
    assert owner.client.post(path, json={**data, "seed": "0"}).status_code == 422
    assert owner.client.post(path, json={**data, "result": "a" * 4001}).status_code == 422
    created = owner.client.post(path, json=data)
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["commit"] == "a" * 40 and item["seed"] == 0
    assert viewer.client.get(f"{path}/{item['id']}").json() == item
    assert viewer.client.get(path).headers["cache-control"] == "private, no-store"
    assert owner.client.get(f"{path}/{item['id']}".replace(pid, other["id"])).status_code == 404
    (first,) = viewer.client.get(path).json()["items"]
    assert first["id"] == item["id"] and "environment" not in first
    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    assert owner.client.post(path, json=data).status_code == 409
    assert viewer.client.get(f"{path}/{item['id']}").status_code == 200


def test_run_links_only_to_correct_input_kind_and_project(owner, outsider):
    pid = owner.new_project()["id"]
    other = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    inputs = f"/api/v1/projects/{pid}/experiment-input-versions"
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    dataset = {"kind": "dataset", "name": "Evaluation", "version": "v1", "sha256": "B" * 64}
    assert viewer.client.post(inputs, json=dataset).status_code == 403
    assert outsider.client.get(f"{inputs}?kind=dataset").status_code == 404
    data = owner.client.post(inputs, json=dataset)
    assert data.status_code == 201, data.text
    assert data.json()["sha256"] == "b" * 64
    assert viewer.client.get(f"{inputs}?kind=dataset").json() == [data.json()]
    assert owner.client.post(inputs, json=dataset).status_code == 409
    env = owner.client.post(inputs, json={"kind": "environment", "name": "CPU", "version": "3.12"})
    assert env.status_code == 201
    foreign = owner.client.post(inputs.replace(pid, other), json=dataset).json()["id"]
    payload = {
        "title": "Run",
        "commit": "a" * 40,
        "seed": 0,
        "result": "result",
        "outcome": "completed",
        "dataset_input_id": data.json()["id"],
        "environment_input_id": env.json()["id"],
    }
    assert owner.client.post(runs, json={**payload, "dataset_input_id": foreign}).status_code == 404
    assert (
        owner.client.post(runs, json={**payload, "dataset_input_id": env.json()["id"]}).status_code
        == 404
    )
    assert owner.client.post(runs, json={**payload, "dataset_input_id": None}).status_code == 422
    response = owner.client.post(runs, json=payload)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["dataset_version"] == "Evaluation · v1" and saved["environment"] == "CPU · 3.12"
    assert saved["dataset_input"] == data.json() and saved["environment_input"] == env.json()
    assert owner.client.post(inputs, json={**dataset, "version": "v2"}).status_code == 201
    assert viewer.client.get(f"{runs}/{saved['id']}").json() == saved


def _research_references(account, project_id: str) -> tuple[dict, dict, dict]:
    question = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Does it hold?"},
    )
    assert question.status_code == 201, question.text
    question_body = question.json()
    hypothesis = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions/{question_body['id']}/hypotheses",
        json={"statement": "It holds", "falsification": "It does not hold"},
    )
    assert hypothesis.status_code == 201, hypothesis.text
    plan = account.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_body['id']}/plan",
        json={
            "title": "Plan",
            "method": "Compare",
            "validation": "Repeat",
            "expected_version": 0,
        },
    )
    assert plan.status_code == 200, plan.text
    return question_body, hypothesis.json(), plan.json()


def test_run_records_project_references_and_the_graph_draws_them(owner):
    pid = owner.new_project()["id"]
    question, hypothesis, plan = _research_references(owner, pid)
    path = f"/api/v1/projects/{pid}/experiment-runs"
    payload = {
        "title": "Linked run",
        "commit": "a" * 40,
        "dataset_version": "d1",
        "environment": "CPU",
        "seed": 0,
        "result": "observed",
        "outcome": "completed",
        "hypothesis_id": hypothesis["id"],
        "question_id": question["id"],
        "plan_id": plan["plan_id"],
    }
    created = owner.client.post(path, json=payload)
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["hypothesis_id"] == hypothesis["id"]
    assert run["question_id"] == question["id"]
    assert run["plan_id"] == plan["plan_id"]

    graph = owner.client.get(f"/api/v1/projects/{pid}/brain-graph")
    assert graph.status_code == 200, graph.text
    edges = {
        (edge["source"], edge["target"], edge["relation"])
        for edge in graph.json()["edges"]
    }
    assert (f"experiment:{run['id']}", f"hypothesis:{hypothesis['id']}", "验证") in edges
    # The plan reference resolves through the plan's question, the same 依赖 edge as the
    # explicit question_id; the builder does not duplicate it.
    assert (f"experiment:{run['id']}", f"question:{question['id']}", "依赖") in edges

    rerun = owner.client.post(f"{path}/{run['id']}/rerun")
    assert rerun.status_code == 201, rerun.text
    assert rerun.json()["hypothesis_id"] == hypothesis["id"]
    assert rerun.json()["question_id"] == question["id"]
    assert rerun.json()["plan_id"] == plan["plan_id"]

    other = owner.new_project()["id"]
    foreign_question, foreign_hypothesis, foreign_plan = _research_references(owner, other)
    for field, ident in (
        ("hypothesis_id", foreign_hypothesis["id"]),
        ("question_id", foreign_question["id"]),
        ("plan_id", foreign_plan["plan_id"]),
    ):
        rejected = owner.client.post(path, json={**payload, field: ident})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["error"]["code"] == "experiment_reference"


def test_unreferenced_input_version_can_be_deleted_but_linked_one_cannot(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    other = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    inputs = f"/api/v1/projects/{pid}/experiment-input-versions"
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    dataset = {"kind": "dataset", "name": "Typo", "version": "v1"}

    first = owner.client.post(inputs, json=dataset)
    assert first.status_code == 201, first.text
    url = f"{inputs}/{first.json()['id']}"
    assert outsider.client.delete(url).status_code == 404
    assert viewer.client.delete(url).status_code == 403
    assert owner.client.delete(url.replace(pid, other)).status_code == 404
    assert owner.client.delete(url).status_code == 204
    assert owner.client.get(f"{inputs}?kind=dataset").json() == []

    recreated = owner.client.post(inputs, json=dataset)
    assert recreated.status_code == 201, recreated.text
    linked = recreated.json()["id"]
    run = owner.client.post(
        runs,
        json={
            "title": "Linked run",
            "commit": "a" * 40,
            "seed": 0,
            "result": "observed",
            "outcome": "completed",
            "dataset_input_id": linked,
            "environment": "CPU",
        },
    )
    assert run.status_code == 201, run.text
    blocked = owner.client.delete(f"{inputs}/{linked}")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "input_version_in_use"

    spare = owner.client.post(
        inputs, json={"kind": "environment", "name": "CPU", "version": "3.12"}
    )
    assert spare.status_code == 201
    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    archived = owner.client.delete(f"{inputs}/{spare.json()['id']}")
    assert archived.status_code == 409
    assert archived.json()["error"]["code"] == "project_archived"


def test_metrics_compare_units_status_and_unconfirmed_provenance(owner, outsider):
    pid = owner.new_project()["id"]
    other = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    base = f"/api/v1/projects/{pid}/experiment-runs"
    payload = {
        "title": "Trial",
        "commit": "a" * 40,
        "seed": 1,
        "result": "observed",
        "dataset_version": "same label",
        "environment": "CPU",
        "outcome": "completed",
    }
    metric = {"name": "Error", "unit": "%", "value": 7}

    def save(path=base, **params):
        response = owner.client.post(path, json={**payload, **params})
        assert response.status_code == 201, response.text
        return response.json()

    left = save(metrics=[metric])
    right = save(seed=2, metrics=[{**metric, "value": 2}, {**metric, "unit": "ratio"}])
    abandoned = save(outcome="failed", metrics=[metric])
    foreign = save(base.replace(pid, other))
    assert foreign["metrics"] == []
    for metrics in (
        [metric, metric],
        [{**metric, "value": "7"}],
        [{**metric, "value": True}],
        [{**metric, "value": 1e101}],
        [metric] * 21,
    ):
        assert owner.client.post(base, json={**payload, "metrics": metrics}).status_code == 422

    def compare(actor, candidate):
        return actor.client.get(
            f"{base}/compare", params={"baseline_id": left["id"], "candidate_id": candidate["id"]}
        )

    response = compare(viewer, right)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    comparison = response.json()
    assert comparison["baseline"] == left and comparison["candidate"] == right
    assert comparison["changed_inputs"] == ["seed"]
    assert comparison["unverified_inputs"] == ["dataset", "environment"]
    assert comparison["metrics"] == [
        {"name": "Error", "unit": "%", "baseline": 7, "candidate": 2, "delta": -5},
        {"name": "Error", "unit": "ratio", "baseline": None, "candidate": 7, "delta": None},
    ]
    assert compare(viewer, abandoned).json()["metrics"][0]["delta"] is None
    assert compare(viewer, left).status_code == 422
    assert compare(viewer, foreign).status_code == 404
    assert compare(outsider, right).status_code == 404
    assert viewer.client.get(f"{base}/{left['id']}/manifest").json()["run"]["metrics"] == [metric]
