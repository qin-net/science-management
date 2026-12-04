"""Optional, real MLflow tracking for evaluation and experiment runs (AUDIT-09).

MLflow is an optional dependency (``mlflow-skinny``). When ``MLFLOW_ENABLED`` is false the
module reports ``disabled`` and touches nothing. When it is enabled but the SDK is missing or
a write fails, the module reports ``unavailable`` and never invents a run id.

Runs are identified by deterministic names and tags (``researchos.eval_run_id`` and
``researchos.experiment_run_id``), so the report can discover an existing run with
``MlflowClient.search_runs`` without adding a database column.
"""

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

# MLflow allows alphanumerics, underscores, dashes, periods, spaces and slashes in keys.
_UNSAFE_KEY = re.compile(r"[^A-Za-z0-9_.\- /]")
_SENSITIVE_QUERY = ("token", "secret", "password", "passwd", "key", "sig", "credential")
_EVAL_TAG = "researchos.eval_run_id"
_EXPERIMENT_TAG = "researchos.experiment_run_id"
_PARAM_VALUE_LIMIT = 500


def _enabled(settings) -> bool:
    return bool(getattr(settings, "mlflow_enabled", False))


def _tracking_uri(settings) -> str:
    return (getattr(settings, "mlflow_tracking_uri", "") or "").strip()


def _experiment_name(settings) -> str:
    return (getattr(settings, "mlflow_experiment_name", "") or "").strip() or "researchos"


def _safe_uri(value: str) -> str:
    """Redact credentials and sensitive query values before a URI reaches an API response."""

    if not value:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    netloc = parts.netloc
    if parts.username or parts.password:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        netloc = host
    query = ""
    if parts.query:
        pairs = []
        for chunk in parts.query.split("&"):
            key = chunk.split("=", 1)[0]
            lowered = key.lower()
            if any(marker in lowered for marker in _SENSITIVE_QUERY):
                pairs.append(f"{key}=***")
            else:
                pairs.append(chunk)
        query = "&".join(pairs)
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _base_state(settings) -> dict:
    return {
        "enabled": _enabled(settings),
        "tracking_uri": _safe_uri(_tracking_uri(settings)),
        "experiment_name": _experiment_name(settings),
    }


def _empty_state(settings, status: str, detail: str | None) -> dict:
    return {
        **_base_state(settings),
        "status": status,
        "experiment_id": None,
        "run_id": None,
        "run_name": None,
        "artifact_uri": None,
        "ui_url": None,
        "detail": detail,
    }


def _disabled_state(settings) -> dict:
    return _empty_state(
        settings,
        "disabled",
        "MLFLOW_ENABLED 未开启；评测与实验运行只保存在 ResearchOS 自身数据库中。",
    )


def _unavailable_state(settings, detail: str) -> dict:
    return _empty_state(settings, "unavailable", detail)


def _error_detail(settings, exc: Exception) -> str:
    message = str(exc).replace("\n", " ")[:300]
    uri = _tracking_uri(settings)
    if uri:
        message = message.replace(uri, "<tracking-uri>")
    return f"MLflow 不可用：{type(exc).__name__}: {message}"


def _import_mlflow():
    """Import lazily so a disabled deployment does not pay the import cost or require the extra."""

    import mlflow
    from mlflow.tracking import MlflowClient

    return mlflow, MlflowClient


def _allow_local_file_store(uri: str) -> None:
    """MLflow 3.x gates its file store; opt in only when the configured URI is local."""

    try:
        scheme = urlsplit(uri).scheme.lower()
    except ValueError:
        return
    if scheme == "file" and not os.environ.get("MLFLOW_ALLOW_FILE_STORE"):
        os.environ["MLFLOW_ALLOW_FILE_STORE"] = "true"


def _guard(settings):
    """Return either an explicit state or the MLflow entry points and tracking URI."""

    if not _enabled(settings):
        return _disabled_state(settings), None
    uri = _tracking_uri(settings)
    if not uri:
        detail = "MLFLOW_ENABLED 已开启，但 MLFLOW_TRACKING_URI 为空。"
        return _unavailable_state(settings, detail), None
    _allow_local_file_store(uri)
    try:
        mlflow, client_class = _import_mlflow()
    except Exception as exc:  # import errors and broken installations are not fatal
        return _unavailable_state(settings, _error_detail(settings, exc)), None
    return None, (mlflow, client_class, uri)


def _sanitize_key(value: str) -> str:
    cleaned = _UNSAFE_KEY.sub("_", value).strip()
    return cleaned[:250] or "value"


def _param_value(value: Any) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    elif isinstance(value, int | float):
        text = str(value)
    else:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text[:_PARAM_VALUE_LIMIT]


