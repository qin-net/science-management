"""Bounded LAB-14..17 contracts against the real PostgreSQL test database.

Optuna is optional: the fake-engine test injects a small module with the same surface, and
the real-engine test is skipped when the package is not installed.
"""

import types
from datetime import UTC, datetime, timedelta

import pytest

from researchos import lab_automl as engine
from tests.conftest import add_member


def _payload(**changes):
    payload = {
        "name": "Learning rate search",
        "seed": 7,
        "engine": "fallback",
        "space": [
            {"kind": "numeric", "name": "lr", "low": 0.1, "high": 0.5, "step": 0.1},
            {"kind": "categorical", "name": "optimizer", "values": ["adam", "sgd"]},
        ],
        "objectives": [
            {
                "name": "accuracy",
                "metric_name": "Accuracy",
                "unit": "%",
                "direction": "maximize",
            }
        ],
        "budget": {"max_trials": 10},
    }
    payload.update(changes)
    return payload


def _create(account, project_id, **changes):
    response = account.client.post(
        f"/api/v1/projects/{project_id}/lab/search-studies", json=_payload(**changes)
    )
    assert response.status_code == 201, response.text
    return response.json()


def _trial(params, accuracy, **changes):
    payload = {
        "params": params,
        "readings": {"accuracy": accuracy},
        "status": "completed",
        "duration_seconds": 0,
        "tokens": 0,
        "gpu_seconds": 0,
    }
    payload.update(changes)
    return payload


