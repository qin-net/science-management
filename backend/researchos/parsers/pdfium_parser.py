"""pypdfium2-based extractor: text lines with real, verified page coordinates.

It is the default because it needs no model download and runs in seconds. It does not
reconstruct document structure (headings/sections/tables); Docling does that at much
higher cost. The warning below says so explicitly rather than implying paragraph
structure we did not compute.

Lines come from per-character iteration rather than count_rects/get_text_bounded: bounded
reads duplicated characters on 7 of 15 pages of a real paper, see specs/spikes.

Figures and tables are found by their captions (specs/018). Only embedded images and form
objects count as graphics; a figure drawn with loose vector paths is reported with its
caption alone rather than with a guessed region. A table is located by its own caption
text box: PDFium exposes no table structure, so the caption is the only deterministic
region, and a table whose caption has no usable box keeps bbox=None.
"""

import re
import time
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from pypdfium2 import PdfiumError

from researchos.parsers.base import (
    ParsedBlock,
    ParsedFigure,
    ParseError,
    ParseResult,
    display_bbox,
)

PARSER_NAME = "pdfium"
LINE_BREAKS = {"\r", "\n"}
# PDFium's marker for a hyphen at a line end.
HYPHEN_MARKERS = {"\x02", "￾"}
REPLACEMENT = "�"
MAX_CODE_POINT = 0x10FFFF

# A caption starts a line and has a separator after the number, so "Figure 2 shows" in the
# running text is not one.
CAPTION = re.compile(r"^(Figure|Fig\.|FIGURE|Table|TABLE|图|表)\s*(\d{1,4})\s*[:.：|]")
TABLE_WORDS = {"Table", "TABLE", "表"}
MAX_CAPTION_LINES = 8
MAX_CAPTION_CHARS = 1000
CAPTION_INDENT = 0.01
MAX_FIGURES = 300
# Graphics smaller than this (in page fractions) are logos, bullets or rules.
MIN_GRAPHIC_SIDE = 0.03
# Larger than this is a page background or a scan, not a figure.
MAX_GRAPHIC_AREA = 0.8
# How far below its graphics a caption may sit, as a fraction of the page height.
MAX_CAPTION_GAP = 0.3
RENDER_SCALE = 2.0
MAX_RENDER_SIDE = 2400
CROP_PAD = 0.005
GRAPHIC_TYPES = (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_FORM)

MAX_PAGE_CHAR_BOXES = 12_000
MAX_DOCUMENT_CHAR_BOXES = 250_000

RawBox = tuple[float, float, float, float]
Line = tuple[str, RawBox, list[RawBox | None]]
Box = list[float]


def _char(code: int) -> str:
    if not code:
        return ""
    if code > MAX_CODE_POINT:
        return REPLACEMENT
    return chr(code)


def _bounds(boxes: list[RawBox]) -> RawBox:
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _code_point_boxes(
    chars: list[str], boxes: list[RawBox | None], decoded: str
) -> list[RawBox | None]:
    if len(chars) == len(decoded):
        return boxes
    merged = []
    index = 0
    for char in decoded:
        # PDFium may represent a supplementary character as a single value or as two units.
        width = 2 if ord(char) > 0xFFFF and 0xD800 <= ord(chars[index]) <= 0xDBFF else 1
        candidates = [box for box in boxes[index : index + width] if box is not None]
        merged.append(_bounds(candidates) if candidates else None)
        index += width
    return merged


def _page_lines(textpage) -> list[Line]:
    lines = []
    chars: list[str] = []
    boxes: list[RawBox | None] = []

    def flush() -> None:
        units = "".join(chars).encode("utf-16-le", errors="surrogatepass")
        decoded = units.decode("utf-16-le", errors="replace")
        text = decoded.strip()
        visible = [box for box in boxes if box is not None]
        if text and visible:
            start = len(decoded) - len(decoded.lstrip())
            by_char = _code_point_boxes(chars, boxes, decoded)[start : start + len(text)]
            lines.append((text, _bounds(visible), by_char))
        chars.clear()
        boxes.clear()

    for index in range(textpage.count_chars()):
        char = _char(raw.FPDFText_GetUnicode(textpage, index))
        if char in LINE_BREAKS:
            flush()
            continue
        if not char:
            continue
        chars.append("-" if char in HYPHEN_MARKERS else char)
        # Whitespace and synthesized characters have no reliable ink position.
        box = None
        if char.strip() and not raw.FPDFText_IsGenerated(textpage, index):
            candidate = textpage.get_charbox(index)
            if candidate[2] > candidate[0] and candidate[3] > candidate[1]:
                box = candidate
        boxes.append(box)
    flush()
    return lines


