"""Consent-gated recording, transcript, minutes and the virtual advisor (MEET-07/08/09/12).

Real PostgreSQL, no network: the language model is tests/fake_model.py and the ASR/TTS adapters
are explicitly unavailable. Audio is only ever bytes in the database.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.api import meeting_recording as recording_api
from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply


def base(project_id: str, meeting_id: str) -> str:
    return f"/api/v1/projects/{project_id}/meetings/{meeting_id}"


def make_meeting(account: Account, project_id: str, title: str = "Weekly") -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={
            "title": title,
            "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def consent(account: Account, project_id: str, meeting_id: str, granted: bool = True, note=None):
    return account.client.post(
        f"{base(project_id, meeting_id)}/recording/consent",
        json={"granted": granted, **({"note": note} if note else {})},
    )


def start(account: Account, project_id: str, meeting_id: str):
    return account.client.post(f"{base(project_id, meeting_id)}/recording/sessions")


def chunk(
    account: Account,
    project_id: str,
    meeting_id: str,
    session_id: str,
    sequence: int,
    key: str,
    data: bytes = b"audio-bytes",
    content_type: str = "audio/webm",
):
    return account.client.post(
        f"{base(project_id, meeting_id)}/recording/sessions/{session_id}/chunks",
        params={"sequence": sequence, "idempotency_key": key},
        content=data,
        headers={"Content-Type": content_type},
    )


def add_segments(account: Account, project_id: str, meeting_id: str, session_id: str, *items):
    return account.client.post(
        f"{base(project_id, meeting_id)}/recording/sessions/{session_id}/segments",
        json={"segments": list(items)},
    )


def segment(start_ms: int, end_ms: int, text: str, speaker_id: str = "speaker_1", source="manual"):
    return {
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text,
        "speaker_id": speaker_id,
        "source": source,
    }


def setup_recording(account: Account, project_id: str | None = None, *, with_segment=True):
    project_id = project_id or account.new_project()["id"]
    meeting = make_meeting(account, project_id)
    assert consent(account, project_id, meeting["id"]).status_code == 200
    session = start(account, project_id, meeting["id"])
    assert session.status_code == 201, session.text
    session = session.json()
    segment_row = None
    if with_segment:
        added = add_segments(
            account, project_id, meeting["id"], session["id"],
            segment(0, 3000, "We will run the ablation next week."),
        )
        assert added.status_code == 201, added.text
        segment_row = added.json()["items"][0]
    return project_id, meeting, session, segment_row


def turn_count() -> int:
    with get_engine().begin() as conn:
        return conn.execute(text("SELECT count(*) FROM meeting_advisor_turns")).scalar_one()


# --- MEET-07: consent evidence and session lifecycle ------------------------------------------


def test_consent_is_required_recorded_and_revocable(owner: Account):
    project = owner.new_project()["id"]
    meeting = make_meeting(owner, project)

    blocked = start(owner, project, meeting["id"])
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "consent_required"

    granted = consent(owner, project, meeting["id"], note="记录用于周会")
    assert granted.status_code == 200, granted.text
    body = granted.json()
    assert body["granted"] is True
    assert body["granted_by"] == owner.user["id"]
    assert body["note"] == "记录用于周会"
    assert body["granted_at"].endswith("+00:00")

    status = owner.client.get(f"{base(project, meeting['id'])}/recording")
    assert status.status_code == 200
    assert status.headers["cache-control"] == "private, no-store"
    data = status.json()
    assert data["consent"]["granted"] is True
    assert data["asr"]["available"] is False
    assert data["asr"]["provider"] == "unavailable"
    assert "FunASR" in data["asr"]["reason"]
    assert data["tts"]["available"] is False
    assert data["tts"]["fallback"] == "browser"
    assert data["can_record"] is True

    session = start(owner, project, meeting["id"])
    assert session.status_code == 201, session.text

    revoked = consent(owner, project, meeting["id"], granted=False)
    assert revoked.status_code == 200
    assert revoked.json()["granted"] is False
    assert revoked.json()["revoked_at"].endswith("+00:00")

    # Revocation stops the running session and blocks a new one.
    stopped = owner.client.get(
        f"{base(project, meeting['id'])}/recording/sessions/{session.json()['id']}"
    )
    assert stopped.json()["status"] == "stopped"
    after = owner.client.get(f"{base(project, meeting['id'])}/recording").json()
    assert after["consent"]["granted"] is False
    assert after["consent"]["revoked_at"].endswith("+00:00")
    assert after["can_record"] is False
    assert start(owner, project, meeting["id"]).json()["error"]["code"] == "consent_required"


def test_consent_and_recording_permissions(owner: Account):
    project = owner.new_project()["id"]
    meeting = make_meeting(owner, project)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    assert consent(viewer, project, meeting["id"]).status_code == 403
    assert start(viewer, project, meeting["id"]).status_code == 403
    assert consent(outsider, project, meeting["id"]).status_code == 404
    assert start(outsider, project, meeting["id"]).status_code == 404

    assert consent(member, project, meeting["id"]).status_code == 200
    assert start(member, project, meeting["id"]).status_code == 201


def test_an_archived_project_is_read_only(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner)
    current = owner.client.get(f"/api/v1/projects/{project_id}").json()
    archived = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert archived.status_code == 200, archived.text

    for path in ("recording", "transcript", "minutes", "advisor/turns"):
        read = owner.client.get(f"{base(project_id, meeting['id'])}/{path}")
        assert read.status_code == 200, (path, read.text)

    writes = [
        consent(owner, project_id, meeting["id"]),
        start(owner, project_id, meeting["id"]),
        chunk(owner, project_id, meeting["id"], session["id"], 1, "archived-key-1"),
        add_segments(
            owner, project_id, meeting["id"], session["id"],
            segment(0, 1000, "later"),
        ),
        owner.client.put(
            f"{base(project_id, meeting['id'])}/speakers/speaker_1",
            json={"display_name": "张三"},
        ),
        owner.client.put(
            f"{base(project_id, meeting['id'])}/minutes/draft",
            json={"minutes": "x", "key_questions": [], "highlights": []},
        ),
        owner.client.post(
            f"{base(project_id, meeting['id'])}/advisor/ask", json={"question": "问题"}
        ),
    ]
    for response in writes:
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "project_archived"


def test_chunk_idempotency_order_and_validation(owner: Account, settings):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    sid = session["id"]

    first = chunk(owner, project_id, meeting["id"], sid, 1, "key-abcdef-1", b"aaaa")
    assert first.status_code == 200, first.text
    assert first.json()["duplicate"] is False
    assert first.json()["next_sequence"] == 2
    assert first.json()["chunk_count"] == 1

    again = chunk(owner, project_id, meeting["id"], sid, 1, "key-abcdef-1", b"aaaa")
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["chunk_count"] == 1

    conflict = chunk(owner, project_id, meeting["id"], sid, 1, "key-abcdef-1", b"bbbb")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"

    # Same sequence and bytes but a different content type is a different chunk identity.
    different_type = chunk(
        owner,
        project_id,
        meeting["id"],
        sid,
        1,
        "key-abcdef-1",
        b"aaaa",
        content_type="audio/ogg",
    )
    assert different_type.status_code == 409
    assert different_type.json()["error"]["code"] == "idempotency_conflict"

    jumped = chunk(owner, project_id, meeting["id"], sid, 3, "key-abcdef-3")
    assert jumped.status_code == 409
    assert jumped.json()["error"]["code"] == "chunk_out_of_order"
    assert jumped.json()["error"]["details"]["expected_sequence"] == 2

    wrong_type = chunk(
        owner, project_id, meeting["id"], sid, 2, "key-abcdef-2", content_type="text/plain"
    )
    assert wrong_type.status_code == 415
    assert wrong_type.json()["error"]["code"] == "chunk_type_not_allowed"

    empty = chunk(owner, project_id, meeting["id"], sid, 2, "key-abcdef-e", b"")
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "empty_chunk"

    huge = chunk(
        owner, project_id, meeting["id"], sid, 2, "key-abcdef-h",
        b"a" * (2 * 1024 * 1024 + 1),
    )
    assert huge.status_code == 413
    assert huge.json()["error"]["code"] == "chunk_too_large"

    # The failed uploads did not move the sequence.
    stopped = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{sid}/stop"
    )
    assert stopped.status_code == 200
    after_stop = chunk(owner, project_id, meeting["id"], sid, 2, "key-abcdef-2", b"bbbb")
    assert after_stop.status_code == 409
    assert after_stop.json()["error"]["code"] == "recording_stopped"


def test_chunk_and_session_caps(owner: Account, monkeypatch):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    sid = session["id"]
    monkeypatch.setattr(recording_api, "MAX_RECORDING_CHUNKS", 1)
    assert chunk(owner, project_id, meeting["id"], sid, 1, "cap-key-1").status_code == 200
    over = chunk(owner, project_id, meeting["id"], sid, 2, "cap-key-2")
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "chunk_limit"

    other_project = owner.new_project("Other")["id"]
    other_meeting = make_meeting(owner, other_project)
    assert consent(owner, other_project, other_meeting["id"]).status_code == 200
    other = start(owner, other_project, other_meeting["id"]).json()
    monkeypatch.setattr(recording_api, "MAX_RECORDING_SESSION_BYTES", 5)
    assert chunk(owner, other_project, other_meeting["id"], other["id"], 1,
                 "size-key-1", b"abc").status_code == 200
    too_big = chunk(owner, other_project, other_meeting["id"], other["id"], 2,
                    "size-key-2", b"abcd")
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "session_too_large"


def test_reconnect_continues_from_next_sequence(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    sid = session["id"]
    assert chunk(owner, project_id, meeting["id"], sid, 1, "recon-key-1").status_code == 200
    state = owner.client.get(
        f"{base(project_id, meeting['id'])}/recording/sessions/{sid}"
    )
    assert state.status_code == 200
    assert state.json()["last_seq"] == 1
    assert state.json()["next_sequence"] == 2
    assert chunk(owner, project_id, meeting["id"], sid, 2, "recon-key-2").status_code == 200
    assert owner.client.get(
        f"{base(project_id, meeting['id'])}/recording/sessions/{sid}"
    ).json()["next_sequence"] == 3


# --- MEET-08: anonymous speakers and reversible manual names ---------------------------------


def test_anonymous_speakers_and_reversible_manual_mapping(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    added = add_segments(
        owner, project_id, meeting["id"], session["id"],
        segment(0, 2000, "第一段", "speaker_1"),
        segment(2000, 4000, "第二段", "speaker_2", "browser_speech"),
    )
    assert added.status_code == 201, added.text
    body = added.json()
    assert body["total"] == 2
    assert [item["speaker_name"] for item in body["items"]] == [None, None]
    assert {sp["speaker_id"] for sp in body["speakers"]} == {"speaker_1", "speaker_2"}
    assert all(sp["display_name"] is None for sp in body["speakers"])

    renamed = owner.client.put(
        f"{base(project_id, meeting['id'])}/speakers/speaker_1",
        json={"display_name": "张三"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["display_name"] == "张三"
    transcript = owner.client.get(f"{base(project_id, meeting['id'])}/transcript").json()
    assert transcript["items"][0]["speaker_name"] == "张三"
    assert transcript["items"][1]["speaker_name"] is None

    removed = owner.client.delete(
        f"{base(project_id, meeting['id'])}/speakers/speaker_1"
    )
    assert removed.status_code == 204
    transcript = owner.client.get(f"{base(project_id, meeting['id'])}/transcript").json()
    assert transcript["items"][0]["speaker_name"] is None

    # No auto-identification: names are never accepted on the segment itself.
    bad_name = add_segments(
        owner, project_id, meeting["id"], session["id"],
        {**segment(4000, 5000, "x"), "display_name": "李四"},
    )
    assert bad_name.status_code == 422
    bad_id = add_segments(
        owner, project_id, meeting["id"], session["id"],
        segment(4000, 5000, "x", "Alice"),
    )
    assert bad_id.status_code == 422
    assert owner.client.put(
        f"{base(project_id, meeting['id'])}/speakers/speaker_9",
        json={"display_name": "王五"},
    ).status_code == 404


def test_transcript_source_and_bounds(owner: Account, monkeypatch):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    bad_source = add_segments(
        owner, project_id, meeting["id"], session["id"],
        segment(0, 1000, "x", source="asr"),
    )
    assert bad_source.status_code == 422
    bad_range = add_segments(
        owner, project_id, meeting["id"], session["id"], segment(2000, 1000, "x")
    )
    assert bad_range.status_code == 422

    monkeypatch.setattr(recording_api, "MAX_TRANSCRIPT_SEGMENTS", 1)
    assert add_segments(
        owner, project_id, meeting["id"], session["id"], segment(0, 1000, "ok")
    ).status_code == 201
    over = add_segments(
        owner, project_id, meeting["id"], session["id"], segment(1000, 2000, "more")
    )
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "transcript_limit"


def test_viewers_read_transcript_but_cannot_write(owner: Account):
    project_id, meeting, session, segment_row = setup_recording(owner)
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    assert viewer.client.get(
        f"{base(project_id, meeting['id'])}/transcript"
    ).status_code == 200
    assert outsider.client.get(
        f"{base(project_id, meeting['id'])}/transcript"
    ).status_code == 404
    for response in (
        viewer.client.post(
            f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/segments",
            json={"segments": [segment(3000, 4000, "x")]},
        ),
        viewer.client.put(
            f"{base(project_id, meeting['id'])}/speakers/speaker_1",
            json={"display_name": "张三"},
        ),
        viewer.client.delete(f"{base(project_id, meeting['id'])}/speakers/speaker_1"),
        viewer.client.put(
            f"{base(project_id, meeting['id'])}/minutes/draft",
            json={"minutes": "x", "key_questions": [], "highlights": []},
        ),
        viewer.client.post(
            f"{base(project_id, meeting['id'])}/advisor/ask",
            json={"question": "问题"},
        ),
    ):
        assert response.status_code == 403, response.text


# --- Transcript reachability: offset/cursor paging and lightweight projection ------------------


def add_many_segments(account: Account, project_id: str, meeting_id: str, session_id: str,
                      count: int) -> None:
    """Append ``count`` segments through the real API (batches of 100, the documented max)."""
    for start in range(1, count + 1, 100):
        items = [
            segment((number - 1) * 10, number * 10, f"segment {number}")
            for number in range(start, min(start + 100, count + 1))
        ]
        response = add_segments(account, project_id, meeting_id, session_id, *items)
        assert response.status_code == 201, response.text


def test_transcript_paging_reaches_every_segment(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    total = 2100
    add_many_segments(owner, project_id, meeting["id"], session["id"], total)
    url = f"{base(project_id, meeting['id'])}/transcript"

    # The default used to stop at 500 with no way to see the rest; it now says so.
    first = owner.client.get(url)
    assert first.status_code == 200
    body = first.json()
    assert body["total"] == total
    assert body["offset"] == 0
    assert body["limit"] == recording_api.TRANSCRIPT_READ_LIMIT
    assert body["has_more"] is True
    assert body["next_offset"] == body["limit"]
    assert [item["sequence"] for item in body["items"]] == list(range(1, body["limit"] + 1))
    assert body["next_cursor"] == str(body["items"][-1]["sequence"])
    # Speaker counts cover the whole meeting, not just this page.
    assert body["speakers"][0]["segment_count"] == total

    seen: list[int] = []
    offset = 0
    while True:
        page = owner.client.get(url, params={"offset": offset, "limit": 500}).json()
        seen.extend(item["sequence"] for item in page["items"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            assert page["next_cursor"] is None
            break
        assert page["next_offset"] == offset + len(page["items"])
        offset = page["next_offset"]
    # Segments 2001-2100 (and everything before them) are reachable exactly once.
    assert seen == list(range(1, total + 1))

    tail = owner.client.get(url, params={"offset": 2000, "limit": 500}).json()
    assert [item["sequence"] for item in tail["items"]] == list(range(2001, total + 1))
    assert tail["has_more"] is False
    assert tail["next_offset"] is None

    # The per-request ceiling still applies, and it reaches up to the documented maximum.
    assert len(owner.client.get(url, params={"limit": 2000}).json()["items"]) == 2000
    for params in ({"limit": 0}, {"limit": 2001}, {"offset": -1}):
        assert owner.client.get(url, params=params).status_code == 422


def test_transcript_cursor_paging_and_summary_projection(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    total = 600
    add_many_segments(owner, project_id, meeting["id"], session["id"], total)
    url = f"{base(project_id, meeting['id'])}/transcript"

    first = owner.client.get(url, params={"limit": 500}).json()
    assert first["has_more"] is True
    cursor = first["next_cursor"]
    assert cursor == "500"
    page = owner.client.get(url, params={"cursor": cursor, "limit": 500}).json()
    assert [item["sequence"] for item in page["items"]] == list(range(501, total + 1))
    assert page["offset"] == 500
    assert page["has_more"] is False

    # Offset and a cursor are mutually exclusive ways to choose the page start.
    ambiguous = owner.client.get(url, params={"offset": 1, "cursor": cursor})
    assert ambiguous.status_code == 422
    assert ambiguous.json()["error"]["code"] == "ambiguous_paging"

    # Minute/advisor indexes may read locations only, so late pages stay lightweight.
    summary = owner.client.get(url, params={"view": "summary", "limit": 5}).json()
    assert summary["total"] == total
    assert summary["has_more"] is True
    assert [item["sequence"] for item in summary["items"]] == list(range(1, 6))
    assert "text" not in summary["items"][0]
    assert summary["items"][0]["source"] == "manual"
    assert summary["items"][0]["speaker_name"] is None
    assert owner.client.get(url, params={"view": "everything"}).status_code == 422


def test_transcript_paging_keeps_read_permissions(owner: Account):
    project_id, meeting, _, _ = setup_recording(owner)
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    url = f"{base(project_id, meeting['id'])}/transcript"

    assert viewer.client.get(url, params={"offset": 0, "limit": 1}).status_code == 200
    assert outsider.client.get(url, params={"offset": 0, "limit": 1}).status_code == 404


# --- MEET-09: provisional vs final minutes, timestamps ---------------------------------------


def test_provisional_draft_and_final_revision(owner: Account):
    project_id, meeting, session, first = setup_recording(owner, with_segment=False)
    second = None
    added = add_segments(
        owner, project_id, meeting["id"], session["id"],
        segment(0, 3000, "First topic."),
        segment(3000, 6000, "Second topic."),
    )
    assert added.status_code == 201
    first, second = added.json()["items"][:2]

    url = f"{base(project_id, meeting['id'])}/minutes"
    draft = owner.client.put(
        f"{url}/draft",
        json={
            "minutes": "临时第一版",
            "key_questions": [{"text": "为什么做消融？", "at_ms": 1000}],
            "highlights": [{"text": "第二个主题", "segment_id": second["id"]}],
        },
    )
    assert draft.status_code == 200, draft.text
    body = draft.json()
    assert body["revision_no"] == 1
    assert body["status"] == "provisional"
    assert body["immutable"] is False
    assert body["key_questions"][0]["at_ms"] == 1000
    assert body["key_questions"][0]["segment_id"] == first["id"]
    assert body["highlights"][0]["at_ms"] == 3000
    assert body["highlights"][0]["segment_id"] == second["id"]
    assert body["created_at"].endswith("+00:00")

    saved = owner.client.put(
        f"{url}/draft",
        json={
            "expected_revision": 1,
            "minutes": "临时第二版",
            "key_questions": [],
            "highlights": [],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["revision_no"] == 1  # incremental save keeps the draft revision
    conflict = owner.client.put(
        f"{url}/draft",
        json={"expected_revision": 9, "minutes": "x", "key_questions": [], "highlights": []},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "version_conflict"

    final = owner.client.post(f"{url}/finalize", json={"expected_revision": 1})
    assert final.status_code == 200, final.text
    assert final.json()["revision_no"] == 2
    assert final.json()["status"] == "final"
    assert final.json()["immutable"] is True
    assert final.json()["minutes"] == "临时第二版"
    assert final.json()["finalized_at"].endswith("+00:00")

    assert owner.client.post(f"{url}/finalize", json={"expected_revision": 1}).status_code == 409

    # Editing a final revision opens a new provisional revision; the final stays intact.
    edited = owner.client.patch(
        f"{url}/revisions/2",
        json={"minutes": "对最终稿的新修改", "key_questions": [], "highlights": []},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["revision_no"] == 3
    assert edited.json()["status"] == "provisional"
    listing = owner.client.get(url).json()
    assert listing["final"]["revision_no"] == 2
    assert listing["final"]["minutes"] == "临时第二版"
    assert listing["provisional"]["revision_no"] == 3


def test_highlights_must_locate_to_a_segment(owner: Account):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    add_segments(
        owner, project_id, meeting["id"], session["id"], segment(0, 3000, "First topic.")
    )
    url = f"{base(project_id, meeting['id'])}/minutes/draft"
    outside = owner.client.put(
        url,
        json={
            "minutes": "x",
            "key_questions": [],
            "highlights": [{"text": "越界", "at_ms": 9000}],
        },
    )
    assert outside.status_code == 422
    assert outside.json()["error"]["code"] == "timestamp_not_in_transcript"
    missing = owner.client.put(
        url,
        json={"minutes": "x", "key_questions": [{"text": "无时间"}], "highlights": []},
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "timestamp_required"
    foreign = owner.client.put(
        url,
        json={
            "minutes": "x",
            "key_questions": [],
            "highlights": [{"text": "别的会议片段", "segment_id": str(uuid.uuid4())}],
        },
    )
    assert foreign.status_code == 422
    assert foreign.json()["error"]["code"] == "invalid_segment_reference"


def test_minutes_revision_limit(owner: Account, monkeypatch):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    add_segments(owner, project_id, meeting["id"], session["id"], segment(0, 1000, "x"))
    monkeypatch.setattr(recording_api, "MAX_MINUTES_REVISIONS", 1)
    assert owner.client.put(
        f"{base(project_id, meeting['id'])}/minutes/draft",
        json={"minutes": "one", "key_questions": [], "highlights": []},
    ).status_code == 200
    over = owner.client.post(
        f"{base(project_id, meeting['id'])}/minutes/finalize",
        json={"expected_revision": 1},
    )
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "minutes_revision_limit"


# --- MEET-12: virtual advisor ----------------------------------------------------------------


def ask(account: Account, project_id: str, meeting_id: str, question="下周做什么？", **body):
    return account.client.post(
        f"{base(project_id, meeting_id)}/advisor/ask",
        json={"question": question, **body},
    )


def reply(model_api, *, answerable=True, answer_text="下周做消融实验。", citations=None):
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": answerable,
                    "answer": answer_text,
                    "citations": citations or [],
                }
            )
        )
    )


def test_advisor_requires_transcript_and_a_model(owner: Account, model_api, settings):
    project_id, meeting, session, _ = setup_recording(owner, with_segment=False)
    no_text = ask(owner, project_id, meeting["id"])
    assert no_text.status_code == 422
    assert no_text.json()["error"]["code"] == "no_transcript"
    assert model_api.calls == []

    add_segments(owner, project_id, meeting["id"], session["id"], segment(0, 3000, "下周做消融。"))
    settings.set(anthropic_api_key="")
    missing = ask(owner, project_id, meeting["id"])
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == []
    assert turn_count() == 0


def test_advisor_answer_citations_and_label(owner: Account, model_api):
    project_id, meeting, session, _ = setup_recording(owner)
    reply(
        model_api,
        citations=[{"segment_id": 1, "quote": "run the ablation next week"}],
    )
    response = ask(owner, project_id, meeting["id"], input_kind="asr")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["answerable"] is True
    assert body["answer"] == "下周做消融实验。"
    assert body["label"] == "虚拟导师，非真实导师"
    assert body["tts_available"] is False
    assert body["tts_fallback"] == "browser"
    assert body["input_kind"] == "asr"
    assert "浏览器语音识别" in body["input_note"]
    assert body["created_at"].endswith("+00:00")
    assert len(body["citations"]) == 1
    citation = body["citations"][0]
    assert citation["quote"] == "run the ablation next week"
    assert citation["sequence"] == 1
    assert citation["start_ms"] == 0
    assert citation["speaker_id"] == "speaker_1"

    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert "<transcript>" in prompt and 'speaker="speaker_1"' in prompt
    assert "<question>下周做什么？</question>" in prompt
    assert "not a real advisor" in model_api.calls[0].body["system"]

    turns = owner.client.get(f"{base(project_id, meeting['id'])}/advisor/turns")
    assert turns.status_code == 200
    assert turns.headers["cache-control"] == "private, no-store"
    assert turns.json()["total"] == 1
    assert turns.json()["items"][0]["label"] == "虚拟导师，非真实导师"


def test_advisor_fabricated_quotes_and_segments_are_dropped(owner: Account, model_api):
    project_id, meeting, _, _ = setup_recording(owner)
    reply(
        model_api,
        citations=[
            {"segment_id": 1, "quote": "run the ablation next week"},
            {"segment_id": 1, "quote": "this sentence is not in the transcript"},
            {"segment_id": 99, "quote": "invented"},
        ],
    )
    body = ask(owner, project_id, meeting["id"]).json()
    assert len(body["citations"]) == 1
    assert body["dropped_citations"] == 2


def test_advisor_unanswerable_is_saved_without_citations(owner: Account, model_api):
    project_id, meeting, _, _ = setup_recording(owner)
    reply(model_api, answerable=False, answer_text="", citations=[])
    body = ask(owner, project_id, meeting["id"]).json()
    assert body["answerable"] is False
    assert body["citations"] == []
    assert body["answer"]
    assert turn_count() == 1


def test_advisor_upstream_failures_do_not_save_turns(owner: Account, model_api):
    project_id, meeting, _, _ = setup_recording(owner)
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = ask(owner, project_id, meeting["id"])
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"
    assert turn_count() == 0

    model_api.queue_reply(ModelReply(529, {"type": "error"}))
    busy = ask(owner, project_id, meeting["id"])
    assert busy.status_code == 503
    assert busy.json()["error"]["code"] == "model_busy"

    model_api.queue_reply(message_reply(text="{not json"))
    bad = ask(owner, project_id, meeting["id"])
    assert bad.status_code == 502
    assert bad.json()["error"]["code"] == "model_bad_output"
    assert turn_count() == 0

    reply(model_api, answerable=True, answer_text="   ")
    empty = ask(owner, project_id, meeting["id"])
    assert empty.status_code == 502
    assert turn_count() == 0


def test_advisor_turn_limit_transcript_size_and_question_bounds(
    owner: Account, model_api, monkeypatch
):
    from researchos.config import get_settings

    project_id, meeting, _, _ = setup_recording(owner)
    reply(model_api, citations=[{"segment_id": 1, "quote": "run the ablation next week"}])
    assert ask(owner, project_id, meeting["id"]).status_code == 201
    monkeypatch.setattr(recording_api, "MAX_ADVISOR_TURNS", 1)
    over = ask(owner, project_id, meeting["id"])
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "advisor_turn_limit"

    long_question = ask(owner, project_id, meeting["id"], question="问" * 2001)
    assert long_question.status_code == 422

    monkeypatch.setattr(recording_api, "MAX_ADVISOR_TURNS", 200)
    other_project, other_meeting, _, _ = setup_recording(owner)
    before = len(model_api.calls)
    monkeypatch.setattr(get_settings(), "model_context_chars", 10)
    too_long = ask(owner, other_project, other_meeting["id"])
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "transcript_too_long"
    assert len(model_api.calls) == before


def test_advisor_and_recording_are_project_scoped(owner: Account, model_api):
    project_id, meeting, session, _ = setup_recording(owner)
    other = owner.new_project("Other")["id"]
    reply(model_api, citations=[{"segment_id": 1, "quote": "run the ablation next week"}])
    assert owner.client.post(
        f"/api/v1/projects/{other}/meetings/{meeting['id']}/advisor/ask",
        json={"question": "问题"},
    ).status_code == 404
    assert owner.client.get(
        f"/api/v1/projects/{other}/meetings/{meeting['id']}/transcript"
    ).status_code == 404
    assert owner.client.get(
        f"/api/v1/projects/{other}/meetings/{meeting['id']}/recording/sessions/{session['id']}"
    ).status_code == 404
    assert model_api.calls == []
