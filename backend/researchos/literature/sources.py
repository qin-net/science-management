"""Request building and bounded HTTP for literature sources. No database access here."""

import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx

from researchos import __version__
from researchos.config import Settings
from researchos.literature import parsers
from researchos.literature.types import SOURCES, BadResponse, Record

MAX_BODY_BYTES = 2 * 1024 * 1024
CONNECT_TIMEOUT = 3.0
PUBMED_SPACING = 0.4
OPENALEX_SELECT = (
    "id,doi,title,publication_year,authorships,cited_by_count,primary_location,"
    "best_oa_location,locations,open_access,abstract_inverted_index"
)
OPENALEX_CITATION_FIELDS = "id,doi,title,publication_year"
OPENALEX_RELATED_FIELDS = (
    "id,doi,title,publication_year,authorships,cited_by_count,primary_location,primary_topic"
)
OPENALEX_RELATED_ROOT_FIELDS = (
    f"{OPENALEX_RELATED_FIELDS},locations,referenced_works,referenced_works_count"
)
CROSSREF_SELECT = (
    "DOI,title,author,issued,published,container-title,abstract,is-referenced-by-count,URL"
)
SEMANTIC_SCHOLAR_FIELDS = "paperId,title,authors,year,venue,externalIds,citationCount"
# ACM Digital Library assigns every record a DOI under this prefix. The "acm" source is a
# Crossref view limited to that prefix, so no ACM page is fetched or scraped.
ACM_DOI_PREFIX = "10.1145/"
# EXTRA-03 sources. The base URLs are environment-driven so tests and self-hosted deployments
# can point at a local stand-in without touching config.py. Production defaults are the real
# public APIs. No HTML page is ever fetched for any of them.
GITHUB_DEFAULT_BASE_URL = "https://api.github.com"
ZENODO_DEFAULT_BASE_URL = "https://zenodo.org"
GITHUB_API_VERSION = "2022-11-28"
# OpenAlex conference view: proceedings articles, not every work hosted in a venue.
CONFERENCE_OPENALEX_FILTER = "type:proceedings-article"
_ARXIV_TERM_DROP = re.compile(r"[^\w.\-]", re.UNICODE)


def github_base_url() -> str:
    return (os.environ.get("GITHUB_API_BASE_URL") or GITHUB_DEFAULT_BASE_URL).rstrip("/")


def zenodo_base_url() -> str:
    return (os.environ.get("ZENODO_BASE_URL") or ZENODO_DEFAULT_BASE_URL).rstrip("/")


def github_token() -> str:
    """Optional operator token. Deliberately independent of SEMANTIC_SCHOLAR_API_KEY."""
    return (os.environ.get("GITHUB_TOKEN") or "").strip()


def source_availability(settings: Settings) -> list[dict]:
    """Deterministic capability report used by the UI before a search or a Radar save.

    ``available`` means the adapter is implemented and would be called. IEEE is the only
    source whose availability depends on deployment configuration. Nothing here makes a
    network request.
    """
    key = ieee_api_key(settings)
    report = []
    for source in SOURCES:
        available = source != "ieee" or bool(key)
        reason = None if available else "ieee_api_key_missing"
        note = None
        if source == "github":
            note = (
                "GitHub repository search uses the public REST API without a token by default; "
                "an optional GITHUB_TOKEN raises the rate limit."
            )
        elif source == "zenodo":
            note = "Dataset records come from the Zenodo REST API (resource type dataset)."
        elif source == "conference":
            note = "Conference view filters OpenAlex works to proceedings articles."
        report.append(
            {
                "name": source,
                "available": available,
                "reason": reason,
                "requires_key": source == "ieee",
                "note": note,
            }
        )
    return report


class FetchTimeout(Exception):
    pass


class FetchUnavailable(Exception):
    pass


@dataclass
class HttpResult:
    status: int
    body: bytes
    headers: httpx.Headers
    parsed: tuple[list[Record], int | None] | None = None


@dataclass
class Request:
    url: str
    params: dict[str, str | int]
    headers: dict[str, str]


# arXiv's index leaves out the usual Lucene English stop words, so `all:is` matches nothing and
# one such word makes an AND query return zero results. Observed live on 2026-10-31:
# "attention is all you need" gave 0 hits, without "is" it gave the paper.
_ARXIV_STOP_WORDS = frozenset(
    "a an and are as at be but by for if in into is it no not of on or such that the their then "
    "there these they this to was will with".split()
)


