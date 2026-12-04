"""Optional LightRAG retrieval over already-parsed paper blocks (specs/lightrag-retrieval).

LightRAG is imported lazily and only when ``LIGHTRAG_ENABLED`` is set. Its storage is
project-scoped under ``LIGHTRAG_WORKING_DIR`` and uses the library's own no-server
backends (JSON key/value, NanoVectorDB vectors, NetworkX graph, JSON document status).
Every document id and file path is deterministic, so a retrieved chunk can be mapped
back to the project, paper version and original block row.

This adapter never invents evidence: a query result without a resolvable block is
dropped, and an empty index returns no hits so the caller keeps its previous path.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import knowledge, model
from researchos.config import Settings
from researchos.errors import ApiError
from researchos.models import Paper, PaperBlock, PaperVersion

log = logging.getLogger(__name__)

EMBEDDING_DIM = knowledge.DIMENSIONS
MAX_TOKEN_SIZE = 512
# LightRAG's own chunker defaults; kept explicit so a storage change is visible.
CHUNK_TOKENS = 512
CHUNK_OVERLAP_TOKENS = 64
INSERT_BATCH = 16
PATH_PREFIX = "ros"
_METADATA = re.compile(
    r"^ros-paper-(?P<paper>[0-9a-fA-F-]{36})"
    r"__version-(?P<version>[0-9a-fA-F-]{36})"
    r"__block-(?P<block>[0-9a-fA-F-]{36})"
    r"__page-(?P<page>\d+)"
    r"__seq-(?P<seq>\d+)$"
)


@dataclass(frozen=True)
class LightRAGHit:
    """A LightRAG chunk resolved to the real block it came from."""

    block: PaperBlock
    paper_id: uuid.UUID
    version_id: uuid.UUID
    page_no: int
    seq: int
    text: str
    start: int
    end: int
    rank: int
    score: float | None = None


@dataclass(frozen=True)
class IndexResult:
    total_blocks: int
    inserted: int
    skipped: int
    working_dir: str
    mode: str


def _require_lightrag():
    try:
        from lightrag import LightRAG, QueryParam
        from lightrag.kg.shared_storage import initialize_pipeline_status
        from lightrag.utils import EmbeddingFunc
    except ImportError as error:  # pragma: no cover - depends on the optional extra
        raise ApiError(
            503,
            "lightrag_unavailable",
            "the LightRAG backend is not installed; install the lightrag extra",
        ) from error
    return LightRAG, QueryParam, EmbeddingFunc, initialize_pipeline_status


def doc_id(block_id: uuid.UUID) -> str:
    """A deterministic LightRAG document id for one block."""
    return f"block-{block_id}"


def metadata_path(paper_id: uuid.UUID, version_id: uuid.UUID, block: PaperBlock) -> str:
    """The file path LightRAG keeps on every chunk, with no separators it would strip."""
    return (
        f"{PATH_PREFIX}-paper-{paper_id}__version-{version_id}"
        f"__block-{block.id}__page-{block.page_no}__seq-{block.seq}"
    )


def parse_metadata_path(value: str) -> dict[str, Any] | None:
    """Read the metadata LightRAG echoed back, tolerating a basename or full path."""
    name = Path(value.replace("\\", "/")).name
    match = _METADATA.match(name)
    if match is None:
        return None
    try:
        return {
            "paper_id": uuid.UUID(match.group("paper")),
            "version_id": uuid.UUID(match.group("version")),
            "block_id": uuid.UUID(match.group("block")),
            "page_no": int(match.group("page")),
            "seq": int(match.group("seq")),
        }
    except ValueError:
        return None


def project_working_dir(settings: Settings, project_id: uuid.UUID) -> Path:
    base = Path(settings.lightrag_working_dir or "").expanduser()
    if not str(base):
        raise ApiError(
            503, "lightrag_misconfigured", "LIGHTRAG_WORKING_DIR is not configured"
        )
    return base / f"project-{project_id}"


def _doc_status_file(settings: Settings, project_id: uuid.UUID) -> Path:
    # LightRAG nests the storage files under the workspace name inside working_dir.
    return (
        project_working_dir(settings, project_id)
        / f"project_{project_id}"
        / "kv_store_doc_status.json"
    )


def _read_status_counts(settings: Settings, project_id: uuid.UUID) -> dict[str, int]:
    """Count LightRAG documents without loading a model or the graph."""
    path = _doc_status_file(settings, project_id)
    if not path.is_file():
        return {"total": 0, "processed": 0, "failed": 0}
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"total": 0, "processed": 0, "failed": 0}
    if not isinstance(rows, dict):
        return {"total": 0, "processed": 0, "failed": 0}
    statuses = [row.get("status") for row in rows.values() if isinstance(row, dict)]
    return {
        "total": len(statuses),
        "processed": sum(1 for status in statuses if status == "processed"),
        "failed": sum(1 for status in statuses if status == "failed"),
    }


def _safe_working_dir(settings: Settings, project_id: uuid.UUID) -> str:
    try:
        return str(project_working_dir(settings, project_id))
    except ApiError:
        return ""


def status(settings: Settings, project_id: uuid.UUID) -> dict[str, Any]:
    """Explicit availability for the endpoint and for tests."""
    working_dir = _safe_working_dir(settings, project_id)
    if not settings.lightrag_working_dir:
        return {
            "enabled": settings.lightrag_enabled,
            "available": False,
            "reason": "working_dir_not_configured",
            "working_dir": "",
            "mode": settings.lightrag_mode,
            "indexed_documents": 0,
            "failed_documents": 0,
        }
    counts = _read_status_counts(settings, project_id)
    if not settings.lightrag_enabled:
        return {
            "enabled": False,
            "available": False,
            "reason": "disabled",
            "working_dir": working_dir,
            "mode": settings.lightrag_mode,
            "indexed_documents": counts["processed"],
            "failed_documents": counts["failed"],
        }
    try:
        _require_lightrag()
    except ApiError:
        return {
            "enabled": True,
            "available": False,
            "reason": "lightrag_not_installed",
            "working_dir": working_dir,
            "mode": settings.lightrag_mode,
            "indexed_documents": counts["processed"],
            "failed_documents": counts["failed"],
        }
    if not settings.private_embedding_model_dir:
        return {
            "enabled": True,
            "available": False,
            "reason": "embedding_not_configured",
            "working_dir": working_dir,
            "mode": settings.lightrag_mode,
            "indexed_documents": counts["processed"],
            "failed_documents": counts["failed"],
        }
    return {
        "enabled": True,
        "available": True,
        "reason": None,
        "working_dir": working_dir,
        "mode": settings.lightrag_mode,
        "indexed_documents": counts["processed"],
        "failed_documents": counts["failed"],
    }


def _embedding_func(settings: Settings) -> Callable[[list[str]], Awaitable[Any]]:
    """Bridge the existing on-device E5 encoder to LightRAG's async embedding contract."""

    async def embed(texts: list[str], **_kwargs) -> Any:
        import numpy as np

        model_dir = settings.private_embedding_model_dir
        if not model_dir:
            raise RuntimeError("PRIVATE_EMBEDDING_MODEL_DIR is not configured")
        vectors = await asyncio.to_thread(knowledge.embed, model_dir, list(texts))
        return np.asarray(vectors, dtype=np.float32)

    return embed


