"""READ-08: optional OCR word boxes for scanned pages."""

import shutil
import subprocess

import pytest
from fpdf import FPDF
from sqlalchemy import text

from researchos import ocr
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf, transformed_pdf


def upload(owner, project_id):
    paper = owner.upload(project_id, text_pdf())
    assert paper.status_code == 202, paper.text
    return paper.json()


TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)
TSV = "\n".join(
    [
        TSV_HEADER,
        "5\t1\t1\t1\t1\t1\t100\t120\t40\t20\t96.5\tHello",
        "5\t1\t1\t1\t1\t2\t400\t120\t80\t20\t88.0\tworld",
        "5\t1\t1\t1\t1\t3\t600\t120\t20\t20\t-1\t",
    ]
)


def row(left, top, width, height, confidence, text, level=5, line=1, word=1):
    return (
        f"{level}\t1\t1\t1\t{line}\t{word}\t{left}\t{top}\t{width}\t{height}\t{confidence}\t{text}"
    )


def parse(*rows: str, width: int = 1000, height: int = 2000) -> list[ocr.OcrBox]:
    return ocr.parse_tsv("\n".join([TSV_HEADER, *rows]), width, height)


# --- TSV parsing: malformed and adversarial input ------------------------------------------


def test_ocr_boxes_are_parsed_and_normalized(owner, outsider, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    assert Worker().run_once() is True

    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")
    monkeypatch.setattr("researchos.ocr.render_page", lambda path, page: (b"png", 1000, 2000))
    monkeypatch.setattr(
        "researchos.ocr.run_tesseract", lambda image, binary, timeout, language=None: TSV
    )

    url = f"/api/v1/projects/{project}/papers/{paper['id']}/ocr"
    viewer = add_member(owner, "viewer")
    response = viewer.client.get(url, params={"page": 1})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["page"] == 1 and body["paper_id"] == paper["id"]
    assert [item["text"] for item in body["boxes"]] == ["Hello", "world"]
    assert body["boxes"][0] == {
        "text": "Hello",
        "confidence": 0.965,
        "box": [0.1, 0.06, 0.14, 0.07],
    }
    assert body["boxes"][1]["box"] == [0.4, 0.06, 0.48, 0.07]

    assert outsider.client.get(url, params={"page": 1}).status_code == 404


def test_parse_tsv_skips_malformed_and_offscreen_boxes():
    boxes = parse(
        "garbage without tabs",
        row("x", 10, 20, 20, 90, "bad-left"),
        row(10, 10, 0, 20, 90, "zero-width"),
        row(10, 10, 20, -5, 90, "negative-height"),
        row(2000, 10, 20, 20, 90, "right-of-page"),
        row(10, 10, 20, 20, 90, "good"),
    )
    assert [box.text for box in boxes] == ["good"]
    assert boxes[0].box == [0.01, 0.005, 0.03, 0.015]


def test_parse_tsv_keeps_duplicate_words_at_their_own_boxes():
    boxes = parse(
        row(10, 10, 40, 20, 90, "repeat"),
        row(500, 300, 40, 20, 90, "repeat"),
    )
    assert [box.text for box in boxes] == ["repeat", "repeat"]
    assert boxes[0].box != boxes[1].box


def test_parse_tsv_drops_guessed_and_non_finite_confidence_rows():
    boxes = parse(
        row(10, 10, 20, 20, -1, "unrecognized"),
        row(10, 10, 20, 20, 101, "over-confident"),
        row(10, 10, 20, 20, "nan", "not-a-number"),
        row(10, 10, 20, 20, "inf", "infinite"),
        row(10, 10, 20, 20, 0, "zero"),
        row(10, 10, 20, 20, 100, "full"),
    )
    assert [box.text for box in boxes] == ["zero", "full"]
    assert [box.confidence for box in boxes] == [0.0, 1.0]


def test_parse_tsv_reads_every_line_of_a_multiline_block_in_order():
    boxes = parse(
        row(10, 10, 40, 20, 95, "first", line=1, word=1),
        row(70, 10, 40, 20, 94, "line", line=1, word=2),
        row(10, 40, 40, 20, 93, "second", line=2, word=1),
        row(10, 40, 20, 20, 92, "level-four", level=4, line=2, word=2),
    )
    assert [box.text for box in boxes] == ["first", "line", "second"]


def test_parse_tsv_rejects_an_unknown_image_size():
    for width, height in ((0, 100), (100, 0), (-1, 100)):
        with pytest.raises(ocr.OcrError):
            ocr.parse_tsv(TSV, width, height)


# --- process, language and render bounds ---------------------------------------------------


def test_run_tesseract_reports_missing_language_data_as_unavailable(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=[], returncode=1, stdout=b"", stderr=b"Failed loading language 'zzz'\n"
    )
    monkeypatch.setattr(ocr.subprocess, "run", lambda *args, **kwargs: completed)
    with pytest.raises(ocr.OcrUnavailable):
        ocr.run_tesseract(b"png", "/usr/bin/tesseract", language="zzz")


def test_run_tesseract_maps_timeout_and_other_failures_to_ocr_error(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="tesseract", timeout=1)

    monkeypatch.setattr(ocr.subprocess, "run", timeout)
    with pytest.raises(ocr.OcrError):
        ocr.run_tesseract(b"png", "/usr/bin/tesseract")

    def cannot_start(*args, **kwargs):
        raise FileNotFoundError("tesseract")

    monkeypatch.setattr(ocr.subprocess, "run", cannot_start)
    with pytest.raises(ocr.OcrUnavailable):
        ocr.run_tesseract(b"png", "/usr/bin/tesseract")

    completed = subprocess.CompletedProcess(
        args=[], returncode=2, stdout=b"", stderr=b"generic failure"
    )
    monkeypatch.setattr(ocr.subprocess, "run", lambda *args, **kwargs: completed)
    with pytest.raises(ocr.OcrError):
        ocr.run_tesseract(b"png", "/usr/bin/tesseract")


def test_language_codes_are_validated_before_the_binary_sees_them():
    for value in ("eng", "chi_sim", "eng+chi_sim"):
        assert ocr.valid_language(value)
    for value in ("", "../etc/passwd", "eng;rm -rf /", "eng chi", "a" * 65, "eng+"):
        assert not ocr.valid_language(value)


def test_render_scale_caps_pixels_and_dimensions_but_refuses_absurd_pages():
    assert ocr.render_scale(400, 600) == ocr.RENDER_SCALE
    capped = ocr.render_scale(3_000, 10_000)
    assert capped < ocr.RENDER_SCALE
    assert 3_000 * 10_000 * capped * capped <= ocr.MAX_RENDER_PIXELS
    assert max(3_000, 10_000) * capped <= ocr.MAX_RENDER_DIMENSION + 1
    with pytest.raises(ocr.OcrError):
        ocr.render_scale(100_000, 100_000)
    with pytest.raises(ocr.OcrError):
        ocr.render_scale(0, 600)


def test_render_page_honours_rotation_and_crop(tmp_path):
    rotated = tmp_path / "rotated.pdf"
    rotated.write_bytes(transformed_pdf(90))
    png, width, height = ocr.render_page(rotated, 1)
    assert png.startswith(b"\x89PNG") and width > height

    full = ocr.render_page(rotated, 1)[1:]
    cropped_path = tmp_path / "cropped.pdf"
    cropped_path.write_bytes(transformed_pdf(0, (30, 300, 330, 590)))
    _, cropped_width, cropped_height = ocr.render_page(cropped_path, 1)
    assert cropped_width < full[1] and cropped_height > 0

    with pytest.raises(ocr.OcrPageOutOfRange):
        ocr.render_page(rotated, 2)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract is not installed")
def test_real_tesseract_reads_a_small_rendered_page(tmp_path):
    pdf = FPDF(unit="pt", format=(500, 250))
    pdf.add_page()
    pdf.set_font("helvetica", size=48)
    pdf.text(50, 150, "HELLO")
    path = tmp_path / "hello.pdf"
    path.write_bytes(bytes(pdf.output()))
    try:
        boxes = ocr.ocr_page(path, 1)
    except ocr.OcrUnavailable as error:  # binary present but no eng traineddata
        pytest.skip(str(error))
    assert any("HELLO" in box.text.upper() for box in boxes)
    assert all(0.0 <= box.confidence <= 1.0 for box in boxes)


# --- endpoint contract ---------------------------------------------------------------------


def test_ocr_is_explicitly_unavailable_without_the_binary(owner, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: None)
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr", params={"page": 1}
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ocr_unavailable"


def test_ocr_rejects_a_page_outside_the_current_pdf(owner):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    assert Worker().run_once() is True
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr", params={"page": 99}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_page"


def test_ocr_rejects_an_out_of_range_page_when_page_count_is_unknown(owner, monkeypatch):
    project = owner.new_project()["id"]
    created = owner.upload(project, transformed_pdf(0))
    assert created.status_code == 202, created.text
    paper = created.json()
    assert Worker().run_once() is True
    detail = owner.client.get(f"/api/v1/projects/{project}/papers/{paper['id']}").json()
    version = detail["current_version"]["id"]
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE paper_versions SET page_count = NULL WHERE id = :id"),
            {"id": version},
        )
    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr", params={"page": 2}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_page"


def test_ocr_rejects_an_invalid_language_before_running_tesseract(owner, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr",
        params={"page": 1, "lang": "../etc/passwd"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_language"


def test_ocr_reports_missing_language_data_as_unavailable(owner, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")

    def unavailable(*args, **kwargs):
        raise ocr.OcrUnavailable("the requested tesseract language data is not installed")

    monkeypatch.setattr("researchos.ocr.ocr_page", unavailable)
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr",
        params={"page": 1, "lang": "zzz"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ocr_unavailable"


def test_ocr_renders_an_unreadable_page_as_a_gateway_error(owner, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")

    def broken(*args, **kwargs):
        raise ocr.OcrError("tesseract exited with a non-zero status")

    monkeypatch.setattr("researchos.ocr.ocr_page", broken)
    response = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/ocr", params={"page": 1}
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "ocr_failed"
