"""Error, lease and recovery branches that the end-to-end job tests do not reach."""

import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from researchos import storage, storage_cleanup, worker
from researchos.db import session_factory
from researchos.models import Job, Paper, PaperVersion
from researchos.parsers.base import ParsedBlock, ParsedFigure, ParseError, ParseResult
from researchos.worker import Claim, LeaseLost, Shutdown, Worker, validate_figures, validate_result
from tests.pdf_samples import figure_pdf, text_pdf


def _result(**overrides) -> ParseResult:
    data = dict(
        parser="fake",
        parser_version="1",
        page_count=1,
        blocks=[ParsedBlock(1, "text", "hello", [0, 0, 1, 1], "block")],
        figures=None,
    )
    data.update(overrides)
    return ParseResult(**data)


def _block(**overrides) -> ParsedBlock:
    data = dict(page_no=1, kind="text", text="x", bbox=[0, 0, 1, 1], granularity="block")
    data.update(overrides)
    return ParsedBlock(**data)


def test_validate_result_rejects_each_malformed_shape():
    with pytest.raises(ParseError, match="invalid page"):
        validate_result(_result(blocks=[_block(page_no=2)]))
    with pytest.raises(ParseError, match="invalid character boxes"):
        validate_result(
            _result(blocks=[_block(bbox=None, granularity="page", char_boxes=[[0, 0, 1, 1]])])
        )
    with pytest.raises(ParseError, match="character boxes"):
        validate_result(_result(blocks=[_block(char_boxes=[])]))
    with pytest.raises(ParseError, match="character boxes"):
        validate_result(_result(blocks=[_block(char_boxes=[[2, 0, 1, 1]])]))
    with pytest.raises(ParseError, match="page-level"):
        validate_result(_result(blocks=[_block(bbox=None, granularity="block")]))
    with pytest.raises(ParseError, match="wrong shape"):
        validate_result(_result(blocks=[_block(bbox=[0, 0, 1])]))
    with pytest.raises(ParseError, match="out of range"):
        validate_result(_result(blocks=[_block(bbox=[1, 0, 0, 1])]))


def _figure(**overrides) -> ParsedFigure:
    data = dict(
        page_no=1,
        kind="figure",
        label="Figure 1",
        number=1,
        caption="Caption",
        caption_bbox=[0.1, 0.1, 0.9, 0.2],
        bbox=[0.1, 0.2, 0.9, 0.8],
        image=None,
    )
    data.update(overrides)
    return ParsedFigure(**data)


def test_validate_figures_rejects_bad_metadata_bounds_names_and_payloads(tmp_path):
    with pytest.raises(ParseError, match="too many figures"):
        validate_figures(_result(figures=[_figure()] * 301), tmp_path)
    with pytest.raises(ParseError, match="invalid figure metadata"):
        validate_figures(_result(figures=[_figure(page_no=2)]), tmp_path)
    with pytest.raises(ParseError, match="invalid figure metadata"):
        validate_figures(_result(figures=[_figure(kind="photo")]), tmp_path)
    with pytest.raises(ParseError, match="invalid figure metadata"):
        validate_figures(_result(figures=[_figure(caption="  ")]), tmp_path)
    with pytest.raises(ParseError, match="invalid figure bounds"):
        validate_figures(_result(figures=[_figure(caption_bbox=[0.9, 0.1, 0.1, 0.2])]), tmp_path)
    with pytest.raises(ParseError, match="image name"):
        validate_figures(_result(figures=[_figure(image="crop.png")]), tmp_path)
    with pytest.raises(ParseError, match="image is missing"):
        validate_figures(_result(figures=[_figure(image="p1-0.png")]), tmp_path)
    (tmp_path / "p1-0.png").write_bytes(b"not-a-png")
    with pytest.raises(ParseError, match="not a PNG"):
        validate_figures(_result(figures=[_figure(image="p1-0.png")]), tmp_path)
    (tmp_path / "p1-0.png").write_bytes(b"\x89PNG\r\n\x1a\nrest")
    assert validate_figures(_result(figures=[_figure(image="p1-0.png")]), tmp_path) is None
    assert validate_figures(_result(figures=None), tmp_path) is None


