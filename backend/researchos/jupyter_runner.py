"""Real JupyterHub and Jupyter Server clients for the notebook runner seam (LAB-08/09).

There is no HTTP endpoint in Jupyter Server that executes code: kernels are driven through the
documented Jupyter messaging WebSocket at ``/api/kernels/{id}/channels``. This module therefore
uses ``httpx`` for the JupyterHub control plane (user lookup, spawn, server URL) and for the
Jupyter Server contents/kernel REST API, and the official ``websockets`` client for the kernel
channel. It never builds a shell command and never executes anything outside a notebook cell.
With ``NOTEBOOK_RUNNER_BACKEND=jupyterhub`` and no usable URL/token the adapter is absent and
callers record the existing explicit ``unavailable`` state.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from researchos import runner
from researchos.config import Settings

log = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 256 * 1024
MAX_NOTEBOOK_BYTES = 1 * 1024 * 1024
MAX_PENDING_JOBS = 256
MAX_QUEUED_JOBS_PER_NOTEBOOK = 32
MAX_CONCURRENT_EXECUTIONS = 8
PENDING_JOB_TTL_SECONDS = 3600.0
KERNEL_DEAD_CODE = "jupyter_kernel_dead"
INTERRUPTED_CODE = "jupyter_interrupted"
TIMEOUT_CODE = "jupyter_timeout"
EXECUTION_ERROR_CODE = "jupyter_execution_error"


class _OutputBuffer:
    """Accumulate kernel output without letting a single cell grow memory unbounded.

    The buffer stops adding characters at the configured limit and records that truncation
    happened, so ``result`` can append an explicit marker instead of silently dropping text.
    """

    def __init__(self, limit: int) -> None:
        self._limit = max(1, limit)
        self._parts: list[str] = []
        self._length = 0
        self._truncated = False

    def append(self, value: object) -> None:
        if value is None:
            return
        if isinstance(value, (list, tuple)):
            value = "".join(str(item) for item in value)
        if not isinstance(value, str):
            return
        text = runner.sanitize_text(value)
        if not text:
            return
        remaining = self._limit - self._length
        if remaining <= 0:
            self._truncated = True
            return
        if len(text) > remaining:
            self._parts.append(text[:remaining])
            self._length = self._limit
            self._truncated = True
        else:
            self._parts.append(text)
            self._length += len(text)

    def result(self) -> str | None:
        return runner.bound_output(
            "".join(self._parts), self._limit, truncated=self._truncated
        )


class JupyterError(runner.RunnerError):
    """The Jupyter control plane could not accept or answer a request."""


class JupyterUnavailable(JupyterError):
    """The service is not configured or did not become ready within the bound."""


def _header_token(token: str) -> dict[str, str]:
    # JupyterHub and Jupyter Server both document the ``token`` authorization scheme.
    return {"Authorization": f"token {token}"} if token else {}


def _bounded_json(response: httpx.Response) -> Any:
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise JupyterError("Jupyter response is too large")
    try:
        return response.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise JupyterError("Jupyter response is not valid JSON") from exc


def _clean_path(value: str, limit: int = 128) -> str:
    """Notebook paths are derived from IDs; keep them to a safe character set."""

    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value)
    cleaned = cleaned.strip(".") or "item"
    return cleaned[:limit]


class JupyterHubClient:
    """Minimal JupyterHub REST client: user lookup, spawn and server URL resolution."""

    def __init__(
        self,
        api_url: str,
        public_url: str,
        token: str,
        username: str,
        http_timeout: float,
        spawn_timeout: float,
        poll_seconds: float,
    ) -> None:
        self._api = api_url.rstrip("/")
        self._public = (public_url.strip() or self._default_public()).rstrip("/")
        self._token = token
        self._username = username
        self._deadline_seconds = spawn_timeout
        self._poll_seconds = poll_seconds
        self._headers = {"Accept": "application/json", **_header_token(token)}
        self._timeout = httpx.Timeout(http_timeout)

    def _default_public(self) -> str:
        suffix = "/hub/api"
        if self._api.endswith(suffix):
            return self._api[: -len(suffix)]
        return self._api

    def close(self) -> None:
        """Kept for symmetry; HTTP clients are scoped to each request."""

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            with httpx.Client(
                headers=self._headers, timeout=self._timeout, follow_redirects=False
            ) as client:
                return client.request(method, f"{self._api}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise JupyterUnavailable("JupyterHub is unreachable") from exc

    def user(self) -> dict | None:
        response = self._request("GET", f"/users/{quote(self._username, safe='')}")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise JupyterError(f"JupyterHub user lookup returned {response.status_code}")
        payload = _bounded_json(response)
        if not isinstance(payload, dict):
            raise JupyterError("JupyterHub user response is not an object")
        return payload

    def server_state(self) -> dict:
        """Return ``{present, ready, pending, url}`` without treating login as execution."""

        user = self.user()
        if user is None:
            return {"present": False, "ready": False, "pending": False, "url": None}
        server = user.get("server")
        if isinstance(server, str):
            return {"present": True, "ready": True, "pending": False, "url": server}
        if not isinstance(server, dict):
            return {"present": False, "ready": False, "pending": False, "url": None}
        return {
            "present": True,
            "ready": bool(server.get("ready")),
            "pending": bool(server.get("pending") or server.get("spawn_pending")),
            "url": server.get("url"),
        }

    def spawn(self) -> None:
        response = self._request("POST", f"/users/{quote(self._username, safe='')}/server")
        if response.status_code in (200, 201, 202, 409):
            return
        raise JupyterError(f"JupyterHub spawn returned {response.status_code}")

    def absolute_url(self, url: str | None) -> str | None:
        if not url:
            return None
        if url.startswith("http://") or url.startswith("https://"):
            return url.rstrip("/")
        return f"{self._public}/{url.lstrip('/')}".rstrip("/")

    def ensure_server(self) -> str:
        deadline = time.monotonic() + self._deadline_seconds
        state = self.server_state()
        if state["ready"] and state["url"]:
            return self.absolute_url(state["url"]) or ""
        if not state["present"]:
            self.spawn()
        poll = self._poll_seconds
        spawned_at = time.monotonic()
        while time.monotonic() < deadline:
            state = self.server_state()
            if state["ready"] and state["url"]:
                url = self.absolute_url(state["url"])
                if url:
                    return url
            if not state["present"] and time.monotonic() - spawned_at > poll:
                self.spawn()
                spawned_at = time.monotonic()
            time.sleep(min(poll, max(0.05, deadline - time.monotonic())))
        raise JupyterUnavailable("JupyterHub server did not become ready")


class JupyterServerClient:
    """Jupyter Server REST client for notebook contents and kernel lifecycle."""

    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float,
        kernel_name: str,
        max_output_chars: int,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._kernel_name = kernel_name
        self._max_output = max_output_chars
        self._headers = {"Accept": "application/json", **_header_token(token)}
        self._timeout_seconds = timeout
        self._timeout: httpx.Timeout = httpx.Timeout(timeout)

    def close(self) -> None:
        """Kept for symmetry; HTTP clients are scoped to each request."""

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            with httpx.Client(
                headers=self._headers, timeout=self._timeout, follow_redirects=False
            ) as client:
                return client.request(method, f"{self._base}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise JupyterUnavailable("Jupyter Server is unreachable") from exc

    def ensure_directory(self, path: str) -> None:
        parts = [part for part in path.split("/") if part][:-1]
        for index in range(1, len(parts) + 1):
            directory = "/".join(parts[:index])
            response = self._request(
                "PUT",
                f"/api/contents/{quote(directory, safe='/')}",
                json={"type": "directory"},
            )
            # Existing directories may answer 400/409 depending on the server version.
            if response.status_code not in (200, 201, 204, 400, 409):
                raise JupyterError(
                    f"Jupyter contents directory returned {response.status_code}"
                )

    def upload_notebook(self, path: str, code: str) -> None:
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {
                    "name": self._kernel_name,
                    "display_name": self._kernel_name,
                    "language": "python",
                }
            },
            "cells": [
                {
                    "cell_type": "code",
                    "metadata": {},
                    "source": [code],
                    "outputs": [],
                    "execution_count": None,
                }
            ],
        }
        body = json.dumps(notebook, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_NOTEBOOK_BYTES:
            raise JupyterError("notebook content exceeds the Jupyter upload bound")
        self.ensure_directory(path)
        response = self._request(
            "PUT",
            f"/api/contents/{quote(path, safe='/')}",
            json={"type": "notebook", "format": "json", "content": notebook},
        )
        if response.status_code not in (200, 201):
            raise JupyterError(f"Jupyter contents upload returned {response.status_code}")

    def create_kernel(self) -> str:
        response = self._request("POST", "/api/kernels", json={"name": self._kernel_name})
        if response.status_code not in (200, 201):
            raise JupyterError(f"Jupyter kernel creation returned {response.status_code}")
        payload = _bounded_json(response)
        kernel_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(kernel_id, str) or not kernel_id:
            raise JupyterError("Jupyter did not return a kernel id")
        return kernel_id

    def delete_kernel(self, kernel_id: str) -> None:
        try:
            self._request("DELETE", f"/api/kernels/{quote(kernel_id, safe='')}")
        except JupyterUnavailable:
            log.warning("Jupyter kernel cleanup could not reach the server")

    def interrupt_kernel(self, kernel_id: str) -> None:
        try:
            self._request("POST", f"/api/kernels/{quote(kernel_id, safe='')}/interrupt")
        except JupyterUnavailable:
            log.warning("Jupyter kernel interrupt could not reach the server")

    def _channel_url(self, kernel_id: str, session_id: str) -> str:
        parts = urlsplit(self._base)
        scheme = "wss" if parts.scheme == "https" else "ws"
        path = (
            f"{parts.path.rstrip('/')}/api/kernels/"
            f"{quote(kernel_id, safe='')}/channels"
        )
        query = f"session_id={quote(session_id, safe='')}"
        return urlunsplit((scheme, parts.netloc, path, query, ""))

    def execute(self, kernel_id: str, code: str, timeout: float) -> runner.RunnerOutcome:
        """Execute one code cell through the Jupyter messaging WebSocket.

        The result is always explicit: a closed channel maps to ``jupyter_kernel_dead``, a
        missing reply within the bound to ``jupyter_timeout``, and an ``aborted`` reply to
        ``jupyter_interrupted``. Partial output accumulated before any of those is retained
        (bounded, with a truncation marker) rather than discarded.
        """

        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect

        started = time.monotonic()
        session_id = uuid.uuid4().hex
        message_id = uuid.uuid4().hex
        request = {
            "header": {
                "msg_id": message_id,
                "username": "researchos",
                "session": session_id,
                "date": datetime.now(UTC).isoformat(),
                "msg_type": "execute_request",
                "version": "5.3",
            },
            "parent_header": {},
            "metadata": {},
            "content": {
                "code": code,
                "silent": False,
                "store_history": False,
                "user_expressions": {},
                "allow_stdin": False,
                "stop_on_error": True,
            },
            "buffers": [],
            "channel": "shell",
        }
        output = _OutputBuffer(self._max_output)
        error_name: str | None = None
        error_value: str | None = None
        reply_status: str | None = None
        timed_out = False
        connection_lost = False
        connected = False
        try:
            with connect(
                self._channel_url(kernel_id, session_id),
                open_timeout=min(self._timeout_seconds, timeout),
                close_timeout=5,
                additional_headers=_header_token(self._token),
                # A single oversized frame is rejected by the websocket protocol; allow up
                # to the notebook upload bound so large text is truncated by our buffer
                # instead of being misreported as a dead kernel.
                max_size=MAX_NOTEBOOK_BYTES,
            ) as socket:
                connected = True
                socket.send(json.dumps(request, ensure_ascii=False))
                deadline = time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        break
                    try:
                        raw = socket.recv(timeout=remaining)
                    except TimeoutError:
                        timed_out = True
                        break
                    except (WebSocketException, OSError):
                        # The kernel or the channel died after the request was sent.
                        connection_lost = True
                        break
                    except Exception:  # noqa: BLE001 - odd transport frame; treat as death
                        log.warning("unexpected Jupyter channel read failure")
                        connection_lost = True
                        break
                    if isinstance(raw, (bytes, bytearray)):
                        # Binary frames are legal websocket traffic; decode leniently so a
                        # non-UTF-8 byte cannot crash the runner.
                        raw = bytes(raw).decode("utf-8", "replace")
                    try:
                        message = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(message, dict):
                        continue
                    kind = message.get("msg_type") or (message.get("header") or {}).get(
                        "msg_type"
                    )
                    content = message.get("content")
                    if not isinstance(content, dict):
                        content = {}
                    if kind == "stream":
                        output.append(content.get("text"))
                    elif kind in {"execute_result", "display_data"}:
                        data = content.get("data")
                        if not isinstance(data, dict):
                            data = {}
                        text = data.get("text/plain")
                        if isinstance(text, str):
                            output.append(text + ("" if text.endswith("\n") else "\n"))
                        elif isinstance(text, list):
                            output.append("".join(str(part) for part in text) + "\n")
                    elif kind == "error":
                        raw_name = content.get("ename")
                        error_name = runner.sanitize_text(
                            raw_name if isinstance(raw_name, str) else "jupyter_error"
                        )[:64] or "jupyter_error"
                        raw_value = content.get("evalue")
                        error_value = runner.sanitize_text(
                            raw_value if isinstance(raw_value, str) else ""
                        )[:500]
                    elif kind == "execute_reply":
                        raw_status = content.get("status")
                        reply_status = (
                            runner.sanitize_text(raw_status)
                            if isinstance(raw_status, str)
                            else ""
                        )
                        break
        except (OSError, WebSocketException) as exc:
            if not connected:
                # Handshake/auth failures happen before execution; nothing was run.
                raise JupyterError("Jupyter kernel channel failed") from exc
            connection_lost = True
        except Exception as exc:  # noqa: BLE001 - never leak credentials or tracebacks
            if not connected:
                raise JupyterError("Jupyter kernel channel failed") from exc
            log.warning("unexpected Jupyter channel failure: %s", type(exc).__name__)
            connection_lost = True

        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        partial = output.result()
        if timed_out:
            self.interrupt_kernel(kernel_id)
            return runner.RunnerOutcome(
                status="failed",
                output=partial,
                error_code=TIMEOUT_CODE,
                error_message="the kernel did not finish within the execution bound",
                duration_ms=duration_ms,
            )
        if error_name is not None:
            return runner.RunnerOutcome(
                status="failed",
                output=partial,
                error_code=error_name,
                error_message=error_value,
                duration_ms=duration_ms,
            )
        if reply_status == "ok":
            return runner.RunnerOutcome(
                status="succeeded", output=partial, duration_ms=duration_ms
            )
        if reply_status == "aborted":
            return runner.RunnerOutcome(
                status="failed",
                output=partial,
                error_code=INTERRUPTED_CODE,
                error_message="the kernel execution was interrupted before completion",
                duration_ms=duration_ms,
            )
        if connection_lost or reply_status is None or reply_status == "dead":
            return runner.RunnerOutcome(
                status="failed",
                output=partial,
                error_code=KERNEL_DEAD_CODE,
                error_message=(
                    "the kernel channel closed before returning an execution reply"
                    if connection_lost
                    else "the kernel returned no execution reply"
                ),
                duration_ms=duration_ms,
            )
        return runner.RunnerOutcome(
            status="failed",
            output=partial,
            error_code=EXECUTION_ERROR_CODE,
            error_message=f"the kernel returned status {reply_status or 'unknown'}"[:500],
            duration_ms=duration_ms,
        )


@dataclass
class _PendingJob:
    event: threading.Event
    outcome: runner.RunnerOutcome | None = None
    created_at: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def complete(self, outcome: runner.RunnerOutcome) -> None:
        """Publish exactly one outcome; later/losing writers are ignored."""

        with self._lock:
            if self.event.is_set():
                return
            self.outcome = outcome
            self.event.set()


class _Registry:
    """Bounded, thread-safe map of in-flight Jupyter jobs.

    Only completed jobs are evicted. Running jobs are never silently dropped, because doing
    so would turn a legitimate poll into an ``unknown job`` error while the kernel still runs.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, _PendingJob] = {}

    def add(self, job_id: str, pending: _PendingJob) -> bool:
        with self._lock:
            self._prune_locked()
            if len(self._jobs) >= MAX_PENDING_JOBS:
                return False
            self._jobs[job_id] = pending
            return True

    def discard(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def get(self, job_id: str) -> _PendingJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _prune_locked(self) -> None:
        cutoff = time.monotonic() - PENDING_JOB_TTL_SECONDS
        for key in [
            key
            for key, pending in self._jobs.items()
            if pending.event.is_set() and pending.created_at < cutoff
        ]:
            self._jobs.pop(key, None)


class _KeyedSerialExecutor:
    """Run tasks for the same key one at a time, in submission (FIFO) order.

    Notebook cells that share a notebook/version must not interleave: even though each job
    gets a fresh kernel, overlapping submissions would make completion order non-deterministic
    and could exceed the bounded concurrency the operator sized for. Different notebooks keep
    independent workers and still run in parallel.
    """

    def __init__(self, max_queued: int = MAX_QUEUED_JOBS_PER_NOTEBOOK) -> None:
        self._lock = threading.Lock()
        self._queues: dict[object, deque[Callable[[], None]]] = {}
        self._workers: dict[object, threading.Thread] = {}
        self._max_queued = max_queued

    def submit(self, key: object, task: Callable[[], None]) -> bool:
        with self._lock:
            queue = self._queues.setdefault(key, deque())
            if len(queue) >= self._max_queued:
                return False
            queue.append(task)
            worker = self._workers.get(key)
            if worker is None or not worker.is_alive():
                worker = threading.Thread(
                    target=self._drain,
                    args=(key,),
                    name=f"jupyter-serial-{str(key)[-8:]}",
                    daemon=True,
                )
                self._workers[key] = worker
                worker.start()
            return True

    def _drain(self, key: object) -> None:
        while True:
            with self._lock:
                queue = self._queues.get(key)
                if not queue:
                    self._queues.pop(key, None)
                    self._workers.pop(key, None)
                    return
                task = queue.popleft()
            try:
                task()
            except Exception:  # noqa: BLE001 - a broken task must not kill the worker
                log.exception("notebook execution task failed")


_REGISTRY = _Registry()
_EXECUTOR = _KeyedSerialExecutor()
# Independent notebooks may execute in parallel, but the whole API process keeps a bounded
# number of live kernel sessions so a burst of submissions cannot exhaust the host.
_EXECUTION_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_EXECUTIONS)