def arxiv_search_query(query: str, year_from: int | None, year_to: int | None) -> str | None:
    """Every word becomes an `all:` term, except stop words (kept only if nothing else is left).
    Anything that is query syntax in arXiv's grammar is removed from the word first, so user
    input cannot add fields, groups or operators."""
    words = [_ARXIV_TERM_DROP.sub("", word) for word in query.split()]
    words = [word for word in words if word.strip(".-")]
    content = [word for word in words if word.lower() not in _ARXIV_STOP_WORDS]
    terms = [f"all:{term}" for term in content or words]
    if not terms:
        return None
    text = " AND ".join(terms)
    if year_from is not None or year_to is not None:
        low = f"{year_from or 1000:04d}01010000"
        high = f"{year_to or 2999:04d}12312359"
        text += f" AND submittedDate:[{low} TO {high}]"
    return text


def ieee_api_key(settings: Settings) -> str:
    """The configured IEEE Xplore key, or an empty string. Tolerates a plain string so tests
    can set it without constructing a SecretStr."""
    value = settings.ieee_api_key
    get = getattr(value, "get_secret_value", None)
    return str(get()) if callable(get) else str(value or "")


def _headers(settings: Settings, source: str) -> dict[str, str]:
    agent = f"ResearchOS/{__version__}"
    if settings.contact_email:
        agent += f" (mailto:{settings.contact_email})"
    headers = {"User-Agent": agent, "Accept": "application/json, application/atom+xml"}
    if source in ("openalex", "conference") and settings.openalex_api_key:
        # In a header, not the URL: URLs end up in logs and error messages.
        headers["Authorization"] = f"Bearer {settings.openalex_api_key}"
    if source == "semantic_scholar" and settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key.get_secret_value()
    if source == "github":
        # The semantic-scholar key is intentionally never reused for GitHub.
        headers["X-GitHub-Api-Version"] = GITHUB_API_VERSION
        token = github_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def build_search(
    settings: Settings,
    source: str,
    query: str,
    limit: int,
    year_from: int | None,
    year_to: int | None,
) -> Request | None:
    """None means the query has nothing this source can search for."""
    headers = _headers(settings, source)
    if source == "arxiv":
        text = arxiv_search_query(query, year_from, year_to)
        if text is None:
            return None
        return Request(
            f"{settings.arxiv_base_url}/api/query",
            {"search_query": text, "start": 0, "max_results": limit},
            headers,
        )
    if source == "openalex":
        params: dict[str, str | int] = {
            "search": query,
            "select": OPENALEX_SELECT,
            "per_page": limit,
        }
        if year_from is not None and year_to is not None:
            params["filter"] = f"publication_year:{year_from}-{year_to}"
        elif year_from is not None:
            params["filter"] = f"publication_year:>{year_from - 1}"
        elif year_to is not None:
            params["filter"] = f"publication_year:<{year_to + 1}"
        return Request(f"{settings.openalex_base_url}/works", params, headers)
    if source == "pubmed":
        params = {
            "db": "pubmed",
            "term": query,
            "retmax": limit,
            "retmode": "json",
            "sort": "relevance",
            "tool": "researchos",
        }
        if year_from is not None or year_to is not None:
            params.update({
                "datetype": "pdat",
                "mindate": f"{year_from or 1500}/01/01",
                "maxdate": f"{year_to or datetime.now(UTC).year + 1}/12/31",
            })
        if settings.contact_email:
            params["email"] = settings.contact_email
        return Request(f"{settings.pubmed_base_url.rstrip('/')}/esearch.fcgi", params, headers)
    if source == "dblp":
        if year_from is not None or year_to is not None:
            return None
        return Request(
            f"{settings.dblp_base_url.rstrip('/')}/search/publ/api",
            {"q": query, "format": "json", "h": limit, "c": 0},
            headers,
        )
    if source == "semantic_scholar":
        params = {"query": query, "limit": limit, "fields": SEMANTIC_SCHOLAR_FIELDS}
        if year_from is not None or year_to is not None:
            params["year"] = (
                str(year_from) if year_from == year_to else f"{year_from or ''}-{year_to or ''}"
            )
        return Request(
            f"{settings.semantic_scholar_base_url.rstrip('/')}/graph/v1/paper/search",
            params,
            headers,
        )
    if source == "ieee":
        key = ieee_api_key(settings)
        if not key:
            # The search path reports this explicitly before calling here; never send a request
            # with an empty credential and never invent results.
            return None
        ieee_params: dict[str, str | int] = {
            # The Xplore Metadata API takes its credential as a query parameter. It must not be
            # logged; logs.py silences httpx's URL-bearing request line.
            "apikey": key,
            "format": "json",
            "querytext": query,
            "max_records": limit,
            "start_record": 1,
        }
        if year_from is not None:
            ieee_params["start_year"] = year_from
        if year_to is not None:
            ieee_params["end_year"] = year_to
        return Request(
            f"{settings.ieee_base_url.rstrip('/')}/api/v1/search/articles",
            ieee_params,
            headers,
        )
    if source == "acm":
        params = {"query.bibliographic": query, "select": CROSSREF_SELECT, "rows": limit}
        filters = [f"prefix:{ACM_DOI_PREFIX.rstrip('/')}"]
        if year_from is not None:
            filters.append(f"from-pub-date:{year_from}")
        if year_to is not None:
            filters.append(f"until-pub-date:{year_to}")
        params["filter"] = ",".join(filters)
        if settings.contact_email:
            params["mailto"] = settings.contact_email
        return Request(f"{settings.acm_base_url.rstrip('/')}/works", params, headers)
    if source == "github":
        # Repository search only: code file search requires authentication and is not used.
        # Year ranges are rejected by the validator, so the query is sent unchanged.
        return Request(
            f"{github_base_url()}/search/repositories",
            {"q": query, "per_page": limit},
            headers,
        )
    if source == "zenodo":
        # Records API, dataset resource type. No HTML, no token. Year ranges are rejected by
        # the validator rather than guessed at.
        return Request(
            f"{zenodo_base_url()}/api/records",
            {"q": query, "size": limit, "sort": "bestmatch", "type": "dataset"},
            headers,
        )
    if source == "conference":
        filters = [CONFERENCE_OPENALEX_FILTER]
        if year_from is not None:
            filters.append(f"publication_year:>{year_from - 1}")
        if year_to is not None:
            filters.append(f"publication_year:<{year_to + 1}")
        return Request(
            f"{settings.openalex_base_url}/works",
            {
                "search": query,
                "select": OPENALEX_SELECT,
                "per_page": limit,
                "filter": ",".join(filters),
            },
            headers,
        )
    params = {"query.bibliographic": query, "select": CROSSREF_SELECT, "rows": limit}
    filters = []
    if year_from is not None:
        filters.append(f"from-pub-date:{year_from}")
    if year_to is not None:
        filters.append(f"until-pub-date:{year_to}")
    if filters:
        params["filter"] = ",".join(filters)
    if settings.contact_email:
        params["mailto"] = settings.contact_email
    return Request(f"{settings.crossref_base_url}/works", params, headers)