def test_kill_group_terminates_processes_and_ignores_stale_pids(monkeypatch):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    worker._kill_group(proc)
    assert proc.returncode is not None

    class Killed:
        def __init__(self, raise_lookup: bool = False) -> None:
            self.pid = 123
            self.killed = False
            self.waited = False
            self.raise_lookup = raise_lookup

        def kill(self):
            self.killed = True

        def wait(self):
            self.waited = True

    fake = Killed()
    monkeypatch.delattr(os, "killpg")
    worker._kill_group(fake)
    assert fake.killed and fake.waited

    missing = Killed(raise_lookup=True)

    def missing_group(*_):
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", missing_group, raising=False)
    worker._kill_group(missing)
    assert missing.waited


class FakeLease:
    def __init__(self) -> None:
        self.acquire_result = "token"
        self.renew_result = True
        self.fail_acquire = False
        self.fail_release = False
        self.fail_renew = False
        self.released: list[tuple] = []

    def acquire(self, scope, name, token=None):
        if self.fail_acquire:
            raise RuntimeError("redis down")
        return self.acquire_result

    def renew(self, scope, name, token):
        if self.fail_renew:
            raise RuntimeError("redis down")
        return self.renew_result

    def release(self, scope, name, token):
        if self.fail_release:
            raise RuntimeError("redis down")
        self.released.append((scope, name, token))


def test_worker_lease_paths_are_best_effort(monkeypatch):
    lease = FakeLease()
    w = Worker()
    w.lease = lease

    w._beat_worker_lease()
    assert w._worker_lock_token == "token"
    lease.renew_result = False
    w._beat_worker_lease()
    lease.acquire_result = None
    lease.renew_result = False
    w._beat_worker_lease()
    lease.fail_renew = True
    w._beat_worker_lease()

    lease.acquire_result = "token"
    assert w._acquire_job_lock(uuid.uuid4()) == "token"
    lease.fail_acquire = True
    assert w._acquire_job_lock(uuid.uuid4()) is None
    assert w._redis_error is True
    w._release_job_lock(uuid.uuid4(), "token")
    lease.fail_release = True
    w._release_job_lock(uuid.uuid4(), "token")

    claim = Claim(uuid.uuid4(), 1, "pdfium", "k", 1, "s", "token")
    lease.fail_acquire = False
    lease.fail_renew = False
    lease.renew_result = True
    w._renew_job_lock(claim)
    lease.renew_result = False
    lease.acquire_result = None
    with pytest.raises(LeaseLost):
        w._renew_job_lock(claim)
    lease.fail_renew = True
    w._renew_job_lock(claim)

    w._worker_lock_token = "token"
    w.sign_off()


def test_claim_recovers_cancelled_and_exhausted_jobs(owner):
    project = owner.new_project()["id"]
    cancelled = owner.upload(project, text_pdf("cancel"))
    assert cancelled.status_code == 202
    owner.upload(project, text_pdf("exhausted"))
    with session_factory()() as db:
        jobs = list(db.scalars(select(Job).order_by(Job.created_at)))
        for job, values in (
            (
                jobs[0],
                {"status": "running", "cancel_requested": True, "attempts": 1},
            ),
            (
                jobs[1],
                {"status": "running", "attempts": 5, "max_attempts": 5},
            ),
        ):
            db.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1), **values)
            )
        db.commit()
        ids = [job.id for job in jobs]

    assert Worker().claim() is None
    with session_factory()() as db:
        assert db.get(Job, ids[0]).status == "cancelled"
        second = db.get(Job, ids[1])
        assert second.status == "failed" and second.error_code == "worker_lost"


def test_claim_fails_jobs_whose_parser_is_unavailable(owner):
    project = owner.new_project()["id"]
    assert owner.upload(project, text_pdf("parser")).status_code == 202
    with session_factory()() as db:
        job = db.scalars(select(Job)).first()
        ident = job.id
        db.execute(update(Job).where(Job.id == ident).values(parser="missing"))
        db.commit()
    assert Worker(commands={"pdfium": [sys.executable, "-c", ""]}).claim() is None
    with session_factory()() as db:
        row = db.get(Job, ident)
        assert row.status == "failed" and row.error_code == "parser_unavailable"


