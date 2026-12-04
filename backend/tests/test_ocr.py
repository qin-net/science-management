"""READ-08: optional OCR word boxes for scanned pages."""

from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def upload(owner, project_id):
    paper = owner.upload(project_id, text_pdf())
    assert paper.status_code == 202, paper.text
    return paper.json()


TSV = "\n".join(
    [
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
        "5\t1\t1\t1\t1\t1\t100\t120\t40\t20\t96.5\tHello",
        "5\t1\t1\t1\t1\t2\t400\t120\t80\t20\t88.0\tworld",
        "5\t1\t1\t1\t1\t3\t600\t120\t20\t20\t-1\t",
    ]
)


def test_ocr_boxes_are_parsed_and_normalized(owner, outsider, monkeypatch):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    assert Worker().run_once() is True

    monkeypatch.setattr("researchos.ocr.tesseract_binary", lambda: "/usr/bin/tesseract")
    monkeypatch.setattr(
        "researchos.ocr.render_page", lambda path, page: (b"png", 1000, 2000)
    )
    monkeypatch.setattr(
        "researchos.ocr.run_tesseract", lambda image, binary, timeout: TSV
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