def build_lookup(settings: Settings, source: str, identifier: str) -> Request:
    """`identifier` has already passed the DOI / arXiv ID validators; it is still encoded as
    a path segment so that no character can change the path."""
    headers = _headers(settings, source)
    if source == "arxiv":
        return Request(
            f"{settings.arxiv_base_url}/api/query",
            {"search_query": "", "id_list": identifier, "start": 0, "max_results": 1},
            headers,
        )
    if source == "openalex":
        return Request(
            f"{settings.openalex_base_url}/works/doi:{quote(identifier, safe='/')}",
            {"select": OPENALEX_SELECT},
            headers,
        )
    params: dict[str, str | int] = {}
    if settings.contact_email:
        params["mailto"] = settings.contact_email
    url = f"{settings.crossref_base_url}/works/{quote(identifier, safe='/')}"
    return Request(url, params, headers)


def build_citation_lookup(settings: Settings, doi: str) -> Request:
    return Request(
        f"{settings.openalex_base_url}/works/doi:{quote(doi, safe='/')}",
        {"select": f"{OPENALEX_CITATION_FIELDS},locations,referenced_works,referenced_works_count"},
        _headers(settings, "openalex"),
    )


def build_citation_works(
    settings: Settings, filter_: str, limit: int, *, incoming: bool
) -> Request:
    params: dict[str, str | int] = {
        "filter": filter_,
        "select": OPENALEX_CITATION_FIELDS,
        "per_page": limit,
    }
    if incoming:
        params["select"] = f"{OPENALEX_CITATION_FIELDS},referenced_works"
        params["sort"] = "publication_date:desc"
    return Request(f"{settings.openalex_base_url}/works", params, _headers(settings, "openalex"))


def build_related_lookup(
    settings: Settings, *, doi: str | None = None, openalex_id: str | None = None
) -> Request:
    """One public identifier, never a title: DOI lookups keep the same shape as the citation
    network; OpenAlex IDs are already validated `W…` values from the paper metadata."""
    assert (doi is None) != (openalex_id is None)
    path = f"/works/{openalex_id}" if openalex_id else f"/works/doi:{quote(doi or '', safe='/')}"
    return Request(
        f"{settings.openalex_base_url}{path}",
        {"select": OPENALEX_RELATED_ROOT_FIELDS},
        _headers(settings, "openalex"),
    )


def build_related_works(settings: Settings, filter_: str, limit: int) -> Request:
    return Request(
        f"{settings.openalex_base_url}/works",
        {
            "filter": filter_,
            "select": OPENALEX_RELATED_FIELDS,
            "per_page": limit,
            "sort": "cited_by_count:desc",
        },
        _headers(settings, "openalex"),
    )


