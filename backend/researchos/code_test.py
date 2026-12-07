"""Project test execution through an external Runner bridge (AUDIT-06 / ``code.test``).

ResearchOS never launches a test process itself: no ``subprocess``, no shell and no
in-process import of repository code. A configured bridge receives one bounded test
request (a commit snapshot plus one fixed command label) and returns the result. With no
``CODE_TEST_RUNNER_URL`` the caller must record an explicit ``unavailable`` state.

See specs/code-test-runs.md for the contract, status semantics and parsing bounds.
"""

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Literal, Protocol
from urllib.request import Request, urlopen

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from researchos import code_workspace
from researchos.config import Settings
from researchos.errors import ApiError
from researchos.models import CodeFileVersion

TestStatus = Literal[
    "unavailable", "running", "succeeded", "failed", "timeout", "error"
]
TestOutcomeStatus = Literal["succeeded", "failed", "timeout", "error"]
CommandLabel = Literal["pytest", "npm_test", "cargo_test", "go_test"]

MAX_LOG_BYTES = 64 * 1024
MAX_FAILED_CASES = 50
MAX_CASE_CHARS = 300
MAX_SNAPSHOT_FILES = 500
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
MAX_TIMEOUT_SECONDS = 600
DEFAULT_TIMEOUT_SECONDS = 120
MAX_RESPONSE_BYTES = MAX_LOG_BYTES + 512 * 1024
MAX_COUNT = 1_000_000
MAX_EXIT_CODE = 255
MAX_DURATION_MS = 24 * 60 * 60 * 1000
TRUNCATION_TEMPLATE = "\n...[truncated {bytes} bytes]"
UNAVAILABLE_CODE = "code_test_runner_unavailable"
UNAVAILABLE_MESSAGE = (
    "No code-test runner endpoint is configured (CODE_TEST_RUNNER_URL); tests were not run."
)
RUNNER_ERROR_CODE = "code_test_runner_error"
RUNNER_ERROR_MESSAGE = (
    "The code-test runner bridge could not be reached or returned an invalid response."
)
TIMEOUT_CODE = "code_test_timeout"
TIMEOUT_MESSAGE = "The code-test runner did not finish within the requested timeout."
CAVEAT = (
    "测试通过只表示所选测试命令在该提交上的既定测试通过，不代表科研指标复现成功。"
)

COMMANDS: dict[str, dict] = {
    "pytest": {
        "command": "pytest -q",
        "language": "python",
        "markers": (
            "pytest.ini",
            "pyproject.toml",
            "setup.py",
            "setup.cfg",
            "tox.ini",
        ),
        "extensions": (".py",),
    },
    "npm_test": {
        "command": "npm test",
        "language": "javascript",
        "markers": ("package.json",),
        "extensions": (),
    },
    "cargo_test": {
        "command": "cargo test",
        "language": "rust",
        "markers": ("cargo.toml",),
        "extensions": (".rs",),
    },
    "go_test": {
        "command": "go test ./...",
        "language": "go",
        "markers": ("go.mod",),
        "extensions": (".go",),
    },
}


class CodeTestRunnerError(Exception):
    """The bridge could not answer; nothing about the test result is known."""


class CodeTestTimeout(Exception):
    """The bridge did not finish before the requested timeout; the run was terminated."""


