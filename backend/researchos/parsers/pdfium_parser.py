"""pypdfium2-based extractor: text lines with real, verified page coordinates.

It is the default because it needs no model download and runs in seconds. It reconstructs
only what the text layer proves: a conservative heading classification from font size
(the native PDF outline is a page-level fallback when font sizes are flat), plus
caption-located figures and tables. It does not infer paragraphs or table cells; Docling
does that at much higher cost, and the warning below says which structure was actually
computed.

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
from collections import Counter
from pathlib import Path
from statistics import median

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

# A caption starts a line. The number may end the line when the caption itself continues
# on the next line, and a Chinese label may be followed directly by its text. A separator
# or a line end is still required, so "Figure 2 shows" is running text, not a caption.
CAPTION = re.compile(
    r"^(Figure|Fig\.|FIGURE|Table|TABLE|图|表)\s*(\d{1,4})\s*"
    r"(?:[:.：|]|$|(?=[一-鿿]))"
)
TABLE_WORDS = {"Table", "TABLE", "表"}
MAX_CAPTION_LINES = 8
MAX_CAPTION_CHARS = 1000
CAPTION_INDENT = 0.03
MAX_FIGURES = 300

# Heading cues. Numbered and clearly all-caps lines may be only slightly larger than body
# text; unlabelled title-case headings need a clearer size jump. Bold-only headings at
# body size stay undetected rather than guessed.
HEADING_SIZE_RATIO = 1.12
NUMBERED_HEADING_SIZE_RATIO = 1.05
# A slightly larger unlabelled line is only trusted when its font says bold.
HEADING_BOLD_SIZE_RATIO = 1.25
BOLD_FONT_WEIGHT = 600
MAX_HEADING_CHARS = 160
TERMINAL_PUNCTUATION = ".!?;。！？；，,"
NUMBERED_HEADING = re.compile(r"^\d{1,3}(?:\.\d{1,3}){0,3}\.?\s+\S")
CHINESE_NUMBERED_HEADING = re.compile(r"^[一二三四五六七八九十百零〇]+[、.．]\s*\S")
PAGE_NUMBER = re.compile(r"^(?:page|p\.?)?\s*\d{1,4}$", re.IGNORECASE)
AFFILIATION = re.compile(
    r"@|\b(?:university|institute|department|laboratory|school of|college of)\b",
    re.IGNORECASE,
)
MATH_SYMBOL = re.compile(r"[=≈≠≤≥∑∫√±×÷]")
# Two text boxes share a column when a meaningful part of the narrower one overlaps.
MIN_COLUMN_OVERLAP = 0.25
MIN_HEADING_BODY_LINES = 2

# A running header/footer repeats a candidate string at the same place on several pages.
MIN_REPEAT_PAGES = 3
MAX_REPEAT_ENTRIES = 12
REPEAT_Y_TOLERANCE = 0.04
REPEAT_X_TOLERANCE = 0.08
# The profile pass keeps only text, coordinates and sizes, never character boxes.
MAX_PROFILE_LINES = 50_000
# A native outline can confirm sections when font sizes are flat; entries stay page-level.
MAX_OUTLINE_ENTRIES = 500
# A horizontal jump wider than this many line heights on the same baseline is a column or
# cell boundary. PDFium often emits both columns without a newline between them.
COLUMN_GAP_FACTOR = 2.0
COLUMN_GAP_MIN = 8.0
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
Line = tuple[str, RawBox, list[RawBox | None], float, bool]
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
    sizes: list[float] = []
    weights: list[int] = []
    last_box: RawBox | None = None

    def flush() -> None:
        units = "".join(chars).encode("utf-16-le", errors="surrogatepass")
        decoded = units.decode("utf-16-le", errors="replace")
        text = decoded.strip()
        visible = [box for box in boxes if box is not None]
        if text and visible:
            start = len(decoded) - len(decoded.lstrip())
            by_char = _code_point_boxes(chars, boxes, decoded)[start : start + len(text)]
            visible_sizes = [
                size for char, size in zip(chars, sizes, strict=True) if char.strip() and size > 0
            ]
            line_size = float(median(visible_sizes)) if visible_sizes else 0.0
            # Unknown weights (0) are ignored; a line is bold only when its visible glyphs
            # are mostly bold. This keeps substituted fonts conservative.
            visible_weights = [
                weight
                for char, weight in zip(chars, weights, strict=True)
                if char.strip() and weight > 0
            ]
            line_bold = bool(visible_weights) and median(visible_weights) >= BOLD_FONT_WEIGHT
            lines.append((text, _bounds(visible), by_char, line_size, line_bold))
        chars.clear()
        boxes.clear()
        sizes.clear()
        weights.clear()

    for index in range(textpage.count_chars()):
        char = _char(raw.FPDFText_GetUnicode(textpage, index))
        if char in LINE_BREAKS:
            flush()
            last_box = None
            continue
        if not char:
            continue
        # Whitespace and synthesized characters have no reliable ink position.
        box = None
        if char.strip() and not raw.FPDFText_IsGenerated(textpage, index):
            candidate = textpage.get_charbox(index)
            if candidate[2] > candidate[0] and candidate[3] > candidate[1]:
                box = candidate
        if box is not None and last_box is not None:
            # A wide horizontal jump on the same baseline is a column or cell boundary, not
            # a space. PDFium's text stream often carries no newline between columns.
            height = last_box[3] - last_box[1]
            same_line = box[1] < last_box[3] and box[3] > last_box[1]
            if same_line and box[0] - last_box[2] > max(COLUMN_GAP_MIN, COLUMN_GAP_FACTOR * height):
                flush()
                last_box = None
        chars.append("-" if char in HYPHEN_MARKERS else char)
        boxes.append(box)
        sizes.append(round(float(raw.FPDFText_GetFontSize(textpage, index)), 1))
        weights.append(int(raw.FPDFText_GetFontWeight(textpage, index)))
        if box is not None:
            last_box = box
    flush()
    return lines


def _all_caps(text: str) -> bool:
    cased = [char for char in text if char.isalpha() and (char.islower() or char.isupper())]
    return len(cased) >= 4 and all(char.isupper() for char in cased)


def _looks_like_equation(text: str) -> bool:
    if not MATH_SYMBOL.search(text):
        return False
    return len(re.findall(r"[A-Za-z]{3,}", text)) < 2


def _looks_like_author_line(text: str) -> bool:
    if AFFILIATION.search(text):
        return True
    # Author name lists separate people with commas; headings almost never need two.
    return text.count(",") >= 2


def _is_labelled_heading(text: str) -> bool:
    """Numbering or all-caps already says "heading" without relying on weight."""
    return bool(
        NUMBERED_HEADING.match(text) or CHINESE_NUMBERED_HEADING.match(text) or _all_caps(text)
    )


def _is_heading_candidate(text: str, size: float, body_size: float, bold: bool) -> bool:
    stripped = text.strip()
    if body_size <= 0 or not stripped or len(stripped) > MAX_HEADING_CHARS:
        return False
    labelled = _is_labelled_heading(stripped)
    ratio = NUMBERED_HEADING_SIZE_RATIO if labelled else HEADING_SIZE_RATIO
    if size < body_size * ratio:
        return False
    # A regular-weight line only slightly larger than body text is usually a lead-in,
    # attribution or cover sentence. Require real weight or a clear size jump.
    if not labelled and size < body_size * HEADING_BOLD_SIZE_RATIO and not bold:
        return False
    if CAPTION.match(stripped) or PAGE_NUMBER.match(stripped):
        return False
    if not any(char.isalpha() for char in stripped):
        return False
    if stripped[-1] in TERMINAL_PUNCTUATION:
        return False
    return not (_looks_like_equation(stripped) or _looks_like_author_line(stripped))


def _repeat_key(text: str) -> str:
    """Case/space-insensitive text with a trailing page number removed."""
    normalized = " ".join(text.casefold().split())
    return re.sub(r"\s+\d{1,4}$", "", normalized)


def _repeated_heading_keys(
    pages: list[list[tuple[str, Box, float, bool]]], body_size: float
) -> set[str]:
    """Candidate strings repeated at a similar place on several pages.

    Such a line is a running header/footer, not a section heading. Only lightweight
    coordinates are kept, and each key is sampled a bounded number of times.
    """
    sightings: dict[str, list[tuple[int, float, float]]] = {}
    for page_no, lines in enumerate(pages, start=1):
        for text, box, size, bold in lines:
            if not _is_heading_candidate(text, size, body_size, bold):
                continue
            entries = sightings.setdefault(_repeat_key(text), [])
            if len(entries) < MAX_REPEAT_ENTRIES:
                entries.append((page_no, box[1], box[0]))
    repeated: set[str] = set()
    for key, entries in sightings.items():
        # Cluster by position. A cluster spanning enough pages is a running header/footer,
        # regardless of whether the same title also appears once as a real heading.
        for _page, top, left in entries:
            cluster = [
                entry
                for entry in entries
                if abs(entry[1] - top) <= REPEAT_Y_TOLERANCE
                and abs(entry[2] - left) <= REPEAT_X_TOLERANCE
            ]
            if len({entry[0] for entry in cluster}) >= MIN_REPEAT_PAGES:
                repeated.add(key)
                break
    return repeated


def _document_profile(pdf) -> tuple[float, set[str]]:
    """Character-weighted body size plus repeated running-header keys.

    Body text dominates by character count in real papers. Footers and page numbers are
    small but rare, so they do not win. Displayed line boxes are kept for the repeated
    check, but character boxes are not: memory stays bounded by ``MAX_PROFILE_LINES``.
    """
    counts: Counter[float] = Counter()
    pages: list[list[tuple[str, Box, float, bool]]] = []
    stored = 0
    for page in pdf:
        textpage = page.get_textpage()
        try:
            for index in range(textpage.count_chars()):
                char = _char(raw.FPDFText_GetUnicode(textpage, index))
                if not char.strip() or raw.FPDFText_IsGenerated(textpage, index):
                    continue
                size = round(float(raw.FPDFText_GetFontSize(textpage, index)), 1)
                if size > 0:
                    counts[size] += 1
            lines = _page_lines(textpage)
        finally:
            textpage.close()
        page_box = page.get_bbox()
        rotation = page.get_rotation()
        shown: list[tuple[str, Box, float, bool]] = []
        if stored < MAX_PROFILE_LINES:
            for text, box, _chars, size, bold in lines:
                shown.append((text, display_bbox(*box, page_box, rotation), size, bold))
                stored += 1
                if stored >= MAX_PROFILE_LINES:
                    break
        pages.append(shown)
        page.close()
    body_size = counts.most_common(1)[0][0] if counts else 0.0
    return body_size, _repeated_heading_keys(pages, body_size)


def _normalized_title(text: str) -> str:
    return " ".join(text.casefold().split())


def _outline_title_key(text: str) -> str:
    """Normalized title without a leading section number, so 1 Introduction == Introduction."""
    return _normalized_title(NUMBER_PREFIX.sub("", text))


NUMBER_PREFIX = re.compile(
    r"^\s*(?:\d{1,3}(?:\.\d{1,3})*[.)、]?\s+|[一二三四五六七八九十百零〇]+[、.．]\s*)"
)


def _outline_entries(pdf, page_count: int) -> dict[int, list[str]]:
    """Bookmark titles grouped by zero-based destination page, in TOC order.

    A native outline is a deterministic section signal when the text layer's font sizes
    are flat. It gives a title and a destination page only, so no hierarchy or bounding
    box is invented here. A damaged outline is ignored rather than failing text parsing.
    """
    entries: dict[int, list[str]] = {}
    seen: set[tuple[int, str]] = set()
    total = 0
    try:
        for bookmark in pdf.get_toc(max_depth=15):
            if total >= MAX_OUTLINE_ENTRIES:
                break
            title = bookmark.get_title().strip()
            destination = bookmark.get_dest()
            page_index = destination.get_index() if destination is not None else None
            if not title or page_index is None or not 0 <= page_index < page_count:
                continue
            key = (page_index, _normalized_title(title))
            if key in seen:
                continue
            seen.add(key)
            entries.setdefault(page_index, []).append(title)
            total += 1
    except Exception:  # noqa: BLE001 - a damaged outline must not fail text parsing
        return entries
    return entries


def _share_column(a: Box, b: Box) -> bool:
    """True when two boxes overlap enough to belong to the same text column."""
    overlap = min(a[2], b[2]) - max(a[0], b[0])
    if overlap <= 0:
        return False
    narrower = min(a[2] - a[0], b[2] - b[0])
    return narrower > 0 and overlap / narrower >= MIN_COLUMN_OVERLAP


def _confirmed_by_body_below(
    shown: list[tuple[str, Box, float, bool]],
    index: int,
    body_size: float,
    heading_box: Box,
) -> bool:
    """A heading needs body-size lines spatially below it, in the same column.

    Content order alone is not enough: in a two-column page the next body lines in the
    stream may belong to the other column. Display coordinates grow downward, so a body
    line starts below the heading when its top is at/after the heading's bottom.
    """
    confirmed = 0
    for other, (text, box, size, _bold) in enumerate(shown):
        if other == index or not 0 < size <= body_size * 1.05:
            continue
        if CAPTION.match(text.strip()):
            continue
        if box[1] < heading_box[3] - 0.01:
            continue
        if not _share_column(heading_box, box):
            continue
        confirmed += 1
        if confirmed >= MIN_HEADING_BODY_LINES:
            return True
    return False


def _heading_indices(
    lines: list[Line],
    body_size: float,
    page_box: tuple[float, float, float, float],
    rotation: int,
    repeated: set[str] | None = None,
) -> set[int]:
    """Conservative heading cue: typography, a real position, and body text below.

    A generated one-line page must not become a heading, so a candidate also needs body
    lines below it in the same column. Repeated candidates at a fixed position across
    pages are running headers/footers. Bold-only headings at body size are deliberately
    missed rather than guessed.
    """
    if body_size <= 0:
        return set()
    repeated = repeated or set()
    shown = [
        (text, display_bbox(*box, page_box, rotation), size, bold)
        for text, box, _chars, size, bold in lines
    ]
    found: set[int] = set()
    for index, (text, heading_box, size, bold) in enumerate(shown):
        stripped = text.strip()
        if not _is_heading_candidate(stripped, size, body_size, bold):
            continue
        if _repeat_key(stripped) in repeated:
            continue
        if _confirmed_by_body_below(shown, index, body_size, heading_box):
            found.add(index)
    return found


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

    Horizontal overlap must be substantial, so a caption in one column cannot claim a
    graphic in another. A table has no graphic to attach (PDFium exposes no table
    structure), so its determinable region is the located caption box itself. When that
    box is unavailable, the region stays None instead of being invented.
    """
    owned: list[list[Box]] = [[] for _ in captions]
    for graphic in graphics:
        best, best_gap = None, MAX_CAPTION_GAP
        for index, caption in enumerate(captions):
            box = caption["caption_bbox"]
            gap = box[1] - graphic[3]
            if caption["kind"] == "figure" and _share_column(graphic, box) and -0.01 <= gap:
                if gap <= best_gap:
                    best, best_gap = index, gap
        if best is not None:
            owned[best].append(graphic)
    regions: list[Box | None] = []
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
    for text, box, *_rest in lines:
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
        body_size, repeated_headings = _document_profile(pdf)
        outline = _outline_entries(pdf, page_count)
        font_heading_count = 0
        outline_heading_count = 0
        for page_index in range(page_count):
            page = pdf[page_index]
            textpage = page.get_textpage()
            try:
                lines = _page_lines(textpage)
                page_box = page.get_bbox()
                rotation = page.get_rotation()
                headings = _heading_indices(lines, body_size, page_box, rotation, repeated_headings)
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
            font_heading_count += len(headings)
            heading_titles = {_outline_title_key(lines[index][0]) for index in headings}
            for title in outline.get(page_index, []):
                # A detected heading with the same title already locates the section.
                if _outline_title_key(title) in heading_titles:
                    continue
                blocks.append(
                    ParsedBlock(
                        page_no=page_index + 1,
                        kind="section_header",
                        text=title,
                        bbox=None,
                        granularity="page",
                    )
                )
                outline_heading_count += 1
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
            for index, (text, box, raw_char_boxes, _size, _bold) in enumerate(lines):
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
                        kind="section_header" if index in headings else "text_line",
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
    sources = []
    if font_heading_count:
        sources.append(f"{font_heading_count} section headers from font-size cues")
    if outline_heading_count:
        sources.append(
            f"{outline_heading_count} section headers from the PDF outline with page-level locators"
        )
    warnings.append(
        "structure partially reconstructed: "
        + ("; ".join(sources) if sources else "no section headers detected")
        + "; tables, paragraphs and cells are not reconstructed"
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
