"""Local literature source stand-ins reached over real sockets.

By default it replays the responses recorded on 2026-10-31 (tests/fixtures/sources). A test
installs a handler to make one source slow, rate limited, truncated and so on. Every request is
logged with its raw request line and the times it started and finished. A path prefix selects
the source. The PubMed, DBLP, Semantic Scholar, IEEE Xplore, ACM view and citation network
fixtures are synthetic.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

FIXTURES = Path(__file__).parent / "fixtures" / "sources"
SOURCES = (
    "arxiv",
    "openalex",
    "crossref",
    "pubmed",
    "dblp",
    "semantic_scholar",
    "ieee",
    "acm",
    "github",
    "zenodo",
    "conference",
)
# ExtRA-03 synthetic payloads. Shapes follow the real GitHub and Zenodo REST documents;
# no HTML page is part of either source.
GITHUB_SEARCH = b"""{
  "total_count": 2,
  "incomplete_results": false,
  "items": [
    {
      "id": 101,
      "name": "attention-is-all-you-need",
      "full_name": "alice/attention-is-all-you-need",
      "owner": {"login": "alice"},
      "description": "Synthetic reference implementation.",
      "html_url": "https://github.com/alice/attention-is-all-you-need",
      "language": "Python",
      "stargazers_count": 42,
      "created_at": "2020-02-03T10:00:00Z"
    },
    {
      "id": 102,
      "name": "transformer-notes",
      "full_name": "bob/transformer-notes",
      "owner": {"login": "bob"},
      "description": "Synthetic teaching notes.",
      "html_url": "https://github.com/bob/transformer-notes",
      "language": "Jupyter Notebook",
      "stargazers_count": 7,
      "created_at": "2022-06-07T10:00:00Z"
    }
  ]
}"""
ZENODO_SEARCH = b"""{
  "hits": {
    "total": 2,
    "hits": [
      {
        "id": "900001",
        "doi": "10.5281/zenodo.900001",
        "metadata": {
          "title": "Synthetic benchmark dataset",
          "creators": [{"name": "Ada Lovelace"}, {"name": "Rui Chen"}],
          "publication_date": "2021-05-06",
          "description": "Synthetic dataset description.",
          "resource_type": {"type": "dataset", "title": "Dataset"}
        },
        "links": {"self_html": "https://zenodo.org/records/900001"}
      },
      {
        "id": "900002",
        "metadata": {
          "title": "Synthetic ablation data",
          "creators": [{"name": "Grace Hopper"}],
          "publication_date": "2023-01-02",
          "description": "Another synthetic dataset.",
          "resource_type": {"type": "dataset", "title": "Dataset"}
        },
        "links": {"self_html": "https://zenodo.org/records/900002"}
      }
    ]
  }
}"""

ARXIV_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom" '
    'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
)
ARXIV_EMPTY = ARXIV_HEAD + "<opensearch:totalResults>0</opensearch:totalResults></feed>"
ARXIV_ERROR = (
    ARXIV_HEAD + "<opensearch:totalResults>1</opensearch:totalResults><entry>"
    "<id>https://arxiv.org/api/errors#incorrect_id_format_for_notanid</id>"
    "<title>Error</title><summary>incorrect id format for notanid</summary></entry></feed>"
)


@dataclass
class Reply:
    status: int = 200
    body: bytes | str = b""
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0
    drop: bool = False  # close the socket without answering
    cut_after: int | None = None  # send only this many body bytes, then close


@dataclass
class Seen:
    request_line: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    started: float
    finished: float = 0.0


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _recorded_headers(name: str) -> dict[str, str]:
    pairs = (line.split(": ", 1) for line in _fixture(name).decode().splitlines() if ": " in line)
    return {key: value for key, value in pairs}


def _json_404(message: str) -> Reply:
    return Reply(404, f'{{"error": "{message}"}}', {"Content-Type": "application/json"})


def default_arxiv(seen: Seen) -> Reply:
    query = seen.query
    ids = query.get("id_list", [""])[0]
    if ids:
        if ids == "notanid":
            return Reply(body=ARXIV_ERROR)
        return Reply(body=_fixture("arxiv-1706.03762.xml") if ids == "1706.03762" else ARXIV_EMPTY)
    if not query.get("search_query", [""])[0]:
        return Reply(body=ARXIV_ERROR)
    return Reply(body=_fixture("arxiv-search.xml"))


def default_openalex(seen: Seen) -> Reply:
    headers = {"Content-Type": "application/json", **_recorded_headers("openalex-headers.txt")}
    if seen.path == "/openalex/works/doi:10.48550/arxiv.1706.03762":
        return Reply(body=_fixture("openalex-citation-root.json"), headers=headers)
    if seen.path == "/openalex/works/doi:10.1038/nature14539":
        return Reply(body=_fixture("openalex-related-root.json"), headers=headers)
    if seen.path.rstrip("/") == "/openalex/works":
        filter_ = seen.query.get("filter", [""])[0]
        if filter_.startswith("openalex:W1002"):
            return Reply(body=_fixture("openalex-citation-references.json"), headers=headers)
        if filter_ == "cites:W1001":
            return Reply(body=_fixture("openalex-citation-incoming.json"), headers=headers)
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=_fixture("openalex-related-authors.json"), headers=headers)
        if filter_ == "primary_topic.id:T10001":
            return Reply(body=_fixture("openalex-related-topic.json"), headers=headers)
        if filter_.startswith("openalex:W3001"):
            return Reply(body=_fixture("openalex-related-references.json"), headers=headers)
        return Reply(body=_fixture("openalex-search.json"), headers=headers)
    return _json_404("not found")


def default_crossref(seen: Seen) -> Reply:
    headers = {"Content-Type": "application/json", **_recorded_headers("crossref-headers.txt")}
    if seen.path.rstrip("/") == "/crossref/works":
        return Reply(body=_fixture("crossref-search.json"), headers=headers)
    if seen.path == "/crossref/works/10.1038/nature14539":
        return Reply(body=_fixture("crossref-work.json"), headers=headers)
    return Reply(404, "Resource not found.", {"Content-Type": "text/plain"})


def default_pubmed(seen: Seen) -> Reply:
    if seen.path == "/pubmed/esearch.fcgi":
        return Reply(body=_fixture("pubmed-esearch.json"))
    if seen.path == "/pubmed/esummary.fcgi":
        return Reply(body=_fixture("pubmed-esummary.json"))
    return _json_404("not found")


def default_dblp(seen: Seen) -> Reply:
    if seen.path == "/dblp/search/publ/api":
        return Reply(
            body=_fixture("dblp-search.json"),
            headers={"Content-Type": "application/json"},
        )
    return _json_404("not found")


def default_semantic_scholar(seen: Seen) -> Reply:
    if seen.path == "/semantic_scholar/graph/v1/paper/search":
        return Reply(
            body=_fixture("semantic-scholar-search.json"),
            headers={"Content-Type": "application/json"},
        )
    return _json_404("not found")


def default_ieee(seen: Seen) -> Reply:
    if seen.path == "/ieee/api/v1/search/articles":
        return Reply(
            body=_fixture("ieee-search.json"), headers={"Content-Type": "application/json"}
        )
    return _json_404("not found")


def default_acm(seen: Seen) -> Reply:
    if seen.path == "/acm/works":
        return Reply(body=_fixture("acm-search.json"), headers={"Content-Type": "application/json"})
    return _json_404("not found")


def default_github(seen: Seen) -> Reply:
    if seen.path == "/github/search/repositories":
        return Reply(body=GITHUB_SEARCH, headers={"Content-Type": "application/json"})
    return _json_404("not found")


def default_zenodo(seen: Seen) -> Reply:
    if seen.path == "/zenodo/api/records":
        return Reply(body=ZENODO_SEARCH, headers={"Content-Type": "application/json"})
    return _json_404("not found")


def default_conference(seen: Seen) -> Reply:
    # The conference view uses the OpenAlex endpoint, so this branch is normally unreachable.
    return Reply(
        body=b'{"results": [], "meta": {"count": 0}}',
        headers={"Content-Type": "application/json"},
    )


Handler = Callable[[Seen], Reply]


class FakeUpstream:
    def __init__(self) -> None:
        self.handlers: dict[str, Handler] = {
            "arxiv": default_arxiv,
            "openalex": default_openalex,
            "crossref": default_crossref,
            "pubmed": default_pubmed,
            "dblp": default_dblp,
            "semantic_scholar": default_semantic_scholar,
            "ieee": default_ieee,
            "acm": default_acm,
            "github": default_github,
            "zenodo": default_zenodo,
            "conference": default_conference,
        }
        self.seen: dict[str, list[Seen]] = {name: [] for name in SOURCES}
        self.lock = threading.Lock()
        fake = self

        class RequestHandler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                source = parts.path.strip("/").split("/")[0]
                seen = Seen(
                    request_line=self.requestline,
                    path=unquote(parts.path),
                    query=parse_qs(parts.query, keep_blank_values=True),
                    headers={k.lower(): v for k, v in self.headers.items()},
                    started=time.monotonic(),
                )
                with fake.lock:
                    fake.seen.setdefault(source, []).append(seen)
                reply = fake.handlers[source](seen) if source in fake.handlers else Reply(404)
                try:
                    self._send(reply)
                finally:
                    seen.finished = time.monotonic()

            def _send(self, reply: Reply) -> None:
                if reply.delay:
                    time.sleep(reply.delay)
                if reply.drop:
                    self.close_connection = True
                    self.connection.close()
                    return
                body = reply.body.encode() if isinstance(reply.body, str) else reply.body
                self.send_response(reply.status)
                for key, value in reply.headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body if reply.cut_after is None else body[: reply.cut_after])
                if reply.cut_after is not None:
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> "FakeUpstream":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def count(self, source: str) -> int:
        return len(self.seen[source])

    def set(self, source: str, handler: Handler | Reply) -> None:
        self.handlers[source] = handler if callable(handler) else (lambda _seen: handler)
