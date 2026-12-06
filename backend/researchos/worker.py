"""Durable parse worker.

Jobs live in PostgreSQL. A worker claims one with SKIP LOCKED and owns it through a lease;
every write it makes afterwards is fenced on (lease_owner, attempts), so a worker that lost
its lease cannot publish late results. attempts is charged at claim time, which keeps a
crashing file from looping forever even if the worker dies with it.

Run with `python -m researchos.worker`.
"""

import hashlib
import json
import logging
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from researchos import citations, events, redis_client, storage, storage_cleanup
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.jobs import PARSE_KIND
from researchos.logs import configure_logging
from researchos.models import Job, Paper, PaperBlock, PaperVersion, WorkerHeartbeat
from researchos.parsers.base import ParseError, ParseResult
from researchos.parsers.registry import parser_commands, parser_env
from researchos.redis_lease import get_lease

log = logging.getLogger("researchos.worker")

TICK_SECONDS = 0.1
RENEW_SECONDS = 1.0
MAX_ERROR_MESSAGE = 500


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Claim:
    job_id: uuid.UUID
    attempt: int
    parser: str
    storage_key: str
    size_bytes: int
    sha256: str
    # Redis lease token when REDIS_URL is configured; None on the database-only path.
    lock_token: str | None = None


class LeaseLost(Exception):
    """Another worker owns the job now; stop without touching it."""


class CancelRequested(Exception):
    pass


class Shutdown(Exception):
    pass


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        else:  # Windows has no process groups; terminate the child directly.
            proc.kill()
    except ProcessLookupError:
        pass
    proc.wait()


