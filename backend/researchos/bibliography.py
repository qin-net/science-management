"""Format project bibliographies using local Pandoc citeproc and pinned CSL styles."""

import json
import subprocess
from pathlib import Path
from threading import BoundedSemaphore

from researchos.citations import _flat, link, split_author
from researchos.config import get_settings
from researchos.errors import ApiError
from researchos.models import Paper

STYLES = {
    "apa": "apa.csl",
    "gbt7714-2015": "china-national-standard-gb-t-7714-2015-numeric.csl",
    "gbt7714-2025": "china-national-standard-gb-t-7714-2025-numeric.csl",
}
_STYLES_DIR = Path(__file__).with_name("csl_styles")
_RENDER_SLOT = BoundedSemaphore()
_MAX_INPUT_BYTES = 4 * 1024 * 1024


def _name(value: str) -> dict[str, str]:
    if parts := split_author(value):
        return {"family": parts[0], "given": parts[1]}
    return {"literal": value}


def _reference(paper: Paper) -> dict[str, object]:
    preprint = paper.arxiv_id and not paper.doi
    fields: dict[str, object] = {
        "id": str(paper.id),
        "type": "article" if preprint else "document",
        "title": _flat(paper.title or ""),
    }
    authors = [_name(name) for author in paper.authors if (name := _flat(author))]
    if authors:
        fields["author"] = authors
    if paper.year is not None:
        fields["issued"] = {"date-parts": [[paper.year]]}
    if paper.venue and (venue := _flat(paper.venue)):
        fields["container-title"] = venue
    if paper.doi:
        fields["DOI"] = paper.doi
    if url := link(paper):
        fields["URL"] = url
    if preprint:
        fields["archive"] = "arXiv"
        fields["number"] = paper.arxiv_id
    return fields


def format_bibliography(papers: list[Paper], style: str) -> str:
    references = [_reference(paper) for paper in papers]
    payload = json.dumps(references, ensure_ascii=False).encode("utf-8")
    if len(payload) > _MAX_INPUT_BYTES:
        raise ApiError(422, "citation_data_too_large", "choose a smaller subset of papers")

    if not _RENDER_SLOT.acquire(blocking=False):
        raise ApiError(503, "citation_renderer_busy", "bibliography export is busy")
    try:
        output = subprocess.run(
            [
                get_settings().pandoc_binary,
                "--from=csljson",
                "--to=plain",
                "--sandbox",
                "--wrap=none",
                "--citeproc",
                f"--csl={_STYLES_DIR / STYLES[style]}",
            ],
            input=payload,
            capture_output=True,
            timeout=10,
            check=True,
        )
        rendered = output.stdout.decode("utf-8")
        if not rendered.strip():
            raise ValueError("Pandoc returned no bibliography")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ApiError(
            503, "citation_renderer_unavailable", "bibliography renderer unavailable"
        ) from exc
    finally:
        _RENDER_SLOT.release()
    return rendered