def test_permissions_space_validation_and_archived(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    studies = f"/api/v1/projects/{pid}/lab/search-studies"
    viewer = add_member(owner, "viewer")

    assert viewer.client.post(studies, json=_payload()).status_code == 403
    assert outsider.client.get(studies).status_code == 404
    assert outsider.client.post(studies, json=_payload()).status_code == 404

    for broken in (
        {**_payload(), "space": []},
        _payload(
            space=[{"kind": "numeric", "name": "lr", "low": 1, "high": 1, "step": 0.1}]
        ),
        _payload(
            space=[{"kind": "numeric", "name": "lr", "low": 0.1, "high": 1, "step": 0}]
        ),
        _payload(
            space=[{"kind": "numeric", "name": "lr", "low": 0, "high": 1, "log": True}]
        ),
        _payload(
            space=[
                {"kind": "categorical", "name": "x", "values": ["a", "a"]}
            ]
        ),
        _payload(
            space=[
                {"kind": "numeric", "name": "a", "low": 0, "high": 1},
                {"kind": "numeric", "name": "a", "low": 0, "high": 1},
            ]
        ),
        _payload(
            space=[
                {"kind": "categorical", "name": f"c{index}", "values": ["a", "b"]}
                for index in range(10)
            ]
        ),
        _payload(objectives=[]),
    ):
        assert owner.client.post(studies, json=broken).status_code == 422, broken

    created = _create(owner, pid)
    assert created["engine"] == "fallback"
    assert created["status"] == "ready"
    assert [item["kind"] for item in created["space"]] == ["numeric", "categorical"]
    assert created["objectives"][0]["direction"] == "maximize"
    assert created["budget"]["max_trials"] == 10
    assert created["budget"]["used"] == {
        "trials": 0.0,
        "seconds": 0.0,
        "tokens": 0.0,
        "gpu_seconds": 0.0,
    }
    stamped = datetime.fromisoformat(created["created_at"])
    assert stamped.utcoffset() == timedelta(0)
    assert stamped.tzinfo == UTC

    response = viewer.client.get(f"{studies}/{created['id']}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["pareto_trial_numbers"] == []
    assert viewer.client.post(
        f"{studies}/{created['id']}/trials",
        json={"evaluations": [_trial({"lr": 0.1, "optimizer": "adam"}, 80)]},
    ).status_code == 403
    assert outsider.client.get(f"{studies}/{created['id']}").status_code == 404

    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    assert owner.client.post(studies, json=_payload()).status_code == 409
    assert owner.client.post(
        f"{studies}/{created['id']}/trials",
        json={"evaluations": [_trial({"lr": 0.1, "optimizer": "adam"}, 80)]},
    ).status_code == 409
    assert viewer.client.get(f"{studies}/{created['id']}").status_code == 200


def test_trial_validation_and_fallback_determinism(owner):
    project = owner.new_project()
    pid = project["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid)
    trials = f"{base}/{study['id']}/trials"

    invalid = [
        {"evaluations": []},
        {"evaluations": [_trial({"lr": 0.15, "optimizer": "adam"}, 80)]},
        {"evaluations": [_trial({"lr": 0.9, "optimizer": "adam"}, 80)]},
        {"evaluations": [_trial({"lr": 0.1}, 80)]},
        {"evaluations": [_trial({"lr": 0.1, "optimizer": "rmsprop"}, 80)]},
        {"evaluations": [{"params": {"lr": 0.1, "optimizer": "adam"}}]},
        {"evaluations": [_trial({"lr": 0.1, "optimizer": "adam"}, 80, status="failed")]},
        {"evaluations": [_trial({"lr": 0.1, "optimizer": "adam"}, None)]},
    ]
    for payload in invalid:
        response = owner.client.post(trials, json=payload)
        assert response.status_code == 422, (payload, response.text)
    # Rejected requests wrote nothing.
    assert owner.client.get(f"{base}/{study['id']}").json()["trials"] == []

    evaluations = [
        _trial({"lr": 0.1, "optimizer": "adam"}, 80),
        _trial({"lr": 0.2, "optimizer": "adam"}, 90),
        _trial({"lr": 0.2, "optimizer": "sgd"}, 70),
        _trial({"lr": 0.3, "optimizer": "sgd"}, 85),
        {"params": {"lr": 0.4, "optimizer": "sgd"}, "status": "failed", "failure_reason": "OOM"},
    ]
    first = owner.client.post(trials, json={"evaluations": evaluations})
    assert first.status_code == 200, first.text
    body = first.json()
    assert [trial["number"] for trial in body["trials"]] == [1, 2, 3, 4, 5]
    assert body["trials"][4]["status"] == "failed" and body["trials"][4]["readings"] == {}
    assert body["best_trial_number"] == 2
    assert body["pareto_trial_numbers"] == [2]
    assert body["analysis"]["engine"] == "fallback"
    assert body["analysis"]["sampler"] == "deterministic_grid"
    assert body["analysis"]["evaluated_trials"] == 4
    assert body["analysis"]["suggested_params"] == {"lr": 0.1, "optimizer": "sgd"}

    second = _create(owner, pid)
    again = owner.client.post(
        f"{base}/{second['id']}/trials", json={"evaluations": evaluations}
    )
    assert again.status_code == 200, again.text
    repeat = again.json()
    assert repeat["best_trial_number"] == body["best_trial_number"]
    assert repeat["pareto_trial_numbers"] == body["pareto_trial_numbers"]
    assert repeat["analysis"] == body["analysis"]
    assert owner.client.get(f"{base}/{second['id']}").json()["pareto_trial_numbers"] == [2]


def test_multi_objective_pareto_front(owner):
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(
        owner,
        pid,
        space=[{"kind": "numeric", "name": "x", "low": 1, "high": 5, "step": 1}],
        objectives=[
            {"name": "loss", "metric_name": "Loss", "direction": "minimize"},
            {"name": "cost", "metric_name": "Cost", "unit": "s", "direction": "minimize"},
        ],
    )
    evaluations = [
        {
            "params": {"x": value},
            "readings": {"loss": loss, "cost": cost},
            "status": "completed",
        }
        for value, (loss, cost) in enumerate(
            [(1, 5), (2, 2), (3, 3), (4, 1), (2, 6)], start=1
        )
    ]
    response = owner.client.post(
        f"{base}/{study['id']}/trials", json={"evaluations": evaluations}
    )
    assert response.status_code == 200, response.text
    assert response.json()["pareto_trial_numbers"] == [1, 2, 4]
    assert response.json()["analysis"]["pareto_trial_numbers"] == [1, 2, 4]
    assert response.json()["analysis"]["best_trial_number"] == 1


def test_readings_can_come_from_recorded_experiment_runs(owner):
    pid = owner.new_project()["id"]
    other_pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    study = _create(owner, pid)

    def run(path, accuracy, unit="%"):
        response = owner.client.post(
            path,
            json={
                "title": f"Run {accuracy}",
                "commit": "a" * 40,
                "dataset_version": "frozen",
                "environment": "CPU",
                "seed": 0,
                "result": "observed",
                "outcome": "completed",
                "metrics": [{"name": "Accuracy", "unit": unit, "value": accuracy}],
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    recorded = run(runs, 91)
    foreign = run(f"{runs.replace(pid, other_pid)}", 99)
    wrong_unit = run(runs, 88, unit="ratio")
    trials = f"{base}/{study['id']}/trials"

    response = owner.client.post(
        trials,
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.2, "optimizer": "adam"},
                    "readings": {"accuracy": 91},
                    "run_id": recorded["id"],
                    "status": "completed",
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    trial = response.json()["trials"][0]
    assert trial["source"] == "experiment_run" and trial["run_id"] == recorded["id"]
    assert trial["readings"] == {"accuracy": 91}

    assert owner.client.post(
        trials,
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.3, "optimizer": "adam"},
                    "readings": {"accuracy": 10},
                    "run_id": recorded["id"],
                }
            ]
        },
    ).json()["error"]["code"] == "lab_reading_mismatch"
    assert owner.client.post(
        trials,
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.3, "optimizer": "adam"},
                    "readings": {"accuracy": 88},
                    "run_id": wrong_unit["id"],
                }
            ]
        },
    ).json()["error"]["code"] == "lab_run_metric_missing"
    assert owner.client.post(
        trials,
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.3, "optimizer": "adam"},
                    "readings": {"accuracy": 99},
                    "run_id": foreign["id"],
                }
            ]
        },
    ).status_code == 404
    assert len(owner.client.get(f"{base}/{study['id']}").json()["trials"]) == 1


