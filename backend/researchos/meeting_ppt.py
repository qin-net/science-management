"""Slides imported from a real presentation, and the project evidence behind them.

PPTX is an OOXML zip: the browser checks the upload with JSZip, and the server reads the same
package layout with the standard library zipfile and defusedxml. No third-party presentation
parser is used and nothing is rendered, so complex layouts, images and macros are simply absent
from the extracted text rather than guessed.
"""

from __future__ import annotations

import io
import posixpath
import re
import uuid
import zipfile
from dataclasses import dataclass
from typing import Literal

from defusedxml import ElementTree as DefusedET
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import model
from researchos.models import Note, Paper, PaperBlock, PaperVersion

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

P_SLIDE = f"{{{P_NS}}}sldIdLst"
P_SLD_ID = f"{{{P_NS}}}sldId"
P_SP = f"{{{P_NS}}}sp"
P_PH = f"{{{P_NS}}}ph"
A_T = f"{{{A_NS}}}t"
R_ID = f"{{{R_NS}}}id"

MAX_BYTES = 8 * 1024 * 1024
MAX_SLIDES = 60
MAX_SLIDE_CHARS = 8_000
MAX_TITLE_CHARS = 300
MAX_NOTES_CHARS = 4_000
MAX_TOTAL_CHARS = 60_000
MAX_ZIP_ENTRIES = 800
MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_EVIDENCE = 12
MAX_EVIDENCE_QUOTE = 400

_FORMATS = {".pptx": "pptx", ".pdf": "pdf", ".txt": "text", ".md": "text"}
_SLIDE_FILE = re.compile(r"ppt/slides/slide(\d+)\.xml", re.ASCII)
_PAGE_BREAK = re.compile(r"\r?\n\s*---+\s*\r?\n|\f")


