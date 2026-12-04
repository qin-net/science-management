"""Remote BGE-M3 reranking for explicitly authorized public metadata searches."""

import json
import logging
import math
import threading
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from researchos.literature.merge import Merged
from researchos.literature.ranking import MAX_CANDIDATES, passage_texts

SEMANTIC = "bge_m3_cosine"
MODEL = "bge-m3"
DIMENSIONS = 1024
MAX_PASSAGE_CHARS = 1500
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_slot = threading.BoundedSemaphore()
logger = logging.getLogger(__name__)


def _unit_vector(value: Any) -> list[float]:
    if not isinstance(value, list) or len(value) != DIMENSIONS:
        raise ValueError("invalid embedding dimensions")
    if any(type(number) not in (float, int) or not math.isfinite(number) for number in value):
        raise ValueError("invalid embedding component")
    norm = math.hypot(*value)
    if norm == 0 or not math.isfinite(norm):
        raise ValueError("invalid embedding norm")
    return [number / norm for number in value]


def _decode_vectors(payload: bytearray, count: int) -> list[list[float]]:
    decoded = json.loads(payload)
    rows = decoded.get("data") if isinstance(decoded, dict) else None
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("invalid embedding batch size")
    ordered: dict[int, list[float]] = {}
    for row in rows:
        index = row.get("index") if isinstance(row, dict) else None
        if type(index) is not int or not 0 <= index < count or index in ordered:
            raise ValueError("invalid embedding index")
        ordered[index] = _unit_vector(row.get("embedding"))
    return [ordered[index] for index in range(count)]


def _url(base_url: str) -> str:
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid embedding URL")
    return base_url.rstrip("/") + "/v1/embeddings"


def rerank(
    base_url: str, api_key: str, budget: float, query: str, candidates: list[Merged]
) -> tuple[str, list[tuple[Merged, float | None]]]:
    fallback: list[tuple[Merged, float | None]] = [(item, None) for item in candidates]
    if not base_url or not api_key:
        return "unavailable", fallback
    if len(candidates) > MAX_CANDIDATES:
        return "budget_exceeded", fallback
    passages = passage_texts(candidates, MAX_PASSAGE_CHARS)
    if not passages:
        return "no_text", fallback
    if not _slot.acquire(blocking=False):
        return "busy", fallback
    deadline = monotonic() + budget
    try:
        inputs = [query, *(text for _, text in passages)]
        with (
            httpx.Client(timeout=budget, follow_redirects=False, trust_env=False) as client,
            client.stream(
                "POST",
                _url(base_url),
                json={"model": MODEL, "input": inputs},
                headers={"Authorization": f"Bearer {api_key}", "Accept-Encoding": "identity"},
            ) as response,
        ):
            if response.status_code == 429:
                return "busy", fallback
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                if monotonic() >= deadline:
                    return "budget_exceeded", fallback
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    return "budget_exceeded", fallback
                body.extend(chunk)
        query_vector, *vectors = _decode_vectors(body, len(inputs))
        ranked = list(fallback)
        for (index, _), vector in zip(passages, vectors, strict=True):
            score = math.fsum(x * y for x, y in zip(query_vector, vector, strict=True))
            ranked[index] = candidates[index], max(-1.0, min(1.0, score))
        if monotonic() >= deadline:
            return "budget_exceeded", fallback
    except httpx.TimeoutException:
        return "budget_exceeded", fallback
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, OverflowError, RecursionError) as error:
        logger.warning("remote literature ranking unavailable (%s)", type(error).__name__)
        return "unavailable", fallback
    finally:
        _slot.release()
    ranked.sort(key=lambda row: -row[1] if row[1] is not None else math.inf)
    return "semantic", ranked
