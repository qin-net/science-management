"""Optional Graphiti temporal knowledge graph (specs/graphiti-temporal-graph).

Graphiti is imported lazily. The adapter is a real implementation: it creates a
Graphiti client against Neo4j/FalkorDB, adds episodes derived from stored
ResearchOS objects, and runs Graphiti's own search. It does not fabricate facts
when the backend is disabled or unconfigured; callers get an explicit
``graphiti_unavailable`` status instead.

The model and embedding clients reuse this application's configured gateway and
on-device E5 encoder. Tests may inject their own clients/driver through the
``llm_client``, ``embedder``, ``cross_encoder`` and ``graph_driver`` arguments.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import knowledge
from researchos import model as gateway
from researchos.config import Settings
from researchos.errors import ApiError, not_found
from researchos.models import Decision, Meeting, Note, Paper, PaperVersion, utcnow

log = logging.getLogger(__name__)

GROUP_PREFIX = "project"
MAX_BODY_CHARS = 20_000
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass(frozen=True)
class EpisodeSpec:
    name: str
    body: str
    source_description: str
    reference_time: datetime
    object_type: str
    object_id: uuid.UUID
    metadata: dict[str, Any] = field(default_factory=dict)


def group_id(project_id: uuid.UUID) -> str:
    return f"{GROUP_PREFIX}-{project_id}"


def _secret(value: Any) -> str:
    """Accept both a SecretStr from Settings and a plain value set by a test."""
    return value.get_secret_value() if hasattr(value, "get_secret_value") else str(value or "")


def _require_graphiti():
    try:
        from graphiti_core import Graphiti
        from graphiti_core.cross_encoder.client import CrossEncoderClient
        from graphiti_core.embedder.client import EmbedderClient
        from graphiti_core.llm_client.client import LLMClient
        from graphiti_core.llm_client.config import LLMConfig
        from graphiti_core.nodes import EpisodeType
    except ImportError as error:  # pragma: no cover - depends on the optional extra
        raise ApiError(
            503,
            "graphiti_unavailable",
            "the Graphiti backend is not installed; install the graphiti extra",
        ) from error
    return Graphiti, LLMClient, LLMConfig, EmbedderClient, CrossEncoderClient, EpisodeType


def availability(settings: Settings, project_id: uuid.UUID) -> dict[str, Any]:
    base = {
        "enabled": settings.graphiti_enabled,
        "available": False,
        "reason": None,
        "uri": settings.graphiti_neo4j_uri or None,
        "group_id": group_id(project_id),
    }
    if not settings.graphiti_enabled:
        return {**base, "reason": "disabled"}
    # Configuration is checked before the optional import: an operator who has not enabled
    # or configured the backend should see that, not a missing-extra message.
    if not settings.graphiti_neo4j_uri:
        return {**base, "reason": "neo4j_not_configured"}
    if not _secret(settings.graphiti_neo4j_password):
        return {**base, "reason": "neo4j_password_not_configured"}
    try:
        _require_graphiti()
    except ApiError:
        return {**base, "reason": "graphiti_not_installed"}
    if not settings.anthropic_api_key:
        return {**base, "reason": "llm_not_configured"}
    if not settings.private_embedding_model_dir:
        return {**base, "reason": "embedding_not_configured"}
    return {**base, "available": True}


def _json_object(text: str) -> dict[str, Any]:
    cleaned = _FENCE.sub("", text).strip()
    try:
        value = json.loads(cleaned)
    except ValueError as error:
        raise RuntimeError("the model returned invalid graph JSON") from error
    if not isinstance(value, dict):
        raise RuntimeError("the model returned a non-object graph response")
    return value


def _client_classes():
    Graphiti, LLMClient, LLMConfig, EmbedderClient, CrossEncoderClient, EpisodeType = (
        _require_graphiti()
    )

    class GatewayLLMClient(LLMClient):
        """Graphiti LLM calls routed through the application's Anthropic gateway."""

        def __init__(self, settings: Settings) -> None:
            super().__init__(
                LLMConfig(
                    api_key=settings.anthropic_api_key,
                    model=settings.model_name,
                    base_url=settings.anthropic_base_url,
                ),
                cache=False,
            )
            self._settings = settings

        async def _generate_response(
            self,
            messages: list[Any],
            response_model: type[BaseModel] | None = None,
            max_tokens: int = 16384,
            model_size: Any = None,
            *,
            model: str | None = None,
        ) -> dict[str, Any]:
            system_parts = [
                str(getattr(message, "content", ""))
                for message in messages
                if getattr(message, "role", "") == "system"
            ]
            user_parts = [
                str(getattr(message, "content", ""))
                for message in messages
                if getattr(message, "role", "") != "system"
            ]
            schema = response_model.model_json_schema() if response_model is not None else None

            def call() -> str:
                return gateway.complete_text(
                    self._settings,
                    system="\n\n".join(system_parts) or None,
                    user_message="\n\n".join(user_parts),
                    schema=schema,
                )

            try:
                text = await asyncio.to_thread(call)
            except gateway.ModelFailure as failure:
                raise RuntimeError(failure.error.message) from failure
            except ApiError as error:
                raise RuntimeError(error.message) from error
            if schema is None:
                # A free-form prompt has no structure for Graphiti to validate.
                return {"text": text.strip()}
            return _json_object(text)

    class LocalE5Embedder(EmbedderClient):
        """The project's on-device encoder, exposed to Graphiti asynchronously."""

        def __init__(self, settings: Settings) -> None:
            self._settings = settings

        async def create(self, input_data):
            if isinstance(input_data, str):
                return (await self.create_batch([input_data]))[0]
            if isinstance(input_data, list) and all(isinstance(item, str) for item in input_data):
                return await self.create_batch(input_data)
            raise TypeError("the local E5 embedder accepts text only")

        async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
            model_dir = self._settings.private_embedding_model_dir
            if not model_dir:
                raise RuntimeError("PRIVATE_EMBEDDING_MODEL_DIR is not configured")
            return await asyncio.to_thread(knowledge.embed, model_dir, list(input_data_list))

    class LexicalCrossEncoder(CrossEncoderClient):
        """Deterministic token-overlap reranking; no external reranker is required."""

        async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
            wanted = {token for token in query.casefold().split() if token}

            def score(passage: str) -> float:
                have = {token for token in passage.casefold().split() if token}
                return float(len(wanted & have))

            ranked = sorted(
                ((passage, score(passage)) for passage in passages),
                key=lambda item: (-item[1], item[0]),
            )
            return ranked

    return Graphiti, GatewayLLMClient, LocalE5Embedder, LexicalCrossEncoder, EpisodeType


