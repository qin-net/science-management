"""Client for the external PaperAgent autonomous-research service.

PaperAgent is deployed separately, pinned to one upstream commit. It is **not** vendored in
this repository and its upstream project has no LICENSE file; the project owner has authorized
using it as an external service only. See ``specs/paperagent-integration.md``.

The client never fabricates work, task state, files or paper text. Every value returned here
comes from an actual HTTP/WebSocket response. Credentials are read from Settings, never logged,
and never included in raised errors.

Pinned upstream commit: ``275ef880dcd9da68d0e10afca629cadbed3219c8``.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

try:  # websockets is pulled in by uvicorn[standard]; the import is explicit by design.
    from websockets.exceptions import ConnectionClosed, WebSocketException
    from websockets.sync.client import connect as websocket_connect
except ImportError:  # pragma: no cover - deployment dependency check
    # Optional dependency fallback: the import name is rebound when websockets is absent.
    websocket_connect = None  # type: ignore[assignment]

    class WebSocketException(Exception):  # type: ignore[no-redef]
        pass

    class ConnectionClosed(WebSocketException):  # type: ignore[no-redef]
        pass


from researchos.config import Settings

UPSTREAM_COMMIT = "275ef880dcd9da68d0e10afca629cadbed3219c8"
OUTPUT_MODES = ("markdown", "word", "latex")
DEFAULT_TIMEOUT = 30.0
MAX_ERROR_BODY = 4096
MAX_ERROR_DETAIL = 500
MAX_EVENT_BYTES = 8 * 1024 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PaperAgentError(Exception):
    """A real upstream or transport failure. ``code`` is surfaced by the API unchanged."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        upstream_status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.upstream_status = upstream_status
        self.details = details or {}


def _secret(value) -> str:
    try:
        return value.get_secret_value().strip()
    except AttributeError:
        return str(value or "").strip()


def configured(settings: Settings) -> bool:
    """True only when a base URL and a token or email/password pair are present."""
    base = settings.paperagent_base_url.strip()
    has_token = bool(_secret(settings.paperagent_token))
    has_password = bool(settings.paperagent_email.strip() and _secret(settings.paperagent_password))
    return bool(base and (has_token or has_password))


def credentials_configured(settings: Settings) -> bool:
    return bool(
        _secret(settings.paperagent_token)
        or (settings.paperagent_email.strip() and _secret(settings.paperagent_password))
    )


def _clean_detail(value: Any) -> str:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = _CONTROL.sub(" ", str(value or "")).strip()
    return text[:MAX_ERROR_DETAIL]


