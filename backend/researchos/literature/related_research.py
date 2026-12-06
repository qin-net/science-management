"""On-demand OpenAlex related research: same authors, same topic and key references.

Nothing is persisted beyond the existing source cache. Every recommendation is built from the
fields OpenAlex returned for the root work and for each candidate; missing fields stay missing.
"""

import re
from functools import partial

from researchos.config import Settings
from researchos.literature import gateway, parsers
from researchos.literature import sources as http
from researchos.literature.ids import normalize_doi
from researchos.literature.types import Record, SourceOutcome

SOURCE = "openalex"
LIMIT = 10
AUTHOR_ID_LIMIT = 10
REFERENCE_FETCH_LIMIT = 30
BUCKET_LABELS = {
    "same_author": "同作者其他论文",
    "same_topic": "同主题高被引",
    "key_reference": "关键论文",
}
_OPENALEX_ID = re.compile(r"^(?:https://openalex\.org/)?(W[1-9][0-9]{0,19})/?$")


def public_identifier(
    doi: str | None, source_links: dict | None
) -> tuple[str, str] | None:
    """The first public identifier already stored on the paper, or None.

    DOIs win; otherwise an OpenAlex work ID in the stored source links. Titles, abstracts and
    user-entered names are never used to find the root.
    """
    if doi and (value := normalize_doi(doi)) and all(char.isprintable() for char in value):
        return "doi", value
    if isinstance(source_links, dict):
        raw = source_links.get("openalex_id") or source_links.get("landing_url")
        if isinstance(raw, str) and (match := _OPENALEX_ID.fullmatch(raw.strip())):
            return "openalex", match[1]
    return None


def _lookup(settings: Settings, kind: str, value: str) -> SourceOutcome:
    if kind == "doi":
        request = http.build_related_lookup(settings, doi=value)
        params = {"doi": value}
        parse = partial(parsers.parse_related_root, doi=value)
    else:
        request = http.build_related_lookup(settings, openalex_id=value)
        params = {"openalex_id": value}
        parse = partial(parsers.parse_related_root, openalex_id=value)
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
        lambda body: parsers.parse_related_works(body, LIMIT),
        retry=False,
    )


def _citation_reason(item: dict) -> str | None:
    count = item["cited_by_count"]
    return f"被引 {count} 次" if count is not None else None


def _same_as_root(record: Record, root: Record) -> bool:
    if record.openalex_id is not None and record.openalex_id == root.openalex_id:
        return True
    return bool(record.doi and root.doi and record.doi == root.doi)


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


def _sorted(records: list[Record]) -> list[Record]:
    """OpenAlex is asked for cited_by_count:desc; sort again so fixtures and partial responses
    cannot change the visible order. Python's sort is stable for ties."""
    return sorted(
        records,
        key=lambda record: record.citations if record.citations is not None else -1,
        reverse=True,
    )


def load(settings: Settings, kind: str, value: str) -> dict:
    anchor = _lookup(settings, kind, value)
    report: dict[str, object] = {
        "source": SOURCE,
        "status": anchor.status,
        "message": anchor.message,
        "limit": LIMIT,
        "root": None,
        "items": [],
        "buckets": [],
    }
    if not anchor.records:
        return report

    root = anchor.records[0]
    author_names = {
        author_id: name
        for author_id, name in zip(root.author_ids, root.author_id_names, strict=False)
        if name
    }
    author_ids = list(dict.fromkeys(root.author_ids))[:AUTHOR_ID_LIMIT]
    author_id_set = set(author_ids)
    reference_ids = list(dict.fromkeys(root.referenced_work_ids or []))[:REFERENCE_FETCH_LIMIT]
    reference_id_set = set(reference_ids)

    # Each tuple is (bucket key, upstream filter or None when the root lacks the input).
    plans: list[tuple[str, str | None, int]] = [
        ("same_author", "authorships.author.id:" + "|".join(author_ids) if author_ids else None,
         len(author_ids)),
        ("same_topic", f"primary_topic.id:{root.primary_topic_id}"
         if root.primary_topic_id else None, 1),
        ("key_reference", "openalex:" + "|".join(reference_ids) if reference_ids else None,
         len(reference_ids)),
    ]

    items: dict[str, dict] = {}
    bucket_ids: dict[str, list[str]] = {key: [] for key, _, _ in plans}
    buckets: list[dict] = []
    for key, filter_, considered in plans:
        if filter_ is None:
            buckets.append({
                "key": key,
                "label": BUCKET_LABELS[key],
                **_direction("empty", [], 0, considered),
                "message": (
                    "OpenAlex 未返回作者标识。" if key == "same_author"
                    else "OpenAlex 未返回主题标识。" if key == "same_topic"
                    else "OpenAlex 未返回参考文献标识。"
                ),
            })
            continue
        outcome = _candidates(settings, filter_)
        records = _sorted(outcome.records)
        directions = _direction(outcome.status, records, outcome.total, considered,
                                outcome.message)
        if key == "key_reference" and anchor.total is not None and anchor.total > considered:
            directions["truncated"] = True
            directions["total"] = anchor.total
            directions["message"] = f"只取用前 {considered} 个参考文献标识。"
        for record in records:
            assert record.openalex_id is not None
            if _same_as_root(record, root):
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
        bucket["items"] = [items[item_id] for item_id in dict.fromkeys(bucket_ids[bucket["key"]])]
        bucket["count"] = len(bucket["items"])
    # A group can fetch records that were all excluded as the root; keep the report honest.
    for bucket in buckets:
        if bucket["status"] == "ok" and bucket["fetched"] and not bucket["items"]:
            bucket["message"] = "OpenAlex 只返回了中心文献本身。"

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
