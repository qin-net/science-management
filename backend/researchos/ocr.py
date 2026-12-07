"""Optional OCR word boxes for pages that have no usable text layer (READ-08).

The path is deliberately local and deterministic: render one page with pypdfium2, run the
Tesseract binary with a bounded timeout and no shell, and translate its TSV output into
page-normalized boxes. Nothing is cached and no user-supplied path is ever executed; the
caller passes a storage key resolved by the storage layer.

A missing binary is not an error to hide: ``OcrUnavailable`` lets the API answer an explicit
503 so the UI can say OCR is not installed instead of showing an empty overlay.
"""

from __future__ import annotations

import io
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

OCR_TIMEOUT_SECONDS = 20.0
RENDER_SCALE = 2.0
# A render is bounded in both total pixels and either side. A poster-sized or maliciously
# huge MediaBox must not be able to exhaust memory before Tesseract is even started.
MAX_RENDER_PIXELS = 12_000_000
MAX_RENDER_DIMENSION = 5_000
MIN_RENDER_SCALE = 0.25
MAX_PNG_BYTES = 16 * 1024 * 1024
MAX_TSV_BYTES = 4 * 1024 * 1024
MAX_BOXES = 10_000
# Tesseract's --psm 6 assumes one uniform block of text, which matches a paper page better
# than full automatic segmentation.
TESSERACT_ARGS = ("--psm", "6", "tsv")
# Tesseract reports -1 for rows that are not real words. Anything outside 0..100, or a
# non-finite value, is a malformed/guessed row and must not reach the reader.
MIN_RAW_CONFIDENCE = 0.0
MAX_RAW_CONFIDENCE = 100.0
# ``eng``, ``chi_sim`` and combinations such as ``eng+chi_sim`` are the only shapes
# Tesseract accepts. This also keeps the value out of a filename/argument-injection path.
_LANGUAGE_PATTERN = re.compile(r"[A-Za-z0-9_]{1,32}(?:\+[A-Za-z0-9_]{1,32})*")
MAX_LANGUAGE_LENGTH = 64


class OcrUnavailable(Exception):
    """Tesseract cannot run: the binary, its language data, or permission is missing."""


class OcrError(Exception):
    """The page could not be rendered or the OCR process failed."""


class OcrPageOutOfRange(OcrError):
    """The requested page does not exist in the rendered document."""


@dataclass(frozen=True)
class OcrBox:
    text: str
    confidence: float  # 0..1
    # [x0, y0, x1, y1] normalized to the displayed page, origin top-left, like PdfBox.
    box: list[float]


def valid_language(value: str) -> bool:
    """Whether ``value`` is a syntactically valid Tesseract language selection.

    This says nothing about whether the language data is installed; that is discovered when
    Tesseract runs and reported as ``OcrUnavailable``.
    """
    return (
        bool(value)
        and len(value) <= MAX_LANGUAGE_LENGTH
        and _LANGUAGE_PATTERN.fullmatch(value) is not None
    )


def render_scale(width: float, height: float) -> float:
    """Pick the render scale for a page whose unrotated size is ``width`` by ``height``.

    Area is invariant under 90/180/270 degree rotation, so an area cap is enough to bound
    the bitmap whichever way PDFium displays the page. An extremely large page is refused
    rather than quietly rendered below a readable resolution.
    """
    if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
        raise OcrError("page has no renderable area")
    scale = RENDER_SCALE
    area = width * height
    if area * scale * scale > MAX_RENDER_PIXELS:
        scale = math.sqrt(MAX_RENDER_PIXELS / area)
    longest = max(width, height)
    if longest * scale > MAX_RENDER_DIMENSION:
        scale = min(scale, MAX_RENDER_DIMENSION / longest)
    if scale < MIN_RENDER_SCALE:
        raise OcrError("the page is too large to render safely")
    return scale


def tesseract_binary() -> str | None:
    """The configured binary, or the first ``tesseract`` on PATH.

    ``RESEARCHOS_TESSERACT_BINARY`` is read directly because Settings is intentionally not
    extended by this slice. The value is a binary name/path chosen by the operator, never by
    an API request.
    """
    configured = os.environ.get("RESEARCHOS_TESSERACT_BINARY", "").strip()
    candidate = configured or "tesseract"
    return shutil.which(candidate)


