"""Generates real PDF files for tests and reads back where their ink actually lands."""

import io
import uuid
from pathlib import Path

import pypdfium2 as pdfium
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    RectangleObject,
    TextStringObject,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_PAPER = REPO_ROOT / "samples" / "pdfs" / "1706.03762.pdf"
PAGE_SIZE = (400, 600)


def text_pdf(
    marker: str = "Marker text",
    *,
    pages: int = 1,
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    """A unique file on each call, so a test only hits dedupe when it means to."""
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=14)
    if title:
        pdf.set_title(title)
    if author:
        pdf.set_author(author)
    for number in range(pages):
        pdf.add_page()
        pdf.text(60, 100, f"{marker} {number + 1}" if pages > 1 else marker)
    pdf.add_page()
    pdf.set_font("helvetica", size=6)
    pdf.text(60, 100, uuid.uuid4().hex)
    return bytes(pdf.output())


def cross_block_annotation_pdf() -> bytes:
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.add_page()
    pdf.set_font("helvetica", size=14)
    pdf.text(60, 100, "First selected line")
    pdf.text(60, 135, "The line in the middle")
    pdf.text(60, 170, "Last selected line")
    return bytes(pdf.output())


FACT = "The Orion trial achieved a 71 percent success rate in validation runs."


def pdf_with_late_fact(fact: str = FACT) -> bytes:
    pdf = FPDF(unit="pt")
    pdf.set_font("helvetica", size=12)
    for page in range(12):
        pdf.add_page()
        pdf.text(40, 100, f"Birds breed near the wetland in spring. Survey area {page}.")
    pdf.add_page()
    pdf.text(40, 100, fact)
    return bytes(pdf.output())


def references_pdf() -> bytes:
    """A readable text layer with body citation markers and a numeric reference list."""
    pdf = FPDF(unit="pt")
    pdf.set_font("helvetica", size=11)
    pdf.add_page()
    body = [
        "Prior work [1] improves accuracy.",
        "Replication [2-3] remains limited.",
        "Smith (2020) reports gains.",
        "An unknown source [9] is cited.",
    ]
    for index, line in enumerate(body):
        pdf.text(40, 80 + index * 22, line)
    pdf.add_page()
    references = [
        "References",
        "[1] Smith, J. Scaling laws. Tests Journal, 2020.",
        "[2] Doe, A. Data pipelines. Tests Conference, 2019.",
        "[3] Roe, B. Evaluation. Tests Press, 2021.",
        "[4] Poe, C. Unused appendix. Tests Press, 2018.",
    ]
    for index, line in enumerate(references):
        pdf.text(40, 80 + index * 22, line)
    return bytes(pdf.output())


def experiment_design_pdf() -> bytes:
    """One line per experimental-design category, plus an unrelated page two."""
    lines = [
        "Baseline: ResNet-50.",
        "Dataset: ImageNet-1K.",
        "Metric: top-1 accuracy.",
        "Ablation: remove the gate.",
        "Settings: batch 256, 100 epochs.",
        "Limitation: one dataset only.",
    ]
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=12)
    pdf.add_page()
    for index, line in enumerate(lines):
        pdf.text(40, 90 + index * 26, line)
    pdf.add_page()
    pdf.set_font("helvetica", size=6)
    pdf.text(60, 100, uuid.uuid4().hex)
    return bytes(pdf.output())


def formula_pdf() -> bytes:
    """A formula line, two symbol lines and an assumption, each on its own line."""
    lines = [
        "Formula: y = W_q x + b.",
        "Symbol: W_q, query weight matrix, shape d_model x d_k.",
        "Symbol: d_k, key dimension.",
        "Assumption: the batch size is B.",
    ]
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=12)
    pdf.add_page()
    for index, line in enumerate(lines):
        pdf.text(40, 90 + index * 26, line)
    pdf.add_page()
    pdf.set_font("helvetica", size=6)
    pdf.text(60, 100, uuid.uuid4().hex)
    return bytes(pdf.output())


def outline_pdf() -> bytes:
    reader = PdfReader(io.BytesIO(text_pdf(pages=3)))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    intro = writer.add_outline_item("Introduction", 0)
    methods = writer.add_outline_item("Methods", 1, parent=intro)
    broken = writer.add_outline_item("Missing appendix", 2)
    writer.add_named_destination("methods-page", 1)
    for bookmark, target in ((methods, "methods-page"), (broken, "missing-page")):
        bookmark.get_object()[NameObject("/A")] = DictionaryObject(
            {NameObject("/S"): NameObject("/GoTo"), NameObject("/D"): TextStringObject(target)}
        )
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def figure_pdf() -> bytes:
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=14)
    pdf.add_page()
    pdf.text(60, 100, "Figure test cover")
    pdf.text(60, 120, uuid.uuid4().hex)
    pdf.add_page()
    pdf.image(Image.new("RGB", (160, 100), (28, 72, 150)), x=60, y=100, w=160, h=100)
    pdf.text(60, 225, "Figure 1: Blue rectangle.")
    pdf.add_page()
    pdf.text(60, 150, "Table 1: Results without a graphic.")
    return bytes(pdf.output())


