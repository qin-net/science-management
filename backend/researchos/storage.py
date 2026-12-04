"""Private file storage. Keys are derived from IDs only, never from user-supplied filenames.
Each version owns its key, so concurrent uploads or deletes of equal bytes cannot collide."""

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from researchos import storage_s3
from researchos.config import get_settings
from researchos.errors import ApiError

PDF_MAGIC = b"%PDF-"
CHUNK_SIZE = 256 * 1024
_SINGLE_RANGE = re.compile(r"bytes=(\d{0,20})-(\d{0,20})", re.ASCII)


def uses_s3() -> bool:
    return get_settings().storage_backend == "s3"


def _root() -> Path:
    root = get_settings().storage_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def storage_key(workspace_id: uuid.UUID, project_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"ws/{workspace_id}/pr/{project_id}/{version_id}.pdf"


def clean_filename(raw: str | None) -> str:
    """Reduce a client filename to a display name. It is never used in a path."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[-255:] or "upload.pdf"


def resolve(key: str) -> Path:
    root = get_settings().storage_dir.resolve()
    path = (root / key).resolve()
    if root not in path.parents:
        raise ApiError(400, "invalid_storage_key", "storage key escapes the data directory")
    return path


def temp_dir() -> Path:
    """Scratch space on the same volume and with the same access as stored papers."""
    path = _root() / "tmp"
    path.mkdir(exist_ok=True)
    return path


class IncomingFile:
    """An upload being spooled to a temp file inside storage, so the final rename is atomic."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._digest = hashlib.sha256()
        self._head = b""
        self.path = temp_dir() / f"{uuid.uuid4()}.part"
        self._fh = self.path.open("wb")

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.max_bytes:
            raise ApiError(
                413, "file_too_large", f"file exceeds {self.max_bytes // (1024 * 1024)} MB"
            )
        if len(self._head) < len(PDF_MAGIC):
            self._head += chunk[: len(PDF_MAGIC) - len(self._head)]
        self._digest.update(chunk)
        self._fh.write(chunk)

    def finish(self) -> str:
        """Validate and sync the spooled bytes; returns their sha256."""
        self._fh.flush()
        os.fsync(self._fh.fileno())
        self._fh.close()
        if self.size == 0:
            raise ApiError(415, "not_a_pdf", "uploaded file is empty")
        if self._head != PDF_MAGIC:
            raise ApiError(415, "not_a_pdf", "uploaded file is not a PDF (missing %PDF- header)")
        return self._digest.hexdigest()

    def commit(self, key: str) -> None:
        if uses_s3():
            put_file(key, self.path)
            return
        dest = resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.path, dest)

    def discard(self) -> None:
        if not self._fh.closed:
            self._fh.close()
        self.path.unlink(missing_ok=True)


def open_pdf(key: str) -> Path:
    path = resolve(key)
    if not path.is_file():
        raise ApiError(410, "file_missing", "the stored file is no longer available")
    return path


def delete(key: str) -> None:
    if uses_s3():
        storage_s3.call("delete_object", Key=key)
    else:
        resolve(key).unlink(missing_ok=True)


def version_dir(version_key: str) -> str:
    """Files derived from a version live next to it, so deleting the version finds them."""
    return version_key.removesuffix(".pdf")


def figure_dir(version_key: str, job_id: uuid.UUID) -> str:
    return f"{version_dir(version_key)}/figures/{job_id}"


def put_file(key: str, source: Path) -> None:
    if uses_s3():
        with source.open("rb") as body:
            storage_s3.call("put_object", Key=key, Body=body, ContentLength=source.stat().st_size)
        return
    dest = resolve(key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def open_file(key: str) -> Path:
    path = resolve(key)
    if not path.is_file():
        raise ApiError(410, "file_missing", "the stored file is no longer available")
    return path


def delete_tree(key: str) -> bool:
    if uses_s3():
        return storage_s3.remove_prefix(f"{key}/")
    shutil.rmtree(resolve(key), ignore_errors=True)
    return True


def storage_writable() -> bool:
    try:
        root = _root()
        probe = root / f".write-probe-{uuid.uuid4()}"
        probe.write_text("ok")
        probe.unlink()
        if uses_s3():
            key = f"health/{uuid.uuid4()}"
            storage_s3.call("put_object", Key=key, Body=b"ok")
            delete(key)
        return True
    except (OSError, ApiError):
        return False


def materialize_pdf(key: str, target: Path, size: int, sha256: str) -> Path:
    """Use the local file directly or copy, bound and verify an S3 object in job scratch space."""
    if not uses_s3():
        return open_pdf(key)
    result = storage_s3.call("get_object", Key=key)
    from botocore.exceptions import BotoCoreError

    body = result["Body"]
    digest = hashlib.sha256()
    written = 0
    try:
        if result["ContentLength"] != size:
            raise ApiError(503, "storage_unavailable", "stored PDF length changed")
        with target.open("wb") as out:
            while chunk := body.read(CHUNK_SIZE):
                written += len(chunk)
                if written > size:
                    raise ApiError(503, "storage_unavailable", "stored PDF length changed")
                digest.update(chunk)
                out.write(chunk)
        if written != size or digest.hexdigest() != sha256:
            raise ApiError(503, "storage_unavailable", "stored PDF failed integrity checks")
    except BotoCoreError as exc:
        raise ApiError(503, "storage_unavailable", "object read interrupted") from exc
    finally:
        body.close()
    return target


def _normalize_range(value: str, size: int) -> str | None:
    match = _SINGLE_RANGE.fullmatch(value)
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if first:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
    else:
        start = max(size - int(last), 0)
        end = size - 1
    if start > end:
        raise ValueError("Range outside object")
    return f"bytes={start}-{end}"


def respond(
    key: str,
    media_type: str,
    headers: dict[str, str],
    *,
    request: Request | None = None,
    size: int = 0,
    digest: str | None = None,
    filename: str | None = None,
) -> Response:
    if not uses_s3():
        return FileResponse(
            open_file(key),
            media_type=media_type,
            filename=filename,
            content_disposition_type="inline",
            headers=headers,
        )
    response_headers = dict(headers)
    args = {"Key": key}
    if filename:
        encoded = quote(filename, safe="")
        disposition = (
            f"filename*=utf-8''{encoded}" if encoded != filename else f'filename="{filename}"'
        )
        response_headers["Content-Disposition"] = f"inline; {disposition}"
    if request is not None and digest:
        etag = f'"{digest}"'
        response_headers.update({"ETag": etag, "Accept-Ranges": "bytes"})
        if (value := request.headers.get("range")) and request.headers.get(
            "if-range", etag
        ) == etag:
            try:
                requested = _normalize_range(value, size)
            except ValueError:
                return Response(
                    status_code=416,
                    headers={
                        **response_headers,
                        "Content-Range": f"bytes */{size}",
                    },
                )
            if requested:
                args["Range"] = requested
    result = storage_s3.call("get_object", **args)
    body = result["Body"]
    response_headers["Content-Length"] = str(result["ContentLength"])
    partial = result.get("ContentRange")
    if partial:
        response_headers["Content-Range"] = partial

    async def chunks():
        try:
            while chunk := await run_in_threadpool(body.read, CHUNK_SIZE):
                yield chunk
        finally:
            body.close()

    return StreamingResponse(
        chunks(),
        headers=response_headers,
        media_type=media_type,
        status_code=206 if partial else 200,
        background=BackgroundTask(body.close),
    )