def _metric_key(name: str, unit: str = "") -> str:
    label = f"{name} [{unit}]" if unit else name
    return _sanitize_key(label)


def _run_state(settings, run_info) -> dict:
    return {
        **_base_state(settings),
        "status": "logged",
        "experiment_id": str(run_info.experiment_id),
        "run_id": run_info.run_id,
        "run_name": run_info.run_name,
        "artifact_uri": run_info.artifact_uri,
        "ui_url": _ui_url(settings, run_info.experiment_id, run_info.run_id),
        "detail": None,
    }


def _ui_url(settings, experiment_id, run_id) -> str | None:
    """Only HTTP(S) tracking servers have a browser UI; a file store has no link."""

    uri = _tracking_uri(settings)
    try:
        scheme = urlsplit(uri).scheme.lower()
    except ValueError:
        return None
    if scheme not in {"http", "https"}:
        return None
    base = _safe_uri(uri).rstrip("/")
    return f"{base}/#/experiments/{experiment_id}/runs/{run_id}"


def _find_run(client, experiment_id: str, tag_key: str, value: str):
    escaped = value.replace("'", "\\'")
    runs = client.search_runs(
        experiment_ids=[experiment_id],
        filter_string=f"tags.`{tag_key}` = '{escaped}'",
        max_results=1,
    )
    return runs[0] if runs else None


def _experiment_id(client, name: str) -> str | None:
    experiment = client.get_experiment_by_name(name)
    return str(experiment.experiment_id) if experiment is not None else None


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _discover(settings, tag_key: str, value: str):
    """Look up an already-logged run. Never creates one and never fakes an id."""

    blocked, context = _guard(settings)
    if blocked is not None:
        return blocked
    mlflow, client_class, uri = context
    try:
        client = client_class(tracking_uri=uri)
        experiment_id = _experiment_id(client, _experiment_name(settings))
        if experiment_id is None:
            return _empty_state(
                settings, "not_logged", "MLflow 实验中尚无本次运行的记录。"
            )
        run = _find_run(client, experiment_id, tag_key, value)
        if run is None:
            return _empty_state(
                settings, "not_logged", "MLflow 实验中尚无本次运行的记录。"
            )
        return _run_state(settings, run.info)
    except Exception as exc:
        return _unavailable_state(settings, _error_detail(settings, exc))


def eval_run_state(settings, eval_run_id) -> dict:
    """Discover the MLflow run for an agent evaluation without creating anything."""

    return _discover(settings, _EVAL_TAG, str(eval_run_id))


def experiment_run_state(settings, experiment_run_id) -> dict:
    """Discover the MLflow run for an experiment record without creating anything."""

    return _discover(settings, _EXPERIMENT_TAG, str(experiment_run_id))


def _eval_params(report: dict) -> dict[str, str]:
    params = {
        "model_name": _param_value(report.get("model_name")),
        "prompt_version": _param_value(report.get("prompt_version")),
        "graph_version": _param_value(report.get("graph_version")),
        "sample_count": _param_value(report.get("sample_count")),
        "case_count": _param_value(report.get("case_count")),
        "submitted_results": _param_value(report.get("submitted_results")),
        "missing_results": _param_value(report.get("missing_results")),
        "dataset_revision_id": _param_value(report.get("dataset_revision_id")),
        "revision_no": _param_value(report.get("revision_no")),
        "revision_input_sha256": _param_value(report.get("revision_input_sha256")),
        "status": _param_value(report.get("status")),
        "optimization_steps": _param_value(",".join(report.get("optimization_steps") or [])),
        "optimization_step_count": _param_value(len(report.get("optimization_steps") or [])),
    }
    for name, version in sorted((report.get("tool_versions") or {}).items()):
        params[f"tool.{_sanitize_key(str(name))}"] = _param_value(version)
    return params


def _eval_metrics(report: dict) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for item in report.get("metrics") or []:
        value = item.get("value")
        if value is not None:
            metrics[_sanitize_key(str(item["name"]))] = float(value)
    for name in (
        "avg_latency_ms",
        "max_latency_ms",
        "total_tokens",
        "total_cost",
        "total_tool_calls",
        "total_tool_errors",
        "total_retries",
        "measured_cases",
    ):
        value = (report.get("cost") or {}).get(name)
        if value is not None:
            metrics[name] = float(value)
    return metrics


