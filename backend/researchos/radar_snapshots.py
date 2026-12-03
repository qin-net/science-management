"""Persist scope-matched samples for both manual and scheduled Radar capture."""

import uuid
from datetime import UTC

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from researchos.literature.ids import arxiv_id_from_doi, normalize_arxiv_id, normalize_doi, safe_url
from researchos.models import RadarSnapshot

MAX_HISTORY = 100


def _project_results(rows: list[dict]) -> list[dict]:
    results = []
    for row in rows:
        doi = normalize_doi(row["doi"])
        arxiv = normalize_arxiv_id(row["arxiv_id"]) or arxiv_id_from_doi(doi)
        results.append(
            {
                "title": (row["title"] or "").replace("\x00", "")[:500] or None,
                "year": row["year"],
                "doi": doi,
                "arxiv_id": arxiv,
                "sources": row["sources"],
                "url": safe_url(row["landing_url"]),
            }
        )
    return results


def _keys(row: dict) -> set[tuple[str, str]]:
    return {(name, row[name]) for name in ("doi", "arxiv_id") if row[name]}


def _unmatched(rows: list[dict], other: list[dict]) -> list[dict]:
    identities = {key for row in other for key in _keys(row)}
    return [row for row in rows if (keys := _keys(row)) and not keys & identities]


def persist_snapshot(
    db: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    scope: dict,
    scope_key: str,
    report: dict,
    *,
    schedule: dict | None = None,
) -> RadarSnapshot:
    """Caller holds the project row lock and commits the sample with its publication state."""
    sources = {
        source: {name: info.get(name) for name in ("status", "cached", "fetched_at", "count")}
        for source, info in report["sources"].items()
    }
    complete = all(sources.get(source, {}).get("status") == "ok" for source in scope["sources"])
    results = _project_results(report["results"])
    ordered = (
        select(RadarSnapshot)
        .where(RadarSnapshot.project_id == project_id)
        .order_by(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc())
    )
    diff = None
    if complete:
        previous = db.scalar(
            ordered.where(
                RadarSnapshot.scope_key == scope_key, RadarSnapshot.complete.is_(True)
            ).limit(1)
        )
        if previous is not None:
            earlier = previous.payload["results"]
            diff = {
                "baseline_id": str(previous.id),
                "baseline_at": previous.created_at.astimezone(UTC).isoformat(),
                "added": _unmatched(results, earlier),
                "removed": _unmatched(earlier, results),
            }
    payload = {"scope": scope, "sources": sources, "results": results, "diff": diff}
    if schedule is not None:
        payload["schedule"] = schedule
    row = RadarSnapshot(
        project_id=project_id,
        created_by=actor_id,
        scope_key=scope_key,
        complete=complete,
        payload=payload,
    )
    db.add(row)
    db.flush()
    overflow = ordered.with_only_columns(RadarSnapshot.id).offset(MAX_HISTORY)
    db.execute(delete(RadarSnapshot).where(RadarSnapshot.id.in_(overflow)))
    return row