def single_page_pdf(marker: str = "Marker text") -> bytes:
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=14)
    pdf.add_page()
    pdf.text(60, 100, marker)
    return bytes(pdf.output())


def transformed_pdf(rotate: int = 0, crop: tuple[int, int, int, int] | None = None) -> bytes:
    reader = PdfReader(io.BytesIO(single_page_pdf()))
    writer = PdfWriter()
    page = reader.pages[0]
    if crop:
        page.cropbox = RectangleObject(crop)
    if rotate:
        page.rotate(rotate)
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def scanned_pdf() -> bytes:
    """Pixels only: no text layer, like a scanner's output."""
    image = Image.new("RGB", (400, 600), "white")
    image.paste((0, 0, 0), (60, 90, 300, 110))
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.add_page()
    pdf.image(image, 0, 0, 400, 600)
    return bytes(pdf.output())


def partly_scanned_pdf() -> bytes:
    reader = PdfWriter()
    for source in (single_page_pdf(), scanned_pdf()):
        reader.add_page(PdfReader(io.BytesIO(source)).pages[0])
    out = io.BytesIO()
    reader.write(out)
    return out.getvalue()


def encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_page(PdfReader(io.BytesIO(single_page_pdf())).pages[0])
    writer.encrypt("open-sesame")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def corrupt_pdf() -> bytes:
    return b"%PDF-1.7\n" + b"this is not a real pdf body\n" * 50


def ink_box(data: bytes, page_index: int = 0) -> list[float]:
    """Bounds of everything dark on the rendered page, normalized like the parser's bbox."""
    document = pdfium.PdfDocument(data)
    image = document[page_index].render(scale=3).to_pil().convert("L")
    width, height = image.size
    left, top, right, bottom = image.point(lambda v: 255 if v < 200 else 0).getbbox()
    document.close()
    return [left / width, top / height, right / width, bottom / height]


def unicode_annotation_pdf() -> bytes:
    """A known text-layer mapping for a mathematical symbol followed by a CJK character."""
    pdf = PdfWriter(clone_from=io.BytesIO(single_page_pdf("AxyB")))
    font = next(iter(pdf.pages[0]["/Resources"]["/Font"].values())).get_object()
    cmap = DecodedStreamObject()
    cmap.set_data(
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        b"/CMapName /Test def /CMapType 2 def 1 begincodespacerange <00> <ff> endcodespacerange "
        b"4 beginbfchar <41> <0041> <78> <D835DC65> <79> <53F6> <42> <0042> endbfchar "
        b"endcmap CMapName currentdict /CMap defineresource pop end end"
    )
    font[NameObject("/ToUnicode")] = pdf._add_object(cmap)
    out = io.BytesIO()
    pdf.write(out)
    return out.getvalue()


def experiment_data_pdf() -> bytes:
    """Dataset, metric, baseline, a small results table and a figure-derived number."""
    lines = [
        "Dataset: ImageNet-1K.",
        "Metric: top-1 accuracy (%).",
        "Baseline: ResNet-50.",
        "Table 1: Results on ImageNet-1K.",
        "Method | Top-1 (%) | Params (M)",
        "Ours | 82.3 | 25.6",
        "ResNet-50 | 76.5 | 25.6",
        "Result: Ours reaches 82.3% top-1 accuracy on ImageNet-1K.",
        "Figure 3: accuracy rises to 84.1% with more data.",
    ]
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=10)
    pdf.add_page()
    for index, line in enumerate(lines):
        pdf.text(30, 80 + index * 24, line)
    pdf.add_page()
    pdf.set_font("helvetica", size=6)
    pdf.text(60, 100, uuid.uuid4().hex)
    return bytes(pdf.output())


def many_formulas_pdf(pages: int = 13) -> bytes:
    """Five formula-like lines per page, enough to exercise the per-version cap."""
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=10)
    for page in range(pages):
        pdf.add_page()
        for row in range(5):
            pdf.text(30, 90 + row * 26, f"x_{page}_{row} = {page + row + 1}")
    return bytes(pdf.output())


def crowded_formula_pdf(count: int = 7) -> bytes:
    """One small text line with many semicolon-separated formulas, all in one parsed block."""
    pdf = FPDF(unit="pt", format=PAGE_SIZE)
    pdf.set_font("helvetica", size=6)
    pdf.add_page()
    line = "; ".join(f"a{i} = {i}" for i in range(count))
    pdf.text(20, 100, line)
    return bytes(pdf.output())