@dataclass(frozen=True)
class CodeTestJob:
    project_id: uuid.UUID
    change_set_id: uuid.UUID
    commit: str
    language: str
    command_label: str
    command_text: str
    timeout_seconds: int
    files: tuple[dict, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CodeTestOutcome:
    status: TestOutcomeStatus
    exit_code: int | None = None
    duration_ms: int | None = None
    passed: int | None = None
    failed: int | None = None
    skipped: int | None = None
    log: str | None = None
    failed_cases: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str | None = None


class CodeTestRunner(Protocol):
    name: str

    def run(self, job: CodeTestJob) -> CodeTestOutcome: ...


@dataclass(frozen=True)
class CommandOption:
    label: str
    command: str
    language: str
    available: bool
    reason: str | None


def _bounded_int(value, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if minimum <= value <= maximum else None


def detect_commands(paths: list[str]) -> list[CommandOption]:
    """Return all fixed command labels with availability for one commit snapshot."""
    names = {path.rsplit("/", 1)[-1].lower() for path in paths}
    lowered = [path.lower() for path in paths]
    options: list[CommandOption] = []
    for label, spec in COMMANDS.items():
        matched_marker = next(
            (marker for marker in spec["markers"] if marker in names), None
        )
        matched_extension = next(
            (ext for ext in spec["extensions"] if any(path.endswith(ext) for path in lowered)),
            None,
        )
        available = matched_marker is not None or matched_extension is not None
        reason = None
        if not available:
            reason = f"此提交没有 {spec['command']} 可用的项目标记或源文件"
        options.append(
            CommandOption(
                label=label,
                command=spec["command"],
                language=spec["language"],
                available=available,
                reason=reason,
            )
        )
    return options


def commit_rows(
    db: Session, project_id: uuid.UUID, change_set_id: uuid.UUID
) -> list[CodeFileVersion]:
    return code_workspace.commit_rows(db, project_id, change_set_id)


def snapshot_at(
    db: Session, project_id: uuid.UUID, change_set_id: uuid.UUID
) -> tuple[list[CodeFileVersion], str, int]:
    """The project file state at one change set, plus its deterministic content commit.

    A path's version at that commit is the highest version created at or before the
    change set's earliest row, and rows that belong to the change set itself are always
    included. This keeps old test runs bound to the code that existed then.
    """
    changed = commit_rows(db, project_id, change_set_id)
    if not changed:
        raise ApiError(
            404, "code_test_change_not_found", "code change set not found"
        )
    commit = code_workspace.commit_hash(
        project_id, change_set_id, changed[0].message, changed
    )
    cutoff = min(row.created_at for row in changed)
    latest = (
        select(
            CodeFileVersion.path,
            func.max(CodeFileVersion.version).label("version"),
        )
        .where(
            CodeFileVersion.project_id == project_id,
            or_(
                CodeFileVersion.created_at <= cutoff,
                CodeFileVersion.change_set_id == change_set_id,
            ),
        )
        .group_by(CodeFileVersion.path)
        .subquery()
    )
    rows = list(
        db.scalars(
            select(CodeFileVersion)
            .join(
                latest,
                and_(
                    CodeFileVersion.path == latest.c.path,
                    CodeFileVersion.version == latest.c.version,
                ),
            )
            .where(CodeFileVersion.project_id == project_id)
            .order_by(CodeFileVersion.path)
        )
    )
    return rows, commit, len(rows)


def snapshot_files(rows: list[CodeFileVersion]) -> tuple[tuple[dict, ...], int]:
    if len(rows) > MAX_SNAPSHOT_FILES:
        raise ApiError(
            422,
            "code_test_snapshot_too_large",
            "this commit has more files than the test runner accepts",
            {"files": len(rows), "limit": MAX_SNAPSHOT_FILES},
        )
    total = sum(len(row.content.encode("utf-8")) for row in rows)
    if total > MAX_SNAPSHOT_BYTES:
        raise ApiError(
            422,
            "code_test_snapshot_too_large",
            "this commit is too large to send to the test runner",
            {"bytes": total, "limit": MAX_SNAPSHOT_BYTES},
        )
    files = tuple({"path": row.path, "content": row.content} for row in rows)
    return files, total


def bound_log(value: str | None) -> tuple[str | None, bool]:
    """Keep at most 64 KiB of UTF-8 and say exactly how much was dropped."""
    if value is None:
        return None, False
    raw = value.encode("utf-8")
    if len(raw) <= MAX_LOG_BYTES:
        return value, False
    dropped = len(raw) - MAX_LOG_BYTES
    marker = TRUNCATION_TEMPLATE.format(bytes=dropped)
    budget = MAX_LOG_BYTES - len(marker.encode("utf-8"))
    kept = raw[:budget].decode("utf-8", "ignore")
    return kept + marker, True


def _count(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    if match is None:
        return None
    return _bounded_int(int(match.group(1)), 0, MAX_COUNT)


def parse_counts(log: str | None, label: str) -> dict[str, int | None]:
    """Conservative counts from a known summary format; unknown stays ``None``."""
    counts: dict[str, int | None] = {"passed": None, "failed": None, "skipped": None}
    if not log:
        return counts
    if label == "pytest":
        # pytest prints one summary line such as "2 passed, 1 failed in 0.20s", so the
        # counts are searched on that line rather than anchored to the line start.
        summary = next(
            (
                line
                for line in reversed(log.splitlines())
                if re.search(r"\b\d+ (?:passed|failed|skipped|error)\b", line)
            ),
            "",
        )
        counts["passed"] = _count(summary, r"\b(\d+) passed\b")
        counts["failed"] = _count(summary, r"\b(\d+) failed\b")
        counts["skipped"] = _count(summary, r"\b(\d+) skipped\b")
    elif label == "npm_test":
        block = re.search(r"^Tests:\s*([^\n]+)", log, re.MULTILINE)
        summary = block.group(1) if block else ""
        counts["passed"] = _bounded_int(
            int(match.group(1)) if (match := re.search(r"(\d+) passed\b", summary)) else None,
            0,
            MAX_COUNT,
        )
        counts["failed"] = _bounded_int(
            int(match.group(1)) if (match := re.search(r"(\d+) failed\b", summary)) else None,
            0,
            MAX_COUNT,
        )
        counts["skipped"] = _bounded_int(
            int(match.group(1)) if (match := re.search(r"(\d+) skipped\b", summary)) else None,
            0,
            MAX_COUNT,
        )
    elif label == "cargo_test":
        match = re.search(
            r"test result:.*?(\d+) passed;\s*(\d+) failed;\s*(\d+) ignored", log
        )
        if match:
            counts["passed"] = _bounded_int(int(match.group(1)), 0, MAX_COUNT)
            counts["failed"] = _bounded_int(int(match.group(2)), 0, MAX_COUNT)
            counts["skipped"] = _bounded_int(int(match.group(3)), 0, MAX_COUNT)
    elif label == "go_test":
        markers = {
            "passed": r"^[ \t]*--- PASS:",
            "failed": r"^[ \t]*--- FAIL:",
            "skipped": r"^[ \t]*--- SKIP:",
        }
        for key, pattern in markers.items():
            found = len(re.findall(pattern, log, re.MULTILINE))
            if found:
                counts[key] = min(found, MAX_COUNT)
    return counts


def parse_failed_cases(log: str | None, label: str) -> list[str]:
    if not log:
        return []
    patterns: dict[str, list[str]] = {
        "pytest": [r"^FAILED\s+(.+?)(?:\s+-\s+.*)?$"],
        "npm_test": [r"^\s*✕\s+(.+?)(?:\s+\(\d+(?:\.\d+)?\s*ms\))?\s*$", r"^FAIL\s+(\S+)"],
        "cargo_test": [r"^\s*test\s+(.+?)\s+\.\.\.\s+FAILED\s*$"],
        "go_test": [r"^\s*--- FAIL:\s+(\S+)"],
    }
    cases: list[str] = []
    seen: set[str] = set()
    for pattern in patterns.get(label, []):
        for match in re.finditer(pattern, log, re.MULTILINE):
            name = match.group(1).strip()
            if not name or name in seen:
                continue
            seen.add(name)
            cases.append(name[:MAX_CASE_CHARS])
            if len(cases) >= MAX_FAILED_CASES:
                return cases
    return cases


def clean_failed_cases(values) -> list[str]:
    """Bound and deduplicate names supplied by the bridge itself."""
    if not isinstance(values, (list, tuple)):
        return []
    cases: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        name = value.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        cases.append(name[:MAX_CASE_CHARS])
        if len(cases) >= MAX_FAILED_CASES:
            break
    return cases


class HttpCodeTestRunner:
    """Minimal client for the documented bridge contract in specs/code-test-runs.md."""

    def __init__(self, base_url: str, token: str, name: str) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self.name = name[:64]

    def run(self, job: CodeTestJob) -> CodeTestOutcome:
        payload = {
            "kind": "code_test",
            "project_id": str(job.project_id),
            "change_set_id": str(job.change_set_id),
            "commit": job.commit,
            "language": job.language,
            "command": {"label": job.command_label, "text": job.command_text},
            "timeout_seconds": job.timeout_seconds,
            "files": list(job.files),
        }
        request = Request(  # noqa: S310 - operator-configured runner URL
            f"{self._base}/test-runs",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **(
                    {"Authorization": f"Bearer {self._token}"}
                    if self._token
                    else {}
                ),
            },
        )
        # Give the bridge a small reporting margin past the requested test timeout.
        deadline = min(MAX_TIMEOUT_SECONDS, max(1, int(job.timeout_seconds))) + 5
        try:
            with urlopen(request, timeout=deadline) as response:  # noqa: S310
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except TimeoutError as exc:
            raise CodeTestTimeout(TIMEOUT_MESSAGE) from exc
        except OSError as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                raise CodeTestTimeout(TIMEOUT_MESSAGE) from exc
            raise CodeTestRunnerError(RUNNER_ERROR_MESSAGE) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise CodeTestRunnerError("runner response is too large")
        try:
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CodeTestRunnerError("runner response is not valid JSON") from exc
        if not isinstance(data, dict):
            raise CodeTestRunnerError("runner response is not a JSON object")
        status = data.get("status")
        if status not in {"succeeded", "failed", "timeout", "error"}:
            raise CodeTestRunnerError("runner returned an unknown status")
        log = data.get("log")
        if log is not None and not isinstance(log, str):
            raise CodeTestRunnerError("runner log is not text")
        error_code = data.get("error_code")
        error_message = data.get("error_message")
        return CodeTestOutcome(
            status=status,
            exit_code=_bounded_int(data.get("exit_code"), -MAX_EXIT_CODE, MAX_EXIT_CODE),
            duration_ms=_bounded_int(data.get("duration_ms"), 0, MAX_DURATION_MS),
            passed=_bounded_int(data.get("passed"), 0, MAX_COUNT),
            failed=_bounded_int(data.get("failed"), 0, MAX_COUNT),
            skipped=_bounded_int(data.get("skipped"), 0, MAX_COUNT),
            log=log,
            failed_cases=tuple(clean_failed_cases(data.get("failed_cases"))),
            error_code=error_code[:64] if isinstance(error_code, str) else None,
            error_message=(
                error_message[:500] if isinstance(error_message, str) else None
            ),
        )


def get_adapter(settings: Settings) -> CodeTestRunner | None:
    """Return the configured test bridge, or None when no endpoint exists.

    There is intentionally no fallback to ``NOTEBOOK_RUNNER_URL``: that bridge implements
    ``/jobs`` for notebook cells, not the ``/test-runs`` contract used here. Treating one
    as the other would send tests to an incompatible endpoint and could fake a result.
    """
    if not settings.code_test_runner_url.strip():
        return None
    return HttpCodeTestRunner(
        settings.code_test_runner_url,
        settings.code_test_runner_token.get_secret_value(),
        settings.code_test_runner_name,
    )


def combined_counts(
    outcome: CodeTestOutcome, label: str
) -> tuple[int | None, int | None, int | None, bool]:
    """Explicit bridge counts win; only missing values are parsed from the log."""
    parsed = parse_counts(outcome.log, label)
    values = {}
    for key in ("passed", "failed", "skipped"):
        explicit = getattr(outcome, key)
        values[key] = explicit if explicit is not None else parsed[key]
    parsed_any = any(value is not None for value in parsed.values())
    return values["passed"], values["failed"], values["skipped"], parsed_any


def combined_failed_cases(outcome: CodeTestOutcome, label: str) -> list[str]:
    explicit = list(outcome.failed_cases)
    parsed = parse_failed_cases(outcome.log, label)
    seen: set[str] = set()
    merged: list[str] = []
    for name in [*explicit, *parsed]:
        # Bridge-supplied names are untrusted too. Dedupe on the full name first (the spec
        # says "去重后最多 50 条"), then bound each stored name to 300 characters.
        name = name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        merged.append(name[:MAX_CASE_CHARS])
        if len(merged) >= MAX_FAILED_CASES:
            break
    return merged


def elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))
