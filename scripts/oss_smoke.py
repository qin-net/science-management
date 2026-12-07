#!/usr/bin/env python
"""Smoke-test optional self-hosted services through the real ResearchOS clients.

Each subcommand talks to a real service with the same client the application uses. A smoke
run never fabricates success: it prints the client's actual state and exits non-zero unless
the service returned a usable result. Credentials come from arguments or the environment and
are never printed.

Examples:
    # direct Jupyter Server, execute one cell
    python scripts/oss_smoke.py jupyter --url http://127.0.0.1:8888 --token "$TOKEN"

    # MLflow tracking server, log and read back one run
    python scripts/oss_smoke.py mlflow --uri http://127.0.0.1:5000

    # Presenton, generate and download one editable PPTX for a real deck
    python scripts/oss_smoke.py presenton --url http://127.0.0.1:5000 --api-key "$KEY"

    # Any HTTP health endpoint (Temporal UI, Neo4j, Jupyter, MLflow, ...)
    python scripts/oss_smoke.py health --url http://127.0.0.1:8233

Exit codes:
    0  the real service returned a usable result
    2  the client is not configured (missing URL/token/enabled flag)
    3  a health endpoint was unreachable or non-2xx
    4  the service or protocol returned a real error
    5  the result arrived but did not contain the expected evidence
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx
from pydantic import SecretStr
from researchos import jupyter_runner, mlflow_tracking, presenton, runner
from researchos.config import get_settings


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _fail(code: int, message: str, **details: object) -> int:
    _print({"ok": False, "error": message, **details})
    print(message, file=sys.stderr)
    return code


def _jupyter(args: argparse.Namespace) -> int:
    settings = get_settings()
    settings.notebook_runner_backend = "jupyterhub"
    if args.url:
        settings.jupyter_server_url = args.url
    if args.token:
        settings.jupyter_server_token = SecretStr(args.token)
    adapter = jupyter_runner.get_adapter(settings)
    if adapter is None:
        return _fail(2, "Jupyter is not configured: pass --url and --token")

    job = runner.RunnerJob(
        project_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        cell_id="smoke",
        code=args.code,
        timeout_seconds=int(args.timeout),
    )
    try:
        job_id = adapter.submit(job)
        deadline = time.monotonic() + args.timeout + 15
        outcome = adapter.poll(job_id)
        while outcome.status == "running" and time.monotonic() < deadline:
            time.sleep(0.25)
            outcome = adapter.poll(job_id)
    except runner.RunnerError as exc:
        return _fail(4, "Jupyter request failed", detail=str(exc))
    payload = {"ok": outcome.status == "succeeded", "job_id": job_id, **dataclasses.asdict(outcome)}
    if outcome.status == "succeeded" and args.expect not in (outcome.output or ""):
        payload["ok"] = False
        payload["error"] = f"output did not contain {args.expect!r}"
        _print(payload)
        return 5
    _print(payload)
    return 0 if payload["ok"] else 4


def _mlflow(args: argparse.Namespace) -> int:
    settings = get_settings()
    settings.mlflow_enabled = True
    if args.uri:
        settings.mlflow_tracking_uri = args.uri
    if not settings.mlflow_tracking_uri:
        return _fail(2, "MLflow is not configured: pass --uri")

    run_id = uuid.uuid4()
    project_id = uuid.uuid4()
    record = {
        "title": "ResearchOS smoke run",
        "commit": "b" * 40,
        "seed": 7,
        "outcome": "completed",
        "dataset_version": "smoke-v1",
        "environment": "CPU",
        "result": "Reported",
        "metrics": {"score": 0.5},
    }
    state = mlflow_tracking.log_experiment_run(
        settings, project_id=project_id, run_id=run_id, record=record
    )
    read_back = mlflow_tracking.experiment_run_state(settings, run_id)
    payload = {"ok": state.get("status") == "logged", "logged": state, "read_back": read_back}
    _print(payload)
    return 0 if payload["ok"] else 4


def _presenton(args: argparse.Namespace) -> int:
    settings = get_settings()
    settings.presenton_base_url = args.url or settings.presenton_base_url
    if args.api_key:
        settings.presenton_api_key = SecretStr(args.api_key)
    client = presenton.client(settings)
    if client is None:
        return _fail(2, "Presenton is not configured: pass --url")
    try:
        with client:
            presentation_id, body = client.generate_and_wait(
                args.content,
                n_slides=args.slides,
                language=args.language,
                template=args.template,
                poll_seconds=settings.presenton_poll_seconds,
                max_wait_seconds=args.max_wait,
                max_retries=settings.presenton_max_retries,
            )
    except presenton.PresentonError as exc:
        return _fail(4, exc.message, code=exc.code, retryable=exc.retryable)
    if not body.startswith(b"PK"):
        return _fail(5, "download was not a PPTX zip archive", size_bytes=len(body))
    if args.output:
        Path(args.output).write_bytes(body)
    _print(
        {
            "ok": True,
            "presentation_id": presentation_id,
            "size_bytes": len(body),
            "output": args.output,
        }
    )
    return 0


def _health(args: argparse.Namespace) -> int:
    headers = {"Accept": "*/*"}
    if args.bearer:
        headers["Authorization"] = f"Bearer {args.bearer}"
    try:
        response = httpx.get(
            args.url, headers=headers, timeout=args.timeout, follow_redirects=False
        )
    except httpx.HTTPError as exc:
        return _fail(3, "health request failed", url=args.url, detail=type(exc).__name__)
    body = response.text[:300]
    payload = {
        "ok": 200 <= response.status_code < 300,
        "status": response.status_code,
        "content_type": response.headers.get("content-type"),
        "body_prefix": body,
    }
    _print(payload)
    return 0 if payload["ok"] else 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    jupyter = sub.add_parser("jupyter", help="execute one cell on a real Jupyter Server")
    jupyter.add_argument("--url", default=os.environ.get("JUPYTER_SERVER_URL", ""))
    jupyter.add_argument("--token", default=os.environ.get("JUPYTER_SERVER_TOKEN", ""))
    jupyter.add_argument("--code", default="print(6 * 7)")
    jupyter.add_argument("--expect", default="42")
    jupyter.add_argument("--timeout", type=float, default=30.0)
    jupyter.set_defaults(func=_jupyter)

    mlflow = sub.add_parser("mlflow", help="log and read back one real MLflow run")
    mlflow.add_argument("--uri", default=os.environ.get("MLFLOW_TRACKING_URI", ""))
    mlflow.set_defaults(func=_mlflow)

    deck = sub.add_parser("presenton", help="generate and download one real PPTX")
    deck.add_argument("--url", default=os.environ.get("PRESENTON_BASE_URL", ""))
    deck.add_argument("--api-key", default=os.environ.get("PRESENTON_API_KEY", ""))
    deck.add_argument("--content", default="## 进展\n\n完成了真实集成冒烟测试。")
    deck.add_argument("--slides", type=int, default=2)
    deck.add_argument("--language", default="Chinese")
    deck.add_argument("--template", default="general")
    deck.add_argument("--max-wait", type=float, default=180.0)
    deck.add_argument("--output", default="")
    deck.set_defaults(func=_presenton)

    health = sub.add_parser("health", help="HTTP health probe with optional bearer token")
    health.add_argument("--url", required=True)
    health.add_argument("--bearer", default="")
    health.add_argument("--timeout", type=float, default=10.0)
    health.set_defaults(func=_health)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