def render_page(path: Path | str, page_no: int) -> tuple[bytes, int, int]:
    """Render one 1-based page to PNG bytes; returns (png, width_px, height_px).

    PDFium applies the page's crop box and ``/Rotate`` while rendering, and the returned
    pixel size therefore describes the page exactly as a PDF.js viewport does. TSV boxes
    are normalized against that same size, so cropped and rotated pages need no extra
    coordinate transform here.
    """
    document = pdfium.PdfDocument(str(path))
    try:
        count = len(document)
        if not 1 <= page_no <= count:
            raise OcrPageOutOfRange("page is outside the document")
        page = document.get_page(page_no - 1)
        try:
            scale = render_scale(page.get_width(), page.get_height())
            bitmap = page.render(scale=scale)
            try:
                image = bitmap.to_pil()
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        document.close()
    width, height = image.size
    if width <= 0 or height <= 0:
        raise OcrError("rendered page has no pixels")
    if (
        width * height > MAX_RENDER_PIXELS
        or width > MAX_RENDER_DIMENSION
        or height > MAX_RENDER_DIMENSION
    ):
        raise OcrError("rendered page exceeds the OCR pixel cap")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    png = buffer.getvalue()
    if len(png) > MAX_PNG_BYTES:
        raise OcrError("rendered page is too large for OCR")
    return png, width, height


def _missing_language(stderr: bytes) -> bool:
    message = stderr.decode("utf-8", errors="replace").lower()
    return (
        "failed loading language" in message
        or "couldn't load any languages" in message
        or "error opening data file" in message
        or ("tessdata" in message and "not" in message)
    )


def run_tesseract(
    image: bytes,
    binary: str,
    timeout: float = OCR_TIMEOUT_SECONDS,
    language: str | None = None,
) -> str:
    """Run Tesseract over stdin/stdout. No shell, no temporary user-controlled path."""
    args = [binary, "stdin", "stdout"]
    if language:
        args.extend(("-l", language))
    args.extend(TESSERACT_ARGS)
    try:
        completed = subprocess.run(
            args,
            input=image,
            capture_output=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise OcrError("tesseract timed out") from error
    except OSError as error:
        # The binary vanished or cannot be executed. That is an installation problem, so
        # the API must answer 503 instead of blaming the page.
        raise OcrUnavailable("tesseract could not be started") from error
    if len(completed.stdout) > MAX_TSV_BYTES:
        raise OcrError("tesseract produced too much output")
    if completed.returncode != 0:
        # Missing traineddata is an installation problem, not a bad page: the UI must be
        # able to say so explicitly instead of retrying.
        if _missing_language(completed.stderr or b""):
            raise OcrUnavailable("the requested tesseract language data is not installed")
        raise OcrError("tesseract exited with a non-zero status")
    return completed.stdout.decode("utf-8", errors="replace")


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def parse_tsv(raw: str, image_width: int, image_height: int) -> list[OcrBox]:
    """Parse Tesseract TSV word rows (level 5) into normalized boxes.

    Malformed rows are skipped rather than failing the page. Confidence is returned as
    0..1; Tesseract itself prints 0..100.
    """
    if image_width <= 0 or image_height <= 0:
        raise OcrError("the rendered page size is unknown")
    boxes: list[OcrBox] = []
    for index, line in enumerate(raw.splitlines()):
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 12 or (index == 0 and fields[0] == "level"):
            continue
        try:
            level = int(fields[0])
            left = int(fields[6])
            top = int(fields[7])
            width = int(fields[8])
            height = int(fields[9])
            confidence = float(fields[10])
        except ValueError:
            continue
        if not math.isfinite(confidence):
            continue
        # Level 5 is a word row; level 4 is a line, and -1 confidence means Tesseract did
        # not recognize a real word. Such rows are never passed off as guessed text.
        if (
            level != 5
            or width <= 0
            or height <= 0
            or not MIN_RAW_CONFIDENCE <= confidence <= MAX_RAW_CONFIDENCE
        ):
            continue
        text = fields[11].strip()
        if not text:
            continue
        # A box entirely outside the rendered image has no usable location.
        if left >= image_width or top >= image_height or left + width <= 0 or top + height <= 0:
            continue
        x0 = _clamp(left / image_width)
        y0 = _clamp(top / image_height)
        x1 = _clamp((left + width) / image_width)
        y1 = _clamp((top + height) / image_height)
        if x1 <= x0 or y1 <= y0:
            continue
        boxes.append(
            OcrBox(
                text=text,
                confidence=round(_clamp(confidence / 100.0), 4),
                box=[round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6)],
            )
        )
        if len(boxes) >= MAX_BOXES:
            break
    return boxes


def ocr_page(
    path: Path | str,
    page_no: int,
    timeout: float = OCR_TIMEOUT_SECONDS,
    language: str | None = None,
) -> list[OcrBox]:
    """Render and OCR one page. Raises OcrUnavailable when the binary is absent."""
    binary = tesseract_binary()
    if binary is None:
        raise OcrUnavailable("the tesseract binary is not installed")
    if language is not None and not valid_language(language):
        raise OcrError("the requested language code is not valid")
    image, width, height = render_page(path, page_no)
    raw = run_tesseract(image, binary, timeout, language)
    return parse_tsv(raw, width, height)