def scrub(value: str) -> str:
    """Parser strings come from untrusted files. PostgreSQL rejects NUL and UTF-8 rejects
    lone surrogates, and neither should be able to fail an otherwise good parse."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def validate_result(result: ParseResult) -> None:
    """An empty or malformed result must never count as a successful parse."""
    if not any(block.text.strip() for block in result.blocks):
        raise ParseError("parser_empty_output", "the parser finished but returned no text")
    for block in result.blocks:
        if not 1 <= block.page_no <= result.page_count:
            raise ParseError("parser_bad_output", f"block on invalid page {block.page_no}")
        if block.char_boxes is not None and (
            block.bbox is None
            or len(block.char_boxes) != len(block.text)
            or any(
                box is not None
                and (len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1))
                for box in block.char_boxes
            )
        ):
            raise ParseError(
                "parser_bad_output", f"invalid character boxes on page {block.page_no}"
            )
        if block.bbox is None:
            if block.granularity != "page":
                raise ParseError("parser_bad_output", "block without bbox must be page-level")
            continue
        if len(block.bbox) != 4:
            raise ParseError("parser_bad_output", f"bbox has wrong shape on page {block.page_no}")
        x0, y0, x1, y1 = block.bbox
        if not (0 <= x0 <= x1 <= 1 and 0 <= y0 <= y1 <= 1):
            raise ParseError("parser_bad_output", f"bbox out of range on page {block.page_no}")


def validate_figures(result: ParseResult, crops: Path) -> None:
    if result.figures is None:
        return
    if len(result.figures) > 300:
        raise ParseError("parser_bad_output", "too many figures")
    for figure in result.figures:
        if (
            not 1 <= figure.page_no <= result.page_count
            or figure.kind not in ("figure", "table")
            or not figure.caption.strip()
            or not figure.label.strip()
        ):
            raise ParseError("parser_bad_output", "invalid figure metadata")
        for box in (figure.bbox, figure.caption_bbox):
            if box is not None and (
                len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)
            ):
                raise ParseError("parser_bad_output", "invalid figure bounds")
        if figure.image is None:
            continue
        if figure.bbox is None or not re.fullmatch(rf"p{figure.page_no}-[0-9]+\.png", figure.image):
            raise ParseError("parser_bad_output", "invalid figure image name or bounds")
        image = crops / figure.image
        if crops.is_symlink() or image.is_symlink() or not image.is_file():
            raise ParseError("parser_bad_output", "figure image is missing")
        with image.open("rb") as file:
            if file.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ParseError("parser_bad_output", "figure image is not a PNG")


class Worker:
    def __init__(self, commands: dict[str, list[str]] | None = None) -> None:
        self.settings = get_settings()
        self.commands = parser_commands() if commands is None else commands
        unique = uuid.uuid4().hex[:8]
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}-{unique}"[:128]
        self.sessions = session_factory()
        self.stopping = False
        self._next_beat = 0.0
        # Optional: only consulted when REDIS_URL is set. The database remains the fence.
        self.lease = get_lease(self.settings)
        self._worker_lock_token: str | None = None
        self._redis_error = False

    # --- heartbeat -------------------------------------------------------------------

    def beat(self) -> None:
        now = time.monotonic()
        if now < self._next_beat:
            return
        self._next_beat = now + self.settings.worker_stale_seconds / 3
        with self.sessions() as db:
            row = db.get(WorkerHeartbeat, self.worker_id)
            if row is None:
                db.add(WorkerHeartbeat(worker_id=self.worker_id, parsers=sorted(self.commands)))
            else:
                row.last_seen_at = utcnow()
            db.commit()
        self._beat_worker_lease()

    def _beat_worker_lease(self) -> None:
        """Keep a TTL-bounded Redis marker for this worker. Database heartbeat stays primary."""
        if self.lease is None:
            return
        try:
            if self._worker_lock_token is None:
                self._worker_lock_token = self.lease.acquire("worker", self.worker_id)
            elif not self.lease.renew("worker", self.worker_id, self._worker_lock_token):
                # The key expired (or was lost); re-acquire only if nobody else owns it.
                self._worker_lock_token = self.lease.acquire(
                    "worker", self.worker_id, token=self._worker_lock_token
                )
        except Exception as error:
            log.warning("redis worker lease unavailable (%s)", type(error).__name__)

    def sign_off(self) -> None:
        with self.sessions() as db:
            db.execute(delete(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == self.worker_id))
            db.commit()
        if self.lease is not None and self._worker_lock_token is not None:
            try:
                self.lease.release("worker", self.worker_id, self._worker_lock_token)
            except Exception as error:
                log.warning("redis worker lease release failed (%s)", type(error).__name__)
            self._worker_lock_token = None

    # --- claiming --------------------------------------------------------------------

    def claim(self) -> Claim | None:
        while True:
            with self.sessions() as db:
                now = utcnow()
                job = db.scalar(
                    select(Job)
                    .where(
                        Job.kind == PARSE_KIND,
                        or_(
                            and_(Job.status == "queued", Job.next_run_at <= now),
                            and_(Job.status == "running", Job.lease_expires_at < now),
                        ),
                    )
                    .order_by(Job.next_run_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if job is None:
                    return None
                recovered = job.status == "running"
                if recovered and job.cancel_requested:
                    self._finish_cancelled(db, job)
                    db.commit()
                    continue
                if recovered and job.attempts >= job.max_attempts:
                    self._finish_failed(
                        db, job, "worker_lost", "a worker stopped while parsing this file"
                    )
                    db.commit()
                    continue
                if job.parser not in self.commands:
                    self._finish_failed(
                        db,
                        job,
                        "parser_unavailable",
                        f"parser {job.parser!r} is not available on this worker",
                    )
                    db.commit()
                    continue
                version = db.get_one(PaperVersion, job.subject_id)
                # A Redis lease is an extra guard against two workers racing after a database
                # lease expires. Without Redis (or if Redis is down) the row lock below is
                # still authoritative and the claim proceeds exactly as before.
                lock_attempted = self.lease is not None
                lock_token = self._acquire_job_lock(job.id)
                if lock_attempted and lock_token is None and not self._redis_error:
                    db.rollback()
                    return None
                job.status = "running"
                job.stage = "parsing"
                job.attempts += 1
                job.lease_owner = self.worker_id
                job.lease_expires_at = now + timedelta(seconds=self.settings.worker_lease_seconds)
                job.started_at = job.started_at or now
                job.error_code = None
                job.error_message = None
                claim = Claim(
                    job.id,
                    job.attempts,
                    job.parser,
                    version.storage_key,
                    version.size_bytes,
                    version.sha256,
                    lock_token,
                )
                try:
                    db.commit()
                except Exception:
                    self._release_job_lock(job.id, lock_token)
                    raise
                log.info("job claimed", extra={"job_id": str(job.id), "worker_id": self.worker_id})
                return claim

    def _acquire_job_lock(self, job_id: uuid.UUID) -> str | None:
        self._redis_error = False
        if self.lease is None:
            return None
        try:
            return self.lease.acquire("job", str(job_id))
        except Exception as error:
            self._redis_error = True
            log.warning("redis job lease unavailable (%s)", type(error).__name__)
            return None

    def _release_job_lock(self, job_id: uuid.UUID, token: str | None) -> None:
        if self.lease is None or not token:
            return
        try:
            self.lease.release("job", str(job_id), token)
        except Exception as error:
            log.warning("redis job lease release failed (%s)", type(error).__name__)

    def _renew_job_lock(self, claim: Claim) -> None:
        if self.lease is None or not claim.lock_token:
            return
        try:
            if self.lease.renew("job", str(claim.job_id), claim.lock_token):
                return
            # The key expired while the database lease was still ours. Re-create it if no
            # other worker has taken over, otherwise stop before touching the job again.
            if (
                self.lease.acquire("job", str(claim.job_id), token=claim.lock_token)
                is None
            ):
                raise LeaseLost
        except LeaseLost:
            raise
        except Exception as error:
            # Redis is coordination only; the database fence still protects correctness.
            log.warning("redis job lease renewal failed (%s)", type(error).__name__)

    def _owned(self, db: Session, claim: Claim) -> Job | None:
        return db.scalar(
            select(Job)
            .where(
                Job.id == claim.job_id,
                Job.status == "running",
                Job.lease_owner == self.worker_id,
                Job.attempts == claim.attempt,
            )
            .with_for_update()
        )

    def renew(self, claim: Claim) -> None:
        self.beat()
        with self.sessions() as db:
            job = self._owned(db, claim)
            if job is None:
                raise LeaseLost
            job.lease_expires_at = utcnow() + timedelta(seconds=self.settings.worker_lease_seconds)
            cancelled = job.cancel_requested
            db.commit()
        if cancelled:
            raise CancelRequested
        self._renew_job_lock(claim)

    # --- running ---------------------------------------------------------------------

    def _run_parser(self, claim: Claim, pdf: Path, output: Path) -> int:
        """Run the parser in its own process group so that a kill reaches any helpers."""
        proc = subprocess.Popen(
            [*self.commands[claim.parser], str(pdf), str(output)],
            env=parser_env(),
            stdin=subprocess.DEVNULL,
            # Parser output can quote document text, which must stay out of the logs.
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + self.settings.parse_timeout_seconds
        next_renew = time.monotonic() + RENEW_SECONDS
        try:
            while True:
                code = proc.poll()
                if code is not None:
                    return code
                now = time.monotonic()
                if self.stopping:
                    raise Shutdown
                if now >= deadline:
                    raise ParseError(
                        "parse_timeout",
                        f"parsing exceeded {self.settings.parse_timeout_seconds} seconds",
                        retryable=True,
                    )
                if now >= next_renew:
                    self.renew(claim)
                    next_renew = now + RENEW_SECONDS
                time.sleep(TICK_SECONDS)
        finally:
            if proc.poll() is None:
                _kill_group(proc)

    def _parse(self, claim: Claim, scratch: Path | None = None) -> ParseResult:
        if scratch is None:
            with tempfile.TemporaryDirectory(dir=storage.temp_dir()) as path:
                return self._parse(claim, Path(path))
        pdf = storage.materialize_pdf(
            claim.storage_key, scratch / "input.pdf", claim.size_bytes, claim.sha256
        )
        output = scratch / "result.json"
        code = self._run_parser(claim, pdf, output)
        try:
            payload = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ParseError(
                "parser_crashed",
                f"parser exited with code {code} and no readable output",
                retryable=True,
            ) from exc
        if "error" in payload:
            error = payload["error"]
            raise ParseError(error["code"], error["message"], error.get("retryable", False))
        try:
            result = ParseResult.from_dict(payload["result"])
        except (KeyError, TypeError) as exc:
            raise ParseError("parser_bad_output", "parser output has the wrong shape") from exc
        validate_result(result)
        validate_figures(result, scratch / "figures")
        return result

    def execute(self, claim: Claim) -> None:
        try:
            with tempfile.TemporaryDirectory(dir=storage.temp_dir()) as scratch:
                path = Path(scratch)
                result = self._parse(claim, path)
                self._record_success(claim, result, path / "figures")
        except ParseError as exc:
            self._record_failure(claim, exc.code, exc.message, exc.retryable)
        except ApiError as exc:
            self._record_failure(claim, exc.code, exc.message, exc.code == "storage_unavailable")
        except CancelRequested:
            self._record_cancelled(claim)
        except LeaseLost:
            log.warning(
                "lease lost", extra={"job_id": str(claim.job_id), "worker_id": self.worker_id}
            )
        except Shutdown:
            self._release(claim)
        except OperationalError:
            raise  # the main loop waits for the database; the lease recovers this job
        except Exception as exc:
            # Only the type: exception text can quote document content.
            log.error(
                "unexpected worker error: %s",
                type(exc).__name__,
                extra={"job_id": str(claim.job_id), "worker_id": self.worker_id},
            )
            self._record_failure(claim, "worker_error", "the worker hit an internal error", True)

    def run_once(self) -> bool:
        self.beat()
        cleaned = False
        if storage.uses_s3():
            with self.sessions() as db:
                cleaned = storage_cleanup.process_one(db)
        claim = self.claim()
        if claim is None:
            return cleaned
        self.execute(claim)
        return True

    # --- outcomes --------------------------------------------------------------------

    def _event(self, db: Session, job: Job, event_type: str, payload: dict | None = None) -> None:
        events.record(
            db,
            event_type=event_type,
            object_type="paper_version",
            object_id=job.subject_id,
            workspace_id=job.workspace_id,
            project_id=job.project_id,
            actor_id=None,
            payload={"job_id": str(job.id), **(payload or {})},
        )

    def _close(self, job: Job, status: str) -> None:
        job.status = status
        job.stage = None
        job.lease_owner = None
        job.lease_expires_at = None
        job.finished_at = utcnow()

    def _finish_cancelled(self, db: Session, job: Job) -> None:
        self._close(job, "cancelled")
        self._event(db, job, "paper.parse_cancelled")

    def _finish_failed(self, db: Session, job: Job, code: str, message: str) -> None:
        job.error_code = code
        job.error_message = message[:MAX_ERROR_MESSAGE]
        self._close(job, "failed")
        self._event(db, job, "paper.parse_failed", {"error_code": code})

    def _record_cancelled(self, claim: Claim) -> None:
        owned = False
        with self.sessions() as db:
            job = self._owned(db, claim)
            if job is not None:
                self._finish_cancelled(db, job)
                db.commit()
                owned = True
        if owned:
            self._release_job_lock(claim.job_id, claim.lock_token)

    def _record_failure(self, claim: Claim, code: str, message: str, retryable: bool) -> None:
        with self.sessions() as db:
            job = self._owned(db, claim)
            if job is None:
                return
            if job.cancel_requested:
                self._finish_cancelled(db, job)
            elif retryable and job.attempts < job.max_attempts:
                delay = self.settings.parse_retry_base_seconds * 2 ** (job.attempts - 1)
                job.status = "queued"
                job.stage = None
                job.lease_owner = None
                job.lease_expires_at = None
                job.next_run_at = utcnow() + timedelta(seconds=delay)
                job.error_code = code
                job.error_message = message[:MAX_ERROR_MESSAGE]
            else:
                self._finish_failed(db, job, code, message)
            db.commit()
        self._release_job_lock(claim.job_id, claim.lock_token)
        log.warning(
            "parse failed",
            extra={"job_id": str(claim.job_id), "worker_id": self.worker_id, "error_code": code},
        )

    def _release(self, claim: Claim) -> None:
        """Hand the job back on a clean shutdown; this attempt was not the file's fault."""
        with self.sessions() as db:
            job = self._owned(db, claim)
            if job is not None:
                job.status = "queued"
                job.stage = None
                job.attempts -= 1
                job.lease_owner = None
                job.lease_expires_at = None
                job.next_run_at = utcnow()
                db.commit()
                self._release_job_lock(claim.job_id, claim.lock_token)

    def _record_success(self, claim: Claim, result: ParseResult, crops: Path | None = None) -> None:
        with self.sessions() as db:
            job = self._owned(db, claim)
            if job is None:
                log.warning(
                    "late result discarded",
                    extra={"job_id": str(claim.job_id), "worker_id": self.worker_id},
                )
                return
            if job.cancel_requested:
                self._finish_cancelled(db, job)
                db.commit()
                self._release_job_lock(claim.job_id, claim.lock_token)
                return
            version = db.get_one(PaperVersion, job.subject_id, with_for_update=True)
            rows = []
            for seq, block in enumerate(result.blocks):
                text = scrub(block.text)
                digest = hashlib.sha256(text.encode()).hexdigest()
                rows.append(
                    {
                        "id": uuid.uuid4(),
                        "workspace_id": job.workspace_id,
                        "project_id": job.project_id,
                        "paper_version_id": version.id,
                        "parse_job_id": job.id,
                        "seq": seq,
                        "page_no": block.page_no,
                        "kind": block.kind,
                        "text": text,
                        "bbox": block.bbox,
                        "char_boxes": block.char_boxes if len(text) == len(block.text) else None,
                        "granularity": block.granularity,
                        "content_hash": f"sha256:{digest}",
                    }
                )
            db.execute(insert(PaperBlock), rows)
            figures = []
            for figure in result.figures or []:
                item = asdict(figure)
                item["id"] = str(uuid.uuid4())
                item["caption"] = scrub(figure.caption)
                item["label"] = scrub(figure.label)
                image = item.pop("image")
                item["file"] = None
                if image is not None:
                    if crops is None:
                        raise ParseError("parser_bad_output", "figure crop directory is missing")
                    key = f"{storage.figure_dir(version.storage_key, job.id)}/{item['id']}.png"
                    storage.put_file(key, crops / image)
                    item["file"] = key
                figures.append(item)
            version.figures = figures if result.figures is not None else None
            version.page_count = result.page_count
            version.pdf_metadata = {scrub(k): scrub(v) for k, v in result.pdf_metadata.items()}
            version.current_parse_job_id = job.id
            self._apply_metadata(db, version, result)
            job.result = {
                "parser": result.parser,
                "parser_version": result.parser_version,
                "page_count": result.page_count,
                "block_count": len(rows),
                "warnings": [scrub(warning) for warning in result.warnings],
                "duration_seconds": result.duration_seconds,
            }
            self._close(job, "succeeded")
            self._event(db, job, "paper.parsed", {"block_count": len(rows)})
            db.commit()
        self._release_job_lock(claim.job_id, claim.lock_token)
        log.info("job succeeded", extra={"job_id": str(claim.job_id), "worker_id": self.worker_id})

    def _apply_metadata(self, db: Session, version: PaperVersion, result: ParseResult) -> None:
        """Fill gaps from the PDF. A value with a recorded origin other than an earlier parse
        (typed by a user, or supplied by arXiv, OpenAlex or Crossref) is never overwritten."""
        paper = db.get_one(Paper, version.paper_id, with_for_update=True)
        if paper.current_version_id != version.id:
            return
        provenance = dict(paper.metadata_provenance)
        title = scrub(result.title) if result.title else None
        authors = [scrub(author) for author in result.authors]
        for field, value in (("title", title), ("authors", authors)):
            if value and provenance.get(field) in (None, "pdf_metadata"):
                setattr(paper, field, value)
                provenance[field] = "pdf_metadata"
        paper.metadata_provenance = provenance
        citations.assign_key(db, paper)

    # --- main loop -------------------------------------------------------------------

    def run_forever(self) -> None:
        def stop(*_) -> None:
            self.stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        log.info("worker started", extra={"worker_id": self.worker_id})
        log.info("redis coordination %s", redis_client.state(self.settings))
        try:
            while not self.stopping:
                try:
                    worked = self.run_once()
                except OperationalError as exc:
                    self._next_beat = 0.0
                    log.error(
                        "database unavailable: %s",
                        type(exc.orig).__name__,
                        extra={"worker_id": self.worker_id},
                    )
                    worked = False
                if not worked:
                    time.sleep(self.settings.worker_poll_seconds)
        finally:
            try:
                self.sign_off()
            except OperationalError:
                log.warning("could not remove heartbeat", extra={"worker_id": self.worker_id})


def main() -> None:
    configure_logging(get_settings().log_level)
    Worker().run_forever()


if __name__ == "__main__":
    main()