def fetch(request: Request, timeout: float) -> HttpResult:
    """One GET with a hard overall deadline and a body cap. Redirects are not followed: the
    hosts are fixed, and a redirect would be a way to reach another one."""
    deadline = time.monotonic() + timeout
    limits = httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout))
    try:
        with httpx.Client(timeout=limits, follow_redirects=False) as client:
            with client.stream(
                "GET", request.url, params=request.params, headers=request.headers
            ) as response:
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
                    raise BadResponse("response is larger than 2 MB")
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BODY_BYTES:
                        raise BadResponse("response is larger than 2 MB")
                    if time.monotonic() > deadline:
                        raise FetchTimeout()
                    chunks.append(chunk)
                return HttpResult(response.status_code, b"".join(chunks), response.headers)
    except httpx.TimeoutException as exc:
        raise FetchTimeout() from exc
    except httpx.TransportError as exc:
        raise FetchUnavailable(type(exc).__name__) from exc
    except httpx.InvalidURL as exc:
        raise FetchUnavailable("invalid url") from exc


def fetch_pubmed_search(request: Request, timeout: float) -> HttpResult:
    """Fetch ESearch and one batch of ESummary over the same gateway lock and time budget."""
    deadline = time.monotonic() + timeout
    search = fetch(request, timeout)
    if not 200 <= search.status < 300:
        return search
    ids, total = parsers.parse_pubmed_ids(search.body, int(request.params["retmax"]))
    if not ids:
        search.parsed = ([], total)
        return search

    remaining = deadline - time.monotonic() - PUBMED_SPACING
    if remaining <= 0:
        raise FetchTimeout()
    time.sleep(PUBMED_SPACING)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FetchTimeout()
    params: dict[str, str | int] = {
        "db": "pubmed",
        "id": ",".join(ids),
        "retmode": "json",
        "tool": "researchos",
    }
    if "email" in request.params:
        params["email"] = str(request.params["email"])
    summary = fetch(
        Request(f"{request.url.rsplit('/', 1)[0]}/esummary.fcgi", params, request.headers),
        remaining,
    )
    if 200 <= summary.status < 300:
        summary.parsed = (parsers.parse_pubmed_summaries(summary.body, ids), total)
    return summary


def retry_after_seconds(headers: httpx.Headers, default: float) -> float:
    raw = headers.get("retry-after", "").strip()
    if raw.isdigit():
        return min(float(raw), 86_400.0)
    if raw:
        try:
            when = parsedate_to_datetime(raw)
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            return min(max((when - datetime.now(UTC)).total_seconds(), 0.0), 86_400.0)
        except (TypeError, ValueError):
            pass
    return default


def parse_search(
    source: str, body: bytes, *, limit: int = 25
) -> tuple[list[Record], int | None]:
    if source == "arxiv":
        return parsers.parse_arxiv(body)
    if source == "openalex":
        return parsers.parse_openalex_search(body)
    if source == "pubmed":
        raise BadResponse("PubMed results require matching document summaries")
    if source == "dblp":
        return parsers.parse_dblp_search(body, limit)
    if source == "semantic_scholar":
        return parsers.parse_semantic_scholar_search(body, limit)
    if source == "ieee":
        return parsers.parse_ieee_search(body, limit)
    if source == "acm":
        return parsers.parse_acm_search(body, limit)
    if source == "github":
        return parsers.parse_github_search(body, limit)
    if source == "zenodo":
        return parsers.parse_zenodo_search(body, limit)
    if source == "conference":
        records, total = parsers.parse_openalex_search(body)
        # The underlying response is OpenAlex, but provenance must name the selected view.
        for record in records:
            record.source = "conference"
        return records, total
    return parsers.parse_crossref_search(body)


def parse_lookup(source: str, body: bytes) -> list[Record]:
    if source == "arxiv":
        records, _ = parsers.parse_arxiv(body)
        return records[:1]
    if source == "openalex":
        return [parsers.parse_openalex_work(body)]
    return [parsers.parse_crossref_work(body)]


def error_reason(body: bytes) -> str | None:
    """The upstream's own explanation of a 400, reduced to short plain text."""
    import json

    try:
        data = json.loads(body)
    except ValueError:
        return parsers.plain(body[:500].decode("utf-8", "replace"), 200)
    if isinstance(data, dict):
        for key in ("message", "error", "detail"):
            value = data.get(key)
            if isinstance(value, str):
                return parsers.plain(value, 200)
            if isinstance(value, list) and value and isinstance(value[0], dict):
                text = value[0].get("message")
                if isinstance(text, str):
                    return parsers.plain(text, 200)
    return None