def _overlaps(a: Box, b: Box) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0])


def _union(boxes: list[Box]) -> Box:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _captions(located: list[tuple[str, Box]]) -> list[dict]:
    """Caption lines plus the lines that continue them directly below."""
    found = []
    for index, (text, box) in enumerate(located):
        match = CAPTION.match(text)
        if not match:
            continue
        parts, caption_box = [text], list(box)
        line_height = box[3] - box[1]
        for follower, follower_box in located[index + 1 : index + MAX_CAPTION_LINES]:
            # Lines of one paragraph sit closer than a paragraph break.
            gap = follower_box[1] - caption_box[3]
            if CAPTION.match(follower) or not -line_height / 2 <= gap <= line_height * 0.6:
                break
            # A caption paragraph keeps its left edge; table rows below it do not.
            if abs(follower_box[0] - box[0]) > CAPTION_INDENT:
                break
            parts.append(follower)
            caption_box = _union([caption_box, follower_box])
        word = match.group(1)
        found.append(
            {
                "kind": "table" if word in TABLE_WORDS else "figure",
                "label": f"{word} {int(match.group(2))}",
                "number": int(match.group(2)),
                "caption": " ".join(parts)[:MAX_CAPTION_CHARS],
                "caption_bbox": caption_box,
            }
        )
    return found


def _graphics(page, page_box, rotation) -> list[Box]:
    boxes = []
    for obj in page.get_objects(filter=GRAPHIC_TYPES, max_depth=0):
        left, bottom, right, top = obj.get_bounds()
        box = display_bbox(left, bottom, right, top, page_box, rotation)
        width, height = box[2] - box[0], box[3] - box[1]
        if min(width, height) >= MIN_GRAPHIC_SIDE and width * height <= MAX_GRAPHIC_AREA:
            boxes.append(box)
    return boxes


def _attach(captions: list[dict], graphics: list[Box]) -> list[Box | None]:
    """Each figure graphic goes to the nearest figure caption below it in the same column.

    A table has no graphic to attach (PDFium exposes no table structure), so its
    determinable region is the located caption box itself. When that box is unavailable,
    the region stays None instead of being invented.
    """
    owned: list[list[Box]] = [[] for _ in captions]
    for graphic in graphics:
        best, best_gap = None, MAX_CAPTION_GAP
        for index, caption in enumerate(captions):
            box = caption["caption_bbox"]
            gap = box[1] - graphic[3]
            if caption["kind"] == "figure" and _overlaps(graphic, box) and -0.01 <= gap:
                if gap <= best_gap:
                    best, best_gap = index, gap
        if best is not None:
            owned[best].append(graphic)
    regions = []
    for caption, boxes in zip(captions, owned, strict=True):
        if boxes:
            regions.append(_union(boxes))
        elif caption["kind"] == "table" and caption["caption_bbox"] is not None:
            regions.append(list(caption["caption_bbox"]))
        else:
            regions.append(None)
    return regions


def _crop(page, boxes: list[Box], names: list[str], out_dir: Path) -> None:
    width, height = page.get_size()
    scale = min(RENDER_SCALE, MAX_RENDER_SIDE / max(width, height))
    image = page.render(scale=scale).to_pil()
    for box, name in zip(boxes, names, strict=True):
        left = max(box[0] - CROP_PAD, 0) * image.width
        top = max(box[1] - CROP_PAD, 0) * image.height
        right = min(box[2] + CROP_PAD, 1) * image.width
        bottom = min(box[3] + CROP_PAD, 1) * image.height
        image.crop((round(left), round(top), round(right), round(bottom))).save(
            out_dir / name, format="PNG"
        )


def _page_figures(
    page, lines: list[Line], page_box, rotation, page_no: int, out_dir: Path | None
) -> list[ParsedFigure]:
    located = []
    for text, box, _ in lines:
        bbox = display_bbox(*box, page_box, rotation)
        if bbox[2] > bbox[0] and bbox[3] > bbox[1]:
            located.append((text, bbox))
    captions = _captions(located)
    if not captions:
        return []
    regions = _attach(captions, _graphics(page, page_box, rotation))
    figures, crops, names = [], [], []
    for index, (caption, region) in enumerate(zip(captions, regions, strict=True)):
        image = None
        if region is not None and out_dir is not None:
            image = f"p{page_no}-{index}.png"
            crops.append(region)
            names.append(image)
        figures.append(ParsedFigure(page_no=page_no, bbox=region, image=image, **caption))
    if crops and out_dir is not None:
        _crop(page, crops, names, out_dir)
    return figures


