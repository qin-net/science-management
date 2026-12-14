"""Opt-in connectivity tests against real external services.

Each test is skipped unless its environment variable points at a live instance, so the
default suite never needs Docker or the network. Start a service, export the variable,
run this module, then stop the service.
"""

import os
import time
import uuid
from pathlib import Path

import httpx
import pytest

from researchos import grobid, mlflow_tracking, oidc, redis_client, redis_lease
from researchos.config import get_settings
from researchos.errors import ApiError

REDIS_URL = os.environ.get("TEST_REDIS_URL", "")
MLFLOW_URI = os.environ.get("TEST_MLFLOW_URI", "")
JUPYTER_URL = os.environ.get("TEST_JUPYTER_SERVER_URL", "")
JUPYTER_TOKEN = os.environ.get("TEST_JUPYTER_TOKEN", "")
GROBID_URL = os.environ.get("TEST_GROBID_URL", "")
OIDC_ISSUER = os.environ.get("TEST_OIDC_ISSUER", "")
SMTP_HOST = os.environ.get("TEST_SMTP_HOST", "")
SMTP_PORT = os.environ.get("TEST_SMTP_PORT", "")
SMTP_HTTP = os.environ.get("TEST_SMTP_HTTP_URL", "")
REAL_PAPER = Path(__file__).resolve().parents[2] / "samples" / "pdfs" / "1706.03762.pdf"


@pytest.mark.skipif(not REDIS_URL, reason="set TEST_REDIS_URL to a live Redis server")
def test_real_redis_client_health_and_lease(settings):
    settings.set(redis_url=REDIS_URL, redis_prefix="researchos-live-test")
    redis_client.reset_client()
    try:
        client = redis_client.get_client(get_settings())
        assert client is not None and client.ping()
        assert redis_client.state(get_settings()) == "enabled"
        assert redis_client.health(get_settings()) == {"status": "ok"}

        probe = redis_client.key(get_settings(), "probe")
        client.set(probe, "1", ex=30)
        assert client.get(probe) == "1"
        client.delete(probe)

        lease = redis_lease.get_lease(get_settings())
        assert lease is not None
        name = uuid.uuid4().hex
        token = lease.acquire("live-test", name, ttl_seconds=5)
        assert token
        assert lease.acquire("live-test", name, ttl_seconds=5) is None
        assert lease.renew("live-test", name, token, ttl_seconds=5) is True
        assert lease.renew("live-test", name, "someone-else", ttl_seconds=5) is False
        assert lease.release("live-test", name, token) is True
        assert lease.release("live-test", name, token) is False
    finally:
        redis_client.reset_client()


@pytest.mark.skipif(not MLFLOW_URI, reason="set TEST_MLFLOW_URI to a live MLflow server")
def test_real_mlflow_logs_idempotent_eval_and_experiment_runs(settings):
    settings.set(
        mlflow_enabled=True,
        mlflow_tracking_uri=MLFLOW_URI,
        mlflow_experiment_name="researchos-live-test",
    )
    project_id = uuid.uuid4()
    eval_run_id = uuid.uuid4().hex
    report = {
        "model_name": "live-test",
        "prompt_version": "v1",
        "graph_version": "g1",
        "sample_count": 3,
        "case_count": 3,
        "submitted_results": 3,
        "missing_results": 0,
        "status": "passed",
        "tool_versions": {"search": "1.0"},
        "optimization_steps": ["a", "b"],
        "metrics": [{"name": "score", "value": 0.9}],
        "cost": {"avg_latency_ms": 12.5, "total_tokens": 100},
        "cases": [{"case": "one", "ok": True}],
    }
    first = mlflow_tracking.log_eval_report(
        get_settings(), project_id=project_id, eval_run_id=eval_run_id, report=report
    )
    assert first["status"] == "logged", first["detail"]
    assert first["run_id"] and first["ui_url"]

    again = mlflow_tracking.log_eval_report(
        get_settings(), project_id=project_id, eval_run_id=eval_run_id, report=report
    )
    assert again["run_id"] == first["run_id"]
    discovered = mlflow_tracking.eval_run_state(get_settings(), eval_run_id)
    assert discovered["status"] == "logged" and discovered["run_id"] == first["run_id"]

    experiment_run_id = uuid.uuid4().hex
    record = {
        "title": "live experiment",
        "commit": "deadbeef",
        "seed": 7,
        "outcome": "succeeded",
        "metrics": [{"name": "accuracy", "value": 0.75, "unit": "%"}],
        "parameters": {"lr": 0.1},
        "result": {"ok": True},
    }
    experiment = mlflow_tracking.log_experiment_run(
        get_settings(), project_id=project_id, run_id=experiment_run_id, record=record
    )
    assert experiment["status"] == "logged", experiment["detail"]
    duplicate = mlflow_tracking.log_experiment_run(
        get_settings(), project_id=project_id, run_id=experiment_run_id, record=record
    )
    assert duplicate["run_id"] == experiment["run_id"]