class _FakeDistribution:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs


class _FakeTrial:
    def suggest_float(self, name, low, high, **kwargs):
        return low

    def suggest_categorical(self, name, values):
        return values[-1]


class _FakeStudy:
    def __init__(self):
        self.added = []
        self.told = None

    def add_trial(self, trial):
        self.added.append(trial)

    def ask(self):
        return _FakeTrial()

    def tell(self, trial, state=None):
        self.told = (trial, state)


class _FakeOptuna:
    __version__ = "fake-1.0"

    def __init__(self):
        self.directions = None
        self.sampler = None
        self.study = None
        self.distributions = types.SimpleNamespace(
            FloatDistribution=_FakeDistribution,
            CategoricalDistribution=_FakeDistribution,
        )
        self.samplers = types.SimpleNamespace(
            TPESampler=lambda seed=None: types.SimpleNamespace(name="TPESampler", seed=seed),
            NSGAIISampler=lambda seed=None: types.SimpleNamespace(
                name="NSGAIISampler", seed=seed
            ),
        )
        self.trial = types.SimpleNamespace(
            create_trial=lambda **kwargs: kwargs,
            TrialState=types.SimpleNamespace(FAIL="fail"),
        )

    def create_study(self, *, directions, sampler):
        self.directions = list(directions)
        self.sampler = sampler
        self.study = _FakeStudy()
        return self.study


