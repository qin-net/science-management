"""Deterministic branch tests for stateless modules.

These cover boundary and error branches in ``runner``, ``password_reset``, ``knowledge``
and ``formula_detect`` without touching the network, a model or real credentials. Each
test arranges only the module seam it exercises (subprocess transport, clock, token
transport, encoder) so the assertion is about product behaviour, not a mock call count.
"""

import json
import uuid
from collections import deque
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from researchos import formula_detect, knowledge, password_reset, runner
from researchos.config import get_settings
from researchos.errors import ApiError
from researchos.notification_worker import DeliveryError

# --- shared helpers ---------------------------------------------------------------------------


def _job() -> runner.RunnerJob:
    return runner.RunnerJob(
        project_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        cell_id="cell-1",
        code="print(1)",
        timeout_seconds=5,
    )


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, size: int = -1) -> bytes:
        return self._data if size < 0 else self._data[:size]

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_exc) -> bool:
        return False


class _FakeResult:
    def __init__(self, rows) -> None:
        self._rows = list(rows)

    def __iter__(self):
        return iter(self._rows)

    def all(self):
        return list(self._rows)


class _FakeDb:
    """Returns one prepared result per ``execute`` call, in order."""

    def __init__(self, *results) -> None:
        self._results = list(results)

    def execute(self, _statement) -> _FakeResult:
        return _FakeResult(self._results.pop(0))


def _version(job_id):
    return SimpleNamespace(id=uuid.uuid4(), current_parse_job_id=job_id)


# --- runner: sanitising and bounding -----------------------------------------------------------


def test_sanitize_text_and_bound_output_handle_degenerate_inputs():
    class _BadStr(str):
        def encode(self, *_args, **_kwargs):
            raise ValueError("cannot encode")

    assert runner.sanitize_text(123) == ""
    assert runner.sanitize_text(None) == ""
    assert runner.sanitize_text(_BadStr("text")) == ""
    assert runner.sanitize_text("a\x00b") == "ab"

    assert runner.bound_output("hidden", 10, truncated=True) == runner.TRUNCATION_MARKER[:10]
    # Exactly the marker length is the boundary: still no room for any retained text.
    assert (
        runner.bound_output("hidden", len(runner.TRUNCATION_MARKER), truncated=True)
        == runner.TRUNCATION_MARKER
    )


# --- runner: HTTP bridge transport -------------------------------------------------------------