def log_eval_report(settings, *, project_id, eval_run_id, report: dict) -> dict:
    """Log a completed evaluation's params, deterministic metrics and JSON artifacts.

    Idempotent: an existing run with the same ``researchos.eval_run_id`` tag is returned
    instead of creating a duplicate.
    """

    eval_run_id = str(eval_run_id)
    blocked, context = _guard(settings)
    if blocked is not None:
        return blocked
    mlflow, client_class, uri = context
    try:
        client = client_class(tracking_uri=uri)
        experiment_id = _experiment_id(client, _experiment_name(settings))
        if experiment_id is None:
            experiment_id = str(client.create_experiment(_experiment_name(settings)))
        existing = _find_run(client, experiment_id, _EVAL_TAG, eval_run_id)
        if existing is not None:
            return _run_state(settings, existing.info)

        tags = {
            "researchos.kind": "agent_eval",
            _EVAL_TAG: eval_run_id,
            "researchos.project_id": str(project_id),
            "researchos.dataset_id": str(report.get("dataset_id")),
            "researchos.dataset_revision_id": str(report.get("dataset_revision_id")),
            "researchos.status": str(report.get("status")),
        }
        params = _eval_params(report)
        metrics = _eval_metrics(report)
        artifact_report = dict(report)
        artifact_report.pop("mlflow", None)

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(experiment_id=experiment_id)
        with tempfile.TemporaryDirectory(prefix="researchos-mlflow-") as directory:
            root = Path(directory)
            _write_json(root / "report.json", artifact_report)
            _write_json(
                root / "per_case_results.json",
                {
                    "run_id": eval_run_id,
                    "revision_input_sha256": report.get("revision_input_sha256"),
                    "cases": report.get("cases") or [],
                },
            )
            with mlflow.start_run(
                run_name=f"eval-{eval_run_id}", tags=tags, nested=False
            ) as active:
                mlflow.log_params(params)
                if metrics:
                    mlflow.log_metrics(metrics)
                mlflow.log_artifacts(str(root), artifact_path="researchos")
                info = active.info
        return _run_state(settings, info)
    except Exception as exc:
        return _unavailable_state(settings, _error_detail(settings, exc))


def _experiment_params(record: dict) -> dict[str, str]:
    params = {
        "title": _param_value(record.get("title")),
        "commit": _param_value(record.get("commit")),
        "seed": _param_value(record.get("seed")),
        "outcome": _param_value(record.get("outcome")),
        "dataset_version": _param_value(record.get("dataset_version")),
        "environment": _param_value(record.get("environment")),
        "parameters": _param_value(record.get("parameters")),
        "result": _param_value(record.get("result")),
    }
    if record.get("dataset_input_id"):
        params["dataset_input_id"] = _param_value(record.get("dataset_input_id"))
    if record.get("environment_input_id"):
        params["environment_input_id"] = _param_value(record.get("environment_input_id"))
    return params


def _experiment_metrics(record: dict) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for item in record.get("metrics") or []:
        try:
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            continue
        metrics[_metric_key(str(item.get("name", "")), str(item.get("unit", "")))] = value
    return metrics


def log_experiment_run(settings, *, project_id, run_id, record: dict) -> dict:
    """Log a recorded external experiment run (completed or failed) to MLflow."""

    run_id = str(run_id)
    blocked, context = _guard(settings)
    if blocked is not None:
        return blocked
    mlflow, client_class, uri = context
    try:
        client = client_class(tracking_uri=uri)
        experiment_id = _experiment_id(client, _experiment_name(settings))
        if experiment_id is None:
            experiment_id = str(client.create_experiment(_experiment_name(settings)))
        existing = _find_run(client, experiment_id, _EXPERIMENT_TAG, run_id)
        if existing is not None:
            return _run_state(settings, existing.info)

        tags = {
            "researchos.kind": "experiment_run",
            _EXPERIMENT_TAG: run_id,
            "researchos.project_id": str(project_id),
            "researchos.outcome": str(record.get("outcome")),
        }
        params = _experiment_params(record)
        metrics = _experiment_metrics(record)
        artifact_manifest = {
            "schema_version": 1,
            "researchos": {
                "project_id": str(project_id),
                "experiment_run_id": run_id,
            },
            "record": record,
        }

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(experiment_id=experiment_id)
        with tempfile.TemporaryDirectory(prefix="researchos-mlflow-") as directory:
            root = Path(directory)
            _write_json(root / "manifest.json", artifact_manifest)
            with mlflow.start_run(
                run_name=f"experiment-{run_id}", tags=tags, nested=False
            ) as active:
                mlflow.log_params(params)
                if metrics:
                    mlflow.log_metrics(metrics)
                mlflow.log_artifacts(str(root), artifact_path="researchos")
                info = active.info
        return _run_state(settings, info)
    except Exception as exc:
        return _unavailable_state(settings, _error_detail(settings, exc))
