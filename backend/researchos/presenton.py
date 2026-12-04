"""Presenton self-hosted HTTP client (MEET-03/AUDIT-04).

Presenton exposes an asynchronous generation API: submit slide content, poll the presentation
status and download the editable PPTX. The documented paths differ between releases, so the
paths and the API version are settings; the defaults follow the v3 self-hosted API
(``/api/v1/presentation/...``). This client never reports success unless it downloaded a real
``PK`` zip archive, and it refuses download URLs that leave the configured origin.
"""

from __future__ import annotations

import time
from urllib.parse import urljoin, urlsplit

import httpx

from researchos.config import Settings

MAX_JSON_BYTES = 256 * 1024
COMPLETED = {"completed", "complete", "succeeded", "success", "done", "ready"}
FAILED = {"failed", "error", "cancelled", "canceled"}


class PresentonError(Exception):
    """A refusal or upstream failure; the caller must not store an artifact."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class PresentonClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        generate_path: str,
        status_path: str,
        download_path: str,
        timeout: float,
        max_download_bytes: int,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._headers = {"Accept": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"
        self._generate_path = generate_path
        self._status_path = status_path
        self._download_path = download_path
        self._max_download = max_download_bytes
        self._client = httpx.Client(
            headers=self._headers,
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
        )

    def __enter__(self) -> PresentonClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def _url(self, path: str) -> str:
        return f"{self._base}/{path.lstrip('/')}"

    def _check(self, response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise PresentonError(
                "presenton_auth_failed", "Presenton rejected the API credentials"
            )
        if response.status_code >= 500:
            raise PresentonError(
                "presenton_upstream_error",
                f"Presenton returned {response.status_code}",
                retryable=True,
            )
        if response.status_code >= 400:
            raise PresentonError(
                "presenton_request_failed",
                f"Presenton returned {response.status_code}",
            )

    def _json(self, response: httpx.Response) -> dict:
        if len(response.content) > MAX_JSON_BYTES:
            raise PresentonError("presenton_response_too_large", "Presenton response is too large")
        try:
            payload = response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise PresentonError(
                "presenton_invalid_response", "Presenton did not return JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise PresentonError("presenton_invalid_response", "Presenton returned no object")
        return payload

    @staticmethod
    def _presentation_id(payload: dict) -> str | None:
        for container in (payload, payload.get("data"), payload.get("presentation")):
            if not isinstance(container, dict):
                continue
            for key in ("presentation_id", "id", "job_id"):
                value = container.get(key)
                if isinstance(value, str) and value.strip():
                    return value[:200]
        return None

    def generate(
        self,
        content: str,
        *,
        n_slides: int,
        language: str,
        template: str,
    ) -> str:
        try:
            response = self._client.post(
                self._url(self._generate_path),
                json={
                    "content": content,
                    "n_slides": n_slides,
                    "language": language,
                    "template": template,
                    "export_as": "pptx",
                },
            )
        except httpx.HTTPError as exc:
            raise PresentonError(
                "presenton_unavailable", "Presenton is unreachable", retryable=True
            ) from exc
        self._check(response)
        presentation_id = self._presentation_id(self._json(response))
        if presentation_id is None:
            raise PresentonError(
                "presenton_invalid_response", "Presenton did not return a presentation id"
            )
        return presentation_id

    def status(self, presentation_id: str) -> dict:
        path = self._status_path.format(presentation_id=presentation_id)
        try:
            response = self._client.get(self._url(path))
        except httpx.HTTPError as exc:
            raise PresentonError(
                "presenton_unavailable", "Presenton is unreachable", retryable=True
            ) from exc
        self._check(response)
        return self._json(response)

    @staticmethod
    def _state(payload: dict) -> tuple[str, str | None]:
        for container in (payload, payload.get("data"), payload.get("presentation")):
            if not isinstance(container, dict):
                continue
            raw = container.get("status") or container.get("state")
            download = (
                container.get("download_url")
                or container.get("pptx_url")
                or container.get("file_url")
            )
            if isinstance(raw, str) and raw.strip():
                return raw.strip().lower(), download if isinstance(download, str) else None
            if isinstance(download, str) and download.strip():
                return "completed", download
        return "unknown", None

    def _download_target(self, presentation_id: str, download_url: str | None) -> str:
        if not download_url:
            return self._url(
                self._download_path.format(presentation_id=presentation_id)
            )
        base = urlsplit(self._base)
        target = urlsplit(download_url)
        if target.scheme or target.netloc:
            if (target.scheme, target.netloc) != (base.scheme, base.netloc):
                raise PresentonError(
                    "presenton_invalid_download_url",
                    "Presenton returned a download URL outside the configured origin",
                )
            return download_url
        if download_url.startswith("/"):
            return self._url(download_url)
        return urljoin(f"{self._base}/", download_url)

    def download(self, presentation_id: str, download_url: str | None = None) -> bytes:
        target = self._download_target(presentation_id, download_url)
        try:
            response = self._client.get(target)
        except httpx.HTTPError as exc:
            raise PresentonError(
                "presenton_unavailable", "Presenton download is unreachable", retryable=True
            ) from exc
        self._check(response)
        if len(response.content) > self._max_download:
            raise PresentonError(
                "presenton_download_too_large", "the generated PPTX exceeds the size bound"
            )
        if not response.content.startswith(b"PK\x03\x04"):
            raise PresentonError(
                "presenton_invalid_pptx", "Presenton did not return an editable PPTX archive"
            )
        return response.content

    def generate_and_wait(
        self,
        content: str,
        *,
        n_slides: int,
        language: str,
        template: str,
        poll_seconds: float,
        max_wait_seconds: float,
        max_retries: int,
    ) -> tuple[str, bytes]:
        presentation_id = self.generate(
            content, n_slides=n_slides, language=language, template=template
        )
        deadline = time.monotonic() + max_wait_seconds
        transient = 0
        download_url: str | None = None
        while time.monotonic() < deadline:
            try:
                state, download_url = self._state(self.status(presentation_id))
            except PresentonError as exc:
                if not exc.retryable:
                    raise
                transient += 1
                if transient > max_retries:
                    raise PresentonError(
                        "presenton_unavailable",
                        "Presenton did not answer the status request after retries",
                    ) from exc
                state = "pending"
            if state in COMPLETED:
                return presentation_id, self.download(presentation_id, download_url)
            if state in FAILED:
                raise PresentonError(
                    "presenton_generation_failed", "Presenton reported a failed generation"
                )
            time.sleep(min(poll_seconds, max(0.05, deadline - time.monotonic())))
        raise PresentonError(
            "presenton_timeout", "Presenton did not finish within the polling bound"
        )


def configured(settings: Settings) -> bool:
    return bool(settings.presenton_base_url.strip())


def client(settings: Settings) -> PresentonClient | None:
    if not configured(settings):
        return None
    return PresentonClient(
        settings.presenton_base_url,
        settings.presenton_api_key.get_secret_value(),
        generate_path=settings.presenton_generate_path,
        status_path=settings.presenton_status_path,
        download_path=settings.presenton_download_path,
        timeout=settings.presenton_timeout_seconds,
        max_download_bytes=settings.presenton_max_download_bytes,
    )
