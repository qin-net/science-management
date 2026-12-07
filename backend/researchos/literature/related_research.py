"""On-demand OpenAlex related research: same authors, same topic and key references.

Nothing is persisted beyond the existing source cache. Every recommendation is built from the
fields OpenAlex returned for the root work and for each candidate; missing fields stay missing.

Upstream JSON is treated as untrusted. Payloads are parsed locally (rather than through the
general search parser) so that malformed shapes, nulls and wrong types degrade to missing
fields instead of exceptions, and every array is bounded before it is copied or sorted. One
bucket's failure never hides the other buckets or invents a recommendation.
"""

import json
import re
from functools import partial

from researchos.config import Settings
from researchos.literature import gateway, parsers
from researchos.literature import sources as http
from researchos.literature.ids import normalize_doi
from researchos.literature.types import BadResponse, Record, SourceOutcome

SOURCE = "openalex"
LIMIT = 10
AUTHOR_ID_LIMIT = 10
REFERENCE_FETCH_LIMIT = 30
# Untrusted arrays. The spec consumes at most LIMIT results and the first few author/reference
# IDs, so anything beyond these caps is never materialized or sorted.
AUTHORSHIP_LIMIT = 200
LOCATION_LIMIT = 100
REFERENCE_LIMIT = 5_000
MAX_TOTAL = 2_147_483_647
BUCKET_LABELS = {
    "same_author": "同作者其他论文",
    "same_topic": "同主题高被引",
    "key_reference": "关键论文",
}
# OpenAlex returns IDs as bare `W…` values and as absolute URLs. A trailing slash is a URL
# normalization detail, not a different work, so all forms collapse to one public ID.
_OPENALEX_HOST = r"(?:https?://(?:www\.)?openalex\.org/)"
_WORK_ID = re.compile(rf"^{_OPENALEX_HOST}?(W[1-9][0-9]{{0,19}})/?$")
_AUTHOR_ID = re.compile(rf"^{_OPENALEX_HOST}?(A[1-9][0-9]{{0,19}})/?$")
_TOPIC_ID = re.compile(rf"^{_OPENALEX_HOST}?(T[1-9][0-9]{{0,19}})/?$")


def public_identifier(
    doi: str | None, source_links: dict | None
) -> tuple[str, str] | None:
    """The first public identifier already stored on the paper, or None.

    DOIs win; otherwise an OpenAlex work ID in the stored source links. Titles, abstracts and
    user-entered names are never used to find the root.
    """
    if (
        isinstance(doi, str)
        and (value := normalize_doi(doi))
        and all(char.isprintable() for char in value)
    ):
        return "doi", value
    if isinstance(source_links, dict):
        raw = source_links.get("openalex_id") or source_links.get("landing_url")
        if isinstance(raw, str) and (match := _WORK_ID.fullmatch(raw.strip())):
            return "openalex", match[1]
    return None