def build_client(
    settings: Settings,
    *,
    llm_client: Any = None,
    embedder: Any = None,
    cross_encoder: Any = None,
    graph_driver: Any = None,
):
    if not settings.graphiti_enabled:
        raise ApiError(503, "graphiti_disabled", "the Graphiti temporal graph is disabled")
    if graph_driver is None:
        if not settings.graphiti_neo4j_uri:
            raise ApiError(
                503, "graphiti_not_configured", "set GRAPHITI_NEO4J_URI to use Graphiti"
            )
        if not _secret(settings.graphiti_neo4j_password):
            raise ApiError(
                503,
                "graphiti_not_configured",
                "set GRAPHITI_NEO4J_PASSWORD to authenticate to Neo4j",
            )
    Graphiti, GatewayLLMClient, LocalE5Embedder, LexicalCrossEncoder, _EpisodeType = (
        _client_classes()
    )
    if llm_client is None:
        if not settings.anthropic_api_key:
            raise ApiError(
                503, "graphiti_llm_not_configured", "set ANTHROPIC_API_KEY for Graphiti"
            )
        llm_client = GatewayLLMClient(settings)
    if embedder is None:
        if not settings.private_embedding_model_dir:
            raise ApiError(
                503,
                "graphiti_embedding_not_configured",
                "set PRIVATE_EMBEDDING_MODEL_DIR for Graphiti",
            )
        embedder = LocalE5Embedder(settings)
    return Graphiti(
        uri=settings.graphiti_neo4j_uri or None,
        user=settings.graphiti_neo4j_user or None,
        password=_secret(settings.graphiti_neo4j_password) or None,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder or LexicalCrossEncoder(),
        graph_driver=graph_driver,
    )


