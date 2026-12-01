"""Exercise the compare route without binding network ports or starting a database."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from researchos.api import experiment_runs
from researchos.db import get_db
from researchos.main import create_app
from researchos.security import current_user


def test_experiment_compare_preserves_missing_units_and_suppresses_failed_delta(monkeypatch):
    project, left, right = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    actor = SimpleNamespace(id=uuid.uuid4())
    db = Mock()
    app = create_app()
    app.dependency_overrides[current_user] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    require = Mock()
    monkeypatch.setattr(experiment_runs, "require_project", require)
    common = {
        "title": "External result",
        "commit": "a" * 40,
        "dataset_version": "manual",
        "environment": "CPU",
        "seed": 0,
        "result": "observed",
        "outcome": "completed",
    }

    def row(ident, **record):
        return SimpleNamespace(
            id=ident,
            created_by=actor.id,
            created_at=datetime(2026, 11, 30, tzinfo=UTC),
            dataset_input_id=None,
            environment_input_id=None,
            record={**common, **record},
        )

    first = row(left, metrics=[{"name": "score", "unit": "%", "value": 2}])
    second = row(
        right,
        seed=1,
        metrics=[
            {"name": "score", "unit": "%", "value": 5},
            {"name": "score", "unit": "ratio", "value": 0.05},
        ],
    )
    db.scalars.return_value = [first, second]
    url = f"/api/v1/projects/{project}/experiment-runs/compare"
    params = {"baseline_id": str(left), "candidate_id": str(right)}
    with TestClient(app) as client:
        response = client.get(url, params=params)
        require.assert_called_once_with(db, actor, project)
        assert (
            response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
        )
        result = response.json()
        assert result["changed_inputs"] == ["seed"]
        assert result["unverified_inputs"] == ["dataset", "environment"]
        assert [(metric["baseline"], metric["delta"]) for metric in result["metrics"]] == [
            (2, 3),
            (None, None),
        ]
        second.record["outcome"] = "failed"
        assert client.get(url, params=params).json()["metrics"][0]["delta"] is None
        db.scalars.return_value = [first]
        assert client.get(url, params=params).status_code == 404
        assert client.get(url, params={**params, "candidate_id": str(left)}).status_code == 422