# --- defensive parsing ---------------------------------------------------------------


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise BadResponse("OpenAlex returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise BadResponse("OpenAlex returned an unexpected document")
    return data


def _list(value: object, limit: int) -> list[object]:
    """A real list cut to a fixed bound; every other shape is treated as absent."""
    return value[:limit] if isinstance(value, list) else []


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _year(value: object) -> int | None:
    year = _int(value)
    return year if year is not None and 1000 <= year <= 3000 else None


def _doi(value: object) -> str | None:
    # normalize_doi assumes a string; a list/object must not reach `.strip()`. The cap keeps a
    # hostile multi-megabyte value from becoming a response field.
    return normalize_doi(value[:255]) if isinstance(value, str) else None


def _entity_id(value: object, pattern: re.Pattern[str]) -> str | None:
    if not isinstance(value, str):
        return None
    match = pattern.fullmatch(value.strip())
    return match[1] if match else None


def _related_record(item: dict) -> Record | None:
    """One OpenAlex work, or None when it has no usable public work ID.

    Missing/oversized/typed-wrong fields become empty values. Unicode titles and author names
    are passed through unchanged; no locale-specific normalization is applied.
    """
    work_id = _entity_id(item.get("id"), _WORK_ID)
    if work_id is None:
        return None

    authors: list[str] = []
    author_ids: list[str] = []
    author_id_names: list[str] = []
    for authorship in _list(item.get("authorships"), AUTHORSHIP_LIMIT):
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author")
        author = author if isinstance(author, dict) else {}
        name = parsers.plain(author.get("display_name"), 500)
        if name is None:
            name = parsers.plain(authorship.get("raw_author_name"), 500)
        if name:
            authors.append(name)
        author_id = _entity_id(author.get("id"), _AUTHOR_ID)
        if author_id is not None:
            author_ids.append(author_id)
            author_id_names.append(name or "")

    primary = item.get("primary_location")
    primary = primary if isinstance(primary, dict) else {}
    origin = primary.get("source")
    venue = parsers.plain(
        origin.get("display_name") if isinstance(origin, dict) else None, 1000
    )
    topic = item.get("primary_topic")
    topic = topic if isinstance(topic, dict) else {}
    return Record(
        source="openalex",
        openalex_id=work_id,
        title=parsers.plain(item.get("title"), 2000),
        authors=authors,
        author_ids=author_ids,
        author_id_names=author_id_names,
        year=_year(item.get("publication_year")),
        venue=venue,
        doi=_doi(item.get("doi")),
        citations=_int(item.get("cited_by_count")),
        primary_topic_id=_entity_id(topic.get("id"), _TOPIC_ID),
        primary_topic_name=parsers.plain(topic.get("display_name"), 1000),
        landing_url=f"https://openalex.org/{work_id}",
    )


def _reference_ids(item: dict, own_id: str | None) -> list[str] | None:
    """Valid, unique references in upstream order with the root itself removed.

    None means the root did not carry a `referenced_works` list at all (the group is empty
    because the identifier is missing); an empty list means the list was present but empty.
    """
    references = item.get("referenced_works")
    if not isinstance(references, list):
        return None
    ids: list[str] = []
    seen: set[str] = set()
    for value in references[:REFERENCE_LIMIT]:
        work_id = _entity_id(value, _WORK_ID)
        if work_id is None or work_id == own_id or work_id in seen:
            continue
        seen.add(work_id)
        ids.append(work_id)
    return ids


def _parse_related_root(
    body: bytes, *, doi: str | None = None, openalex_id: str | None = None
) -> tuple[list[Record], int | None]:
    item = _json(body)
    root = _related_record(item)
    if root is None:
        raise BadResponse("OpenAlex returned an invalid work identifier")
    if openalex_id is not None:
        requested = _entity_id(openalex_id, _WORK_ID)
        if requested is None or root.openalex_id != requested:
            raise BadResponse("OpenAlex returned a work that does not match the requested ID")
    else:
        requested = _doi(doi)
        if requested is None:
            raise BadResponse("OpenAlex returned an invalid DOI request")
        aliases: set[str] = set()
        for location in _list(item.get("locations"), LOCATION_LIMIT):
            if isinstance(location, dict) and (alias := _doi(location.get("doi"))):
                aliases.add(alias)
        if requested != root.doi and requested not in aliases:
            raise BadResponse("OpenAlex returned a work that does not match the requested DOI")

    root.referenced_work_ids = _reference_ids(item, root.openalex_id)
    # `referenced_works_count` is the upstream total. The parsed valid-ID count is the floor:
    # a bounded array may expose only part of the list, but self/invalid IDs never inflate it.
    total = _int(item.get("referenced_works_count"))
    if root.referenced_work_ids is not None:
        total = max(total or 0, len(root.referenced_work_ids))
    return [root], min(total, MAX_TOTAL) if total is not None else None


def _parse_related_works(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    response = _json(body)
    items = response.get("results")
    if not isinstance(items, list):
        raise BadResponse("OpenAlex returned an invalid related result list")
    meta = response.get("meta")
    count = _int(meta.get("count")) if isinstance(meta, dict) else None
    records: dict[str, Record] = {}
    # Upstream may ignore per_page. Only this window is considered, and duplicate ID forms
    # collapse first-wins so the output does not depend on how often a work was repeated.
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        record = _related_record(item)
        if record is None:
            continue
        assert record.openalex_id is not None
        records.setdefault(record.openalex_id, record)
    if count is not None:
        count = min(max(count, len(records)), MAX_TOTAL)
    return list(records.values()), count


# --- guarded calls -------------------------------------------------------------------


def _lookup(settings: Settings, kind: str, value: str) -> SourceOutcome:
    if kind == "doi":
        doi = _doi(value)
        if doi is None:
            return SourceOutcome(SOURCE, "bad_request", message="OpenAlex 无法检索这个 DOI")
        request = http.build_related_lookup(settings, doi=doi)
        params = {"doi": doi}
        parse = partial(_parse_related_root, doi=doi)
    else:
        work_id = _entity_id(value, _WORK_ID)
        if work_id is None:
            return SourceOutcome(SOURCE, "bad_request", message="OpenAlex 无法检索这个标识")
        request = http.build_related_lookup(settings, openalex_id=work_id)
        params = {"openalex_id": work_id}
        parse = partial(_parse_related_root, openalex_id=work_id)
    return gateway.call_source(
        settings,
        SOURCE,
        "lookup",
        gateway.cache_key(SOURCE, "related_lookup", params),
        settings.search_cache_ttl_seconds,
        request,
        parse,
        retry=False,
    )


def _candidates(settings: Settings, filter_: str) -> SourceOutcome:
    request = http.build_related_works(settings, filter_, LIMIT)
    return gateway.call_source(
        settings,
        SOURCE,
        "search",
        gateway.cache_key(SOURCE, "related_works", {"filter": filter_, "limit": LIMIT}),
        settings.search_cache_ttl_seconds,
        request,
        lambda body: _parse_related_works(body, LIMIT),
        retry=False,
    )


def _run_candidates(settings: Settings, filter_: str) -> SourceOutcome:
    """One bucket's call. Building the request is inside the guard as well, so even a local
    failure leaves an explicit status instead of aborting the rest of the report."""
    try:
        return _candidates(settings, filter_)
    except Exception:  # noqa: BLE001 - bucket isolation is the point
        return SourceOutcome(
            SOURCE, "unavailable", message="OpenAlex 暂时无法使用，请稍后再试"
        )


# --- report assembly -----------------------------------------------------------------


def _citation_reason(item: dict) -> str | None:
    count = item["cited_by_count"]
    return f"被引 {count} 次" if count is not None else None


def _same_as_root(record: Record, root: Record, root_doi: str | None) -> bool:
    """The root never appears in a recommendation bucket, even when one side dropped the ID or
    the DOI, or when the same values were spelled as different URL forms."""
    if record.openalex_id is not None and record.openalex_id == root.openalex_id:
        return True
    return bool(record.doi and root_doi and record.doi == root_doi)


def _item(record: Record) -> dict:
    return {
        "openalex_id": record.openalex_id,
        "title": record.title,
        "authors": record.authors,
        "year": record.year,
        "venue": record.venue,
        "doi": record.doi,
        "cited_by_count": record.citations,
        "url": record.landing_url or f"https://openalex.org/{record.openalex_id}",
        "buckets": [],
        "reasons": [],
    }


def _bucket_reason(key: str, record: Record, root: Record, author_names: dict[str, str]) -> str:
    if key == "same_author":
        names = list(dict.fromkeys(
            author_names[author_id]
            for author_id in record.author_ids
            if author_id in author_names and author_names[author_id]
        ))
        return f"同一作者（{'、'.join(names)}）" if names else "同一作者"
    if key == "same_topic":
        return f"同主题：{root.primary_topic_name}" if root.primary_topic_name else "同主题"
    return "关键参考文献"


def _direction(status: str, records: list[Record], total: int | None, considered: int,
               message: str | None = None) -> dict:
    return {
        "status": status,
        "count": len(records),
        "total": total,
        "fetched": len(records),
        "considered": considered,
        "truncated": total is not None and total > len(records),
        "message": message,
    }


def _rank(record: Record) -> tuple[int, int]:
    """Citation count first, then the numeric OpenAlex ID.

    The second key makes ties independent of upstream result order, which keeps a page that
    was reordered or extended beyond the fixed fixtures deterministic.
    """
    citations = record.citations if record.citations is not None else -1
    identifier = record.openalex_id or ""
    try:
        number = int(identifier[1:]) if identifier.startswith("W") else MAX_TOTAL
    except ValueError:
        number = MAX_TOTAL
    return (-citations, number)


def _sorted(records: list[Record]) -> list[Record]:
    return sorted(records, key=_rank)


def load(settings: Settings, kind: str, value: str) -> dict:
    report: dict[str, object] = {
        "source": SOURCE,
        "status": "unavailable",
        "message": None,
        "limit": LIMIT,
        "root": None,
        "items": [],
        "buckets": [],
    }
    try:
        anchor = _lookup(settings, kind, value)
    except Exception:  # noqa: BLE001 - a local failure must still return an honest status
        anchor = SourceOutcome(
            SOURCE, "unavailable", message="OpenAlex 暂时无法使用，请稍后再试"
        )
    report["status"] = anchor.status
    report["message"] = anchor.message
    if not anchor.records:
        return report

    root = anchor.records[0]
    # If the root payload omitted `doi`, the identifier that was used to find it (and that the
    # locations[] alias check accepted) is still the stored paper's public DOI.
    root_doi = root.doi or (_doi(value) if kind == "doi" else None)
    author_names: dict[str, str] = {}
    for author_id, name in zip(root.author_ids, root.author_id_names, strict=False):
        if name and author_id not in author_names:
            author_names[author_id] = name
    author_ids = list(dict.fromkeys(root.author_ids))[:AUTHOR_ID_LIMIT]
    author_id_set = set(author_ids)
    reference_ids = list(dict.fromkeys(root.referenced_work_ids or []))
    reference_ids = reference_ids[:REFERENCE_FETCH_LIMIT]
    reference_id_set = set(reference_ids)

    # Each tuple is (bucket key, upstream filter or None when the root lacks the input).
    plans: list[tuple[str, str | None, int]] = [
        (
            "same_author",
            "authorships.author.id:" + "|".join(author_ids) if author_ids else None,
            len(author_ids),
        ),
        (
            "same_topic",
            f"primary_topic.id:{root.primary_topic_id}" if root.primary_topic_id else None,
            1,
        ),
        (
            "key_reference",
            "openalex:" + "|".join(reference_ids) if reference_ids else None,
            len(reference_ids),
        ),
    ]

    items: dict[str, dict] = {}
    bucket_ids: dict[str, list[str]] = {key: [] for key, _, _ in plans}
    buckets: list[dict] = []
    for key, filter_, considered in plans:
        if filter_ is None:
            missing = (
                "OpenAlex 未返回作者标识。" if key == "same_author"
                else "OpenAlex 未返回主题标识。" if key == "same_topic"
                else "OpenAlex 未返回参考文献标识。"
            )
            # For references, the root's declared count still explains a window we could not
            # use at all; the other two groups have no analogous upstream total.
            total = anchor.total if key == "key_reference" else 0
            buckets.append({
                "key": key,
                "label": BUCKET_LABELS[key],
                **_direction("empty", [], total, considered),
                "message": missing,
            })
            continue

        outcome = _run_candidates(settings, filter_)
        records = _sorted(outcome.records)
        directions = _direction(
            outcome.status, records, outcome.total, considered, outcome.message
        )
        if key == "key_reference" and anchor.total is not None and anchor.total > considered:
            window = f"只取用前 {considered} 个参考文献标识。"
            directions["truncated"] = True
            directions["total"] = anchor.total
            # Never replace a failure explanation with the truncation note.
            directions["message"] = (
                f"{outcome.message}；{window}" if outcome.message else window
            )
        for record in records:
            if record.openalex_id is None:
                continue
            if _same_as_root(record, root, root_doi):
                continue
            # Trust the upstream filter only after checking the public identifiers the request
            # actually used: author IDs, never display names; batch extras are ignored.
            if key == "same_author" and not author_id_set.intersection(record.author_ids):
                continue
            if key == "key_reference" and record.openalex_id not in reference_id_set:
                continue
            entry = items.get(record.openalex_id)
            if entry is None:
                entry = _item(record)
                items[record.openalex_id] = entry
            if key not in entry["buckets"]:
                entry["buckets"].append(key)
            reason = _bucket_reason(key, record, root, author_names)
            if reason not in entry["reasons"]:
                entry["reasons"].append(reason)
            bucket_ids[key].append(record.openalex_id)
        directions["count"] = len(set(bucket_ids[key]))
        buckets.append({"key": key, "label": BUCKET_LABELS[key], **directions})

    # The citation count is a property of the work, not a bucket: keep it last in every item.
    for entry in items.values():
        if citation := _citation_reason(entry):
            if citation not in entry["reasons"]:
                entry["reasons"].append(citation)

    # One merged item per OpenAlex work; every group points at the same merged object.
    for bucket in buckets:
        bucket["items"] = [
            items[item_id] for item_id in dict.fromkeys(bucket_ids[bucket["key"]])
        ]
        bucket["count"] = len(bucket["items"])
    # Keep the report honest when a group fetched records but all of them were the root or
    # failed the public-identifier check.
    for bucket in buckets:
        if bucket["status"] == "ok" and bucket["fetched"] and not bucket["items"]:
            bucket["message"] = (
                "OpenAlex 返回的记录均无法归入该组（中心文献或标识不匹配）。"
            )

    return {
        **report,
        "root": {
            "id": root.openalex_id,
            "title": root.title,
            "doi": root.doi,
            "author_ids": root.author_ids,
            "topic": (
                {"id": root.primary_topic_id, "name": root.primary_topic_name}
                if root.primary_topic_id else None
            ),
            "url": root.landing_url or f"https://openalex.org/{root.openalex_id}",
        },
        "items": list(items.values()),
        "buckets": buckets,
    }