def _truncate(value: str | None, limit: int = MAX_BODY_CHARS) -> str:
    return (value or "")[:limit]


def _stamp(value: datetime | None) -> datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def episode_for_object(
    db: Session, project_id: uuid.UUID, object_type: str, object_id: uuid.UUID
) -> EpisodeSpec:
    """Derive one Graphiti episode from a real project object, never from a guess."""
    if object_type == "paper":
        row = db.execute(
            select(Paper, PaperVersion)
            .outerjoin(PaperVersion, PaperVersion.id == Paper.current_version_id)
            .where(Paper.id == object_id, Paper.project_id == project_id)
        ).one_or_none()
        if row is None:
            raise not_found("paper")
        paper, version = row
        body = "\n".join(
            part
            for part in (
                f"Paper: {paper.title or '(untitled)'}",
                f"Authors: {', '.join(paper.authors or [])}",
                f"Year: {paper.year or ''}",
                f"DOI: {paper.doi or ''}",
                f"Venue: {paper.venue or ''}",
                f"Abstract: {_truncate(paper.abstract)}",
                f"Version: {version.version_no if version else ''}",
            )
            if part.strip()
        )
        return EpisodeSpec(
            name=f"paper:{paper.id}",
            body=_truncate(body),
            source_description=f"ResearchOS paper {paper.id}",
            reference_time=_stamp(paper.updated_at or paper.created_at),
            object_type=object_type,
            object_id=paper.id,
            metadata={"project_id": str(project_id), "paper_id": str(paper.id)},
        )
    if object_type == "note":
        note = db.scalar(
            select(Note).where(Note.id == object_id, Note.project_id == project_id)
        )
        if note is None:
            raise not_found("note")
        # The anchored excerpt is the quote; ``text`` is the whole source block and is only a
        # fallback for legacy anchors stored before quotes were captured (spec 4).
        quote = (
            (note.anchor.get("quote") or note.anchor.get("text"))
            if isinstance(note.anchor, dict)
            else None
        )
        body = "\n".join(
            part
            for part in (
                f"Note by user {note.author_id}",
                _truncate(note.body),
                f"Anchored quote: {_truncate(quote, 1000)}" if quote else "",
            )
            if part.strip()
        )
        return EpisodeSpec(
            name=f"note:{note.id}",
            body=body,
            source_description=f"ResearchOS note {note.id}",
            reference_time=_stamp(note.updated_at or note.created_at),
            object_type=object_type,
            object_id=note.id,
            metadata={"project_id": str(project_id), "note_id": str(note.id)},
        )
    if object_type == "decision":
        decision = db.scalar(
            select(Decision).where(
                Decision.id == object_id, Decision.project_id == project_id
            )
        )
        if decision is None:
            raise not_found("decision")
        body = "\n".join(
            part
            for part in (
                f"Decision: {decision.title}",
                _truncate(decision.decision),
                f"Rationale: {_truncate(decision.rationale)}" if decision.rationale else "",
                f"Alternatives: {_truncate(decision.alternatives)}"
                if decision.alternatives
                else "",
                f"Status: {decision.status}",
                f"Decided at: {_stamp(decision.decided_at).isoformat()}",
                f"Review at: {decision.review_at.isoformat() if decision.review_at else ''}",
            )
            if part.strip()
        )
        return EpisodeSpec(
            name=f"decision:{decision.id}",
            body=body,
            source_description=f"ResearchOS decision {decision.id}",
            reference_time=_stamp(decision.decided_at),
            object_type=object_type,
            object_id=decision.id,
            metadata={"project_id": str(project_id), "decision_id": str(decision.id)},
        )
    if object_type == "meeting":
        meeting = db.scalar(
            select(Meeting).where(Meeting.id == object_id, Meeting.project_id == project_id)
        )
        if meeting is None:
            raise not_found("meeting")
        body = "\n".join(
            part
            for part in (
                f"Meeting: {meeting.title}",
                f"Starts at: {_stamp(meeting.starts_at).isoformat()}",
                f"Location: {meeting.location or ''}",
                f"Duration minutes: {meeting.duration_minutes or ''}",
            )
            if part.strip()
        )
        return EpisodeSpec(
            name=f"meeting:{meeting.id}",
            body=body,
            source_description=f"ResearchOS meeting {meeting.id}",
            reference_time=_stamp(meeting.starts_at),
            object_type=object_type,
            object_id=meeting.id,
            metadata={"project_id": str(project_id), "meeting_id": str(meeting.id)},
        )
    raise ApiError(422, "invalid_object_type", "unknown Graphiti object type")


