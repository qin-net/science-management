"""One-hop provider-verified citation network for a public paper identifier."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from researchos.config import Settings
from researchos.literature import gateway, parsers
from researchos.literature import sources as http
from researchos.literature.ids import normalize_arxiv_id, normalize_doi
from researchos.literature.types import Record, SourceOutcome

SOURCE = "openalex"
LIMIT = 20


def public_doi(doi: str | None, arxiv_id: str | None) -> str | None:
    if doi and (value := normalize_doi(doi)) and all(char.isprintable() for char in value):
        return value
    if (arxiv := normalize_arxiv_id(arxiv_id)) is not None:
        return f"10.48550/arxiv.{arxiv}"
    return None


def _neighbors(
    settings: Settings, filter_: str, *, cited_id: str | None = None
) -> SourceOutcome:
    incoming = cited_id is not None
    request = http.build_citation_works(settings, filter_, LIMIT, incoming=incoming)
    key = gateway.cache_key(SOURCE, "citation_neighbors", {"filter": filter_, "limit": LIMIT})
    return gateway.call_source(
        settings,
        SOURCE,
        "search",
        key,
        settings.search_cache_ttl_seconds,
        request,
        lambda body: parsers.parse_citation_works(body, LIMIT, cited_id=cited_id),
        retry=False,
    )


def _node(record: Record) -> dict:
    return {
        "id": record.openalex_id,
        "title": record.title,
        "doi": record.doi,
        "year": record.year,
        "url": record.landing_url,
    }


def _direction(status: str, count: int, total: int | None, message: str | None = None) -> dict:
    return {
        "status": status,
        "count": count,
        "total": total,
        "truncated": total is not None and total > LIMIT,
        "message": message,
    }


def load(settings: Settings, doi: str) -> dict:
    anchor = gateway.call_source(
        settings,
        SOURCE,
        "lookup",
        gateway.cache_key(SOURCE, "citation_lookup", {"doi": doi}),
        settings.search_cache_ttl_seconds,
        http.build_citation_lookup(settings, doi),
        lambda body: parsers.parse_citation_lookup(body, doi),
        retry=False,
    )
    report: dict[str, Any] = {
        "source": SOURCE,
        "status": anchor.status,
        "message": anchor.message,
        "limit": LIMIT,
        "root": None,
        "nodes": [],
        "edges": [],
        "references": None,
        "citations": None,
    }
    if not anchor.records:
        return report

    root = anchor.records[0]
    root_id = root.openalex_id
    assert root_id is not None
    reference_ids = (root.referenced_work_ids or [])[:LIMIT]
    with ThreadPoolExecutor(max_workers=2) as pool:
        incoming = pool.submit(_neighbors, settings, f"cites:{root_id}", cited_id=root_id)
        enrichment = (
            _neighbors(settings, "openalex:" + "|".join(reference_ids)) if reference_ids else None
        )
        cited_by = incoming.result()

    metadata = {
        record.openalex_id: _node(record)
        for record in (enrichment.records if enrichment else [])
    }
    references = [
        metadata.get(work_id) or {
            "id": work_id, "title": None, "doi": None, "year": None,
            "url": f"https://openalex.org/{work_id}",
        }
        for work_id in reference_ids
    ]
    incoming_nodes = [_node(record) for record in cited_by.records]
    nodes = {node["id"]: node for node in [_node(root), *references, *incoming_nodes]}
    edges = [
        *({"from": root_id, "to": work_id, "source": SOURCE} for work_id in reference_ids),
        *({"from": node["id"], "to": root_id, "source": SOURCE} for node in incoming_nodes),
    ]

    reference_status = "ok"
    reference_message = None
    if root.referenced_work_ids is None:
        reference_status = "bad_response"
    elif (
        (enrichment and any(work_id not in metadata for work_id in reference_ids))
        or (anchor.total is not None and len(references) < min(anchor.total, LIMIT))
    ):
        reference_status = "partial"
        reference_message = enrichment.message if enrichment else None
    citation_status = cited_by.status
    if (
        citation_status == "ok"
        and cited_by.total is not None
        and len(incoming_nodes) < min(cited_by.total, LIMIT)
    ):
        citation_status = "partial"

    return {
        **report,
        "root": nodes[root_id],
        "nodes": list(nodes.values()),
        "edges": edges,
        "references": _direction(
            reference_status, len(references), anchor.total, reference_message
        ),
        "citations": _direction(
            citation_status, len(incoming_nodes), cited_by.total, cited_by.message
        ),
    }