def test_injected_optuna_fake_drives_the_sampler(owner, monkeypatch):
    fake = _FakeOptuna()
    monkeypatch.setattr(engine, "optuna", fake)
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid, engine="auto")
    assert study["engine"] == "optuna"
    response = owner.client.post(
        f"{base}/{study['id']}/trials",
        json={
            "evaluations": [
                _trial({"lr": 0.1, "optimizer": "adam"}, 80),
                _trial({"lr": 0.2, "optimizer": "sgd"}, 90),
            ]
        },
    )
    assert response.status_code == 200, response.text
    analysis = response.json()["analysis"]
    assert analysis["engine"] == "optuna"
    assert analysis["sampler"] == "TPESampler"
    assert analysis["suggested_params"] == {"lr": 0.1, "optimizer": "sgd"}
    assert analysis["optuna_version"] == "fake-1.0"
    assert fake.directions == ["maximize"]
    assert len(fake.study.added) == 2
    assert fake.study.told[1] == "fail"

    multi = _create(
        owner,
        pid,
        engine="auto",
        objectives=[
            {"name": "accuracy", "metric_name": "Accuracy", "direction": "maximize"},
            {"name": "cost", "metric_name": "Cost", "direction": "minimize"},
        ],
    )
    response = owner.client.post(
        f"{base}/{multi['id']}/trials",
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.2, "optimizer": "adam"},
                    "readings": {"accuracy": 90, "cost": 2},
                    "status": "completed",
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["analysis"]["sampler"] == "NSGAIISampler"
    assert fake.directions == ["maximize", "minimize"]


def test_real_optuna_is_optional(owner):
    pytest.importorskip("optuna")
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid, engine="auto")
    assert study["engine"] == "optuna"
    response = owner.client.post(
        f"{base}/{study['id']}/trials",
        json={"evaluations": [_trial({"lr": 0.1, "optimizer": "adam"}, 80)]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["analysis"]["engine"] == "optuna"
    assert response.json()["analysis"]["optuna_version"]


def test_automl_candidates_are_bounded_and_deterministic(owner):
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid)
    url = f"{base}/{study['id']}/automl/candidates"

    first = owner.client.post(url, json={"max_candidates": 3})
    second = owner.client.post(url, json={"max_candidates": 3})
    assert first.status_code == 200, first.text
    body = first.json()
    assert {key: value for key, value in body.items() if key != "generated_at"} == {
        key: value for key, value in second.json().items() if key != "generated_at"
    }
    assert body["training_started"] is False
    assert body["selection_rule"]
    assert [item["algorithm"] for item in body["candidates"]] == [
        "logistic_regression",
        "random_forest",
        "gradient_boosting",
    ]
    assert body["candidates"][0]["params"] == {"lr": 0.3, "optimizer": "adam"}
    assert all(
        step["executed"] is False
        for candidate in body["candidates"]
        for step in candidate["pipeline"]
    )
    assert owner.client.post(url, json={"algorithms": ["dnn"]}).status_code == 422
    assert owner.client.post(url, json={"max_candidates": 0}).status_code == 422
    assert owner.client.post(url, json={"max_candidates": 21}).status_code == 422


def test_active_learning_is_deterministic_and_heuristic(owner):
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid)
    url = f"{base}/{study['id']}/active-learning/queue"
    items = [
        {"key": "c", "uncertainty": 0.5, "tags": ["x", "y"]},
        {"key": "a", "uncertainty": 0.9, "tags": ["x"]},
        {"key": "b", "uncertainty": 0.2, "tags": ["y"]},
    ]
    request = {"strategy": "uncertainty", "items": items, "limit": 2}
    first = owner.client.post(url, json=request)
    assert first.status_code == 200, first.text
    body = first.json()
    assert {key: value for key, value in body.items() if key != "generated_at"} == {
        key: value
        for key, value in owner.client.post(url, json=request).json().items()
        if key != "generated_at"
    }
    assert body["model_training"] is False
    assert [item["key"] for item in body["selected"]] == ["a", "c"]
    assert [item["rank"] for item in body["selected"]] == [1, 2]
    assert [item["heuristic_label"] for item in body["selected"]] == [
        "high_uncertainty",
        "high_uncertainty",
    ]
    assert all(item["label_source"] == "heuristic" for item in body["selected"])

    coverage = owner.client.post(
        url, json={"strategy": "coverage", "items": items, "limit": 2}
    ).json()
    assert [item["key"] for item in coverage["selected"]] == ["c", "a"]
    assert coverage["selected"][0]["heuristic_label"] == "representative"
    assert coverage["selected"][1]["heuristic_label"] == "low_coverage_gain"

    assert owner.client.post(
        url, json={"strategy": "uncertainty", "items": [items[0], items[0]]}
    ).status_code == 422
    assert owner.client.post(
        url, json={"strategy": "uncertainty", "items": [], "limit": 1}
    ).status_code == 422
    assert owner.client.post(
        url, json={"strategy": "uncertainty", "items": items, "limit": 51}
    ).status_code == 422