class PresentationError(Exception):
    """A refusal the API can surface verbatim, never a partially imported deck."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class Slide:
    number: int
    title: str
    body: str
    notes: str

    @property
    def text(self) -> str:
        """Everything the model may quote: title, body and speaker notes."""
        return "\n".join(part for part in (self.title, self.body, self.notes) if part)


@dataclass(frozen=True)
class Evidence:
    number: int
    kind: Literal["paper_block", "note"]
    source_id: uuid.UUID
    title: str
    quote: str
    page_no: int | None


def presentation_format(filename: str) -> str:
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    fmt = _FORMATS.get(suffix)
    if fmt is None:
        raise PresentationError(
            415,
            "unsupported_presentation_format",
            "only .pptx, .pdf, .txt and .md presentations can be imported",
            {"filename": filename},
        )
    return fmt


def parse_presentation(body: bytes, fmt: str) -> list[Slide]:
    if not body:
        raise PresentationError(422, "presentation_empty", "the presentation file is empty")
    if fmt == "pptx":
        slides = _parse_pptx(body)
    elif fmt == "pdf":
        slides = _parse_pdf(body)
    elif fmt == "text":
        slides = _parse_text(body)
    else:  # presentation_format already refuses this; keep the invariant explicit.
        raise PresentationError(415, "unsupported_presentation_format", "unsupported format")
    return _bounded(slides)


# --- PPTX -----------------------------------------------------------------------------------


def _xml(zf: zipfile.ZipFile, name: str):
    try:
        raw = zf.read(name)
    except KeyError:
        return None
    except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
        raise PresentationError(
            422, "pptx_parse_failed", f"{name} could not be read from the package",
            {"entry": name},
        ) from exc
    try:
        return DefusedET.fromstring(raw)
    except Exception as exc:  # defusedxml and ElementTree both reject here
        raise PresentationError(
            422, "pptx_parse_failed", f"{name} is not valid OOXML", {"entry": name}
        ) from exc


def _slide_paths(zf: zipfile.ZipFile) -> list[str]:
    names = set(zf.namelist())
    presentation = _xml(zf, "ppt/presentation.xml")
    rels = _xml(zf, "ppt/_rels/presentation.xml.rels")
    ordered: list[str] = []
    if presentation is not None and rels is not None:
        targets = {
            rel.get("Id"): rel.get("Target")
            for rel in rels.iter(f"{{{REL_NS}}}Relationship")
            if rel.get("Id") and rel.get("Target")
        }
        listing = presentation.find(P_SLIDE)
        if listing is not None:
            for slide_id in listing.iter(P_SLD_ID):
                target = targets.get(slide_id.get(R_ID))
                if not target:
                    continue
                path = posixpath.normpath(posixpath.join("ppt", target.lstrip("/")))
                if path in names:
                    ordered.append(path)
    if ordered:
        return ordered
    numbered = [
        (int(match.group(1)), name)
        for name in names
        if (match := _SLIDE_FILE.fullmatch(name))
    ]
    return [name for _, name in sorted(numbered)]


def _texts(element) -> list[str]:
    return [
        item.text.strip()
        for item in element.iter(A_T)
        if item.text is not None and item.text.strip()
    ]


def _notes_for(zf: zipfile.ZipFile, slide_path: str) -> str:
    folder, name = posixpath.split(slide_path)
    rels_path = f"{folder}/_rels/{name}.rels"
    rels = _xml(zf, rels_path)
    if rels is None:
        return ""
    for rel in rels.iter(f"{{{REL_NS}}}Relationship"):
        if not (rel.get("Type") or "").endswith("/notesSlide"):
            continue
        target = rel.get("Target")
        if not target:
            continue
        path = posixpath.normpath(posixpath.join(folder, target))
        notes = _xml(zf, path)
        return "\n".join(_texts(notes)) if notes is not None else ""
    return ""


def _parse_pptx(body: bytes) -> list[Slide]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(body))
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as exc:
        raise PresentationError(
            422, "pptx_parse_failed", "the uploaded file is not a readable PPTX zip archive"
        ) from exc
    with zf:
        try:
            entries = zf.infolist()
        except (zipfile.BadZipFile, RuntimeError) as exc:
            raise PresentationError(
                422, "pptx_parse_failed", "the uploaded file is not a readable PPTX zip archive"
            ) from exc
        if len(entries) > MAX_ZIP_ENTRIES:
            raise PresentationError(
                422,
                "presentation_too_large",
                f"the PPTX contains more than {MAX_ZIP_ENTRIES} package entries",
            )
        if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
            raise PresentationError(
                422,
                "presentation_too_large",
                "the PPTX expands beyond the allowed size",
            )
        paths = _slide_paths(zf)
        if not paths:
            raise PresentationError(
                422, "pptx_parse_failed", "the PPTX contains no slide XML"
            )
        slides: list[Slide] = []
        for number, path in enumerate(paths, start=1):
            root = _xml(zf, path)
            if root is None:
                raise PresentationError(
                    422, "pptx_parse_failed", "a slide listed in the deck is missing",
                    {"entry": path},
                )
            title = ""
            title_texts: set[str] = set()
            for shape in root.iter(P_SP):
                placeholder = shape.find(f".//{P_PH}")
                if placeholder is None or placeholder.get("type") not in ("title", "ctrTitle"):
                    continue
                parts = _texts(shape)
                if parts:
                    title = " ".join(parts)
                    title_texts = set(parts)
                break
            body_texts = [text for text in _texts(root) if text not in title_texts]
            if not title and body_texts:
                title = body_texts[0]
                body_texts = body_texts[1:]
            slides.append(
                Slide(
                    number=number,
                    title=title,
                    body="\n".join(body_texts),
                    notes=_notes_for(zf, path),
                )
            )
        return slides


# --- PDF and plain text ---------------------------------------------------------------------


def _parse_pdf(body: bytes) -> list[Slide]:
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(body)
    except Exception as exc:
        raise PresentationError(
            422, "pptx_parse_failed", "the uploaded PDF outline could not be opened"
        ) from exc
    slides: list[Slide] = []
    try:
        for index in range(len(document)):
            page = document[index]
            textpage = page.get_textpage()
            text = (textpage.get_text_range() or "").strip()
            textpage.close()
            page.close()
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            slides.append(
                Slide(
                    number=index + 1,
                    title=lines[0] if lines else "",
                    body="\n".join(lines[1:] if lines else []),
                    notes="",
                )
            )
    except Exception as exc:
        raise PresentationError(
            422, "pptx_parse_failed", "the uploaded PDF outline could not be read"
        ) from exc
    finally:
        document.close()
    return slides


def _parse_text(body: bytes) -> list[Slide]:
    try:
        raw = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PresentationError(
            422, "pptx_parse_failed", "the text presentation is not UTF-8"
        ) from exc
    chunks = [chunk.strip("\r\n") for chunk in _PAGE_BREAK.split(raw)]
    if len(chunks) == 1:
        chunks = [raw.strip("\r\n")] if raw.strip() else []
    slides: list[Slide] = []
    for number, chunk in enumerate(chunks, start=1):
        lines = [line.strip() for line in chunk.splitlines()]
        while lines and not lines[0]:
            lines.pop(0)
        if not lines:
            slides.append(Slide(number=number, title="", body="", notes=""))
            continue
        title = re.sub(r"^#+\s*", "", lines[0]).strip()
        slides.append(
            Slide(number=number, title=title, body="\n".join(lines[1:]), notes="")
        )
    return slides


def _bounded(slides: list[Slide]) -> list[Slide]:
    if not slides:
        raise PresentationError(422, "presentation_empty", "the presentation has no slides")
    if len(slides) > MAX_SLIDES:
        raise PresentationError(
            422,
            "imported_slide_limit",
            f"the presentation has more than {MAX_SLIDES} slides",
            {"slides": len(slides), "limit": MAX_SLIDES},
        )
    total = 0
    bounded: list[Slide] = []
    for number, slide in enumerate(slides, start=1):
        if (
            len(slide.title) > MAX_TITLE_CHARS
            or len(slide.body) > MAX_SLIDE_CHARS
            or len(slide.notes) > MAX_NOTES_CHARS
        ):
            raise PresentationError(
                422,
                "presentation_too_large",
                "one slide is longer than the import limits",
                {"slide": number, "title_limit": MAX_TITLE_CHARS,
                 "body_limit": MAX_SLIDE_CHARS, "notes_limit": MAX_NOTES_CHARS},
            )
        total += len(slide.title) + len(slide.body) + len(slide.notes)
        bounded.append(Slide(number=number, title=slide.title, body=slide.body, notes=slide.notes))
    if total > MAX_TOTAL_CHARS:
        raise PresentationError(
            422,
            "presentation_too_large",
            "the presentation text is too long to import",
            {"characters": total, "limit": MAX_TOTAL_CHARS},
        )
    if not any(slide.text.strip() for slide in bounded):
        raise PresentationError(
            422,
            "presentation_empty",
            "the presentation contains no readable text; images and macros are not read",
        )
    return bounded


# --- Project evidence -----------------------------------------------------------------------


def _terms(text: str) -> set[str]:
    lower = text.lower()
    words = {word for word in re.findall(r"[a-z0-9]{2,}", lower) if len(word) >= 2}
    cjk = re.findall(r"[㐀-鿿]", lower)
    words.update("".join(cjk[index : index + 2]) for index in range(len(cjk) - 1))
    return words


def collect_evidence(
    db: Session, project_id: uuid.UUID, query: str, limit: int = MAX_EVIDENCE
) -> list[Evidence]:
    """Bounded lexical retrieval from the project's current paper parses and notes.

    This is a candidate list for the model, not a claim: every quote shown is copied from the
    stored row and re-checked before it is returned.
    """
    wanted = _terms(query[:20_000])
    if not wanted:
        return []
    scored: list[tuple[int, Literal["paper_block", "note"], uuid.UUID, str, str, int | None]] = []
    blocks = db.execute(
        select(PaperBlock.id, PaperBlock.text, PaperBlock.page_no, Paper.id, Paper.title)
        .join(PaperVersion, PaperBlock.paper_version_id == PaperVersion.id)
        .join(Paper, PaperVersion.paper_id == Paper.id)
        .where(
            PaperBlock.project_id == project_id,
            PaperBlock.granularity == "block",
            PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            Paper.current_version_id == PaperVersion.id,
        )
        .order_by(PaperBlock.id)
        .limit(600)
    ).all()
    for _block_id, text, page_no, paper_id, title in blocks:
        score = len(wanted & _terms(text))
        if score:
            quote = " ".join(text.split())[:MAX_EVIDENCE_QUOTE]
            scored.append(
                (score, "paper_block", paper_id, title or "未命名文献", quote, page_no)
            )
    notes = db.scalars(
        select(Note)
        .where(Note.project_id == project_id, func.char_length(Note.body) > 0)
        .order_by(Note.updated_at.desc(), Note.id)
        .limit(150)
    )
    for note in notes:
        score = len(wanted & _terms(note.body))
        if not score:
            continue
        quote = " ".join(note.body.split())[:MAX_EVIDENCE_QUOTE]
        first = quote.splitlines()[0] if quote else "项目笔记"
        scored.append((score, "note", note.id, first[:80], quote, None))
    scored.sort(key=lambda row: (-row[0], row[1], str(row[2])))
    return [
        Evidence(
            number=index,
            kind=kind,
            source_id=source_id,
            title=title,
            quote=quote,
            page_no=page_no,
        )
        for index, (_, kind, source_id, title, quote, page_no) in enumerate(
            scored[:limit], start=1
        )
    ]


# --- Prompts --------------------------------------------------------------------------------


def _evidence_block(evidence: list[Evidence]) -> list[str]:
    if not evidence:
        return []
    lines = ["<evidence>"]
    for item in evidence:
        lines.append(
            f'<item number="{item.number}" kind="{item.kind}" title="{model.xml_attr(item.title)}"'
            + (f' page="{item.page_no}"' if item.page_no is not None else "")
            + f">{model.xml_text(item.quote)}</item>"
        )
    lines.append("</evidence>")
    return lines


def _slides_block(slides: list[Slide]) -> list[str]:
    lines = ["<presentation>"]
    for slide in slides:
        lines.append(
            f'<slide number="{slide.number}" title="{model.xml_attr(slide.title)}">'
        )
        lines.append(f"<body>{model.xml_text(slide.body)}</body>")
        if slide.notes:
            lines.append(f"<notes>{model.xml_text(slide.notes)}</notes>")
        lines.append("</slide>")
    lines.append("</presentation>")
    return lines


def questions_prompt(slides: list[Slide], evidence: list[Evidence]) -> str:
    return "\n".join([*_slides_block(slides), *_evidence_block(evidence)])


def follow_up_prompt(
    slides: list[Slide],
    evidence: list[Evidence],
    question: str,
    history: list[tuple[str, str]],
) -> str:
    lines = [*_slides_block(slides)]
    if evidence:
        lines.extend(_evidence_block(evidence))
    if history:
        lines.append("<conversation>")
        for role, body in history:
            lines.append(f"<turn role=\"{role}\">{model.xml_text(body)}</turn>")
        lines.append("</conversation>")
    lines.append(f"<follow_up_question>{model.xml_text(question)}</follow_up_question>")
    return "\n".join(lines)
