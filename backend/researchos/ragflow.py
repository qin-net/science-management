"""RAGFlow HTTP client and project-scoped paper-block sync (BRAIN-08 / READ-21).

RAGFlow is optional and heavyweight: it runs several containers and is therefore disabled by
default. The client uses the documented ``Authorization: Bearer`` API key, creates one dataset
per project, uploads one document per parsed paper block, then maps retrieval chunks back to
the stored ``paper_id``/``paper_version_id``/``block_id`` through ``ragflow_documents``.
When the flag or URL/key is missing every endpoint answers an explicit 503.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos.config import Settings
from researchos.models import Paper, PaperBlock, PaperVersion, RagflowDocument, utcnow

log = logging.getLogger(__name__)

MAX_JSON_BYTES = 512 * 1024
MAX_CHUNK_CHARS = 4000


class RagflowError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def dataset_name(settings: Settings, project_id: uuid.UUID) -> str:
    prefix = (settings.ragflow_dataset_prefix or "researchos").strip()[:32] or "researchos"
    return f"{prefix}-{project_id}"


class RagflowClient:
    def __init__(self, base_url: str, api_key: str, timeout: float, paths: dict[str, str]):
        self._base = base_url.rstrip("/")
        self._headers = {"Accept": "application/json", "Authorization": f"Bearer {api_key}"}
        self._timeout = httpx.Timeout(timeout)
        self._paths = paths

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            with httpx.Client(
                headers=self._headers, timeout=self._timeout, follow_redirects=False
            ) as client:
                response = client.request(method, f"{self._base}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise RagflowError("ragflow_unavailable", "RAGFlow is unreachable") from exc
        if response.status_code in (401, 403):
            raise RagflowError("ragflow_auth_failed", "RAGFlow rejected the API key")
        if response.status_code >= 400:
            raise RagflowError(
                "ragflow_request_failed", f"RAGFlow returned {response.status_code}"
            )
        if len(response.content) > MAX_JSON_BYTES:
            raise RagflowError("ragflow_response_too_large", "RAGFlow response is too large")
        try:
            payload = response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise RagflowError("ragflow_invalid_response", "RAGFlow did not return JSON") from exc
        if isinstance(payload, dict) and "code" in payload:
            if payload.get("code") != 0:
                message = str(payload.get("message") or payload.get("detail") or "request failed")
                raise RagflowError("ragflow_request_failed", message[:500])
            return payload.get("data")
        return payload

    @staticmethod
    def _items(payload: Any) -> list[dict]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            for key in ("items", "datasets", "documents", "chunks"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
        return []

    @staticmethod
    def _ident(payload: Any, keys: tuple[str, ...]) -> str | None:
        candidates: list[Any] = [payload]
        if isinstance(payload, dict):
            candidates.extend(payload.get(key) for key in ("data", "document", "dataset"))
        for item in candidates:
            if not isinstance(item, dict):
                continue
            for key in keys:
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    return value[:200]
        if isinstance(payload, list) and payload:
            return RagflowClient._ident(payload[0], keys)
        return None

    def ensure_dataset(self, name: str, description: str) -> str:
        listing = self._request(
            "GET", self._paths["list_datasets"], params={"name": name, "page": 1, "page_size": 100}
        )
        for item in self._items(listing):
            if item.get("name") == name:
                ident = self._ident(item, ("id", "dataset_id"))
                if ident:
                    return ident
        created = self._request(
            "POST",
            self._paths["create_dataset"],
            json={"name": name, "description": description[:500], "chunk_method": "naive"},
        )
        ident = self._ident(created, ("id", "dataset_id"))
        if ident is None:
            raise RagflowError("ragflow_invalid_response", "RAGFlow did not return a dataset id")
        return ident

    def upload_document(
        self, dataset_id: str, filename: str, content: bytes, metadata: dict
    ) -> str:
        path = self._paths["upload_document"].format(dataset_id=dataset_id)
        payload = self._request(
            "POST",
            path,
            data={"meta_fields": json.dumps(metadata, ensure_ascii=False)},
            files={"file": (filename, content, "text/plain")},
        )
        ident = self._ident(payload, ("id", "document_id"))
        if ident is None:
            raise RagflowError(
                "ragflow_invalid_response", "RAGFlow did not return a document id"
            )
        return ident

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        path = self._paths["parse_documents"].format(dataset_id=dataset_id)
        self._request("POST", path, json={"document_ids": document_ids})

    def list_documents(self, dataset_id: str) -> list[dict]:
        path = self._paths["list_documents"].format(dataset_id=dataset_id)
        return self._items(self._request("GET", path, params={"page": 1, "page_size": 100}))

    @staticmethod
    def _document_done(document: dict) -> bool:
        status = str(document.get("run_status") or document.get("status") or "").lower()
        if status in {"done", "parsed", "completed", "success", "succeeded"}:
            return True
        run = document.get("run")
        if str(run).lower() in {"3", "done", "parsed"}:
            return True
        try:
            return float(document.get("progress") or 0) >= 1
        except (TypeError, ValueError):
            return False

    def wait_for_parse(
        self, dataset_id: str, document_id: str, timeout: float, poll_seconds: float
    ) -> bool:
        """Best-effort parse completion wait; upstream status fields differ by version."""

        if timeout <= 0:
            return True
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for document in self.list_documents(dataset_id):
                if document.get("id") == document_id and self._document_done(document):
                    return True
            time.sleep(min(poll_seconds, max(0.05, deadline - time.monotonic())))
        return False

    def retrieve(
        self,
        question: str,
        dataset_ids: list[str],
        document_ids: list[str] | None,
        *,
        limit: int,
        similarity_threshold: float,
        vector_weight: float,
    ) -> list[dict]:
        body = {
            "question": question,
            "dataset_ids": dataset_ids,
            "top_k": limit,
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_weight,
        }
        if document_ids:
            body["document_ids"] = document_ids
        payload = self._request("POST", self._paths["retrieval"], json=body)
        if isinstance(payload, dict):
            chunks = payload.get("chunks")
            if isinstance(chunks, list):
                return [item for item in chunks if isinstance(item, dict)]
        return self._items(payload)


@dataclass(frozen=True)
class SyncResult:
    dataset_id: str
    total_blocks: int
    uploaded: int
    skipped: int
    failed: int
    truncated: bool


@dataclass(frozen=True)
class RetrievalResult:
    hits: list[dict]
    dropped: int
    synced: bool


def _blocks(
    db: Session, project_id: uuid.UUID, paper_ids: list[uuid.UUID] | None, limit: int
) -> list[tuple]:
    statement = (
        select(
            PaperBlock.id,
            PaperBlock.paper_version_id,
            PaperBlock.parse_job_id,
            PaperBlock.page_no,
            PaperBlock.text,
            PaperVersion.paper_id,
            Paper.title,
        )
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .where(
            PaperBlock.project_id == project_id,
            PaperBlock.granularity == "block",
            PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            Paper.current_version_id == PaperVersion.id,
            func.length(func.btrim(PaperBlock.text)) > 0,
        )
        .order_by(PaperBlock.paper_version_id, PaperBlock.seq)
        .limit(limit + 1)
    )
    if paper_ids:
        statement = statement.where(Paper.id.in_(paper_ids))
    return list(db.execute(statement).all())


def sync_project(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    client: RagflowClient,
    paper_ids: list[uuid.UUID] | None = None,
) -> SyncResult:
    limit = settings.ragflow_max_documents_per_sync
    rows = _blocks(db, project_id, paper_ids, limit)
    truncated = len(rows) > limit
    rows = rows[:limit]
    dataset_id = client.ensure_dataset(
        dataset_name(settings, project_id), f"ResearchOS project {project_id}"
    )
    block_ids = [row[0] for row in rows]
    existing = (
        {
            row.block_id: row
            for row in db.scalars(
                select(RagflowDocument).where(
                    RagflowDocument.project_id == project_id,
                    RagflowDocument.block_id.in_(block_ids),
                )
            )
        }
        if block_ids
        else {}
    )
    uploaded = skipped = failed = 0
    for (
        block_id,
        version_id,
        parse_job_id,
        page_no,
        text,
        paper_id,
        title,
    ) in rows:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        row = existing.get(block_id)
        if row is not None and row.content_sha256 == digest:
            skipped += 1
            continue
        filename = f"rs-{block_id}.txt"
        content = (
            f"[researchos paper={paper_id} version={version_id} block={block_id} "
            f"page={page_no}]\n{text}"
        ).encode()
        try:
            document_id = client.upload_document(
                dataset_id,
                filename,
                content,
                {
                    "paper_id": str(paper_id),
                    "paper_version_id": str(version_id),
                    "block_id": str(block_id),
                    "page_no": page_no,
                    "title": (title or "")[:200],
                },
            )
            client.parse_documents(dataset_id, [document_id])
            if settings.ragflow_parse_wait_seconds > 0:
                client.wait_for_parse(
                    dataset_id,
                    document_id,
                    settings.ragflow_parse_wait_seconds,
                    settings.ragflow_parse_poll_seconds,
                )
        except RagflowError as error:
            log.warning("RAGFlow block sync failed (%s)", error.code)
            failed += 1
            continue
        if row is None:
            row = RagflowDocument(
                project_id=project_id,
                block_id=block_id,
                created_at=utcnow(),
            )
            db.add(row)
        row.paper_id = paper_id
        row.paper_version_id = version_id
        row.parse_job_id = parse_job_id
        row.dataset_id = dataset_id
        row.document_id = document_id
        row.document_name = filename
        row.content_sha256 = digest
        row.page_no = page_no
        row.status = "parsed"
        row.updated_at = utcnow()
        uploaded += 1
    db.flush()
    return SyncResult(
        dataset_id=dataset_id,
        total_blocks=len(rows),
        uploaded=uploaded,
        skipped=skipped,
        failed=failed,
        truncated=truncated,
    )


def retrieve_project(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    client: RagflowClient,
    question: str,
    limit: int,
    paper_ids: list[uuid.UUID] | None = None,
) -> RetrievalResult:
    rows = list(
        db.scalars(
            select(RagflowDocument).where(RagflowDocument.project_id == project_id)
        )
    )
    if paper_ids:
        allowed = set(paper_ids)
        rows = [row for row in rows if row.paper_id in allowed]
    if not rows:
        return RetrievalResult(hits=[], dropped=0, synced=False)
    mapping = {row.document_id: row for row in rows}
    chunks = client.retrieve(
        question,
        sorted({row.dataset_id for row in rows}),
        sorted({row.document_id for row in rows}) if paper_ids else None,
        limit=limit,
        similarity_threshold=settings.ragflow_similarity_threshold,
        vector_weight=settings.ragflow_vector_similarity_weight,
    )
    hits: list[dict] = []
    dropped = 0
    for chunk in chunks:
        document_id = chunk.get("document_id")
        row = mapping.get(document_id) if isinstance(document_id, str) else None
        if row is None:
            dropped += 1
            continue
        content = chunk.get("content") or chunk.get("content_with_weight") or ""
        if not isinstance(content, str):
            content = str(content)
        try:
            similarity = float(chunk.get("similarity", chunk.get("score", 0.0)))
        except (TypeError, ValueError):
            similarity = 0.0
        hits.append(
            {
                "content": content[:MAX_CHUNK_CHARS],
                "similarity": max(0.0, min(1.0, similarity)),
                "paper_id": row.paper_id,
                "paper_version_id": row.paper_version_id,
                "block_id": row.block_id,
                "page_no": row.page_no,
                "document_id": row.document_id,
            }
        )
        if len(hits) >= limit:
            break
    return RetrievalResult(hits=hits, dropped=dropped, synced=True)


def configured(settings: Settings) -> bool:
    return bool(
        settings.ragflow_enabled
        and settings.ragflow_base_url.strip()
        and settings.ragflow_api_key.get_secret_value()
    )


def client(settings: Settings) -> RagflowClient | None:
    if not configured(settings):
        return None
    return RagflowClient(
        settings.ragflow_base_url,
        settings.ragflow_api_key.get_secret_value(),
        settings.ragflow_timeout_seconds,
        {
            "create_dataset": settings.ragflow_create_dataset_path,
            "list_datasets": settings.ragflow_list_datasets_path,
            "upload_document": settings.ragflow_upload_document_path,
            "parse_documents": settings.ragflow_parse_documents_path,
            "list_documents": settings.ragflow_list_documents_path,
            "retrieval": settings.ragflow_retrieval_path,
        },
    )
