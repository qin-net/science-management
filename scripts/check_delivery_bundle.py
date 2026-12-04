"""Verify the bytes and provenance of the browser-generated fixture archive."""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_meeting_pptx import check


def verify(path: str, project_id: str, report_id: str, mode: str) -> None:
    partial = mode == "partial"
    schedule = mode == "schedule-archived"
    report_version = 2 if schedule else 1
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        files = ["meeting.pptx"] if partial else ["weekly-report.txt", "meeting.pptx"]
        if schedule:
            files.append("gantt-snapshot.json")
        assert sorted(archive.namelist()) == sorted([*files, "manifest.json"])
        assert [item["path"] for item in manifest["artifacts"]] == files
        assert manifest["schema_version"] == (2 if schedule else 1)
        assert manifest["complete"] is not partial
        assert manifest["failures"] == (
            [{"path": "weekly-report.txt", "code": "report_text_unavailable"}] if partial else []
        )
        source = manifest["input"]
        assert (source["project_id"], source["report_id"], source["report_version"]) == (
            project_id, report_id, report_version,
        )
        assert source["source_count"] == 1 and not source["sources_truncated"]
        assert source["period"]["timezone"] == "Asia/Shanghai"
        assert manifest["tools"]["pptxgenjs"] == "4.0.1"
        for item in manifest["artifacts"]:
            data = archive.read(item["path"])
            assert len(data) == item["bytes"] > 0
            assert hashlib.sha256(data).hexdigest() == item["sha256"]
        if not partial:
            text = archive.read("weekly-report.txt").decode()
            if schedule:
                assert "Baseline replicated" in text and "已完成基线验证" not in text
            else:
                assert "已完成基线验证" in text and "Baseline replicated" not in text
        if schedule:
            assert manifest["archive_verified_at"].endswith("Z")
            assert manifest["presentation_source"] == "client_attachment"
            assert manifest["tools"]["template"] == "meeting-gantt-v2"
            snapshot = json.loads(archive.read("gantt-snapshot.json"))
            assert (snapshot["projectId"], snapshot["reportId"], snapshot["reportVersion"]) == (
                project_id, report_id, report_version,
            )
            assert snapshot["window"] == {
                "start": source["period"]["start"], "due": source["period"]["end"]
            }
            assert {task["title"] for task in snapshot["scheduled"]} == {
                "Calibration across window", "Deadline only control"
            }
            assert snapshot["outsideWindow"] == 1 and snapshot["omittedTaskCount"] == 0
        with TemporaryDirectory() as temp:
            deck = Path(temp) / "meeting.pptx"
            deck.write_bytes(archive.read("meeting.pptx"))
            check(str(deck), schedule=schedule, report_version=report_version)


if __name__ == "__main__":
    verify(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
