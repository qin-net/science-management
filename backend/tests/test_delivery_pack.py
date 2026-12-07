"""EXTRA-10: an in-memory, bounded project delivery ZIP with explicit missing items."""

import csv
import hashlib
import io
import json
import uuid
from datetime import date
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from researchos import delivery_pack
from researchos.db import session_factory
from researchos.models import (
    DeliveryArchive,
    LiteratureMatrixCell,
    Paper,
    WeeklyReportVersion,
)
from tests.conftest import add_member


def _manifest(owner, pid: str) -> dict:
    response = owner.client.get(
        f"/api/v1/projects/{pid}/delivery-pack", params={"manifest_only": "true"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def test_delivery_pack_lists_missing_material_for_an_empty_project(owner, outsider):
    project = owner.new_project("Empty pack")
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    assert outsider.client.get(f"/api/v1/projects/{pid}/delivery-pack").status_code == 404
    assert viewer.client.get(f"/api/v1/projects/{pid}/delivery-pack").status_code == 200

    manifest = _manifest(owner, pid)
    assert manifest["schema_version"] == 1
    assert manifest["project_id"] == pid
    assert manifest["project_name"] == "Empty pack"
    assert manifest["complete"] is False
    assert manifest["members"] == []
    assert {item["item"] for item in manifest["missing"]} == {
        "manuscript",
        "weekly_report_archive",
        "literature_matrix",
        "experiment_manifests",
    }

    response = owner.client.get(f"/api/v1/projects/{pid}/delivery-pack")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith("attachment;")
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["manifest.json"]
        stored = json.loads(archive.read("manifest.json"))
    # ``generated_at`` is a real clock reading and differs between two builds.
    assert {key: value for key, value in stored.items() if key != "generated_at"} == {
        key: value for key, value in manifest.items() if key != "generated_at"
    }


def test_delivery_pack_contains_manuscript_and_experiment_manifests(owner):
    project = owner.new_project("Full pack")
    pid = project["id"]
    base = f"/api/v1/projects/{pid}"
    question = owner.client.post(
        f"{base}/research-questions", json={"question": "What is reproducible?"}
    ).json()
    saved = owner.client.put(
        f"{base}/research-questions/{question['id']}/manuscript",
        json={
            "title": "Delivery draft",
            "outline": "Outline",
            "draft": "A complete draft.",
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    run = owner.client.post(
        f"{base}/experiment-runs",
        json={
            "title": "Pack run",
            "commit": "d" * 40,
            "dataset_version": "v1",
            "environment": "CPU",
            "seed": 0,
            "result": "observed",
            "outcome": "completed",
        },
    )
    assert run.status_code == 201, run.text

    manifest = _manifest(owner, pid)
    paths = [member["path"] for member in manifest["members"]]
    assert paths == sorted(paths)
    assert any(path.startswith("manuscript/") for path in paths)
    assert f"experiments/run-{run.json()['id']}.json" in paths
    assert not any(path.startswith("literature/") for path in paths)
    assert {item["item"] for item in manifest["missing"]} == {
        "weekly_report_archive",
        "literature_matrix",
    }

    response = owner.client.get(f"{base}/delivery-pack")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        stored = json.loads(archive.read("manifest.json"))
        for member in stored["members"]:
            assert member["path"] in names
            data = archive.read(member["path"])
            assert member["size_bytes"] == len(data)
            assert member["sha256"] == hashlib.sha256(data).hexdigest()
        assert names[-1] == "manifest.json"


# --- bounded, deterministic behaviour -------------------------------------------------------


def _fake_project() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), name="Fake project")


def _patch_sources(monkeypatch, *, manuscript, weekly, experiments, matrix) -> None:
    monkeypatch.setattr(delivery_pack, "_manuscript_member", lambda db, pid: manuscript)
    monkeypatch.setattr(delivery_pack, "_weekly_member", lambda db, pid: weekly)
    monkeypatch.setattr(
        delivery_pack, "_experiment_members", lambda db, pid, at: experiments
    )
    monkeypatch.setattr(delivery_pack, "_matrix_member", lambda db, pid: matrix)


def _member(path: str, data: bytes, kind: str) -> delivery_pack.Member:
    return delivery_pack.Member(path, data, kind)


def test_per_member_cap_rejects_only_the_oversized_member(monkeypatch):
    monkeypatch.setattr(delivery_pack, "MAX_MEMBER_BYTES", 32)
    _patch_sources(
        monkeypatch,
        manuscript=(_member("manuscript/a.docx", b"ok", "manuscript"), None),
        weekly=(
            _member("weekly-report/big.zip", b"x" * 64, "weekly_report_archive"),
            None,
        ),
        experiments=(
            [_member("experiments/run-1.json", b"{}", "experiment_manifest")],
            [],
        ),
        matrix=(_member("literature/matrix.csv", b"paper_id\n", "literature_matrix"), []),
    )

    members, manifest = delivery_pack.build(None, _fake_project())

    assert [item.path for item in members] == [
        "experiments/run-1.json",
        "literature/matrix.csv",
        "manuscript/a.docx",
    ]
    assert manifest["complete"] is False
    oversized = [
        item for item in manifest["missing"] if item["item"] == "weekly_report_archive"
    ]
    assert len(oversized) == 1
    assert "64 bytes" in oversized[0]["reason"]
    assert "per-member limit" in oversized[0]["reason"]
    # Nothing was silently truncated: every included member fits the cap.
    assert all(item["size_bytes"] <= 32 for item in manifest["members"])


def test_unsafe_duplicate_and_manifest_paths_are_rejected(monkeypatch):
    _patch_sources(
        monkeypatch,
        manuscript=(_member("manuscript/ok.docx", b"ok", "manuscript"), None),
        weekly=(
            _member("weekly-report\\escape.zip", b"zip", "weekly_report_archive"),
            None,
        ),
        experiments=(
            [
                _member("../escape.json", b"{}", "experiment_manifest"),
                _member("/absolute.json", b"{}", "experiment_manifest"),
                _member("manifest.json", b"{}", "experiment_manifest"),
                _member("literature/matrix.csv", b"a", "literature_matrix"),
                _member("Literature/Matrix.CSV", b"b", "literature_matrix"),
            ],
            [],
        ),
        matrix=(None, [{"item": "literature_matrix", "reason": "no registered matrix cells"}]),
    )

    members, manifest = delivery_pack.build(None, _fake_project())

    assert [item.path for item in members] == [
        "literature/matrix.csv",
        "manuscript/ok.docx",
    ]
    reasons = " | ".join(item["reason"] for item in manifest["missing"])
    assert "backslash" in reasons
    assert "absolute" in reasons
    assert "'..'" in reasons
    assert "collides with the pack manifest" in reasons
    assert "duplicate member path" in reasons


def test_member_order_and_manifest_are_deterministic(monkeypatch):
    experiment_members = [
        _member("experiments/run-b.json", b"b", "experiment_manifest"),
        _member("experiments/run-a.json", b"a", "experiment_manifest"),
    ]
    _patch_sources(
        monkeypatch,
        manuscript=(_member("manuscript/z.docx", b"z", "manuscript"), None),
        weekly=(None, {"item": "weekly_report_archive", "reason": "no archived weekly report"}),
        experiments=(experiment_members, []),
        matrix=(_member("literature/matrix.csv", b"m", "literature_matrix"), []),
    )
    project = _fake_project()

    first_members, first_manifest = delivery_pack.build(None, project)
    second_members, second_manifest = delivery_pack.build(None, project)

    expected = [
        "experiments/run-a.json",
        "experiments/run-b.json",
        "literature/matrix.csv",
        "manuscript/z.docx",
    ]
    assert [item.path for item in first_members] == expected
    assert [item.path for item in second_members] == expected
    assert first_manifest["members"] == second_manifest["members"]
    assert first_manifest["missing"] == second_manifest["missing"]
    assert first_manifest["missing"] == sorted(
        first_manifest["missing"], key=lambda item: item["item"]
    )


def test_one_source_failure_does_not_erase_the_rest(monkeypatch):
    monkeypatch.setattr(
        delivery_pack,
        "_manuscript_member",
        lambda db, pid: (_member("manuscript/ok.docx", b"ok", "manuscript"), None),
    )

    def boom(db, pid):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(delivery_pack, "_weekly_member", boom)
    monkeypatch.setattr(
        delivery_pack,
        "_experiment_members",
        lambda db, pid, at: (
            [_member("experiments/run-1.json", b"{}", "experiment_manifest")],
            [],
        ),
    )
    monkeypatch.setattr(
        delivery_pack,
        "_matrix_member",
        lambda db, pid: (_member("literature/matrix.csv", b"m", "literature_matrix"), []),
    )

    members, manifest = delivery_pack.build(None, _fake_project())

    assert [item.path for item in members] == [
        "experiments/run-1.json",
        "literature/matrix.csv",
        "manuscript/ok.docx",
    ]
    assert manifest["complete"] is False
    assert [
        item for item in manifest["missing"] if item["item"] == "weekly_report_archive"
    ] == [{"item": "weekly_report_archive", "reason": "could not be generated"}]
    # The fixed reason never forwards an exception message.
    assert "secret internal detail" not in json.dumps(manifest)


def test_zip_bytes_rejects_unsafe_and_duplicate_paths():
    manifest = {"schema_version": 1}
    with pytest.raises(delivery_pack.ApiError):
        delivery_pack.zip_bytes([_member("../escape.txt", b"x", "x")], manifest)
    with pytest.raises(delivery_pack.ApiError):
        delivery_pack.zip_bytes(
            [_member("a.txt", b"a", "x"), _member("A.txt", b"b", "x")], manifest
        )


def test_zip_bytes_output_order_is_deterministic():
    manifest = {"schema_version": 1}
    first = delivery_pack.zip_bytes(
        [
            _member("b.txt", b"b", "x"),
            _member("a.txt", b"a", "x"),
        ],
        manifest,
    )
    second = delivery_pack.zip_bytes(
        [
            _member("a.txt", b"a", "x"),
            _member("b.txt", b"b", "x"),
        ],
        manifest,
    )
    assert first == second
    with ZipFile(io.BytesIO(first)) as archive:
        assert archive.namelist() == ["a.txt", "b.txt", "manifest.json"]


# --- database-backed truncation, archive and CSV cases --------------------------------------


def _save_manuscript(owner, pid: str) -> None:
    base = f"/api/v1/projects/{pid}"
    question = owner.client.post(
        f"{base}/research-questions", json={"question": "What ships?"}
    ).json()
    saved = owner.client.put(
        f"{base}/research-questions/{question['id']}/manuscript",
        json={
            "title": "Delivery draft",
            "outline": "Outline",
            "draft": "A complete draft.",
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text


def _insert_weekly_archive(
    owner,
    pid: str,
    content: bytes,
    *,
    sha256: str | None = None,
    start: date = date(2026, 1, 5),
    end: date = date(2026, 1, 11),
    version: int = 1,
) -> uuid.UUID:
    with session_factory()() as db:
        report = WeeklyReportVersion(
            project_id=uuid.UUID(pid),
            start_date=start,
            end_date=end,
            timezone="UTC",
            version=version,
            created_by=uuid.UUID(owner.user["id"]),
            content={},
        )
        db.add(report)
        db.flush()
        db.add(
            DeliveryArchive(
                report_id=report.id,
                created_by=uuid.UUID(owner.user["id"]),
                sha256=sha256 or hashlib.sha256(content).hexdigest(),
                size_bytes=len(content),
                content=content,
            )
        )
        db.commit()
        return report.id


def _valid_archive_bytes() -> bytes:
    return delivery_pack.zip_bytes(
        [_member("weekly-report.txt", b"hello", "weekly_report")],
        {"schema_version": 1},
    )


def test_max_runs_truncation_is_explicit(owner, monkeypatch):
    project = owner.new_project("Truncated runs")
    pid = project["id"]
    for index in range(3):
        run = owner.client.post(
            f"/api/v1/projects/{pid}/experiment-runs",
            json={
                "title": f"Run {index}",
                "commit": "d" * 40,
                "dataset_version": "v1",
                "environment": "CPU",
                "seed": index,
                "result": "observed",
                "outcome": "completed",
            },
        )
        assert run.status_code == 201, run.text

    monkeypatch.setattr(delivery_pack, "MAX_RUNS", 2)
    manifest = _manifest(owner, pid)

    run_members = [
        member for member in manifest["members"] if member["kind"] == "experiment_manifest"
    ]
    assert len(run_members) == 2
    truncated = [
        item for item in manifest["missing"] if item["item"] == "experiment_manifests_truncated"
    ]
    assert len(truncated) == 1
    assert "only 2 of 3 runs are included" in truncated[0]["reason"]


def test_max_matrix_rows_truncation_is_explicit(owner, monkeypatch):
    project = owner.new_project("Truncated matrix")
    pid = project["id"]
    with session_factory()() as db:
        paper = Paper(
            workspace_id=uuid.UUID(owner.workspace_id),
            project_id=uuid.UUID(pid),
            title="Matrix paper",
            created_by=uuid.UUID(owner.user["id"]),
        )
        db.add(paper)
        db.flush()
        for dimension in ("question", "method", "dataset"):
            db.add(
                LiteratureMatrixCell(
                    paper_id=paper.id,
                    dimension=dimension,
                    text=f"{dimension} text",
                    version=1,
                )
            )
        db.commit()

    monkeypatch.setattr(delivery_pack, "MAX_MATRIX_ROWS", 2)
    manifest = _manifest(owner, pid)

    assert any(member["path"] == "literature/matrix.csv" for member in manifest["members"])
    truncated = [
        item for item in manifest["missing"] if item["item"] == "literature_matrix_truncated"
    ]
    assert len(truncated) == 1
    assert "first 2 cells" in truncated[0]["reason"]

    response = owner.client.get(f"/api/v1/projects/{pid}/delivery-pack")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        rows = list(
            csv.reader(io.StringIO(archive.read("literature/matrix.csv").decode("utf-8")))
        )
    assert rows[0] == ["paper_id", "paper_title", "dimension", "text", "version"]
    # Ordered by dimension, so the two kept cells are dataset and method.
    assert [row[2] for row in rows[1:]] == ["dataset", "method"]


def test_matrix_csv_round_trips_commas_newlines_and_cjk(owner):
    project = owner.new_project("Escaped matrix")
    pid = project["id"]
    title = '标题, "引号"\n第二行'
    text = "含逗号, 引号\"以及\n换行 😀"
    with session_factory()() as db:
        paper = Paper(
            workspace_id=uuid.UUID(owner.workspace_id),
            project_id=uuid.UUID(pid),
            title=title,
            created_by=uuid.UUID(owner.user["id"]),
        )
        db.add(paper)
        db.flush()
        paper_id = str(paper.id)
        db.add(
            LiteratureMatrixCell(
                paper_id=paper.id,
                dimension="question",
                text=text,
                version=3,
            )
        )
        db.commit()

    response = owner.client.get(f"/api/v1/projects/{pid}/delivery-pack")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        raw = archive.read("literature/matrix.csv")
    assert "标题".encode() in raw
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8"), newline="")))
    assert rows[0] == ["paper_id", "paper_title", "dimension", "text", "version"]
    assert rows[1] == [paper_id, title, "question", text, "3"]


def test_corrupt_weekly_archive_is_excluded_but_other_members_survive(owner):
    project = owner.new_project("Corrupt archive")
    pid = project["id"]
    _save_manuscript(owner, pid)
    _insert_weekly_archive(owner, pid, b"this is definitely not a zip file")

    manifest = _manifest(owner, pid)

    assert any(member["path"].startswith("manuscript/") for member in manifest["members"])
    assert not any(
        member["kind"] == "weekly_report_archive" for member in manifest["members"]
    )
    weekly = [
        item for item in manifest["missing"] if item["item"] == "weekly_report_archive"
    ]
    assert len(weekly) == 1
    assert "not a valid ZIP" in weekly[0]["reason"]


def test_sha_mismatch_in_weekly_archive_is_reported(owner):
    project = owner.new_project("Tampered archive")
    pid = project["id"]
    _insert_weekly_archive(owner, pid, _valid_archive_bytes(), sha256="0" * 64)

    manifest = _manifest(owner, pid)

    weekly = [
        item for item in manifest["missing"] if item["item"] == "weekly_report_archive"
    ]
    assert len(weekly) == 1
    assert "SHA-256" in weekly[0]["reason"]


def test_valid_weekly_archive_is_included_byte_for_byte(owner):
    project = owner.new_project("Valid archive")
    pid = project["id"]
    content = _valid_archive_bytes()
    _insert_weekly_archive(owner, pid, content)

    manifest = _manifest(owner, pid)

    path = "weekly-report/meeting-archive-2026-01-05-2026-01-11-v1.zip"
    member = next(item for item in manifest["members"] if item["path"] == path)
    assert member["kind"] == "weekly_report_archive"
    assert member["size_bytes"] == len(content)
    assert member["sha256"] == hashlib.sha256(content).hexdigest()

    response = owner.client.get(f"/api/v1/projects/{pid}/delivery-pack")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read(path) == content


def test_weekly_size_is_checked_before_content_is_loaded(owner, monkeypatch):
    project = owner.new_project("Oversized archive")
    pid = uuid.UUID(project["id"])
    _insert_weekly_archive(owner, project["id"], b"z" * 64)

    monkeypatch.setattr(delivery_pack, "MAX_MEMBER_BYTES", 32)
    with session_factory()() as db:
        member, reason = delivery_pack._weekly_member(db, pid)

    assert member is None
    assert "64 bytes" in reason["reason"]
    assert "per-member limit" in reason["reason"]
