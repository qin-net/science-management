"""The explicit execution seam for compiled experiment-flow jobs.

No experiment execution service is deployed in this repository. The default adapter never
runs a command and never reports a job as successful: it answers ``unavailable`` so callers
can show that the job was compiled but not submitted. When an operator configures an existing
``NOTEBOOK_RUNNER_URL`` the :class:`HttpExperimentRunner` submits the compiled
``researchos.runner.job.v1`` description to that bridge and polls it for a real answer. The
job description contains no shell command or arbitrary executable path.
"""

import json
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from researchos.config import get_settings

RUNNER_CONTRACT = "researchos.runner.job.v1"
RUNNER_UNAVAILABLE = "runner_unavailable"
MAX_RESPONSE_BYTES = 128 * 1024
MAX_LOG_CHARS = 64 * 1024
MAX_OUTPUT_CHARS = 64 * 1024

PollStatus = Literal["running", "succeeded", "failed"]


class RunnerError(Exception):
    """The bridge could not accept or answer a request; nothing was executed."""


class UnavailableRunner:
    """A Runner that is not configured. ``submit`` returns a non-success state."""

    status = "unavailable"
    code = RUNNER_UNAVAILABLE
    name = "unavailable"

    def submit(self, job: dict) -> dict:
        if job.get("contract") != RUNNER_CONTRACT:
            raise ValueError("unknown runner contract")
        return {
            "status": "unavailable",
            "code": self.code,
            "message": "no experiment runner is configured for this deployment",
            "job_contract": RUNNER_CONTRACT,
        }

    def poll(self, job_id: str) -> dict:
        return {
            "status": "unavailable",
            "code": self.code,
            "message": "no experiment runner is configured for this deployment",
        }


class HttpExperimentRunner:
    """Minimal client for the generic bridge contract (POST /jobs, GET /jobs/{id})."""

    status = "available"
    code = ""

    def __init__(self, base_url: str, token: str, name: str, timeout: float) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self.name = (name or "container-runner")[:64]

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
            raise RunnerError("experiment runner endpoint is unreachable") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RunnerError("experiment runner response is too large")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RunnerError("experiment runner response is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise RunnerError("experiment runner response is not a JSON object")
        return payload

    @staticmethod
    def _text(value: object, limit: int) -> str | None:
        if not isinstance(value, str):
            return None
        return value.replace("\x00", "")[:limit]

    def submit(self, job: dict) -> dict:
        if job.get("contract") != RUNNER_CONTRACT:
            raise ValueError("unknown runner contract")
        # The compiled job already carries kind=experiment_flow; set it explicitly so the
        # bridge never has to infer the request type from the contract alone.
        payload = self._request("POST", "/jobs", {**job, "kind": "experiment_flow"})
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip() or len(job_id) > 200:
            raise RunnerError("experiment runner did not return a usable job id")
        return {
            "status": "submitted",
            "code": "",
            "job_id": job_id.strip(),
            "backend": self.name,
        }

    def poll(self, job_id: str) -> dict:
        payload = self._request("GET", f"/jobs/{quote(job_id, safe='')}")
        status = payload.get("status")
        if status not in {"running", "succeeded", "failed"}:
            raise RunnerError("experiment runner returned an unknown status")
        error = payload.get("error")
        if not isinstance(error, str):
            error = payload.get("error_message")
        duration_ms = payload.get("duration_ms")
        return {
            "status": status,
            "logs": self._text(payload.get("logs"), MAX_LOG_CHARS) or "",
            "output": self._text(payload.get("output"), MAX_OUTPUT_CHARS),
            "error": self._text(error, 500),
            "duration_ms": duration_ms
            if isinstance(duration_ms, int) and not isinstance(duration_ms, bool)
            else None,
        }


def get_runner() -> UnavailableRunner | HttpExperimentRunner:
    """Return the configured experiment-flow backend, or the explicit unavailable default.

    Reuses the existing notebook-runner bridge settings; no new configuration field is added.
    An empty ``NOTEBOOK_RUNNER_URL`` keeps the historical behaviour.
    """

    settings = get_settings()
    url = (getattr(settings, "notebook_runner_url", "") or "").strip()
    if not url:
        return UnavailableRunner()
    token = getattr(settings, "notebook_runner_token", "")
    token_value = (
        token.get_secret_value()
        if hasattr(token, "get_secret_value")
        else str(token or "")
    )
    return HttpExperimentRunner(
        url,
        token_value,
        str(getattr(settings, "notebook_runner_name", "") or "container-runner"),
        float(getattr(settings, "notebook_runner_timeout_seconds", 15.0) or 15.0),
    )
