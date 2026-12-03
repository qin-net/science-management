"""Explicit chapter states saved alongside an immutable manuscript version."""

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
