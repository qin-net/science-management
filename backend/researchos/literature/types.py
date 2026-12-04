"""Normalized records shared by the adapters, the cache and the merge step."""

from dataclasses import asdict, dataclass, field

DEFAULT_SOURCES = ("arxiv", "openalex", "crossref")
# EXTRA-03 adds three opt-in views: code (GitHub REST), datasets (Zenodo REST) and
# conference proceedings (the OpenAlex proceedings-article view). They stay out of the
# default selection so existing searches keep their cost and latency.
SOURCES = (
    *DEFAULT_SOURCES,
    "pubmed",
    "dblp",
    "semantic_scholar",
    "ieee",
    "acm",
    "github",
    "zenodo",
    "conference",
)
# These sources do not accept a publication-year range in this slice. The validator rejects
# the combination before any upstream request instead of silently ignoring the filter.
NO_YEAR_SOURCES = frozenset({"dblp", "github", "zenodo"})


@dataclass
class Record:
    source: str
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    citations: int | None = None
    open_access_url: str | None = None
    landing_url: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    # IEEE Xplore's article number, kept so the original record stays reachable.
    ieee_id: str | None = None
    openalex_id: str | None = None
    referenced_work_ids: list[str] | None = None
    # OpenAlex author IDs in authorship order, parallel to `authors` when both come from one
    # response. They keep same-name distinct authors apart for related-research lookups.
    author_ids: list[str] = field(default_factory=list)
    # Display names aligned with `author_ids` (empty string when OpenAlex gave no name).
    author_id_names: list[str] = field(default_factory=list)
    primary_topic_id: str | None = None
    primary_topic_name: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Record":
        return cls(**data)


class BadResponse(Exception):
    """The upstream answered, but not with something usable."""


@dataclass
class SourceOutcome:
    """What one source contributed to a request. `status` is one of the spec 2.3 values, or
    `not_found` for identifier lookups that the source answered with 404."""

    source: str
    status: str
    records: list[Record] = field(default_factory=list)
    total: int | None = None
    message: str | None = None
    cached: bool = False
    fetched_at: str | None = None
    duration_ms: int = 0
    extra: dict = field(default_factory=dict)