def _notebook_path(settings: Settings, job: runner.RunnerJob) -> str:
    parts = [
        _clean_path(settings.jupyter_notebook_dir, 64),
        _clean_path(str(job.project_id), 64),
        _clean_path(str(job.notebook_id), 64),
        f"v{_clean_path(str(job.version_id), 64)}",
        f"{_clean_path(job.cell_id, 64)}.ipynb",
    ]
    return "/".join(parts)


class JupyterRunnerAdapter:
    """RunnerAdapter that spawns a JupyterHub server and executes one notebook cell."""

    name = "jupyterhub"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._hub: JupyterHubClient | None = None
        if not settings.jupyter_server_url.strip():
            self._hub = JupyterHubClient(
                settings.jupyterhub_api_url,
                settings.jupyterhub_public_url,
                settings.jupyterhub_token.get_secret_value(),
                settings.jupyterhub_username,
                settings.jupyter_http_timeout_seconds,
                settings.jupyter_spawn_timeout_seconds,
                settings.jupyter_spawn_poll_seconds,
            )

    def _server_token(self) -> str:
        direct = self._settings.jupyter_server_token.get_secret_value()
        return direct or self._settings.jupyterhub_token.get_secret_value()

    def _server_base(self) -> str:
        direct = self._settings.jupyter_server_url.strip()
        if direct:
            return direct.rstrip("/")
        assert self._hub is not None
        return self._hub.ensure_server()

    def _server(self, base_url: str) -> JupyterServerClient:
        return JupyterServerClient(
            base_url,
            self._server_token(),
            self._settings.jupyter_http_timeout_seconds,
            self._settings.jupyter_kernel_name,
            self._settings.jupyter_max_output_chars,
        )

    def submit(self, job: runner.RunnerJob) -> str:
        try:
            base_url = self._server_base()
            server = self._server(base_url)
            server.upload_notebook(_notebook_path(self._settings, job), job.code)
            kernel_id = server.create_kernel()
        except JupyterError as exc:
            raise runner.RunnerError(str(exc)) from exc

        job_id = f"jupyter-{uuid.uuid4().hex}"
        timeout = max(
            1,
            min(
                float(job.timeout_seconds),
                self._settings.jupyter_execution_timeout_seconds,
            ),
        )
        pending = _PendingJob(event=threading.Event(), created_at=time.monotonic())
        if not _REGISTRY.add(job_id, pending):
            server.delete_kernel(kernel_id)
            server.close()
            raise runner.RunnerError("too many Jupyter jobs are in flight")

        def run() -> None:
            outcome: runner.RunnerOutcome | None = None
            with _EXECUTION_SLOTS:
                try:
                    outcome = server.execute(kernel_id, job.code, timeout)
                except JupyterError as exc:
                    outcome = runner.RunnerOutcome(
                        status="failed",
                        error_code=EXECUTION_ERROR_CODE,
                        error_message=str(exc)[:500],
                    )
                except Exception:  # noqa: BLE001 - never leak credentials or tracebacks to the API
                    log.exception("unexpected Jupyter execution failure")
                    outcome = runner.RunnerOutcome(
                        status="failed",
                        error_code=EXECUTION_ERROR_CODE,
                        error_message="the kernel channel failed unexpectedly",
                    )
                finally:
                    try:
                        server.delete_kernel(kernel_id)
                    finally:
                        server.close()
            pending.complete(
                outcome
                or runner.RunnerOutcome(
                    status="failed",
                    error_code=EXECUTION_ERROR_CODE,
                    error_message="the Jupyter job produced no result",
                )
            )

        key = (str(job.project_id), str(job.notebook_id))
        if not _EXECUTOR.submit(key, run):
            _REGISTRY.discard(job_id)
            server.delete_kernel(kernel_id)
            server.close()
            raise runner.RunnerError("too many queued executions for this notebook")
        return job_id

    def poll(self, job_id: str) -> runner.RunnerOutcome:
        """Idempotent read of a job's outcome.

        Polling a terminal job repeatedly returns the same outcome; a poll that arrives
        while the kernel is still running reports ``running`` and changes nothing. An
        unknown id (for example after a process restart) raises instead of inventing success.
        """

        pending = _REGISTRY.get(job_id)
        if pending is None:
            raise runner.RunnerError("unknown Jupyter job")
        if not pending.event.is_set():
            return runner.RunnerOutcome(status="running")
        return pending.outcome or runner.RunnerOutcome(
            status="failed",
            error_code=EXECUTION_ERROR_CODE,
            error_message="the Jupyter job produced no result",
        )


def configured(settings: Settings) -> bool:
    if settings.notebook_runner_backend != "jupyterhub":
        return False
    has_server = bool(settings.jupyter_server_url.strip())
    has_hub = bool(settings.jupyterhub_api_url.strip())
    if not (has_server or has_hub):
        return False
    # A Hub session without a token cannot be administered; do not pretend it is a runner.
    if has_hub and not has_server and not settings.jupyterhub_token.get_secret_value():
        return False
    return True


def get_adapter(settings: Settings) -> JupyterRunnerAdapter | None:
    return JupyterRunnerAdapter(settings) if configured(settings) else None