def test_budget_preflight_denial_and_real_ledger_alerts(owner):
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(
        owner,
        pid,
        budget={
            "max_trials": 2,
            "max_seconds": 10,
            "max_tokens": 100,
            "max_gpu_seconds": 5,
        },
    )
    trials = f"{base}/{study['id']}/trials"
    response = owner.client.post(
        trials,
        json={
            "evaluations": [
                _trial(
                    {"lr": 0.1, "optimizer": "adam"},
                    80,
                    duration_seconds=8,
                    tokens=90,
                    gpu_seconds=4,
                )
            ]
        },
    )
    assert response.status_code == 200, response.text
    alerts = owner.client.get(f"{base}/{study['id']}").json()["alerts"]
    assert {(alert["resource"], alert["severity"]) for alert in alerts} == {
        ("seconds", "warning"),
        ("tokens", "warning"),
        ("gpu_seconds", "warning"),
    }
    measured = {alert["resource"]: alert["measured"] for alert in alerts}
    assert measured == {"seconds": 8.0, "tokens": 90.0, "gpu_seconds": 4.0}

    denied = owner.client.post(
        trials,
        json={
            "evaluations": [
                _trial({"lr": 0.2, "optimizer": "adam"}, 81, duration_seconds=1),
                _trial({"lr": 0.3, "optimizer": "adam"}, 82, duration_seconds=1),
            ]
        },
    )
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "lab_budget_exceeded"
    assert denied.json()["error"]["details"]["resource"] == "trials"
    assert len(owner.client.get(f"{base}/{study['id']}").json()["trials"]) == 1

    final = owner.client.post(
        trials,
        json={
            "evaluations": [
                _trial(
                    {"lr": 0.2, "optimizer": "adam"},
                    81,
                    duration_seconds=2,
                    tokens=10,
                    gpu_seconds=1,
                )
            ]
        },
    )
    assert final.status_code == 200, final.text
    detail = owner.client.get(f"{base}/{study['id']}").json()
    assert detail["budget"]["used"] == {
        "trials": 2.0,
        "seconds": 10.0,
        "tokens": 100.0,
        "gpu_seconds": 5.0,
    }
    assert detail["budget"]["ratios"] == {
        "trials": 1.0,
        "seconds": 1.0,
        "tokens": 1.0,
        "gpu_seconds": 1.0,
    }
    severities = {
        (alert["resource"], alert["severity"]) for alert in detail["alerts"]
    }
    assert ("trials", "critical") in severities
    assert ("seconds", "critical") in severities
    assert ("tokens", "critical") in severities
    assert ("gpu_seconds", "critical") in severities
    # Warning rows are retained as history, not duplicated.
    assert sum(1 for alert in detail["alerts"] if alert["resource"] == "tokens") == 2

    assert owner.client.post(
        trials,
        json={"evaluations": [_trial({"lr": 0.4, "optimizer": "sgd"}, 83)]},
    ).status_code == 409


def test_missing_cost_fields_are_zero_not_estimated(owner):
    pid = owner.new_project()["id"]
    base = f"/api/v1/projects/{pid}/lab/search-studies"
    study = _create(owner, pid, budget={"max_trials": 5, "max_seconds": 10})
    response = owner.client.post(
        f"{base}/{study['id']}/trials",
        json={
            "evaluations": [
                {
                    "params": {"lr": 0.1, "optimizer": "adam"},
                    "readings": {"accuracy": 80},
                    "status": "completed",
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    detail = owner.client.get(f"{base}/{study['id']}").json()
    assert detail["budget"]["used"] == {
        "trials": 1.0,
        "seconds": 0.0,
        "tokens": 0.0,
        "gpu_seconds": 0.0,
    }
    assert detail["alerts"] == []