@pytest.mark.skipif(not JUPYTER_URL, reason="set TEST_JUPYTER_SERVER_URL to a live Jupyter Server")
def test_real_jupyter_server_uploads_and_executes_a_cell():
    from researchos.jupyter_runner import JupyterServerClient

    server = JupyterServerClient(
        JUPYTER_URL, JUPYTER_TOKEN, timeout=15.0, kernel_name="python3", max_output_chars=20_000
    )
    path = f"researchos-live/{uuid.uuid4().hex}.ipynb"
    server.upload_notebook(path, "print('live-jupyter-ok')")
    kernel = server.create_kernel()
    try:
        outcome = server.execute(kernel, "print('live-jupyter-ok')", 30.0)
    finally:
        server.delete_kernel(kernel)
    assert outcome.status == "succeeded", outcome.error_message
    assert "live-jupyter-ok" in (outcome.output or "")


@pytest.mark.skipif(
    not GROBID_URL or not REAL_PAPER.exists(),
    reason="set TEST_GROBID_URL and fetch samples/pdfs/1706.03762.pdf",
)
def test_real_grobid_returns_parsable_tei(settings):
    settings.set(grobid_base_url=GROBID_URL, grobid_timeout_seconds=120.0)
    payload = grobid.fetch_tei(get_settings(), REAL_PAPER)
    assert b"TEI" in payload
    references = grobid.parse_tei(payload)
    assert len(references) > 10
    assert any(reference.title or reference.authors for reference in references)
    entry = references[0].to_entry()
    assert entry.raw_text and entry.index == 0


@pytest.mark.skipif(not OIDC_ISSUER, reason="set TEST_OIDC_ISSUER to a live Keycloak realm")
def test_real_keycloak_discovery_jwks_and_rejected_code():
    metadata = oidc.discover(OIDC_ISSUER)
    assert metadata["issuer"].rstrip("/") == OIDC_ISSUER.rstrip("/")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        assert metadata[key].startswith("http")

    keys = oidc._fetch_jwks(metadata["jwks_uri"])
    assert keys.get("keys")

    with pytest.raises(ApiError) as rejected:
        oidc.exchange_code(
            metadata,
            code="not-a-real-code",
            redirect_uri="http://127.0.0.1:3100/api/v1/auth/oidc/callback",
            verifier=oidc.new_code_verifier(),
            client_id="researchos",
            client_secret="",
        )
    assert rejected.value.code == "oidc_token_exchange_failed"


@pytest.mark.skipif(
    not (SMTP_HOST and SMTP_PORT and SMTP_HTTP),
    reason="set TEST_SMTP_HOST, TEST_SMTP_PORT and TEST_SMTP_HTTP_URL to a live SMTP sink",
)
def test_real_smtp_delivery_reaches_the_sink(settings):
    from researchos.notification_worker import send_email

    settings.set(
        smtp_host=SMTP_HOST,
        smtp_port=int(SMTP_PORT),
        smtp_username="",
        smtp_password=None,
        smtp_from="ResearchOS <researchos@example.com>",
        smtp_starttls=False,
    )
    recipient = "live-smtp@example.com"
    subject = f"researchos live smtp {uuid.uuid4().hex}"
    assert send_email(get_settings(), recipient, subject, "hello from the live test")

    url = f"{SMTP_HTTP.rstrip('/')}/api/v1/messages"
    for _ in range(25):
        response = httpx.get(url, timeout=5.0)
        response.raise_for_status()
        for message in response.json().get("messages", []):
            if message.get("Subject") == subject:
                assert recipient in {entry.get("Address") for entry in message["To"]}
                return
        time.sleep(0.2)
    pytest.fail("the SMTP sink did not receive the message")
