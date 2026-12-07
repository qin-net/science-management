"""Explicit chapter states saved alongside an immutable manuscript version."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


class ManuscriptChapter(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00\r\n]+$")
    status: Literal["planned", "confirmed"]


def _distinct(chapters: list[ManuscriptChapter]) -> list[ManuscriptChapter]:
    if len({chapter.title.casefold() for chapter in chapters}) != len(chapters):
        raise ValueError("chapter titles must be distinct")
    return chapters


ManuscriptChapters = Annotated[
    list[ManuscriptChapter], Field(max_length=40), AfterValidator(_distinct)
]
_CHAPTERS = TypeAdapter(ManuscriptChapters)


def saved_chapters(value: object) -> list[ManuscriptChapter] | None:
    """Old or unrecognizable snapshots have no trustworthy chapter state."""
    try:
        return _CHAPTERS.validate_python(value)
    except ValidationError:
        return None


def _bindings(content: dict) -> set[tuple[str, str]] | None:
    rows = content.get("citations")
    if not isinstance(rows, list):
        return None
    bindings = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        key, block = row.get("key"), row.get("block_id")
        if not isinstance(key, str) or not isinstance(block, str):
            return None
        bindings.add((key, block))
    return bindings


def carry_chapters(previous: dict, current: dict) -> list[ManuscriptChapter] | None:
    """Keep planned chapter names when a caller changes the draft without reconfirming."""
    chapters = saved_chapters(previous.get("chapters"))
    if not chapters:
        return chapters
    old_bindings = _bindings(previous)
    if (
        previous.get("outline") == current["outline"]
        and previous.get("draft") == current["draft"]
        and old_bindings is not None
        and old_bindings == _bindings(current)
    ):
        return chapters
    return [ManuscriptChapter(title=chapter.title, status="planned") for chapter in chapters]


# --- deterministic ordered sections from stored Markdown (WRITE-06) --------------------------
#
# The structure is derived from the text saved in one immutable version and is never stored on
# its own. It is a pure function of the outline and draft: the same text always yields the same
# list. Only real ATX headings are reported; an empty or heading-less text yields no sections.

_SOURCE = Literal["outline", "draft"]
# CommonMark ATX heading: up to three spaces of indent, one to six '#', then the title.
_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
# Optional closing '#' sequence, which must be separated from the title by whitespace.
_CLOSING = re.compile(r"[ \t]+#+[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class ManuscriptSection(BaseModel):
    """One heading of the outline or draft, in the order it appears in that text."""

    model_config = ConfigDict(frozen=True)

    source: _SOURCE
    level: int = Field(ge=1, le=6)
    title: str
    line: int = Field(ge=1)
    offset: int = Field(ge=0)


def _headings(source: _SOURCE, text: str) -> list[ManuscriptSection]:
    sections: list[ManuscriptSection] = []
    if not isinstance(text, str) or not text:
        return sections
    # Fenced code blocks are not Markdown structure; tracking them avoids invented headings.
    fence: tuple[str, int] | None = None
    offset = 0
    for number, raw in enumerate(text.splitlines(keepends=True), start=1):
        line = raw.rstrip("\r\n")
        opened = _FENCE.match(line)
        if opened is not None:
            marker = opened.group(1)
            char, length = marker[0], len(marker)
            if fence is None:
                fence = (char, length)
            elif char == fence[0] and length >= fence[1]:
                fence = None
            offset += len(raw)
            continue
        if fence is None:
            heading = _ATX.match(line)
            if heading is not None:
                title = _CLOSING.sub("", heading.group(2) or "").strip()
                sections.append(
                    ManuscriptSection(
                        source=source,
                        level=len(heading.group(1)),
                        title=title,
                        line=number,
                        offset=offset,
                    )
                )
        offset += len(raw)
    return sections


def section_structure(outline: str = "", draft: str = "") -> list[ManuscriptSection]:
    """Ordered sections from the outline, then from the draft; each keeps its own coordinates.

    Document order is preserved and nothing is synthesized. Empty or heading-less input returns
    an empty list rather than placeholder chapters.
    """
    return [*_headings("outline", outline), *_headings("draft", draft)]
