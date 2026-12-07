"""Pure parsers: upstream bytes in, normalized Records out. Missing data stays missing."""

import html
import json
import re
from xml.etree.ElementTree import ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from researchos.literature.ids import (
    arxiv_id_from_doi,
    normalize_arxiv_id,
    normalize_doi,
    safe_url,
)
from researchos.literature.types import BadResponse, Record


class ArxivErrorEntry(BadResponse):
    """arXiv answered HTTP 200 with its own error entry. For an identifier lookup this means
    the ID does not exist; search requests still treat it as a bad response (spec 002 F7)."""

    lookup_not_found = True


ATOM = "{http://www.w3.org/2005/Atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
ARXIV = "{http://arxiv.org/schemas/atom}"

_BLOCKS = re.compile(r"<(script|style)\b.*?</\1\s*>", re.I | re.S)
_TAGS = re.compile(r"</?[A-Za-z][^<>]*>")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MAX_ABSTRACT_WORDS = 20_000


def plain(value: object, limit: int = 20_000) -> str | None:
    """Text only: markup (Crossref JATS, stray HTML) is removed, never interpreted."""
    if not isinstance(value, str):
        return None
    text = _BLOCKS.sub(" ", value)
    text = _TAGS.sub(" ", text) if "<" in text else text
    text = html.unescape(text).replace("\xa0", " ").replace("&nbsp;", " ")
    text = _CONTROL.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Tags that were only separators should not leave "word ," gaps behind.
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text[:limit] or None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _year(value: object) -> int | None:
    year = _int(value)
    return year if year is not None and 1000 <= year <= 3000 else None


# --- arXiv -------------------------------------------------------------------------


