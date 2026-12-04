"""Real JupyterHub/Jupyter Server client behind the notebook runner seam (LAB-08/09)."""

import time
import uuid

from pydantic import SecretStr

from researchos import jupyter_runner, runner
from researchos.config import get_settings
from tests.fake_services import FakeJupyter, RunningApp


def _wait(predicate, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value is not None and value is not False:
            return value
        time.sleep(0.05)
    raise AssertionError("condition did not become true")


def _configure(settings, server_url: str, *, hub: bool) -> None:
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyterhub_api_url=f"{server_url}/hub/api" if hub else "",
        jupyterhub_public_url="",
        jupyterhub_token=SecretStr("hub-token"),
        jupyterhub_username="researchos-runner",
        jupyter_server_url="" if hub else f"{server_url}/user/researchos-runner",
        jupyter_server_token=SecretStr(""),
        jupyter_spawn_poll_seconds=0.05,
        jupyter_spawn_timeout_seconds=5.0,
        jupyter_http_timeout_seconds=2.0,
        jupyter_execution_timeout_seconds=5.0,
        jupyter_notebook_dir="researchos",
    )


def _job(code: str = "print(42)") -> runner.RunnerJob:
    return runner.RunnerJob(
        project_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        cell_id="cell-0001",
        code=code,
        timeout_seconds=5,
    )


def test_direct_jupyter_server_uploads_notebook_executes_kernel_and_maps_output(settings):
    fake = FakeJupyter()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=False)
        adapter = runner.get_adapter(get_settings())
        assert isinstance(adapter, jupyter_runner.JupyterRunnerAdapter)
        job_id = adapter.submit(_job("print(42)"))

        def polled():
            outcome = adapter.poll(job_id)
            return outcome if outcome.status != "running" else None

        outcome = _wait(polled)

    assert outcome.status == "succeeded"
    assert "ran:print(42)" in (outcome.output or "")
    assert "result-42" in (outcome.output or "")
    assert outcome.duration_ms is not None
    assert fake.spawns == 0
    assert fake.executions == ["print(42)"]
    assert len(fake.kernels) == 1 and fake.deleted == fake.kernels
    notebook = fake.notebooks[-1]
    assert notebook["path"].endswith("cell-0001.ipynb")
    assert notebook["body"]["type"] == "notebook"
    assert notebook["body"]["content"]["cells"][0]["source"] == ["print(42)"]
    assert fake.ws_token == "token hub-token"


def test_jupyterhub_spawns_user_server_and_executes_through_notebook_api(
    owner, settings
):
    fake = FakeJupyter()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=True)
        project = owner.new_project()
        pid = project["id"]
        created = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks",
            json={
                "name": "Analysis",
                "description": "",
                "cells": [{"type": "code", "content": "print('hub')"}],
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()

        status = owner.client.get(f"/api/v1/projects/{pid}/notebooks/runner-status")
        assert status.status_code == 200, status.text
        assert status.json() == {
            "backend": "jupyterhub",
            "configured": True,
            "name": "jupyterhub",
        }

        execution = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks/{item['id']}/executions",
            json={"version_id": item["version_id"], "cell_id": item["cells"][0]["id"]},
        )
        assert execution.status_code == 201, execution.text
        assert execution.json()["status"] == "running"
        assert execution.json()["runner_name"] == "jupyterhub"

        def resolved():
            response = owner.client.get(
                f"/api/v1/projects/{pid}/notebooks/{item['id']}/executions/"
                f"{execution.json()['id']}"
            )
            return response.json() if response.json()["status"] != "running" else None

        done = _wait(resolved)
    assert done["status"] == "succeeded"
    assert "ran:print('hub')" in done["output"]
    assert done["finished_at"] is not None
    assert fake.spawns == 1
    assert any(header == "token hub-token" for header in fake.auth_headers)


def test_jupyterhub_unconfigured_is_explicitly_unavailable(owner, settings):
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyterhub_api_url="",
        jupyterhub_public_url="",
        jupyterhub_token=SecretStr(""),
        jupyter_server_url="",
        jupyter_server_token=SecretStr(""),
    )
    assert jupyter_runner.get_adapter(get_settings()) is None

    project = owner.new_project()
    pid = project["id"]
    status = owner.client.get(f"/api/v1/projects/{pid}/notebooks/runner-status")
    assert status.status_code == 503
    assert status.json()["error"]["code"] == "runner_unavailable"
    assert status.json()["error"]["details"]["backend"] == "jupyterhub"

    created = owner.client.post(
        f"/api/v1/projects/{pid}/notebooks",
        json={
            "name": "Analysis",
            "cells": [{"type": "code", "content": "print('never')"}],
        },
    ).json()
    execution = owner.client.post(
        f"/api/v1/projects/{pid}/notebooks/{created['id']}/executions",
        json={"version_id": created["version_id"], "cell_id": created["cells"][0]["id"]},
    )
    assert execution.status_code == 201, execution.text
    assert execution.json()["status"] == "unavailable"
    assert execution.json()["error_code"] == "runner_unavailable"
    assert execution.json()["output"] is None


def test_jupyterhub_spawn_failure_records_unavailable(owner, settings):
    fake = FakeJupyter()
    fake.spawn_status = 503
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=True)
        project = owner.new_project()
        pid = project["id"]
        created = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks",
            json={"name": "Analysis", "cells": [{"type": "code", "content": "print(1)"}]},
        ).json()
        execution = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks/{created['id']}/executions",
            json={"version_id": created["version_id"], "cell_id": created["cells"][0]["id"]},
        )
    assert execution.status_code == 201, execution.text
    assert execution.json()["status"] == "unavailable"
    assert execution.json()["runner_job_id"] is None
    assert fake.executions == []
