#!/usr/bin/env python
"""Smoke-test a deployed PaperAgent service with the same client the API uses.

This script never fabricates a result: it prints only what the upstream service actually
returns. It is safe to run against a staging deployment and never logs credentials.

Prerequisites (environment or ``.env``):
    PAPERAGENT_BASE_URL        e.g. http://127.0.0.1:8002
    PAPERAGENT_TOKEN           bearer token, or
    PAPERAGENT_EMAIL / PAPERAGENT_PASSWORD

Examples:
    # health + create a work only
    python scripts/paperagent_smoke.py --no-submit

    # upload a small PDF and submit a real research question
    python scripts/paperagent_smoke.py --attachment paper.pdf

    # wait up to 120 s for a terminal task state
    python scripts/paperagent_smoke.py --attachment paper.pdf --wait-seconds 120

Exit codes:
    0  upstream returned real success
    2  PaperAgent is not configured
    3  health check failed (unreachable / auth / non-200)
    4  a real upstream or protocol error occurred
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from researchos import paperagent
from researchos.config import get_settings

TERMINAL = {"completed", "failed", "cancelled", "paused", "unavailable"}


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", default="", help="research question to submit")
    parser.add_argument("--attachment", type=Path, help="optional file to upload first")
    parser.add_argument("--title", default="", help="work title (default: smoke-<hex>)")
    parser.add_argument("--no-submit", action="store_true", help="only health-check and create work")
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=0.0,
        help="after the task starts, poll until terminal or this deadline (0 = do not wait)",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    base_url = settings.paperagent_base_url.strip()
    if not paperagent.configured(settings):
        print(
            "PaperAgent is not configured: set PAPERAGENT_BASE_URL and PAPERAGENT_TOKEN "
            "(or PAPERAGENT_EMAIL / PAPERAGENT_PASSWORD).",
            file=sys.stderr,
        )
        return 2

    client = paperagent.PaperAgentClient(settings)
    title = args.title.strip() or f"ResearchOS smoke {uuid.uuid4().hex[:8]}"

    print(f"base_url={base_url} upstream_commit={paperagent.UPSTREAM_COMMIT}", file=sys.stderr)
    if not client.health():
        print("health check failed: the service is unreachable or rejected the request", file=sys.stderr)
        return 3

    try:
        work = client.create_work(title, "ResearchOS integration smoke test")
        work_id = str(work["work_id"])
        result: dict = {"base_url": base_url, "work_id": work_id, "create_work": work}

        if args.attachment is not None:
            data = args.attachment.read_bytes()
            limit = int(settings.paperagent_attachment_max_bytes)
            if len(data) > limit:
                print(
                    f"attachment is {len(data)} bytes, above the configured {limit}-byte limit",
                    file=sys.stderr,
                )
                return 4
            uploaded = client.upload_attachment(
                work_id,
                args.attachment.name,
                data,
                "application/pdf" if args.attachment.suffix.lower() == ".pdf" else "application/octet-stream",
            )
            result["attachment"] = {
                "filename": args.attachment.name,
                "size_bytes": len(data),
                "response": uploaded,
            }

        if args.no_submit:
            _print(result)
            return 0

        question = args.question.strip() or (
            "Smoke test: reply with one sentence confirming you received this request. "
            "Do not invent details."
        )
        client.send_problem(work_id, question)
        task = client.poll_started(work_id)
        result["submitted_question"] = question
        result["task"] = task

        if args.wait_seconds > 0:
            deadline = time.monotonic() + args.wait_seconds
            last = task
            while time.monotonic() < deadline:
                status = str(last.get("status") or "")
                if status in TERMINAL:
                    break
                time.sleep(max(0.5, float(settings.paperagent_poll_interval_seconds)))
                last = client.task_status(work_id)
            result["final_task"] = last
            result["waited_seconds"] = round(args.wait_seconds, 3)

        _print(result)
        return 0
    except paperagent.PaperAgentError as exc:
        _print(
            {
                "base_url": base_url,
                "error_code": exc.code,
                "message": exc.message,
                "upstream_status": exc.upstream_status,
            }
        )
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