def parse_arxiv(body: bytes) -> tuple[list[Record], int | None]:
    try:
        root = fromstring(body, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise BadResponse("arXiv returned XML that could not be read") from exc
    if root.tag != f"{ATOM}feed":
        raise BadResponse("arXiv returned an unexpected document")
    entries = root.findall(f"{ATOM}entry")
    # Bad requests come back as HTTP 200 with a single entry titled "Error".
    for entry in entries:
        entry_id = entry.findtext(f"{ATOM}id") or ""
        if "arxiv.org/api/errors" in entry_id:
            reason = plain(entry.findtext(f"{ATOM}summary")) or "unknown error"
            raise ArxivErrorEntry(f"arXiv rejected the request: {reason[:200]}")
    total_text = root.findtext(f"{OPENSEARCH}totalResults")
    total = int(total_text) if total_text and total_text.strip().isdigit() else None
    records = [_arxiv_entry(entry) for entry in entries]
    return records, total


def _arxiv_entry(entry) -> Record:
    entry_id = entry.findtext(f"{ATOM}id") or ""
    published = entry.findtext(f"{ATOM}published") or ""
    year = _year(int(published[:4])) if published[:4].isdigit() else None
    authors = [
        name
        for author in entry.findall(f"{ATOM}author")
        if (name := plain(author.findtext(f"{ATOM}name"), 500))
    ]
    landing = pdf = None
    for link in entry.findall(f"{ATOM}link"):
        if link.get("rel") == "alternate":
            landing = safe_url(link.get("href"))
        elif link.get("title") == "pdf":
            pdf = safe_url(link.get("href"))
    return Record(
        source="arxiv",
        title=plain(entry.findtext(f"{ATOM}title"), 2000),
        authors=authors,
        year=year,
        doi=normalize_doi(entry.findtext(f"{ARXIV}doi")),
        arxiv_id=normalize_arxiv_id(entry_id),
        abstract=plain(entry.findtext(f"{ATOM}summary")),
        open_access_url=pdf,
        landing_url=landing,
    )


# --- OpenAlex ----------------------------------------------------------------------


def _json(body: bytes, source: str) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise BadResponse(f"{source} returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise BadResponse(f"{source} returned an unexpected document")
    return data


def parse_openalex_search(body: bytes) -> tuple[list[Record], int | None]:
    data = _json(body, "OpenAlex")
    results = data.get("results")
    if not isinstance(results, list):
        raise BadResponse("OpenAlex response has no results list")
    meta = data.get("meta")
    total = _int(meta.get("count")) if isinstance(meta, dict) else None
    return [_openalex_work(work) for work in results if isinstance(work, dict)], total


def parse_openalex_work(body: bytes) -> Record:
    data = _json(body, "OpenAlex")
    if "id" not in data:
        raise BadResponse("OpenAlex response is not a work")
    return _openalex_work(data)


def _abstract_from_index(index: object) -> str | None:
    if not isinstance(index, dict):
        return None
    positions: dict[int, str] = {}
    for word, places in index.items():
        if not isinstance(places, list):
            continue
        for place in places:
            if isinstance(place, int) and 0 <= place < _MAX_ABSTRACT_WORDS:
                positions[place] = str(word)
    return plain(" ".join(positions[i] for i in sorted(positions)))


def _openalex_work(work: dict) -> Record:
    doi = normalize_doi(work.get("doi"))
    arxiv_id = arxiv_id_from_doi(doi)
    locations = [loc for loc in (work.get("locations") or []) if isinstance(loc, dict)]
    primary = work.get("primary_location")
    primary = primary if isinstance(primary, dict) else {}
    for location in locations + [primary]:
        landing = location.get("landing_page_url")
        if arxiv_id is None and isinstance(landing, str) and "arxiv.org/abs/" in landing:
            arxiv_id = normalize_arxiv_id(landing)
    authors = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author")
        name = (author.get("display_name") if isinstance(author, dict) else None) or authorship.get(
            "raw_author_name"
        )
        if cleaned := plain(name, 500):
            authors.append(cleaned)
    origin = primary.get("source")
    venue = plain(origin.get("display_name") if isinstance(origin, dict) else None, 1000)
    best = work.get("best_oa_location")
    best = best if isinstance(best, dict) else {}
    open_access = work.get("open_access")
    open_access = open_access if isinstance(open_access, dict) else {}
    return Record(
        source="openalex",
        title=plain(work.get("title") or work.get("display_name"), 2000),
        authors=authors,
        year=_year(work.get("publication_year")),
        venue=venue,
        doi=doi,
        arxiv_id=arxiv_id,
        abstract=_abstract_from_index(work.get("abstract_inverted_index")),
        citations=_int(work.get("cited_by_count")),
        open_access_url=safe_url(best.get("pdf_url"))
        or safe_url(open_access.get("oa_url"))
        or safe_url(best.get("landing_page_url")),
        landing_url=safe_url(primary.get("landing_page_url")),
    )


# --- Crossref ----------------------------------------------------------------------


def parse_crossref_search(body: bytes) -> tuple[list[Record], int | None]:
    data = _json(body, "Crossref")
    message = data.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("items"), list):
        raise BadResponse("Crossref response has no items list")
    items = message["items"]
    total = _int(message.get("total-results"))
    return [_crossref_item(item) for item in items if isinstance(item, dict)], total


def parse_crossref_work(body: bytes) -> Record:
    data = _json(body, "Crossref")
    message = data.get("message")
    if not isinstance(message, dict) or "DOI" not in message:
        raise BadResponse("Crossref response is not a work")
    return _crossref_item(message)


def _first(value: object) -> object:
    return value[0] if isinstance(value, list) and value else None


def _crossref_year(item: dict) -> int | None:
    for key in ("issued", "published", "published-print", "published-online"):
        parts = item.get(key)
        parts = parts.get("date-parts") if isinstance(parts, dict) else None
        first = _first(parts)
        year = _year(_first(first))  # [[null]] means the year is unknown
        if year is not None:
            return year
    return None


def _crossref_item(item: dict) -> Record:
    authors = []
    for author in item.get("author") or []:
        if not isinstance(author, dict):
            continue
        given, family = author.get("given"), author.get("family")
        name = " ".join(p for p in (given, family) if isinstance(p, str) and p.strip())
        if cleaned := plain(name or author.get("name"), 500):
            authors.append(cleaned)
    doi = normalize_doi(item.get("DOI"))
    return Record(
        source="crossref",
        title=plain(_first(item.get("title")), 2000),
        authors=authors,
        year=_crossref_year(item),
        venue=plain(_first(item.get("container-title")), 1000),
        doi=doi,
        arxiv_id=arxiv_id_from_doi(doi),
        abstract=plain(item.get("abstract")),
        citations=_int(item.get("is-referenced-by-count")),
        landing_url=safe_url(item.get("URL")),
    )


# --- PubMed ------------------------------------------------------------------------


def parse_pubmed_ids(body: bytes, limit: int) -> tuple[list[str], int]:
    data = _json(body, "PubMed ESearch").get("esearchresult")
    if not isinstance(data, dict) or data.get("error"):
        raise BadResponse("PubMed ESearch did not return search results")
    ids, count = data.get("idlist"), data.get("count")
    if (
        not isinstance(ids, list)
        or len(ids) > limit
        or not all(isinstance(uid, str) and re.fullmatch(r"[1-9][0-9]{0,9}", uid) for uid in ids)
        or not isinstance(count, str)
        or not re.fullmatch(r"[0-9]{1,10}", count)
    ):
        raise BadResponse("PubMed ESearch returned invalid PMIDs or result count")
    total = int(count)
    unique_ids = list(dict.fromkeys(ids))
    if not len(unique_ids) <= total <= 2_147_483_647 or (total > 0 and not unique_ids):
        raise BadResponse("PubMed ESearch returned an inconsistent result count")
    return unique_ids, total


def parse_pubmed_summaries(body: bytes, ids: list[str]) -> list[Record]:
    data = _json(body, "PubMed ESummary").get("result")
    if not isinstance(data, dict) or not isinstance(data.get("uids"), list):
        raise BadResponse("PubMed ESummary did not return document summaries")
    listed_ids = {uid for uid in data["uids"] if isinstance(uid, str)}
    records = []
    for uid in ids:
        item = data.get(uid) if uid in listed_ids else None
        if isinstance(item, dict) and item.get("uid") == uid and not item.get("error"):
            records.append(_pubmed_item(uid, item))
    if ids and not records:
        raise BadResponse("PubMed ESummary returned no summaries for the requested PMIDs")
    return records


def _pubmed_item(uid: str, item: dict) -> Record:
    authors = item.get("authors")
    raw_ids = item.get("articleids")
    article_ids = [
        identifier
        for identifier in (raw_ids if isinstance(raw_ids, list) else [])
        if isinstance(identifier, dict)
    ]
    names = [
        name
        for author in (authors if isinstance(authors, list) else [])
        if isinstance(author, dict) and (name := plain(author.get("name"), 500))
    ]
    doi = next(
        (
            value
            for identifier in article_ids
            if identifier.get("idtype") == "doi"
            and (value := normalize_doi(plain(identifier.get("value"), 256)))
        ),
        None,
    )
    pmcid = next(
        (
            value
            for identifier in article_ids
            if identifier.get("idtype") == "pmc"
            and isinstance((value := identifier.get("value")), str)
            and re.fullmatch(r"PMC[1-9][0-9]{0,11}", value)
        ),
        None,
    )
    year = None
    for field in ("pubdate", "epubdate"):
        if match := re.match(r"([0-9]{4})\b", plain(item.get(field), 100) or ""):
            year = _year(int(match.group(1)))
            if year is not None:
                break
    return Record(
        source="pubmed",
        title=plain(item.get("title"), 2000),
        authors=names,
        year=year,
        venue=plain(item.get("fulljournalname"), 1000) or plain(item.get("source"), 1000),
        doi=doi,
        arxiv_id=arxiv_id_from_doi(doi),
        landing_url=f"https://pubmed.ncbi.nlm.nih.gov/{uid}/",
        pmid=uid,
        pmcid=pmcid,
    )


# --- DBLP --------------------------------------------------------------------------


def parse_dblp_search(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    result = _json(body, "DBLP").get("result")
    if not isinstance(result, dict):
        raise BadResponse("DBLP returned no search result")
    status = result.get("status")
    if isinstance(status, dict) and status.get("@code") not in ("200", 200):
        raise BadResponse("DBLP reported a search error")
    hits = result.get("hits")
    if not isinstance(hits, dict):
        raise BadResponse("DBLP response has no publication hits")
    raw_total = hits.get("@total")
    if isinstance(raw_total, str) and re.fullmatch(r"[0-9]{1,10}", raw_total):
        raw_total = int(raw_total)
    total = _int(raw_total)
    if total is None or total > 2_147_483_647:
        raise BadResponse("DBLP returned an invalid hit count")
    if total == 0:
        return [], 0

    items = hits.get("hit")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        raise BadResponse("DBLP response has no publication list")
    records = [
        _dblp_item(info)
        for hit in items[:limit]
        if isinstance(hit, dict) and isinstance((info := hit.get("info")), dict)
    ]
    if not records:
        raise BadResponse("DBLP returned no usable publication records")
    return records, total


def _dblp_item(info: dict) -> Record:
    authors = info.get("authors")
    people = authors.get("author") if isinstance(authors, dict) else None
    if not isinstance(people, list):
        people = [people]
    names = [
        name
        for person in people
        if (name := plain(person.get("text") if isinstance(person, dict) else person, 500))
    ]
    year = info.get("year")
    if isinstance(year, str) and re.fullmatch(r"[0-9]{4}", year):
        year = int(year)
    doi = normalize_doi(plain(info.get("doi"), 255))
    key = info.get("key")
    landing = None
    if (
        isinstance(key, str)
        and len(key) <= 255
        and re.fullmatch(r"(?:[A-Za-z0-9_.:-]+/)+[A-Za-z0-9_.:-]+", key)
        and all(segment not in (".", "..") for segment in key.split("/"))
    ):
        landing = f"https://dblp.org/rec/{key}"
    return Record(
        source="dblp",
        title=plain(info.get("title"), 2000),
        authors=names,
        year=_year(year),
        venue=plain(info.get("venue"), 1000),
        doi=doi,
        arxiv_id=arxiv_id_from_doi(doi),
        landing_url=landing,
    )


# --- OpenAlex citation network ---------------------------------------------------


def _openalex_work_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(?:https://openalex\.org/)?(W[1-9][0-9]{0,19})", value)
    return match[1] if match else None


def _openalex_reference_ids(item: dict, own_id: str) -> list[str] | None:
    references = item.get("referenced_works")
    if not isinstance(references, list):
        return None
    return list(dict.fromkeys(
        work_id for value in references
        if (work_id := _openalex_work_id(value)) and work_id != own_id
    ))


def _openalex_citation_record(item: dict) -> Record | None:
    work_id = _openalex_work_id(item.get("id"))
    if not work_id:
        return None
    return Record(
        source="openalex",
        openalex_id=work_id,
        title=plain(item.get("title"), 2000),
        year=_year(item.get("publication_year")),
        doi=normalize_doi(plain(item.get("doi"), 255)),
        landing_url=f"https://openalex.org/{work_id}",
    )


def parse_citation_lookup(body: bytes, doi: str) -> tuple[list[Record], int | None]:
    item = _json(body, "OpenAlex")
    root = _openalex_citation_record(item)
    if root is None:
        raise BadResponse("OpenAlex returned an invalid work identifier")
    locations = item.get("locations")
    aliases = {
        normalize_doi(plain(location.get("doi"), 255))
        for location in (locations if isinstance(locations, list) else [])
        if isinstance(location, dict)
    }
    if doi != root.doi and doi not in aliases:
        raise BadResponse("OpenAlex returned a work that does not match the requested DOI")
    assert root.openalex_id is not None
    root.referenced_work_ids = _openalex_reference_ids(item, root.openalex_id)
    total = _int(item.get("referenced_works_count"))
    if root.referenced_work_ids is not None:
        total = max(total or 0, len(root.referenced_work_ids))
    return [root], min(total, 2_147_483_647) if total is not None else None


def parse_citation_works(
    body: bytes, limit: int, *, cited_id: str | None
) -> tuple[list[Record], int | None]:
    response = _json(body, "OpenAlex")
    items = response.get("results")
    if not isinstance(items, list):
        raise BadResponse("OpenAlex returned an invalid citation result list")
    meta = response.get("meta")
    count = _int(meta.get("count")) if isinstance(meta, dict) else None
    records: dict[str, Record] = {}
    for item in items[:limit]:
        if not isinstance(item, dict) or not (record := _openalex_citation_record(item)):
            continue
        assert record.openalex_id is not None
        if cited_id and cited_id not in (_openalex_reference_ids(item, record.openalex_id) or []):
            continue
        records.setdefault(record.openalex_id, record)
    if count is not None:
        count = min(max(count, len(records)), 2_147_483_647)
    return list(records.values()), count


# --- OpenAlex related research ---------------------------------------------------


_OPENALEX_AUTHOR_ID = re.compile(r"(?:https://openalex\.org/)?(A[1-9][0-9]{0,19})")
_OPENALEX_TOPIC_ID = re.compile(r"(?:https://openalex\.org/)?(T[1-9][0-9]{0,19})")


def _openalex_entity_id(value: object, pattern: re.Pattern) -> str | None:
    if not isinstance(value, str):
        return None
    match = pattern.fullmatch(value)
    return match[1] if match else None


def _openalex_related_record(item: dict) -> Record | None:
    work_id = _openalex_work_id(item.get("id"))
    if not work_id:
        return None
    authors: list[str] = []
    author_ids: list[str] = []
    author_id_names: list[str] = []
    for authorship in item.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author")
        if not isinstance(author, dict):
            continue
        name = plain(author.get("display_name") or authorship.get("raw_author_name"), 500)
        if name:
            authors.append(name)
        if author_id := _openalex_entity_id(author.get("id"), _OPENALEX_AUTHOR_ID):
            author_ids.append(author_id)
            author_id_names.append(name or "")
    primary = item.get("primary_location")
    primary = primary if isinstance(primary, dict) else {}
    origin = primary.get("source")
    venue = plain(origin.get("display_name") if isinstance(origin, dict) else None, 1000)
    topic = item.get("primary_topic")
    topic = topic if isinstance(topic, dict) else {}
    return Record(
        source="openalex",
        openalex_id=work_id,
        title=plain(item.get("title"), 2000),
        authors=authors,
        author_ids=author_ids,
        author_id_names=author_id_names,
        year=_year(item.get("publication_year")),
        venue=venue,
        doi=normalize_doi(plain(item.get("doi"), 255)),
        citations=_int(item.get("cited_by_count")),
        primary_topic_id=_openalex_entity_id(topic.get("id"), _OPENALEX_TOPIC_ID),
        primary_topic_name=plain(topic.get("display_name"), 1000),
        landing_url=f"https://openalex.org/{work_id}",
    )


def parse_related_root(
    body: bytes, *, doi: str | None = None, openalex_id: str | None = None
) -> tuple[list[Record], int | None]:
    item = _json(body, "OpenAlex")
    root = _openalex_related_record(item)
    if root is None:
        raise BadResponse("OpenAlex returned an invalid work identifier")
    if openalex_id is not None:
        if root.openalex_id != openalex_id:
            raise BadResponse("OpenAlex returned a work that does not match the requested ID")
    else:
        locations = item.get("locations")
        aliases = {
            normalize_doi(plain(location.get("doi"), 255))
            for location in (locations if isinstance(locations, list) else [])
            if isinstance(location, dict)
        }
        if doi != root.doi and doi not in aliases:
            raise BadResponse("OpenAlex returned a work that does not match the requested DOI")
    assert root.openalex_id is not None
    root.referenced_work_ids = _openalex_reference_ids(item, root.openalex_id)
    total = _int(item.get("referenced_works_count"))
    if root.referenced_work_ids is not None:
        total = max(total or 0, len(root.referenced_work_ids))
    return [root], min(total, 2_147_483_647) if total is not None else None


def parse_related_works(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    response = _json(body, "OpenAlex")
    items = response.get("results")
    if not isinstance(items, list):
        raise BadResponse("OpenAlex returned an invalid related result list")
    meta = response.get("meta")
    count = _int(meta.get("count")) if isinstance(meta, dict) else None
    records: dict[str, Record] = {}
    for item in items[:limit]:
        if not isinstance(item, dict) or not (record := _openalex_related_record(item)):
            continue
        assert record.openalex_id is not None
        records.setdefault(record.openalex_id, record)
    if count is not None:
        count = min(max(count, len(records)), 2_147_483_647)
    return list(records.values()), count


# --- Semantic Scholar ------------------------------------------------------------


def parse_semantic_scholar_search(body: bytes, limit: int) -> tuple[list[Record], int]:
    payload = _json(body, "Semantic Scholar")
    total, items = _int(payload.get("total")), payload.get("data")
    if total == 0 and items is None:
        return [], 0
    if total is None or total > 2_147_483_647 or not isinstance(items, list):
        raise BadResponse("Semantic Scholar returned an invalid publication list or count")
    records = []
    for item in items[:limit]:
        paper_id = item.get("paperId") if isinstance(item, dict) else None
        if isinstance(paper_id, str) and re.fullmatch(r"[a-fA-F0-9]{40}", paper_id):
            records.append(_semantic_scholar_item(item, paper_id))
    if (total == 0 and items) or (total > 0 and not records):
        raise BadResponse("Semantic Scholar returned no usable publication records")
    return records, total


def _semantic_scholar_item(item: dict, paper_id: str) -> Record:
    authors = item.get("authors")
    names = [
        name
        for author in (authors if isinstance(authors, list) else [])
        if isinstance(author, dict) and (name := plain(author.get("name"), 500))
    ]
    external_ids = item.get("externalIds")
    identifiers = external_ids if isinstance(external_ids, dict) else {}
    doi = normalize_doi(plain(identifiers.get("DOI"), 255))
    arxiv = normalize_arxiv_id(plain(identifiers.get("ArXiv"), 255)) or arxiv_id_from_doi(doi)
    return Record(
        source="semantic_scholar",
        title=plain(item.get("title"), 2000),
        authors=names,
        year=_year(item.get("year")),
        venue=plain(item.get("venue"), 1000),
        doi=doi,
        arxiv_id=arxiv,
        citations=_int(item.get("citationCount")),
        landing_url=f"https://www.semanticscholar.org/paper/{paper_id.lower()}?utm_source=api",
    )


# --- IEEE Xplore -------------------------------------------------------------------


_IEEE_ARTICLE_NUMBER = re.compile(r"[1-9][0-9]{0,11}")


def parse_ieee_search(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    """Metadata only. The Xplore API is asked for JSON. A missing or malformed document is a
    BadResponse, never an empty result set pretending the search found nothing."""
    data = _json(body, "IEEE Xplore")
    articles = data.get("articles")
    if not isinstance(articles, list):
        raise BadResponse("IEEE Xplore response has no articles list")
    total = _int(data.get("total_records"))
    if total is not None and total > 2_147_483_647:
        raise BadResponse("IEEE Xplore returned an invalid result count")
    if total is not None and total > 0 and not articles:
        raise BadResponse("IEEE Xplore returned an empty page for a positive result count")
    if total is not None and len(articles) > total:
        raise BadResponse("IEEE Xplore returned an inconsistent result count")
    records = [
        record
        for item in articles[:limit]
        if isinstance(item, dict) and (record := _ieee_item(item)) is not None
    ]
    if articles and not records:
        raise BadResponse("IEEE Xplore returned no usable publication records")
    return records, total


def _ieee_item(item: dict) -> Record | None:
    number: str | None = None
    raw_number = item.get("article_number")
    if isinstance(raw_number, int) and not isinstance(raw_number, bool):
        number = str(raw_number)
    elif isinstance(raw_number, str):
        number = raw_number.strip()
    if number is not None and not _IEEE_ARTICLE_NUMBER.fullmatch(number):
        number = None

    people = item.get("authors")
    people = people.get("authors") if isinstance(people, dict) else people
    names = [
        name
        for person in (people if isinstance(people, list) else [])
        if (name := plain(person.get("full_name") if isinstance(person, dict) else person, 500))
    ]
    year = item.get("publication_year")
    if isinstance(year, str) and re.fullmatch(r"[0-9]{4}", year.strip()):
        year = int(year.strip())
    doi = normalize_doi(plain(item.get("doi"), 255))
    title = plain(item.get("article_title") or item.get("title"), 2000)
    if not (title or doi or number):
        return None
    landing = safe_url(item.get("html_url"))
    if landing is None and number:
        landing = f"https://ieeexplore.ieee.org/document/{number}"
    return Record(
        source="ieee",
        title=title,
        authors=names,
        year=_year(year),
        venue=plain(item.get("publication_title"), 1000),
        doi=doi,
        arxiv_id=arxiv_id_from_doi(doi),
        abstract=plain(item.get("abstract")),
        # A pdf_url from Xplore is not evidence of open access; only the record page is kept.
        landing_url=landing,
        ieee_id=number,
    )


# --- ACM Digital Library (Crossref 10.1145 view) -----------------------------------


# --- GitHub repositories (EXTRA-03 code source) -----------------------------------


def parse_github_search(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    """GitHub REST ``search/repositories`` items. Repository names are not papers and keep
    no DOI; the owner is the author and stars are reported as the source's citation count."""
    data = _json(body, "GitHub")
    items = data.get("items")
    if not isinstance(items, list):
        raise BadResponse("GitHub response has no items list")
    total = _int(data.get("total_count"))
    records: list[Record] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        full_name = plain(item.get("full_name"), 1000)
        owner = item.get("owner")
        owner_name = plain(owner.get("login") if isinstance(owner, dict) else None, 500)
        name = full_name or plain(item.get("name"), 1000)
        if name is None:
            continue
        created = item.get("created_at")
        year = (
            _year(int(created[:4]))
            if isinstance(created, str) and created[:4].isdigit()
            else None
        )
        records.append(
            Record(
                source="github",
                title=name,
                authors=[owner_name] if owner_name else [],
                year=year,
                venue=plain(item.get("language"), 200),
                abstract=plain(item.get("description"), 4000),
                citations=_int(item.get("stargazers_count")),
                landing_url=safe_url(item.get("html_url")),
            )
        )
    return records, total


# --- Zenodo datasets (EXTRA-03 dataset source) ------------------------------------


def _zenodo_landing(record: dict) -> str | None:
    links = record.get("links")
    links = links if isinstance(links, dict) else {}
    for key in ("self_html", "html", "self"):
        value = safe_url(links.get(key))
        if value:
            return value
    ident = record.get("id")
    if isinstance(ident, str) and ident.isdigit():
        return f"https://zenodo.org/records/{ident}"
    return None


def parse_zenodo_search(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    """Zenodo ``/api/records`` hits. Only dataset resource types are expected; other types
    are still returned by Zenodo but are not filtered again here, because the query already
    scoped the request and inventing a second filter would hide real answers."""
    data = _json(body, "Zenodo")
    hits = data.get("hits")
    if not isinstance(hits, dict) or not isinstance(hits.get("hits"), list):
        raise BadResponse("Zenodo response has no hits list")
    total = _int(hits.get("total"))
    records: list[Record] = []
    for hit in hits["hits"][:limit]:
        if not isinstance(hit, dict):
            continue
        metadata = hit.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        title = plain(metadata.get("title"), 2000)
        if title is None:
            continue
        authors = []
        for creator in metadata.get("creators") or []:
            if isinstance(creator, dict):
                name = creator.get("name")
            else:
                name = creator
            if cleaned := plain(name, 500):
                authors.append(cleaned)
        published = metadata.get("publication_date")
        year = (
            _year(int(published[:4]))
            if isinstance(published, str) and published[:4].isdigit()
            else None
        )
        # Zenodo may put the DOI in metadata or at the record root.
        doi = normalize_doi(metadata.get("doi") or hit.get("doi"))
        resource = metadata.get("resource_type")
        venue = plain(
            (resource.get("title") if isinstance(resource, dict) else None)
            or metadata.get("publisher"),
            500,
        )
        records.append(
            Record(
                source="zenodo",
                title=title,
                authors=authors,
                year=year,
                venue=venue,
                doi=doi,
                abstract=plain(metadata.get("description"), 4000),
                landing_url=_zenodo_landing(hit),
            )
        )
    return records, total


def parse_acm_search(body: bytes, limit: int) -> tuple[list[Record], int | None]:
    """Crossref items are only kept and relabelled when their DOI is under ACM's prefix."""
    records, total = parse_crossref_search(body)
    acm: list[Record] = []
    for record in records:
        if record.doi and record.doi.startswith("10.1145/"):
            record.source = "acm"
            acm.append(record)
    if records and not acm:
        raise BadResponse("Crossref returned no ACM records for the ACM view")
    # If upstream ignored the prefix filter, do not report its larger count as ACM's.
    if total is not None and len(acm) != len(records):
        total = len(acm)
    return acm[:limit], total
