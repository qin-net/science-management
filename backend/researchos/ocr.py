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
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

OCR_TIMEOUT_SECONDS = 20.0
RENDER_SCALE = 2.0
MAX_TSV_BYTES = 4 * 1024 * 1024
MAX_BOXES = 10_000
# Tesseract's --psm 6 assumes one uniform block of text, which matches a paper page better
# than full automatic segmentation.
TESSERACT_ARGS = ("--psm", "6", "tsv")


class OcrUnavailable(Exception):
    """No Tesseract binary is installed or configured."""


class OcrError(Exception):
    """The page could not be rendered or the OCR process failed."""


@dataclass(frozen=True)
class OcrBox:
    text: str
    confidence: float  # 0..1
    # [x0, y0, x1, y1] normalized to the displayed page, origin top-left, like PdfBox.
    box: list[float]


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
    """Render one 1-based page to PNG bytes; returns (png, width_px, height_px)."""
    document = pdfium.PdfDocument(str(path))
    try:
        count = len(document)
        if not 1 <= page_no <= count:
            raise OcrError("page is outside the document")
        page = document.get_page(page_no - 1)
        try:
            bitmap = page.render(scale=RENDER_SCALE)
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
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue(), width, height


def run_tesseract(image: bytes, binary: str, timeout: float = OCR_TIMEOUT_SECONDS) -> str:
    """Run Tesseract over stdin/stdout. No shell, no temporary user-controlled path."""
    try:
        completed = subprocess.run(
            [binary, "stdin", "stdout", *TESSERACT_ARGS],
            input=image,
            capture_output=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise OcrError("tesseract timed out") from error
    except OSError as error:
        raise OcrError("tesseract could not be started") from error
    if len(completed.stdout) > MAX_TSV_BYTES:
        raise OcrError("tesseract produced too much output")
    if completed.returncode != 0:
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
        if level != 5 or width <= 0 or height <= 0:
            continue
        text = fields[11].strip()
        if not text:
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


def ocr_page(path: Path | str, page_no: int, timeout: float = OCR_TIMEOUT_SECONDS) -> list[OcrBox]:
    """Render and OCR one page. Raises OcrUnavailable when the binary is absent."""
    binary = tesseract_binary()
    if binary is None:
        raise OcrUnavailable("the tesseract binary is not installed")
    image, width, height = render_page(path, page_no)
    raw = run_tesseract(image, binary, timeout)
    return parse_tsv(raw, width, height)
