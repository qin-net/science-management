"""Verify the bytes and provenance of the browser-generated fixture archive."""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_meeting_pptx import check


def verify(path: str, project_id: str, report_id: str, partial: bool) -> None:
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        files = ["meeting.pptx"] if partial else ["weekly-report.txt", "meeting.pptx"]
        assert sorted(archive.namelist()) == sorted([*files, "manifest.json"])
        assert [item["path"] for item in manifest["artifacts"]] == files
        assert manifest["schema_version"] == 1
        assert manifest["complete"] is not partial
        assert manifest["failures"] == (
            [{"path": "weekly-report.txt", "code": "report_text_unavailable"}] if partial else []
        )
        source = manifest["input"]
        assert (source["project_id"], source["report_id"], source["report_version"]) == (
            project_id, report_id, 1,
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
            assert "已完成基线验证" in text and "Baseline replicated" not in text
        with TemporaryDirectory() as temp:
            deck = Path(temp) / "meeting.pptx"
            deck.write_bytes(archive.read("meeting.pptx"))
            check(str(deck))


if __name__ == "__main__":
    verify(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "partial")
