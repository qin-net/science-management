"""Coordinates for selected text on parsed PDF pages."""

from collections.abc import Sequence

from researchos.models import PaperBlock


def range_box(block: PaperBlock, span: Sequence[int] | None) -> list[float] | None:
    if span is None or block.char_boxes is None or len(block.char_boxes) != len(block.text):
        return None
    start, end = span
    if not 0 <= start < end <= len(block.text):
        return None
    boxes = block.char_boxes[start:end]
    chars = block.text[start:end]
    if any(box is None and not char.isspace() for char, box in zip(chars, boxes, strict=True)):
        return None
    ink = [box for box in boxes if box is not None]
    if not ink:
        return None
    return [
        min(box[0] for box in ink),
        min(box[1] for box in ink),
        max(box[2] for box in ink),
        max(box[3] for box in ink),
    ]
