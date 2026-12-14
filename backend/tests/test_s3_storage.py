"""Real S3 API round trip against a test-only loopback gateway."""

import os
import secrets
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import storage, storage_s3
from researchos.config import get_settings
from researchos.db import get_engine
from researchos.models import PaperVersion, StorageCleanup
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.pdf_samples import figure_pdf, text_pdf


@pytest.fixture
def object_bucket(monkeypatch, settings, tmp_path):
    binary = os.getenv("TEST_VERSITYGW")
    if not binary:
        pytest.skip("set TEST_VERSITYGW to the verified gateway binary")
    access, secret = secrets.token_hex(12), secrets.token_hex(24)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", access)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", secret)
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    bucket = "researchos-test-papers"
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    settings.set(storage_backend="s3", storage_s3_endpoint=endpoint, storage_s3_bucket=bucket)
    with (
        (tmp_path / "gateway.log").open("wb") as log,
        subprocess.Popen(
            [binary, "--port", f"127.0.0.1:{port}", "posix", str(tmp_path)],
            env={**os.environ, "ROOT_ACCESS_KEY": access, "ROOT_SECRET_KEY": secret},
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as process,
    ):
        try:
            for _ in range(50):
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if process.poll() is not None:
                    pytest.fail("S3 test gateway exited")
                time.sleep(0.1)
            else:
                pytest.fail("S3 test gateway not ready")
            storage_s3.call("create_bucket")
            yield endpoint, bucket
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            storage_s3._client.cache_clear()


def test_s3_versions_permissions_ranges_parsing_and_retry(
    owner: Account, outsider: Account, object_bucket, settings
):
    endpoint, bucket = object_bucket
    project = owner.new_project()["id"]
    other = owner.new_project("Other project")["id"]
    data = figure_pdf()
    uploaded = owner.upload(project, data)
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    first = paper["current_version"]["id"]
    url = f"/api/v1/projects/{project}/papers/{paper['id']}"
    old_file = f"{url}/versions/{first}/file"
    viewer = add_member(owner, "viewer")
    assert viewer.upload(project, data).status_code == 403
    assert outsider.client.get(old_file).status_code == 404
    assert viewer.client.get(old_file.replace(project, other)).status_code == 404
    assert viewer.client.get(old_file).content == data

    part = viewer.client.get(old_file, headers={"Range": "bytes=3-37"})
    assert part.status_code == 206 and part.content == data[3:38]
    assert part.headers["content-range"] == f"bytes 3-37/{len(data)}"
    suffix = owner.client.get(
        old_file, headers={"Range": "bytes=-13", "If-Range": part.headers["etag"]}
    )
    assert suffix.status_code == 206 and suffix.content == data[-13:]
    assert (
        owner.client.get(old_file, headers={"Range": "bytes=0-9", "If-Range": '"outdated"'}).content
        == data
    )
    invalid = owner.client.get(old_file, headers={"Range": f"bytes={len(data)}-"})
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == f"bytes */{len(data)}"

    worker = Worker()
    assert worker.run_once()
    figures = owner.client.get(f"{url}/versions/{first}/figures").json()
    crop = next(item for item in figures["items"] if item["has_image"])
    image = viewer.client.get(f"{url}/versions/{first}/figures/{crop['id']}/image")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    newer_data = text_pdf("New revision")
    replacement = owner.client.post(
        f"{url}/versions",
        params={"filename": "revision.pdf"},
        content=newer_data,
        headers={"Content-Type": "application/pdf"},
    )
    assert replacement.status_code == 202
    assert worker.run_once()
    version = owner.client.get(url).json()["current_version"]["id"]
    latest = f"{url}/versions/{version}/file"
    assert viewer.client.get(latest).content == newer_data
    assert viewer.client.get(old_file).content == data

    with Session(get_engine()) as db:
        original_row = db.get_one(PaperVersion, first)
        original = original_row.storage_key
        figure_files = {
            item["id"]: item["file"] for item in original_row.figures or [] if item["file"]
        }
        crop_key = next(item["file"] for item in original_row.figures if item["file"])
        newer = db.get_one(PaperVersion, version).storage_key
    for key, content in ((original, data), (newer, newer_data)):
        local = storage.resolve(key)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(content)
    for figure_id, key in figure_files.items():
        local = storage.resolve(key)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(
            viewer.client.get(f"{url}/versions/{first}/figures/{figure_id}/image").content
        )

    verifier = Path(__file__).resolve().parents[2] / "scripts" / "check_s3_migration.py"
    env = dict(
        os.environ,
        DATABASE_URL=get_settings().database_url,
        STORAGE_DIR=str(get_settings().storage_dir),
        STORAGE_S3_ENDPOINT=endpoint,
        STORAGE_S3_BUCKET=bucket,
    )
    expected = 2 + len(figure_files)
    args = [sys.executable, str(verifier)]
    good = subprocess.run(args, env=env, capture_output=True, timeout=15)
    assert (
        good.returncode == 0
        and f"Checked {expected} objects, 0 mismatches".encode() in good.stdout
    ), good.stderr
    storage.resolve(crop_key).write_bytes(b"different crop")
    bad = subprocess.run(args, env=env, capture_output=True, timeout=15)
    assert bad.returncode == 1 and b"Figure differs or is missing" in bad.stderr

    assert httpx.get(f"{endpoint}/{bucket}/{original}", timeout=5).status_code == 403
    assert owner.upload(other, text_pdf("Unrelated")).status_code == 202
    storage_s3.call("delete_object", Key=newer)
    assert viewer.client.get(latest).status_code == 410

    settings.set(storage_s3_bucket="missing-test-bucket")
    assert viewer.client.get(old_file).status_code == 503
    assert owner.client.delete(url).status_code == 204
    assert viewer.client.get(old_file).status_code == 404
    assert worker.run_once()
    with Session(get_engine()) as db:
        pending = list(db.scalars(select(StorageCleanup)))
        assert len(pending) == 2
        assert any(job.next_attempt_at > datetime.now(UTC) for job in pending)
        for job in pending:
            job.next_attempt_at = datetime.now(UTC)
        db.commit()

    settings.set(storage_s3_bucket=bucket)
    assert worker.run_once() and worker.run_once()
    with Session(get_engine()) as db:
        assert not list(db.scalars(select(StorageCleanup)))
    keys = [item["Key"] for item in storage_s3.call("list_objects_v2")["Contents"]]
    assert len(keys) == 1 and other in keys[0]