def _parse_detail(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (UnicodeDecodeError, ValueError):
        return _CONTROL.sub(" ", body.decode("utf-8", "replace")).strip()[:MAX_ERROR_DETAIL]
    if isinstance(payload, dict):
        return _clean_detail(payload.get("detail") or payload.get("message") or payload)
    return _clean_detail(payload)


def _read_bounded(response: httpx.Response, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > limit:
            raise PaperAgentError(
                "paperagent_response_too_large",
                f"PaperAgent response exceeds {limit} bytes",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _ws_url(base_url: str, work_id: str) -> str:
    parts = urlsplit(base_url.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"
    prefix = parts.path.rstrip("/")
    path = f"{prefix}/api/chat/ws/{quote(work_id, safe='')}"
    return urlunsplit((scheme, parts.netloc, path, "", ""))


class PaperAgentClient:
    """Synchronous client. API routes call it from FastAPI's thread pool."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.paperagent_base_url.rstrip("/")
        self.timeout = float(settings.paperagent_timeout_seconds or DEFAULT_TIMEOUT)
        self._token: str | None = None

    # --- transport -------------------------------------------------------------------

    def _http(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
            follow_redirects=False,
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._ensure_token()}"}

    def _error(
        self, response: httpx.Response, *, path: str, body: bytes | None = None
    ) -> PaperAgentError:
        if body is None:
            try:
                body = response.read()
            except Exception:  # a streamed or closed response has no readable body
                body = b""
        detail = _parse_detail(body[:MAX_ERROR_BODY]) if body else ""
        status = response.status_code
        if status == 422 and path.endswith("/research-setup"):
            return PaperAgentError(
                "paperagent_setup_rejected",
                detail or "PaperAgent rejected the research setup",
                upstream_status=status,
                details={"upstream_status": status},
            )
        if path == "/api/works" and status in (400, 403, 404):
            code = {
                400: "paperagent_work_rejected",
                403: "paperagent_template_forbidden",
                404: "paperagent_template_not_found",
            }[status]
            return PaperAgentError(
                code,
                detail or f"PaperAgent returned HTTP {status}",
                upstream_status=status,
                details={"upstream_status": status},
            )
        if status in (401, 403):
            return PaperAgentError(
                "paperagent_auth_failed",
                "PaperAgent rejected the configured credentials",
                upstream_status=status,
                details={"upstream_status": status},
            )
        if status == 409 and path.endswith("/attachment"):
            return PaperAgentError(
                "paperagent_attachment_exists",
                detail or "an attachment with this filename already exists",
                upstream_status=status,
            )
        return PaperAgentError(
            "paperagent_http_error",
            detail or f"PaperAgent returned HTTP {status}",
            upstream_status=status,
            details={"upstream_status": status, "path": path},
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}))
        if auth:
            headers.update(self._auth_headers())
        try:
            with self._http() as client:
                response = client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise PaperAgentError(
                "paperagent_unreachable", "PaperAgent service is unreachable"
            ) from exc
        if not response.is_success:
            raise self._error(response, path=path)
        return response

    def _stream(self, path: str, *, max_bytes: int, allow_missing: bool = False) -> bytes:
        headers = self._auth_headers()
        try:
            with self._http() as client:
                with client.stream("GET", path, headers=headers) as response:
                    if allow_missing and response.status_code == 404:
                        raise PaperAgentError(
                            "paperagent_output_not_found",
                            "PaperAgent has no file at this path",
                            upstream_status=404,
                        )
                    if not response.is_success:
                        raise self._error(response, path=path)
                    declared = response.headers.get("content-length", "")
                    if declared.isascii() and declared.isdecimal() and int(declared) > max_bytes:
                        raise PaperAgentError(
                            "paperagent_response_too_large",
                            f"PaperAgent file exceeds {max_bytes} bytes",
                        )
                    return _read_bounded(response, max_bytes)
        except httpx.HTTPError as exc:
            raise PaperAgentError(
                "paperagent_unreachable", "PaperAgent service is unreachable"
            ) from exc

    # --- auth ------------------------------------------------------------------------

    def _login(self) -> None:
        email = self.settings.paperagent_email.strip()
        password = _secret(self.settings.paperagent_password)
        if not (email and password):
            raise PaperAgentError(
                "paperagent_auth_failed", "PaperAgent email and password are not configured"
            )
        response = self._request(
            "POST",
            "/auth/login",
            auth=False,
            json={"email": email, "password": password},
        )
        try:
            payload = response.json()
            token = payload.get("access_token")
        except (ValueError, AttributeError) as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent login response was not valid JSON"
            ) from exc
        if not isinstance(token, str) or not token:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent login did not return an access token"
            )
        self._token = token

    def _register(self) -> None:
        email = self.settings.paperagent_email.strip()
        password = _secret(self.settings.paperagent_password)
        try:
            self._request(
                "POST",
                "/auth/register",
                auth=False,
                json={
                    "email": email,
                    "password": password,
                    "username": self.settings.paperagent_username.strip() or "ResearchOS",
                },
            )
        except PaperAgentError as exc:
            # A concurrent or prior registration already created the account. Login below
            # decides whether the configured password is actually usable.
            if exc.code in {"paperagent_http_error", "paperagent_auth_failed"}:
                return
            raise

    def _ensure_token(self) -> str:
        if self._token:
            return self._token
        token = _secret(self.settings.paperagent_token)
        if token:
            self._token = token
            return token
        try:
            self._login()
        except PaperAgentError as exc:
            if exc.code == "paperagent_auth_failed" and self.settings.paperagent_auto_register:
                self._register()
                self._login()
            else:
                raise
        assert self._token
        return self._token

    def health(self) -> bool:
        """A best-effort probe. Never raises; an unavailable service returns False."""
        try:
            response = self._request("GET", "/health", auth=False)
        except PaperAgentError:
            return False
        return response.status_code == 200

    # --- works, attachments, messages -------------------------------------------------

    def create_work(
        self,
        title: str,
        description: str = "",
        *,
        template_id: int | None = None,
        output_mode: str = "markdown",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title[:200],
            "description": description[:20000],
            "output_mode": output_mode,
        }
        if template_id is not None:
            body["template_id"] = template_id
        response = self._request("POST", "/api/works", json=body)
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent work response was not valid JSON"
            ) from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("work_id"), str):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent work response has no work_id"
            )
        return payload

    def research_setup(self, work_id: str, setup: dict[str, Any]) -> dict[str, Any]:
        """Apply entry configuration before the first research turn.

        Upstream only accepts this while the work has no graph checkpoint; callers must send
        it after ``create_work`` and before ``send_problem``.
        """
        response = self._request(
            "PUT",
            f"/api/workspace/{quote(work_id, safe='')}/research-setup",
            json=setup,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error",
                "PaperAgent research setup response was not valid JSON",
            ) from exc
        if not isinstance(payload, dict):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent research setup was not an object"
            )
        return payload

    def templates(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return self._template_list("/templates", limit=limit)

    def public_templates(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return self._template_list("/templates/public", limit=limit)

    def _template_list(self, path: str, *, limit: int) -> list[dict[str, Any]]:
        response = self._request(
            "GET", path, params={"skip": 0, "limit": max(1, min(limit, 100))}
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent template list was not valid JSON"
            ) from exc
        if not isinstance(payload, list):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent template list was not an array"
            )
        return [item for item in payload if isinstance(item, dict)]

    def experiments(self, work_id: str) -> dict[str, Any]:
        response = self._request(
            "GET", f"/api/workspace/{quote(work_id, safe='')}/experiments"
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent experiments response was not valid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent experiments response was not an object"
            )
        return payload

    def upload_attachment(
        self,
        work_id: str,
        filename: str,
        content: bytes,
        mime_type: str = "application/octet-stream",
    ) -> dict[str, Any]:
        response = self._request(
            "POST",
            f"/api/works/{quote(work_id, safe='')}/attachment",
            files={"file": (filename, content, mime_type)},
        )
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def send_problem(self, work_id: str, problem: str) -> None:
        """Submit the research question over the upstream WebSocket and confirm receipt.

        Upstream has no HTTP endpoint that starts a task; ``/api/chat/work/{id}/items`` only
        resolves evidence references. A short read after sending catches command validation
        errors. A read timeout means the command was accepted and the task runs server-side.
        """
        if websocket_connect is None:
            raise PaperAgentError(
                "paperagent_protocol_error", "the websockets client package is not installed"
            )
        token = self._ensure_token()
        uri = _ws_url(self.base_url, work_id)
        try:
            with websocket_connect(
                uri,
                open_timeout=self.timeout,
                close_timeout=min(self.timeout, 10.0),
                max_size=MAX_EVENT_BYTES,
            ) as socket:
                socket.send(json.dumps({"token": token}))
                auth = _receive_json(socket, self.timeout)
                if auth.get("type") == "error":
                    raise PaperAgentError(
                        "paperagent_auth_failed",
                        _clean_detail(auth.get("message")) or "PaperAgent rejected the token",
                    )
                socket.send(
                    json.dumps({"problem": problem[:20000], "action": "auto", "request_id": None})
                )
                deadline = time.monotonic() + float(
                    self.settings.paperagent_message_timeout_seconds
                )
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    try:
                        message = _receive_json(socket, remaining)
                    except TimeoutError:
                        return
                    if message.get("type") == "error":
                        raise PaperAgentError(
                            "paperagent_message_rejected",
                            _clean_detail(message.get("message"))
                            or "PaperAgent rejected the message",
                        )
                    # Any real event means the command passed validation and was reserved.
                    return
        except PaperAgentError:
            raise
        except (OSError, TimeoutError, WebSocketException) as exc:
            raise PaperAgentError(
                "paperagent_unreachable", "PaperAgent WebSocket is unreachable"
            ) from exc

    # --- observation -----------------------------------------------------------------

    def task_status(self, work_id: str) -> dict[str, Any]:
        response = self._request("GET", f"/api/chat/work/{quote(work_id, safe='')}/task-status")
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent task status was not valid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent task status was not an object"
            )
        return payload

    def poll_started(self, work_id: str) -> dict[str, Any]:
        """Boundedly wait for the submitted message to be visible as a task."""
        attempts = max(1, int(self.settings.paperagent_poll_max_attempts))
        interval = max(0.0, float(self.settings.paperagent_poll_interval_seconds))
        last: dict[str, Any] = {}
        for attempt in range(attempts):
            last = self.task_status(work_id)
            status = last.get("status")
            if status in {"pending", "running", "completed", "failed", "cancelled"}:
                return last
            if attempt + 1 < attempts and interval:
                time.sleep(interval)
        raise PaperAgentError(
            "paperagent_task_not_started",
            "PaperAgent accepted the message but no task became visible within the poll bound",
            details={"attempts": attempts, "last_status": last.get("status")},
        )

    def research(self, work_id: str) -> dict[str, Any]:
        response = self._request("GET", f"/api/chat/work/{quote(work_id, safe='')}/research")
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def pause(self, work_id: str) -> dict[str, Any]:
        response = self._request("POST", f"/api/chat/work/{quote(work_id, safe='')}/pause")
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def attachments(self, work_id: str) -> dict[str, Any]:
        response = self._request("GET", f"/api/works/{quote(work_id, safe='')}/attachments")
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def list_files(self, work_id: str) -> list[dict[str, Any]]:
        response = self._request("GET", f"/api/workspace/{quote(work_id, safe='')}/files")
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent file list was not valid JSON"
            ) from exc
        return _flatten_files(payload)

    def download(self, work_id: str, path: str, max_bytes: int) -> bytes:
        target = "/api/workspace/{}/download/{}".format(
            quote(work_id, safe=""), quote(path, safe="/")
        )
        return self._stream(target, max_bytes=max_bytes, allow_missing=True)

    def paper(self, work_id: str) -> dict[str, Any]:
        response = self._request("GET", f"/api/workspace/{quote(work_id, safe='')}/paper")
        try:
            payload = response.json()
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def history(self, work_id: str, *, max_bytes: int = 4 * 1024 * 1024) -> dict[str, Any]:
        """Return the upstream chat history so the UI can show the agent's actual reply.

        The history is bounded because a long autonomous run can accumulate many tool items.
        Only the caller-selected final assistant text is exposed by the API; nothing is stored.
        """
        target = f"/api/chat/work/{quote(work_id, safe='')}/history"
        raw = self._stream(target, max_bytes=max_bytes)
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent history was not valid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise PaperAgentError(
                "paperagent_protocol_error", "PaperAgent history was not an object"
            )
        return payload

    def export(self, work_id: str, max_bytes: int) -> bytes:
        target = f"/api/workspace/{quote(work_id, safe='')}/export"
        return self._stream(target, max_bytes=max_bytes)


def _flatten_files(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = []
        for category, items in payload.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict):
                    rows.append({**item, "category": item.get("category") or category})
    else:
        return []
    result: list[dict[str, Any]] = []
    for item in rows:
        path = item.get("path")
        if not isinstance(path, str) or not path:
            continue
        result.append(
            {
                "path": path,
                "name": str(item.get("name") or path.rsplit("/", 1)[-1]),
                "size_bytes": int(item.get("size_bytes", item.get("size", 0)) or 0),
                "modified": item.get("modified"),
                "category": str(item.get("category") or "outputs"),
            }
        )
    return result


def _receive_json(socket, timeout: float) -> dict[str, Any]:
    try:
        raw = socket.recv(timeout=timeout)
    except TimeoutError:
        raise
    except ConnectionClosed:
        raise TimeoutError from None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise PaperAgentError(
            "paperagent_protocol_error", "PaperAgent WebSocket message was not JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise PaperAgentError(
            "paperagent_protocol_error", "PaperAgent WebSocket message was not an object"
        )
    return payload
