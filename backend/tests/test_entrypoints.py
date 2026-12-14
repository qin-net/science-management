"""Entry-point and small maintenance modules that the main suite does not import."""

import json
from datetime import timedelta

import pytest
from pydantic import BaseModel, ValidationError

from researchos import doctor, storage_cleanup, temporal_client, temporal_worker
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.models import StorageCleanup, utcnow
from researchos.parsers import cli
from researchos.parsers.base import ParseError
from tests.pdf_samples import text_pdf


class _Invalid(BaseModel):
    required_value: int


def _validation_error() -> ValidationError:
    try:
        _Invalid()
    except ValidationError as exc:
        return exc
    raise AssertionError("the model unexpectedly validated")


def test_doctor_reports_ok_and_returns_zero(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor,
        "run_checks",
        lambda: {
            "database": {"status": "ok"},
            "migrations": {"status": "ok"},
            "storage": {"status": "ok"},
            "worker": {"status": "ok", "detail": "1 online"},
            "redis": {"status": "ok"},
        },
    )
    monkeypatch.setattr(doctor, "docling_status", lambda: "unavailable")

    assert doctor.main() == 0
    output = capsys.readouterr().out
    assert "[ok] database" in output
    assert "[ok] worker (1 online)" in output
    assert "parser docling: unavailable" in output


def test_doctor_prints_fix_hints_and_returns_one(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor,
        "run_checks",
        lambda: {
            "database": {"status": "failed", "detail": "unreachable"},
            "migrations": {"status": "ok"},
            "storage": {"status": "ok"},
            "worker": {"status": "ok"},
            "redis": {"status": "failed", "detail": "unreachable"},
        },
    )
    monkeypatch.setattr(doctor, "docling_status", lambda: "configured")

    assert doctor.main() == 1
    output = capsys.readouterr().out
    assert "[failed] database (unreachable)" in output
    assert "set DATABASE_URL" in output
    # A failed optional Redis check must not crash the diagnostic.
    assert "[failed] redis" in output
    assert "Redis" in output


def test_doctor_reports_configuration_errors_without_values(monkeypatch, capsys):
    def fail():
        raise _validation_error()

    monkeypatch.setattr(doctor, "get_settings", fail)

    assert doctor.main() == 1
    output = capsys.readouterr().out
    assert "[failed] configuration" in output
    assert "REQUIRED_VALUE" in output


def test_parser_cli_writes_success_payload(tmp_path):
    source = tmp_path / "paper.pdf"
    source.write_bytes(text_pdf("CLI entrypoint"))
    output = tmp_path / "parsed.json"

    assert cli.main(["pdfium", str(source), str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["result"]["parser"] == "pdfium"
    assert payload["result"]["blocks"]


def test_parser_cli_writes_clean_error_payload(tmp_path, monkeypatch):
    def broken(_path: str, _figure_dir: str):
        raise ParseError("pdf_unreadable", "cannot parse", retryable=True)

    monkeypatch.setitem(cli.PARSERS, "broken", broken)
    output = tmp_path / "parsed.json"

    assert cli.main(["broken", "missing.pdf", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload == {
        "error": {
            "code": "pdf_unreadable",
            "message": "cannot parse",
            "retryable": True,
        }
    }


def test_storage_cleanup_returns_false_when_nothing_is_due():
    with session_factory()() as db:
        assert storage_cleanup.process_one(db) is False


def test_storage_cleanup_deletes_object_and_tree(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(storage_cleanup.storage, "delete", lambda key: calls.append(("pdf", key)))
    monkeypatch.setattr(
        storage_cleanup.storage,
        "delete_tree",
        lambda key: calls.append(("tree", key)) or True,
    )
    with session_factory()() as db:
        db.add(
            StorageCleanup(
                key="ws/w/pr/p/v.pdf", next_attempt_at=utcnow() - timedelta(seconds=1)
            )
        )
        db.commit()

        assert storage_cleanup.process_one(db) is True
        assert calls == [("pdf", "ws/w/pr/p/v.pdf"), ("tree", "ws/w/pr/p/v")]
        assert db.get(StorageCleanup, "ws/w/pr/p/v.pdf") is None


def test_storage_cleanup_retries_after_api_error(monkeypatch):
    def unavailable(_key: str):
        raise ApiError(503, "storage_unavailable", "down")

    monkeypatch.setattr(storage_cleanup.storage, "delete", unavailable)
    with session_factory()() as db:
        row = StorageCleanup(
            key="ws/w/pr/p/v.pdf", next_attempt_at=utcnow() - timedelta(seconds=1)
        )
        db.add(row)
        db.commit()
        before = row.next_attempt_at

        assert storage_cleanup.process_one(db) is True
        db.refresh(row)
        assert row.next_attempt_at > before


def test_temporal_cli_parser_defaults_and_conflict():
    parser = temporal_client.build_parser()
    defaults = parser.parse_args([])
    assert defaults.max_cycles is None
    assert defaults.wait is False
    assert parser.parse_args(["--once"]).once is True

    with pytest.raises(SystemExit):
        temporal_client.main(["--once", "--max-cycles", "2"])


def test_temporal_client_refuses_unconfigured_service(settings):
    settings.set(temporal_enabled=False, temporal_host="")

    with pytest.raises(RuntimeError, match="Temporal is not configured"):
        __import__("asyncio").run(
            temporal_client.start_notification_workflow(get_settings())
        )


def test_temporal_worker_reports_configuration(settings, monkeypatch):
    settings.set(temporal_enabled=True, temporal_host=" localhost:7233 ")
    assert temporal_worker.temporal_configured(get_settings()) is True

    settings.set(temporal_enabled=False, temporal_host="localhost:7233")
    assert temporal_worker.temporal_configured(get_settings()) is False

    settings.set(temporal_enabled=False, temporal_host="")
    with pytest.raises(SystemExit, match="Temporal is not configured"):
        temporal_worker.main()
