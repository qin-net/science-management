"""READ-04: the real parser, durable storage and version-scoped reader API."""

import io
import uuid

from PIL import Image

from researchos import storage
from researchos.db import session_factory
from researchos.models import PaperVersion
from researchos.parsers import pdfium_parser
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import (
    figure_pdf,
    split_caption_pdf,
    text_pdf,
    two_column_caption_pdf,
    vector_figure_pdf,
)


def test_table_without_determinable_region_stays_null():
    """No mapped caption box means no determinable table region: bbox stays None."""
    caption = {"kind": "table", "caption_bbox": None}
    assert pdfium_parser._attach([caption], []) == [None]


def test_caption_cannot_claim_a_graphic_in_another_column():
    """A tiny gutter overlap is not enough to attach a caption across columns."""
    caption = {"kind": "figure", "caption_bbox": [0.51, 0.35, 0.92, 0.42]}
    left_graphic = [0.07, 0.15, 0.52, 0.33]
    same_column_graphic = [0.51, 0.15, 0.90, 0.33]
    assert pdfium_parser._attach([caption], [left_graphic]) == [None]
    assert pdfium_parser._attach([caption], [same_column_graphic]) == [same_column_graphic]


def _figures(owner: Account, data: bytes) -> dict:
    project = owner.new_project()["id"]
    response = owner.upload(project, data)
    assert response.status_code == 202, response.text
    paper = response.json()
    assert Worker().run_once()
    route = f"/api/v1/projects/{project}/papers/{paper['id']}"
    return owner.client.get(f"{route}/versions/{paper['current_version']['id']}/figures").json()


def test_two_column_caption_does_not_steal_a_left_column_graphic(owner: Account):
    data = _figures(owner, two_column_caption_pdf())
    (figure,) = data["items"]
    assert figure["caption"] == "Figure 1: Right column caption."
    assert figure["caption_bbox"] is not None
    assert figure["bbox"] is None and figure["has_image"] is False


def test_vector_only_graphic_is_reported_by_its_caption(owner: Account):
    data = _figures(owner, vector_figure_pdf())
    (figure,) = data["items"]
    assert figure["caption"] == "Figure 1: A rectangle drawn with vector paths."
    assert figure["caption_bbox"] is not None
    # Loose vector paths are not a deterministic graphic region.
    assert figure["bbox"] is None and figure["has_image"] is False


def test_caption_split_over_two_lines_keeps_its_graphic(owner: Account):
    data = _figures(owner, split_caption_pdf())
    (figure,) = data["items"]
    assert figure["caption"] == ("Figure 1: A caption that is split across two printed lines.")
    assert figure["caption_bbox"] is not None and figure["bbox"] is not None
    assert figure["has_image"] is True


def test_figures_import_permissions_reparse_and_cleanup(owner: Account):
    project = owner.new_project()
    project_id = project["id"]
    response = owner.upload(project_id, figure_pdf())
    assert response.status_code == 202
    paper = response.json()
    version_id = paper["current_version"]["id"]
    route = f"/api/v1/projects/{project_id}/papers/{paper['id']}"
    base = f"{route}/versions/{version_id}"
    endpoint = f"{base}/figures"
    assert owner.client.get(endpoint).json() == {"parsed": False, "extracted": False, "items": []}

    assert Worker().run_once()
    data = owner.client.get(endpoint).json()
    assert data["parsed"] is True and data["extracted"] is True
    figure, table = data["items"]
    assert figure["caption"] == "Figure 1: Blue rectangle."
    assert figure["bbox"] and figure["caption_bbox"] and figure["page_no"] == 2
    assert figure["kind"] == "figure" and figure["has_image"] is True
    assert set(figure) == {
        "id",
        "kind",
        "label",
        "page_no",
        "caption",
        "caption_bbox",
        "bbox",
        "has_image",
    }
    assert table["kind"] == "table" and table["page_no"] == 3
    # A table's caption is its deterministic region, so it gets a real bbox and crop.
    assert table["bbox"] and table["caption_bbox"] and table["has_image"] is True

    image_url = f"{endpoint}/{figure['id']}/image"
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(endpoint).json() == data
    image = viewer.client.get(image_url)
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert image.headers["cache-control"] == "private, no-store"
    crop = Image.open(io.BytesIO(image.content)).convert("RGB")
    assert crop.getpixel((crop.width // 2, crop.height // 2)) == (28, 72, 150)
    table_image = viewer.client.get(f"{endpoint}/{table['id']}/image")
    assert table_image.status_code == 200
    assert table_image.headers["content-type"] == "image/png"
    outsider = sign_up()
    assert outsider.client.get(endpoint).status_code == 404
    assert outsider.client.get(image_url).status_code == 404

    # A failed retry must not publish metadata, switch the active parse, or remove its PNG.
    assert owner.client.post(f"{base}/parse").status_code == 202
    failed = Worker(commands={"pdfium": ["/nonexistent-test-parser"]})
    while failed.run_once():
        pass
    assert owner.client.get(route).json()["parse_job"]["status"] == "failed"
    assert owner.client.get(endpoint).json() == data
    assert owner.client.get(image_url).status_code == 200
    with session_factory()() as db:
        version = db.get_one(PaperVersion, uuid.UUID(version_id))
        directory = storage.resolve(storage.version_dir(version.storage_key))
        assert version.figures
        crop_path = storage.open_file(version.figures[0]["file"])
    crop_path.unlink()
    assert owner.client.get(image_url).status_code == 410

    # A new version without figures does not inherit the previous version's figures.
    other = owner.client.post(
        f"{route}/versions",
        content=text_pdf(),
        params={"filename": "replacement.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert other.status_code == 202, other.text
    new_id = other.json()["current_version"]["id"]
    assert Worker().run_once()
    new_base = f"{route}/versions/{new_id}/figures"
    assert owner.client.get(new_base).json() == {"parsed": True, "extracted": True, "items": []}
    assert owner.client.get(f"{new_base}/{figure['id']}/image").status_code == 404
    assert owner.client.get(endpoint).json() == data
    assert directory.is_dir()
    assert owner.client.delete(route).status_code == 204
    assert not directory.exists()