def _llm_func(settings: Settings) -> Callable[..., Awaitable[str]]:
    """Bridge the configured Anthropic-compatible gateway to LightRAG's LLM contract."""

    async def complete(
        prompt: str,
        system_prompt: str | None = None,
        history_messages: list[dict[str, str]] | None = None,
        **_kwargs,
    ) -> str:
        user = prompt
        if history_messages:
            transcript = "\n".join(
                f"{message.get('role', 'user')}: {message.get('content', '')}"
                for message in history_messages
                if isinstance(message, dict)
            )
            if transcript:
                user = f"{transcript}\n{user}"
        try:
            return await asyncio.to_thread(
                model.complete_text,
                settings,
                system=system_prompt,
                user_message=user,
            )
        except model.ModelFailure as failure:
            raise RuntimeError(failure.error.message) from failure
        except ApiError as error:
            raise RuntimeError(error.message) from error

    return complete


def build_rag(
    settings: Settings,
    project_id: uuid.UUID,
    *,
    embedding_func: Callable[[list[str]], Awaitable[Any]] | None = None,
    llm_model_func: Callable[..., Awaitable[str]] | None = None,
    embedding_dim: int = EMBEDDING_DIM,
):
    """A real LightRAG instance with local, no-server storage for one project."""
    LightRAG, _QueryParam, EmbeddingFunc, _initialize = _require_lightrag()
    working_dir = project_working_dir(settings, project_id)
    working_dir.mkdir(parents=True, exist_ok=True)
    embedding = embedding_func or _embedding_func(settings)
    llm = llm_model_func or _llm_func(settings)
    return LightRAG(
        working_dir=str(working_dir),
        workspace=f"project_{project_id}",
        kv_storage="JsonKVStorage",
        vector_storage="NanoVectorDBStorage",
        graph_storage="NetworkXStorage",
        doc_status_storage="JsonDocStatusStorage",
        embedding_func=EmbeddingFunc(
            embedding_dim=embedding_dim,
            max_token_size=MAX_TOKEN_SIZE,
            func=embedding,
        ),
        llm_model_func=llm,
        chunk_token_size=CHUNK_TOKENS,
        chunk_overlap_token_size=CHUNK_OVERLAP_TOKENS,
        entity_extract_max_gleaning=1,
        enable_llm_cache=False,
    )


