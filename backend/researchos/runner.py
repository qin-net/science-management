"""External notebook execution seam (LAB-08/LAB-09).

ResearchOS never executes notebook code in-process. A configured bridge in front of
JupyterHub or a container runner receives one bounded cell request and returns a job id;
this module only submits and polls that job. With no ``NOTEBOOK_RUNNER_URL`` the adapter is
absent and callers must record an explicit ``unavailable`` state.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from researchos.config import Settings

OutcomeStatus = Literal["running", "succeeded", "failed"]
MAX_RESPONSE_BYTES = 64 * 1024


class RunnerError(Exception):
    """The bridge could not accept or answer a request; nothing was executed."""


@dataclass(frozen=True)
class RunnerJob:
    project_id: uuid.UUID
    notebook_id: uuid.UUID
    version_id: uuid.UUID
    cell_id: str
    code: str
    timeout_seconds: int


@dataclass(frozen=True)
class RunnerOutcome:
    status: OutcomeStatus
    output: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    duration_ms: int | None = None


class RunnerAdapter(Protocol):
    name: str

    def submit(self, job: RunnerJob) -> str: ...

    def poll(self, job_id: str) -> RunnerOutcome: ...


class HttpRunnerAdapter:
    """Minimal client for the documented bridge contract in specs/lab-notebook-runner.md."""

    def __init__(self, base_url: str, token: str, name: str, timeout: float) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self.name = name[:64]

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(  # noqa: S310 - the URL is an operator-configured bridge
            f"{self._base}{path}",
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **({"Authorization": f"Bearer {self._token}"} if self._token else {}),
            },
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise RunnerError("runner endpoint is unreachable") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RunnerError("runner response is too large")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RunnerError("runner response is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise RunnerError("runner response is not a JSON object")
        return payload

    def submit(self, job: RunnerJob) -> str:
        payload = self._request(
            "POST",
            "/jobs",
            {
                "kind": "notebook_cell",
                "project_id": str(job.project_id),
                "notebook_id": str(job.notebook_id),
                "version_id": str(job.version_id),
                "cell_id": job.cell_id,
                "code": job.code,
                "limits": {"timeout_seconds": job.timeout_seconds},
            },
        )
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip() or len(job_id) > 200:
            raise RunnerError("runner did not return a usable job id")
        return job_id

    def poll(self, job_id: str) -> RunnerOutcome:
        payload = self._request("GET", f"/jobs/{quote(job_id, safe='')}")
        status = payload.get("status")
        if status not in {"running", "succeeded", "failed"}:
            raise RunnerError("runner returned an unknown status")
        output = payload.get("output")
        error_code = payload.get("error_code")
        error_message = payload.get("error_message")
        duration_ms = payload.get("duration_ms")
        return RunnerOutcome(
            status=status,
            output=output[:20000] if isinstance(output, str) else None,
            error_code=error_code[:64] if isinstance(error_code, str) else None,
            error_message=error_message[:500] if isinstance(error_message, str) else None,
            duration_ms=duration_ms
            if isinstance(duration_ms, int) and not isinstance(duration_ms, bool)
            else None,
        )


def get_adapter(settings: Settings) -> RunnerAdapter | None:
    """Return the configured runner backend, or None when no endpoint exists.

    ``NOTEBOOK_RUNNER_BACKEND=jupyterhub`` selects the real JupyterHub/Jupyter Server client
    (specs/jupyterhub-runner.md). The default ``bridge`` keeps the historical generic HTTP
    contract. ``JUPYTERHUB_URL`` alone is intentionally not enough: the notebook engine's
    login page does not define an execution contract, and treating it as one would fake
    isolation.
    """

    if settings.notebook_runner_backend == "jupyterhub":
        # Imported lazily so the bridge path has no websockets/httpx dependency at import
        # time and the two backends remain independent seams.
        from researchos import jupyter_runner

        return jupyter_runner.get_adapter(settings)
    if not settings.notebook_runner_url.strip():
        return None
    return HttpRunnerAdapter(
        settings.notebook_runner_url,
        settings.notebook_runner_token.get_secret_value(),
        settings.notebook_runner_name,
        settings.notebook_runner_timeout_seconds,
    )
