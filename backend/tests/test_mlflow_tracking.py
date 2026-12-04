"""Real MLflow tracking against a local file store: no network, no model calls."""

import json
import uuid
from pathlib import Path

import pytest

mlflow = pytest.importorskip("mlflow")
from mlflow.tracking import MlflowClient  # noqa: E402

from researchos import mlflow_tracking  # noqa: E402

BASE = "/api/v1/projects/{pid}"
EVAL = BASE + "/agent-evaluation"


def _enable_mlflow(settings, tmp_path, name: str | None = None) -> str:
    experiment = name or f"researchos-test-{uuid.uuid4().hex[:10]}"
    settings.set(
        mlflow_enabled=True,
        mlflow_tracking_uri=tmp_path.as_uri(),
        mlflow_experiment_name=experiment,
    )
    return experiment


def _dataset(owner, pid):
    response = owner.client.post(
        f"{EVAL.format(pid=pid)}/datasets",
        json={
            "name": f"Retrieval {uuid.uuid4().hex[:8]}",
            "task_kind": "retrieval_qa",
            "description": "",
            "cases": [
                {
                    "case_key": "q1",
                    "question": "What did the Orion trial achieve?",
                    "frozen_sources": [
                        {
                            "source_id": "s1",
                            "text": "The Orion trial achieved a 71 percent success rate.",
                        }
                    ],
                    "expected_evidence": [
                        {"source_id": "s1", "quote": "71 percent success rate"}
                    ],
                    "limits": {"max_latency_ms": 1000, "max_cost": 0.1},
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _start_eval(owner, pid, revision_id):
    response = owner.client.post(
        f"{EVAL.format(pid=pid)}/runs",
        json={
            "dataset_revision_id": revision_id,
            "model_name": "model-a",
            "prompt_version": "prompt-v1",
            "graph_version": "graph-v1",
            "tool_versions": {"search": "1.0", "writer": "2.0"},
            "optimization_steps": ["context_trim", "model_routing"],
            "sample_count": 1,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _complete_eval(owner, pid):
    dataset = _dataset(owner, pid)
    run = _start_eval(owner, pid, dataset["revision"]["id"])
    submitted = owner.client.post(
        f"{EVAL.format(pid=pid)}/runs/{run['id']}/results",
        json={
            "case_key": "q1",
            "observed_output": "",
            "citations": [{"source_id": "s1", "quote": "71 percent success rate"}],
            "completed": True,
            "tool_calls": 2,
            "tool_errors": 0,
            "retries": 0,
            "latency_ms": 100,
            "tokens": 10,
            "cost": 0.01,
        },
    )
    assert submitted.status_code == 200, submitted.text
    finished = owner.client.post(
        f"{EVAL.format(pid=pid)}/runs/{run['id']}/finish", json={"status": "completed"}
    )
    assert finished.status_code == 200, finished.text
    return run, finished


def _find(client, experiment_id, tag, value):
    runs = client.search_runs(
        experiment_ids=[experiment_id],
        filter_string=f"tags.`{tag}` = '{value}'",
    )
    assert len(runs) == 1
    return runs[0]


def test_completed_eval_run_is_logged_with_params_metrics_and_artifacts(
    owner, settings, tmp_path
):
    experiment = _enable_mlflow(settings, tmp_path)
    pid = owner.new_project()["id"]
    run, finished = _complete_eval(owner, pid)

    tracking = finished.json()["mlflow"]
    assert tracking["status"] == "logged"
    assert tracking["enabled"] is True
    assert tracking["tracking_uri"] == tmp_path.as_uri()
    assert tracking["experiment_name"] == experiment
    assert tracking["run_id"]
    assert tracking["artifact_uri"]

    report = owner.client.get(f"{EVAL.format(pid=pid)}/runs/{run['id']}/report")
    assert report.status_code == 200
    report_body = report.json()
    assert report_body["mlflow"]["status"] == "logged"
    assert report_body["mlflow"]["run_id"] == tracking["run_id"]
    assert report_body["mlflow"]["tracking_uri"] == tmp_path.as_uri()
    assert report_body["mlflow"]["experiment_name"] == experiment

    client = MlflowClient(tracking_uri=tmp_path.as_uri())
    exp = client.get_experiment_by_name(experiment)
    assert exp is not None
    found = _find(client, exp.experiment_id, "researchos.eval_run_id", run["id"])
    assert found.info.run_id == tracking["run_id"]
    assert found.info.run_name == f"eval-{run['id']}"

    stored = client.get_run(found.info.run_id)
    assert stored.data.tags["researchos.kind"] == "agent_eval"
    assert stored.data.tags["researchos.eval_run_id"] == run["id"]
    assert stored.data.tags["researchos.project_id"] == pid
    assert stored.data.tags["researchos.dataset_id"] == run["dataset_id"]
    assert stored.data.tags["researchos.dataset_revision_id"] == run["dataset_revision_id"]
    assert stored.data.tags["researchos.status"] == "completed"

    assert stored.data.params["model_name"] == "model-a"
    assert stored.data.params["prompt_version"] == "prompt-v1"
    assert stored.data.params["graph_version"] == "graph-v1"
    assert stored.data.params["sample_count"] == "1"
    assert stored.data.params["optimization_steps"] == "context_trim,model_routing"
    assert stored.data.params["tool.search"] == "1.0"
    assert stored.data.params["tool.writer"] == "2.0"

    assert stored.data.metrics["citation_locatability"] == pytest.approx(1.0)
    assert stored.data.metrics["quote_verbatim_rate"] == pytest.approx(1.0)
    assert stored.data.metrics["evidence_recall"] == pytest.approx(1.0)
    assert stored.data.metrics["task_completion_rate"] == pytest.approx(1.0)
    assert stored.data.metrics["avg_latency_ms"] == pytest.approx(100.0)
    assert stored.data.metrics["total_tokens"] == pytest.approx(10.0)
    assert stored.data.metrics["total_cost"] == pytest.approx(0.01)

    artifacts = {
        item.path for item in client.list_artifacts(found.info.run_id, "researchos")
    }
    assert {"researchos/report.json", "researchos/per_case_results.json"} <= artifacts
    download_dir = tmp_path / "download"
    report_path = client.download_artifacts(
        found.info.run_id, "researchos/report.json", dst_path=str(download_dir)
    )
    payload = json.loads(Path(report_path).read_text(encoding="utf-8"))
    assert payload["run_id"] == run["id"]
    assert payload["model_name"] == "model-a"
    assert payload["cases"][0]["case_key"] == "q1"
    cases_path = client.download_artifacts(
        found.info.run_id, "researchos/per_case_results.json", dst_path=str(download_dir)
    )
    cases = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    assert cases["run_id"] == run["id"]
    assert cases["cases"][0]["case_key"] == "q1"
    assert cases["cases"][0]["metrics"]["citation_locatability"] == pytest.approx(1.0)

    # Finishing twice is rejected, and re-reading never duplicates the MLflow run.
    assert (
        owner.client.post(
            f"{EVAL.format(pid=pid)}/runs/{run['id']}/finish", json={"status": "completed"}
        ).status_code
        == 409
    )
    assert len(client.search_runs([exp.experiment_id])) == 1


def test_completed_and_failed_experiment_runs_are_logged(owner, settings, tmp_path):
    experiment = _enable_mlflow(settings, tmp_path)
    pid = owner.new_project()["id"]
    base = {"commit": "A" * 40, "dataset_version": "v1", "environment": "Python", "seed": 7}

    completed = owner.client.post(
        f"{BASE.format(pid=pid)}/experiment-runs",
        json={
            **base,
            "title": "Completed trial",
            "parameters": "batch=4",
            "result": "accuracy 0.91",
            "outcome": "completed",
            "metrics": [
                {"name": "accuracy", "unit": "", "value": 0.91},
                {"name": "loss", "unit": "", "value": 0.2},
            ],
        },
    )
    assert completed.status_code == 201, completed.text
    body = completed.json()
    assert body["mlflow"]["status"] == "logged"
    assert body["mlflow"]["run_id"]
    # A single read discovers the same run and returns the same tracking state.
    assert owner.client.get(f"{BASE.format(pid=pid)}/experiment-runs/{body['id']}").json() == body

    client = MlflowClient(tracking_uri=tmp_path.as_uri())
    exp = client.get_experiment_by_name(experiment)
    found = _find(
        client, exp.experiment_id, "researchos.experiment_run_id", body["id"]
    )
    assert found.info.run_id == body["mlflow"]["run_id"]
    stored = client.get_run(found.info.run_id)
    assert stored.data.tags["researchos.kind"] == "experiment_run"
    assert stored.data.tags["researchos.experiment_run_id"] == body["id"]
    assert stored.data.tags["researchos.project_id"] == pid
    assert stored.data.tags["researchos.outcome"] == "completed"
    assert stored.data.params["title"] == "Completed trial"
    assert stored.data.params["commit"] == "a" * 40
    assert stored.data.params["seed"] == "7"
    assert stored.data.params["outcome"] == "completed"
    assert stored.data.metrics["accuracy"] == pytest.approx(0.91)
    assert stored.data.metrics["loss"] == pytest.approx(0.2)
    artifacts = {
        item.path for item in client.list_artifacts(found.info.run_id, "researchos")
    }
    assert "researchos/manifest.json" in artifacts
    manifest_path = client.download_artifacts(
        found.info.run_id, "researchos/manifest.json", dst_path=str(tmp_path / "download")
    )
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    assert manifest["record"]["title"] == "Completed trial"
    assert manifest["researchos"]["experiment_run_id"] == body["id"]

    failed = owner.client.post(
        f"{BASE.format(pid=pid)}/experiment-runs",
        json={
            **base,
            "title": "Failed trial",
            "result": "diverged",
            "outcome": "failed",
            "metrics": [{"name": "accuracy", "unit": "", "value": 0.1}],
        },
    )
    assert failed.status_code == 201, failed.text
    failed_body = failed.json()
    assert failed_body["mlflow"]["status"] == "logged"
    failed_run = client.get_run(failed_body["mlflow"]["run_id"])
    assert failed_run.data.tags["researchos.outcome"] == "failed"
    assert failed_run.data.metrics["accuracy"] == pytest.approx(0.1)


def test_disabled_mode_is_explicit_and_writes_nothing(owner, settings, tmp_path):
    settings.set(
        mlflow_enabled=False,
        mlflow_tracking_uri=(tmp_path / "store").as_uri(),
        mlflow_experiment_name="unused",
    )
    pid = owner.new_project()["id"]
    run, finished = _complete_eval(owner, pid)
    tracking = finished.json()["mlflow"]
    assert tracking["status"] == "disabled"
    assert tracking["enabled"] is False
    assert tracking["run_id"] is None
    report = owner.client.get(f"{EVAL.format(pid=pid)}/runs/{run['id']}/report").json()
    assert report["mlflow"]["status"] == "disabled"
    assert report["mlflow"]["run_id"] is None

    experiment = owner.client.post(
        f"{BASE.format(pid=pid)}/experiment-runs",
        json={
            "title": "Disabled tracking",
            "commit": "B" * 40,
            "dataset_version": "v1",
            "environment": "Python",
            "seed": 1,
            "result": "ok",
            "outcome": "completed",
            "metrics": [{"name": "accuracy", "unit": "", "value": 0.5}],
        },
    )
    assert experiment.status_code == 201, experiment.text
    assert experiment.json()["mlflow"]["status"] == "disabled"
    assert experiment.json()["mlflow"]["run_id"] is None
    assert not (tmp_path / "store").exists()


def test_import_failure_reports_unavailable_and_no_run_id(owner, settings, tmp_path, monkeypatch):
    _enable_mlflow(settings, tmp_path)
    pid = owner.new_project()["id"]

    def unavailable():
        raise ImportError("mlflow-skinny is not installed")

    monkeypatch.setattr(mlflow_tracking, "_import_mlflow", unavailable)
    run, finished = _complete_eval(owner, pid)
    tracking = finished.json()["mlflow"]
    assert tracking["status"] == "unavailable"
    assert tracking["run_id"] is None
    assert "MLflow" in tracking["detail"]
    report = owner.client.get(f"{EVAL.format(pid=pid)}/runs/{run['id']}/report").json()
    assert report["mlflow"]["status"] == "unavailable"
    assert report["mlflow"]["run_id"] is None

    experiment = owner.client.post(
        f"{BASE.format(pid=pid)}/experiment-runs",
        json={
            "title": "Unavailable tracking",
            "commit": "C" * 40,
            "dataset_version": "v1",
            "environment": "Python",
            "seed": 1,
            "result": "ok",
            "outcome": "completed",
        },
    )
    assert experiment.status_code == 201, experiment.text
    assert experiment.json()["mlflow"]["status"] == "unavailable"
    assert experiment.json()["mlflow"]["run_id"] is None