def test_http_request_sends_body_method_and_optional_bearer(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["method"] = request.get_method()
        seen["data"] = request.data
        seen["auth"] = request.headers.get("Authorization")
        seen["timeout"] = timeout
        return _FakeResponse(b'{"job_id": "job-1"}')

    monkeypatch.setattr(runner, "urlopen", fake_urlopen)
    adapter = runner.HttpRunnerAdapter("http://bridge.local/", "secret", "bridge", 2.5)

    assert adapter._request("POST", "/jobs", {"kind": "notebook_cell"}) == {"job_id": "job-1"}
    assert seen["method"] == "POST"
    assert json.loads(seen["data"]) == {"kind": "notebook_cell"}
    assert seen["auth"] == "Bearer secret"
    assert seen["timeout"] == 2.5

    assert adapter._request("GET", "/jobs/job-1") == {"job_id": "job-1"}
    assert seen["data"] is None


@pytest.mark.parametrize(
    "error",
    [
        runner.HTTPError("http://bridge.local", 500, "boom", None, None),
        runner.URLError("down"),
        TimeoutError("slow"),
        OSError("gone"),
    ],
    ids=["http", "url", "timeout", "os"],
)
def test_http_request_maps_transport_failures_to_runner_error(monkeypatch, error):
    def fake_urlopen(_request, timeout=None):
        raise error

    monkeypatch.setattr(runner, "urlopen", fake_urlopen)
    adapter = runner.HttpRunnerAdapter("http://bridge.local", "", "bridge", 1.0)
    with pytest.raises(runner.RunnerError, match="runner endpoint is unreachable"):
        adapter._request("GET", "/jobs/job-1")


def test_http_request_rejects_oversized_invalid_and_non_object_payloads(monkeypatch):
    adapter = runner.HttpRunnerAdapter("http://bridge.local", "", "bridge", 1.0)

    monkeypatch.setattr(
        runner,
        "urlopen",
        lambda *_a, **_k: _FakeResponse(b"x" * (runner.MAX_RESPONSE_BYTES + 1)),
    )
    with pytest.raises(runner.RunnerError, match="runner response is too large"):
        adapter._request("GET", "/jobs/job-1")

    monkeypatch.setattr(runner, "urlopen", lambda *_a, **_k: _FakeResponse(b"not json"))
    with pytest.raises(runner.RunnerError, match="runner response is not valid JSON"):
        adapter._request("GET", "/jobs/job-1")

    monkeypatch.setattr(runner, "urlopen", lambda *_a, **_k: _FakeResponse(b"[]"))
    with pytest.raises(runner.RunnerError, match="runner response is not a JSON object"):
        adapter._request("GET", "/jobs/job-1")


def test_submit_and_poll_reject_unusable_job_ids(monkeypatch):
    adapter = runner.HttpRunnerAdapter("http://bridge.local", "", "bridge", 1.0)

    for payload in ({"job_id": 7}, {"job_id": ""}, {"job_id": "x" * 201}):
        monkeypatch.setattr(adapter, "_request", lambda *_a, payload=payload, **_k: payload)
        with pytest.raises(runner.RunnerError, match="runner did not return a usable job id"):
            adapter.submit(_job())

    monkeypatch.setattr(adapter, "_request", lambda *_a, **_k: {"job_id": "  job-1  "})
    assert adapter.submit(_job()) == "job-1"

    called = []
    monkeypatch.setattr(adapter, "_request", lambda *_a, **_k: called.append(1) or {})
    for bad in (None, "", "   ", "x" * 201, 123):
        with pytest.raises(runner.RunnerError, match="runner job id is not usable"):
            adapter.poll(bad)
    assert called == []


def test_get_adapter_builds_the_bridge_adapter_from_settings(settings):
    settings.set(
        notebook_runner_backend="bridge",
        notebook_runner_url="http://bridge.local/",
        notebook_runner_token=SecretStr("token"),
        notebook_runner_name="bridge-under-test",
        notebook_runner_timeout_seconds=3.0,
    )
    adapter = runner.get_adapter(get_settings())
    assert isinstance(adapter, runner.HttpRunnerAdapter)
    assert adapter.name == "bridge-under-test"
    assert adapter._base == "http://bridge.local"


# --- password reset: request rate limiting -----------------------------------------------------


def test_allow_request_evicts_a_full_table_and_prunes_stale_entries(monkeypatch):
    windows = {"old@example.com": deque([0.0])}
    monkeypatch.setattr(password_reset, "_request_windows", windows)
    monkeypatch.setattr(password_reset, "MAX_TRACKED_RESET_ADDRESSES", 1)
    monkeypatch.setattr(password_reset.time, "monotonic", lambda: 10_000.0)

    assert password_reset.allow_request("new@example.com") is True
    assert "old@example.com" not in windows
    assert windows["new@example.com"] == deque([10_000.0])

    windows = {"user@example.com": deque([0.0, 5.0])}
    now = password_reset.RESET_REQUEST_WINDOW_SECONDS + 10.0
    monkeypatch.setattr(password_reset, "_request_windows", windows)
    monkeypatch.setattr(password_reset, "MAX_TRACKED_RESET_ADDRESSES", 10_000)
    monkeypatch.setattr(password_reset.time, "monotonic", lambda: now)

    # The normalised address is the same key; both stale timestamps are dropped.
    assert password_reset.allow_request(" User@Example.com ") is True
    assert list(windows["user@example.com"]) == [now]


# --- password reset: token lifecycle -----------------------------------------------------------


def test_tokens_require_a_secret_and_reject_signed_malformed_payloads(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4(), password_hash="argon2id$" + "x" * 100)
    monkeypatch.setenv("PASSWORD_RESET_SECRET", "   ")

    with pytest.raises(password_reset.ResetTokenError, match="not configured"):
        password_reset.issue_token(user)
    with pytest.raises(password_reset.ResetTokenError, match="not configured"):
        password_reset.decode_token("encoded.signature")

    secret = "test-only-reset-secret"
    monkeypatch.setenv("PASSWORD_RESET_SECRET", secret)

    def signed(raw: bytes) -> str:
        return password_reset._b64encode(raw) + "." + password_reset._sign(secret, raw)

    malformed = [
        b"not json",  # JSON decoding failure
        b"[]",  # valid JSON, not an object
        b'{"uid": 1, "pp": "prefix", "iat": 1}',  # uid is not a string
        b'{"uid": "id", "pp": "prefix"}',  # issued-at is missing
    ]
    for raw in malformed:
        with pytest.raises(password_reset.ResetTokenError, match="malformed token"):
            password_reset.decode_token(signed(raw))


def test_consume_token_records_first_use_and_detects_a_decode_race(monkeypatch):
    monkeypatch.setattr(password_reset, "decode_token", lambda _token: {"uid": "u"})

    # A fresh token is recorded before returning the claims.
    fresh = "fresh-token"
    used = {}
    monkeypatch.setattr(password_reset, "_used_tokens", used)
    assert password_reset.consume_token(fresh) == {"uid": "u"}
    assert password_reset._token_digest(fresh) in used

    # The token was decoded, then another request consumed it before the lock was taken.
    raced = "raced-token"
    used = {password_reset._token_digest(raced): 10**12}
    monkeypatch.setattr(password_reset, "_used_tokens", used)
    with pytest.raises(password_reset.ResetTokenError, match="token already used"):
        password_reset.consume_token(raced)


def test_prune_used_drops_expired_entries_then_the_oldest_live_ones(monkeypatch):
    used = {
        "expired-a": 10,
        "expired-b": 20,
        "live-a": 5_000,
        "live-b": 5_001,
        "live-c": 5_002,
    }
    monkeypatch.setattr(password_reset, "MAX_USED_TOKENS", 2)
    monkeypatch.setattr(password_reset, "_used_tokens", used)

    password_reset._prune_used(1_000)

    assert "expired-a" not in used and "expired-b" not in used
    assert len(used) == 2
    assert "live-a" not in used  # oldest insertion is dropped first


# --- password reset: links and delivery -------------------------------------------------------


def test_reset_link_and_email_delivery_paths(monkeypatch):
    monkeypatch.delenv("PASSWORD_RESET_PUBLIC_URL", raising=False)
    assert password_reset.reset_link("a b") == "/login?reset_token=a%20b"

    monkeypatch.setenv("PASSWORD_RESET_PUBLIC_URL", "https://example.test/login?tenant=1")
    assert (
        password_reset.reset_link("token")
        == "https://example.test/login?tenant=1&reset_token=token"
    )

    monkeypatch.delenv("PASSWORD_RESET_PUBLIC_URL", raising=False)
    sent = {}

    def fake_send(settings, email, subject, body):
        sent.update(settings=settings, email=email, subject=subject, body=body)
        return True

    monkeypatch.setattr(password_reset, "send_email", fake_send)
    assert password_reset.send_password_reset_email("a@example.com", "token") is True
    assert sent["email"] == "a@example.com"
    assert "/login?reset_token=token" in sent["body"]
    assert "30" in sent["body"]

    def failing_send(*_args, **_kwargs):
        raise DeliveryError("smtp rejected")

    monkeypatch.setattr(password_reset, "send_email", failing_send)
    assert password_reset.send_password_reset_email("a@example.com", "token") is False


# --- knowledge: encoder, passages and embedding -----------------------------------------------


def test_encoder_wraps_runtime_load_failures(monkeypatch):
    def broken_load(*_args, **_kwargs):
        raise ValueError("bad model files")

    monkeypatch.setattr(knowledge, "_load", broken_load)
    with pytest.raises(RuntimeError, match="embedding runtime could not load"):
        knowledge._encoder("model-dir")


def test_passages_rejects_a_tokenizer_that_cannot_advance(monkeypatch):
    encoded = SimpleNamespace(overflowing=True, offsets=[(0, 0)])
    tokenizer = SimpleNamespace(encode=lambda _text: encoded)
    monkeypatch.setattr(knowledge, "_encoder", lambda _model_dir: (tokenizer, 0, None))

    with pytest.raises(ValueError, match="tokenizer produced an empty passage"):
        list(knowledge.passages("model-dir", "some text"))


def test_embed_wraps_inference_failures_and_rejects_invalid_vectors(monkeypatch):
    import numpy as np

    monkeypatch.setattr(knowledge, "_encoder", lambda _model_dir: (object(), 0, object()))

    def broken_vectors(*_args, **_kwargs):
        raise OSError("worker crashed")

    monkeypatch.setattr(knowledge, "_vectors", broken_vectors)
    with pytest.raises(RuntimeError, match="local embedding inference failed"):
        knowledge.embed("model-dir", ["hello"])

    monkeypatch.setattr(knowledge, "_vectors", lambda *_a, **_k: np.zeros((1, 3)))
    with pytest.raises(ValueError, match="invalid private embedding"):
        knowledge.embed("model-dir", ["hello"])

    monkeypatch.setattr(
        knowledge, "_vectors", lambda *_a, **_k: np.zeros((1, knowledge.DIMENSIONS))
    )
    with pytest.raises(ValueError, match="invalid private embedding"):
        knowledge.embed("model-dir", ["hello"])


# --- knowledge: retrieval guards ---------------------------------------------------------------


def test_retrieve_short_circuits_when_disabled_or_out_of_scope():
    with pytest.raises(ApiError) as info:
        knowledge.retrieve(None, uuid.uuid4(), [], "", "question", 5)
    assert info.value.status == 503
    assert info.value.code == "retrieval_disabled"

    assert knowledge.retrieve(_FakeDb([]), uuid.uuid4(), [], "model-dir", "question", 5) == []
    # It stopped before acquiring the embedding slot: another call still succeeds.
    assert knowledge._worker_slot.acquire(blocking=False) is True
    knowledge._worker_slot.release()


def test_retrieve_reports_busy_when_the_embedding_slot_is_held():
    job = uuid.uuid4()
    version = _version(job)
    db = _FakeDb([(job, "ready")])
    assert knowledge._worker_slot.acquire(blocking=False) is True
    try:
        with pytest.raises(ApiError) as info:
            knowledge.retrieve(db, uuid.uuid4(), [version], "model-dir", "question", 5)
    finally:
        knowledge._worker_slot.release()
    assert info.value.status == 503
    assert info.value.code == "retrieval_busy"


def test_retrieve_maps_embedding_failure_to_unavailable(monkeypatch):
    job = uuid.uuid4()
    version = _version(job)
    db = _FakeDb([(job, "ready")])

    def broken_embed(*_args, **_kwargs):
        raise ValueError("bad weights")

    monkeypatch.setattr(knowledge, "embed", broken_embed)
    with pytest.raises(ApiError) as info:
        knowledge.retrieve(db, uuid.uuid4(), [version], "model-dir", "question", 5)
    assert info.value.status == 503
    assert info.value.code == "retrieval_unavailable"


def test_retrieve_reports_not_ready_when_no_chunk_matches(monkeypatch):
    job = uuid.uuid4()
    version = _version(job)
    db = _FakeDb([(job, "ready")], [])
    monkeypatch.setattr(knowledge, "embed", lambda *_a, **_k: [[0.0] * knowledge.DIMENSIONS])

    with pytest.raises(ApiError) as info:
        knowledge.retrieve(db, uuid.uuid4(), [version], "model-dir", "question", 5)
    assert info.value.status == 409
    assert info.value.code == "retrieval_not_ready"


# --- formula detection: operand trimming ------------------------------------------------------


def test_trim_to_operands_handles_relations_and_missing_operands():
    # No relation at all.
    assert formula_detect._trim_to_operands([(0, 5, "hello")]) is None
    # Left operand lives in the relation token itself.
    assert formula_detect._trim_to_operands([(0, 3, "the"), (4, 6, "=x")]) == (0, 1)
    # Nothing usable on the left at all.
    assert formula_detect._trim_to_operands([(0, 2, "=x")]) is None
    # Right operand is the prose token after a relation-terminated token.
    assert (
        formula_detect._trim_to_operands(
            [(0, 2, "x="), (3, 7, "then"), (8, 12, "text")]
        )
        == (0, 1)
    )
    # Nothing usable on the right at all.
    assert formula_detect._trim_to_operands([(0, 2, "x=")]) is None


# --- formula detection: plain-region boundaries and signals -----------------------------------


def test_detect_formulas_ignores_blank_blocks_and_missing_operands():
    assert formula_detect.detect_formulas("") == ([], False)
    assert formula_detect.detect_formulas(" \n\t ") == ([], False)
    assert formula_detect.detect_formulas("= x") == ([], False)


def test_plain_region_trims_leading_punctuation_from_the_span():
    regions, truncated = formula_detect.detect_formulas(",x = 1")
    assert truncated is False
    assert [region.text for region in regions] == ["x = 1"]
    assert regions[0].start == 1


def test_plain_region_over_the_length_bound_is_dropped():
    assert formula_detect.detect_formulas("x = " + "a" * 500) == ([], False)


def test_plain_region_with_too_many_words_and_a_weak_score_is_dropped():
    text = ". one two three four five six seven = eight nine ten ."
    assert formula_detect.detect_formulas(text) == ([], False)


@pytest.mark.parametrize(
    ("text", "signal"),
    [
        ("θ = 1", "greek"),
        ("x×y = 1", "operator"),
        ("sin(x) = 1", "function"),
        ("\\alpha = 1", "latex_command"),
        ("a = b = c", "multi_relation"),
    ],
    ids=["greek", "operator", "function", "latex", "multi-relation"],
)
def test_plain_region_records_evidence_signals(text, signal):
    regions, _truncated = formula_detect.detect_formulas(text)
    assert regions, text
    assert any(signal in region.signals for region in regions)


def test_latex_regions_skip_a_span_over_the_formula_char_bound():
    # The \[...\] pattern can match 402 characters; the extra two must be refused.
    text = "\\[" + "a" * 398 + "\\]"
    assert len(text) == formula_detect.MAX_FORMULA_CHARS + 2
    assert formula_detect._latex_regions(text) == []
    assert formula_detect.detect_formulas(text) == ([], False)