def _run(coroutine):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    coroutine.close()
    raise ApiError(
        500, "graphiti_loop_conflict", "the Graphiti call was made inside a running event loop"
    )


async def _add_episode(
    client,
    spec: EpisodeSpec,
    group: str,
    EpisodeType,
) -> Any:
    await client.build_indices_and_constraints()
    try:
        result = await client.add_episode(
            name=spec.name,
            episode_body=spec.body,
            source_description=spec.source_description,
            reference_time=spec.reference_time,
            source=EpisodeType.text,
            group_id=group,
        )
        return result.episode
    finally:
        await client.close()


def add_episode(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    object_type: str,
    object_id: uuid.UUID,
    *,
    llm_client: Any = None,
    embedder: Any = None,
    cross_encoder: Any = None,
    graph_driver: Any = None,
) -> dict[str, Any]:
    """Create a Graphiti episode from a real ResearchOS object."""
    spec = episode_for_object(db, project_id, object_type, object_id)
    client = build_client(
        settings,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder,
        graph_driver=graph_driver,
    )
    _Graphiti, _LLM, _Config, _Embedder, _Cross, EpisodeType = _require_graphiti()
    episode = _run(_add_episode(client, spec, group_id(project_id), EpisodeType))
    return {
        "status": "ok",
        "episode_uuid": episode.uuid,
        "name": episode.name,
        "group_id": episode.group_id,
        "source": episode.source.value,
        "valid_at": episode.valid_at,
        "object_type": spec.object_type,
        "object_id": spec.object_id,
    }


async def _search(client, query: str, group: str, limit: int) -> list[Any]:
    try:
        return await client.search(query, group_ids=[group], num_results=limit)
    finally:
        await client.close()


def search(
    settings: Settings,
    project_id: uuid.UUID,
    query: str,
    limit: int,
    *,
    llm_client: Any = None,
    embedder: Any = None,
    cross_encoder: Any = None,
    graph_driver: Any = None,
) -> list[dict[str, Any]]:
    """Graphiti's own hybrid fact search, scoped to this project's group."""
    client = build_client(
        settings,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder,
        graph_driver=graph_driver,
    )
    edges = _run(_search(client, query, group_id(project_id), limit))
    return [
        {
            "uuid": edge.uuid,
            "fact": edge.fact,
            "group_id": edge.group_id,
            "source_node_uuid": edge.source_node_uuid,
            "target_node_uuid": edge.target_node_uuid,
            "valid_at": edge.valid_at,
            "invalid_at": edge.invalid_at,
            "created_at": edge.created_at,
            "episodes": list(edge.episodes or []),
        }
        for edge in edges
    ]


async def _episodes(client, group: str, limit: int) -> list[Any]:
    try:
        return await client.retrieve_episodes(
            utcnow(), last_n=limit, group_ids=[group]
        )
    finally:
        await client.close()


def episodes(
    settings: Settings,
    project_id: uuid.UUID,
    limit: int = 20,
    *,
    llm_client: Any = None,
    embedder: Any = None,
    cross_encoder: Any = None,
    graph_driver: Any = None,
) -> list[dict[str, Any]]:
    client = build_client(
        settings,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder,
        graph_driver=graph_driver,
    )
    rows = _run(_episodes(client, group_id(project_id), limit))
    return [
        {
            "uuid": row.uuid,
            "name": row.name,
            "group_id": row.group_id,
            "source": row.source.value,
            "source_description": row.source_description,
            "content": row.content,
            "valid_at": row.valid_at,
            "created_at": row.created_at,
        }
        for row in rows
    ]