def test_execute_handles_every_exception_class(monkeypatch):
    w = Worker()
    claim = Claim(uuid.uuid4(), 1, "pdfium", "k", 1, "s", None)

    def raising(exc):
        monkeypatch.setattr(w, "_parse", lambda *_a, **_k: (_ for _ in ()).throw(exc))

    for exc in (LeaseLost(), Shutdown(), ValueError("boom")):
        raising(exc)
        w.execute(claim)
    raising(OperationalError("stmt", {}, Exception("db")))
    with pytest.raises(OperationalError):
        w.execute(claim)


def test_record_outcomes_for_owned_and_late_jobs(owner):
    project = owner.new_project()["id"]
    assert owner.upload(project, text_pdf("outcome")).status_code == 202
    w = Worker()
    claim = w.claim()
    assert claim is not None

    result = _result()
    w._record_success(claim, result, None)
    late = w.claim()
    assert late is None

    with session_factory()() as db:
        job = db.get_one(Job, claim.job_id)
        assert job.status == "succeeded"

    unknown = Claim(uuid.uuid4(), 1, "pdfium", "k", 1, "s", None)
    w._record_failure(unknown, "worker_error", "late", True)
    w._record_success(unknown, result)


def test_record_success_and_failure_honor_cancellation(owner):
    project = owner.new_project()["id"]
    assert owner.upload(project, text_pdf("canceled success")).status_code == 202
    w = Worker()
    claim = w.claim()
    with session_factory()() as db:
        db.execute(
            update(Job).where(Job.id == claim.job_id).values(cancel_requested=True)
        )
        db.commit()
    w._record_success(claim, _result(), None)
    with session_factory()() as db:
        assert db.get_one(Job, claim.job_id).status == "cancelled"

    assert owner.upload(project, text_pdf("canceled failure")).status_code == 202
    claim = w.claim()
    with session_factory()() as db:
        db.execute(
            update(Job).where(Job.id == claim.job_id).values(cancel_requested=True)
        )
        db.commit()
    w._record_failure(claim, "parse_timeout", "timeout", True)
    with session_factory()() as db:
        assert db.get_one(Job, claim.job_id).status == "cancelled"


def test_record_success_requires_a_crop_directory(owner):
    project = owner.new_project()["id"]
    paper = owner.upload(project, figure_pdf())
    assert paper.status_code == 202
    w = Worker()
    claim = w.claim()
    result = _result(
        figures=[_figure(image="p1-0.png")],
    )
    with pytest.raises(ParseError, match="crop directory"):
        w._record_success(claim, result, None)


def test_apply_metadata_skips_non_current_versions(owner):
    project = owner.new_project()["id"]
    first = owner.upload(project, text_pdf("old version"))
    assert first.status_code == 202
    paper_id = first.json()["id"]
    old_version = first.json()["current_version"]["id"]
    second = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper_id}/versions",
        params={"filename": "new.pdf"},
        content=text_pdf("new version"),
        headers={"Content-Type": "application/pdf"},
    )
    assert second.status_code == 202, second.text

    with session_factory()() as db:
        version = db.get_one(PaperVersion, uuid.UUID(old_version))
        paper = db.get_one(Paper, version.paper_id)
        assert paper.current_version_id != version.id
        Worker()._apply_metadata(db, version, _result(title="ignored"))
        assert paper.title != "ignored"


def test_run_once_processes_s3_cleanup_even_without_jobs(monkeypatch):
    monkeypatch.setattr(storage, "uses_s3", lambda: True)
    monkeypatch.setattr(storage_cleanup, "process_one", lambda _db: True)
    w = Worker()
    monkeypatch.setattr(w, "claim", lambda: None)
    assert w.run_once() is True


def test_run_forever_and_main(monkeypatch):
    w = Worker()
    handled = []
    monkeypatch.setattr(worker.signal, "signal", lambda *a: handled.append(a))
    monkeypatch.setattr(worker.time, "sleep", lambda _s: None)

    calls = {"n": 0}

    def run_once():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("stmt", {}, Exception("db"))
        w.stopping = True
        return False

    monkeypatch.setattr(w, "run_once", run_once)
    w.run_forever()
    assert len(handled) == 2

    monkeypatch.setattr(Worker, "run_forever", lambda self: handled.append("ran"))
    worker.main()
    assert handled[-1] == "ran"