async def _initialize(rag) -> None:
    _, _, _, initialize_pipeline_status = _require_lightrag()
    await rag.initialize_storages()
    await initialize_pipeline_status()


def _run(coroutine):
    """Run an async LightRAG operation from a sync endpoint or helper.

    FastAPI runs these endpoints in a worker thread, so there is no running loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    coroutine.close()
    raise ApiError(
        500, "lightrag_loop_conflict", "the LightRAG call was made inside a running event loop"
    )


def _current_blocks(
    db: Session, project_id: uuid.UUID
) -> list[tuple[PaperBlock, uuid.UUID]]:
    rows = db.execute(
        select(PaperBlock, PaperVersion.paper_id)
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .where(
            PaperBlock.project_id == project_id,
            PaperVersion.project_id == project_id,
            Paper.project_id == project_id,
            PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            PaperBlock.text != "",
        )
        .order_by(PaperVersion.paper_id, PaperBlock.seq)
    ).all()
    return [(block, paper_id) for block, paper_id in rows]


async def _index_async(
    settings: Settings,
    project_id: uuid.UUID,
    rows: list[tuple[PaperBlock, uuid.UUID]],
    *,
    embedding_func,
    llm_model_func,
    embedding_dim: int,
) -> tuple[int, int]:
    rag = build_rag(
        settings,
        project_id,
        embedding_func=embedding_func,
        llm_model_func=llm_model_func,
        embedding_dim=embedding_dim,
    )
    await _initialize(rag)
    ids = [doc_id(block.id) for block, _ in rows]
    existing = await rag.doc_status.get_by_ids(ids)
    seen = {
        identifier
        for identifier, row in zip(ids, existing, strict=True)
        if isinstance(row, dict)
        and row.get("status") in {"processed", "processing", "pending"}
    }
    waiting = [(block, paper_id) for block, paper_id in rows if doc_id(block.id) not in seen]
    inserted = 0
    for start in range(0, len(waiting), INSERT_BATCH):
        batch = waiting[start : start + INSERT_BATCH]
        await rag.ainsert(
            [block.text for block, _ in batch],
            ids=[doc_id(block.id) for block, _ in batch],
            file_paths=[
                metadata_path(paper_id, block.paper_version_id, block)
                for block, paper_id in batch
            ],
        )
        inserted += len(batch)
    return inserted, len(rows) - len(waiting)


def index_project(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    *,
    embedding_func=None,
    llm_model_func=None,
    embedding_dim: int = EMBEDDING_DIM,
) -> IndexResult:
    """Insert every current parsed block into the project's LightRAG index."""
    if not settings.lightrag_enabled:
        raise ApiError(503, "lightrag_disabled", "LightRAG retrieval is disabled")
    if embedding_func is None and not settings.private_embedding_model_dir:
        raise ApiError(
            503,
            "lightrag_embedding_not_configured",
            "set PRIVATE_EMBEDDING_MODEL_DIR before indexing with LightRAG",
        )
    rows = _current_blocks(db, project_id)
    inserted, skipped = _run(
        _index_async(
            settings,
            project_id,
            rows,
            embedding_func=embedding_func,
            llm_model_func=llm_model_func,
            embedding_dim=embedding_dim,
        )
    )
    return IndexResult(
        total_blocks=len(rows),
        inserted=inserted,
        skipped=skipped,
        working_dir=str(project_working_dir(settings, project_id)),
        mode=settings.lightrag_mode,
    )


