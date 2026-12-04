"""JSON-line logging. Only allow-listed fields are emitted, so request bodies, cookies
and credentials cannot reach the log by accident."""

import json
import logging
import sys
from datetime import UTC, datetime

_ALLOWED_EXTRAS = (
    "request_id",
    "method",
    "path",
    "status",
    "duration_ms",
    "job_id",
    "worker_id",
    "error_code",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _ALLOWED_EXTRAS:
            if hasattr(record, key):
                entry[key] = getattr(record, key)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").disabled = True
    # httpx logs the full request URL at INFO. IEEE Xplore requires its API key in the query
    # string, so that line would leak a credential. Source states already report outcomes.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