def parse(path: str, figure_dir: str | None = None) -> ParseResult:
    """`figure_dir` receives a PNG per located figure; without it figures have no image."""
    started = time.monotonic()
    out_dir = Path(figure_dir) if figure_dir else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    try:
        pdf = pdfium.PdfDocument(path)
    except PdfiumError as exc:
        # A corrupt or encrypted file will not get better by retrying.
        raise ParseError("pdf_unreadable", f"PDF could not be opened: {exc}") from exc

    try:
        blocks: list[ParsedBlock] = []
        figures: list[ParsedFigure] = []
        seen: set[tuple[str, int]] = set()
        no_text_pages: list[int] = []
        page_count = len(pdf)
        remaining_document = MAX_DOCUMENT_CHAR_BOXES
        for page_index in range(page_count):
            page = pdf[page_index]
            textpage = page.get_textpage()
            try:
                lines = _page_lines(textpage)
                page_box = page.get_bbox()
                rotation = page.get_rotation()
                found = _page_figures(page, lines, page_box, rotation, page_index + 1, out_dir)
                for figure in found:
                    # Only the first "Figure 3:" counts; a repeat is a reference, not a caption.
                    if (figure.kind, figure.number) not in seen and len(figures) < MAX_FIGURES:
                        seen.add((figure.kind, figure.number))
                        figures.append(figure)
                    elif figure.image and out_dir is not None:
                        (out_dir / figure.image).unlink(missing_ok=True)
            finally:
                textpage.close()
                page.close()
            if not lines:
                no_text_pages.append(page_index + 1)
                blocks.append(
                    ParsedBlock(
                        page_no=page_index + 1,
                        kind="page_text",
                        text="",
                        bbox=None,
                        granularity="page",
                    )
                )
            remaining_page = min(remaining_document, MAX_PAGE_CHAR_BOXES)
            for text, box, raw_char_boxes in lines:
                bbox = display_bbox(*box, page_box, rotation)
                # Text clipped away by the crop box collapses to an edge: it has no location.
                located = bbox[2] > bbox[0] and bbox[3] > bbox[1]
                char_boxes = None
                if located and len(text) <= remaining_page:
                    char_boxes = []
                    for char_box in raw_char_boxes:
                        shown = display_bbox(*char_box, page_box, rotation) if char_box else None
                        char_boxes.append(
                            shown if shown and shown[2] > shown[0] and shown[3] > shown[1] else None
                        )
                    remaining_page -= len(text)
                    remaining_document -= len(text)
                blocks.append(
                    ParsedBlock(
                        page_no=page_index + 1,
                        kind="text_line",
                        text=text,
                        bbox=bbox if located else None,
                        granularity="block" if located else "page",
                        char_boxes=char_boxes,
                    )
                )
        meta = pdf.get_metadata_dict()
    finally:
        pdf.close()

    if len(no_text_pages) == page_count:
        raise ParseError(
            "no_extractable_text",
            "no page has a text layer; this looks like a scan and needs an OCR parser",
        )

    warnings = []
    if no_text_pages:
        warnings.append(
            "pages without extractable text (scanned or image-only): "
            + ", ".join(str(p) for p in no_text_pages[:20])
            + ("..." if len(no_text_pages) > 20 else "")
        )
    warnings.append(
        "structure not reconstructed: blocks are text lines without heading/table labels"
    )
    without_region = sum(1 for figure in figures if figure.bbox is None)
    if without_region:
        warnings.append(
            f"{without_region} figures or tables were found by caption only, without a region"
        )

    author_raw = (meta.get("Author") or "").strip()
    return ParseResult(
        parser=PARSER_NAME,
        parser_version=f"pypdfium2 {pdfium.PYPDFIUM_INFO}, pdfium {pdfium.PDFIUM_INFO}",
        page_count=page_count,
        blocks=blocks,
        title=(meta.get("Title") or "").strip() or None,
        authors=[a.strip() for a in author_raw.replace(";", ",").split(",") if a.strip()],
        pdf_metadata={k: v for k, v in meta.items() if isinstance(v, str) and v.strip()},
        warnings=warnings,
        duration_seconds=round(time.monotonic() - started, 2),
        figures=figures,
    )