async def query_rag(
    rag,
    settings: Settings,
    question: str,
    limit: int,
    *,
    mode: str | None = None,
) -> list[dict[str, Any]]:
    """A real LightRAG data query; returns the raw chunk objects in rank order."""
    _LightRAG, QueryParam, _EmbeddingFunc, _initialize = _require_lightrag()
    param = QueryParam(
        mode=mode or settings.lightrag_mode,
        top_k=settings.lightrag_top_k,
        chunk_top_k=min(limit, settings.lightrag_chunk_top_k),
        enable_rerank=False,
    )
    result = await rag.aquery_data(question, param=param)
    if not isinstance(result, dict) or result.get("status") != "success":
        message = result.get("message") if isinstance(result, dict) else None
        raise ApiError(
            503,
            "lightrag_query_failed",
            message if isinstance(message, str) and message else "LightRAG returned no result",
        )
    data = result.get("data")
    chunks = data.get("chunks") if isinstance(data, dict) else None
    return [chunk for chunk in chunks or [] if isinstance(chunk, dict)]


def _map_chunks(
    db: Session, project_id: uuid.UUID, chunks: list[dict[str, Any]], limit: int
) -> list[LightRAGHit]:
    parsed: list[tuple[int, dict[str, Any]]] = []
    for rank, chunk in enumerate(chunks, start=1):
        metadata = parse_metadata_path(str(chunk.get("file_path") or ""))
        if metadata is not None:
            parsed.append((rank, {**metadata, "content": str(chunk.get("content") or "")}))
    if not parsed:
        return []
    block_ids = [item["block_id"] for _, item in parsed]
    rows = db.execute(
        select(PaperBlock, PaperVersion.paper_id, PaperVersion.current_parse_job_id)
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .where(
            PaperBlock.id.in_(block_ids),
            PaperBlock.project_id == project_id,
            PaperVersion.project_id == project_id,
            Paper.project_id == project_id,
            PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
        )
    ).all()
    by_id = {block.id: (block, paper_id) for block, paper_id, _job in rows}
    hits: list[LightRAGHit] = []
    seen: set[tuple[uuid.UUID, int, int]] = set()
    for rank, item in parsed:
        found = by_id.get(item["block_id"])
        if found is None:
            # A stale index entry for a deleted or re-parsed block is not evidence.
            continue
        block, paper_id = found
        if item["version_id"] != block.paper_version_id:
            continue
        content = item["content"]
        start = block.text.find(content) if content else -1
        if start >= 0:
            end = start + len(content)
            text = content
        else:
            start, end, text = 0, len(block.text), block.text
        key = (block.id, start, end)
        if key in seen:
            continue
        seen.add(key)
        hits.append(
            LightRAGHit(
                block=block,
                paper_id=paper_id,
                version_id=block.paper_version_id,
                page_no=block.page_no,
                seq=block.seq,
                text=text,
                start=start,
                end=end,
                rank=rank,
            )
        )
        if len(hits) >= limit:
            break
    return hits


def retrieve(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    question: str,
    limit: int,
    *,
    mode: str | None = None,
    embedding_func=None,
    llm_model_func=None,
    embedding_dim: int = EMBEDDING_DIM,
) -> list[LightRAGHit]:
    """Query the project index and map chunks back to current block rows.

    An empty index returns ``[]`` (callers keep the existing retrieval path). A
    disabled or unconfigured backend raises an explicit ``ApiError``.
    """
    if not settings.lightrag_enabled:
        raise ApiError(503, "lightrag_disabled", "LightRAG retrieval is disabled")
    counts = _read_status_counts(settings, project_id)
    if counts["processed"] == 0:
        return []
    if not question.strip():
        return []
    if embedding_func is None and not settings.private_embedding_model_dir:
        raise ApiError(
            503,
            "lightrag_embedding_not_configured",
            "set PRIVATE_EMBEDDING_MODEL_DIR before querying LightRAG",
        )
    rag = build_rag(
        settings,
        project_id,
        embedding_func=embedding_func,
        llm_model_func=llm_model_func,
        embedding_dim=embedding_dim,
    )
    chunks = _run(_retrieve_async(rag, settings, question, limit, mode))
    return _map_chunks(db, project_id, chunks, limit)


async def _retrieve_async(rag, settings, question, limit, mode):
    await _initialize(rag)
    return await query_rag(rag, settings, question, limit, mode=mode)


def fingerprint(project_id: uuid.UUID, block_id: uuid.UUID) -> str:
    """Stable short identity used in logs; never contains paper text."""
    return hashlib.sha256(f"{project_id}:{block_id}".encode()).hexdigest()[:16]
