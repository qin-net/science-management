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
from tests.pdf_samples import figure_pdf, text_pdf


def test_table_without_determinable_region_stays_null():
    """No mapped caption box means no determinable table region: bbox stays None."""
    caption = {"kind": "table", "caption_bbox": None}
    assert pdfium_parser._attach([caption], []) == [None]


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
