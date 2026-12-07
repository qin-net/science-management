"""WRITE-02: version-scoped comments and Yjs collaboration. Real PostgreSQL, no fakes."""

import base64
import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from researchos.db import get_engine
from researchos.main import app
from tests.conftest import Account, add_member, sign_up

PRIVATE = "private, no-store"
DRAFT = "方法部分🙂需要补充对照实验，并说明数据来源。"


def code(response) -> str:
    return response.json()["error"]["code"]


def ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def manuscript(account: Account, draft: str = DRAFT) -> tuple[str, dict, str]:
    project = account.new_project("Collab")["id"]
    question = ok(
        account.client.post(
            f"/api/v1/projects/{project}/research-questions",
            json={"question": "How do we collaborate?"},
        ),
        201,
    )["id"]
    saved = ok(
        account.client.put(
            f"/api/v1/projects/{project}/research-questions/{question}/manuscript",
            json={
                "title": "Collaboration draft",
                "outline": "Introduction",
                "draft": draft,
                "citations": [],
                "expected_version": 0,
            },
        )
    )
    return project, saved, question


def thread_url(project: str, manuscript_id: str) -> str:
    return f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/comments"


def add_thread(
    account: Account,
    project: str,
    item: dict,
    quote: str,
    body: str = "请补充对照实验",
    field: str = "draft",
    draft: str = DRAFT,
    **override,
) -> dict:
    start = draft.index(quote)
    payload = {
        "version_no": item["version_no"],
        "field": field,
        "start": start,
        "end": start + len(quote),
        "quote": quote,
        "body": body,
        **override,
    }
    return account.client.post(thread_url(project, item["manuscript_id"]), json=payload)


def collab(project: str, manuscript_id: str, suffix: str = "") -> str:
    return f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/collab{suffix}"


# --- C1/C2: anchors, exact quotes and version binding -----------------------------------------


def test_c1_anchor_is_validated_server_side(owner: Account):
    project, item, _ = manuscript(owner)
    quote = "对照实验"
    start = DRAFT.index(quote)
    made = ok(
        add_thread(owner, project, item, quote),
        201,
    )
    assert made["quote"] == quote
    assert made["start"] == len("方法部分🙂需要补充")
    assert made["end"] == made["start"] + len(quote)
    assert made["status"] == "open"
    assert made["field"] == "draft"
    assert made["version_no"] == 1
    assert made["comments"][0]["body"] == "请补充对照实验"

    wrong = owner.client.post(
        thread_url(project, item["manuscript_id"]),
        json={
            "version_no": 1,
            "field": "draft",
            "start": start,
            "end": start + len(quote),
            "quote": "不存在的原文",
            "body": "x",
        },
    )
    assert wrong.status_code == 422 and code(wrong) == "invalid_anchor_quote"
    outside = owner.client.post(
        thread_url(project, item["manuscript_id"]),
        json={
            "version_no": 1,
            "field": "draft",
            "start": len(DRAFT),
            "end": len(DRAFT) + 1,
            "quote": "x",
            "body": "x",
        },
    )
    assert outside.status_code == 422 and code(outside) == "invalid_anchor_quote"
    missing = owner.client.post(
        thread_url(project, item["manuscript_id"]),
        json={
            "version_no": 99,
            "field": "draft",
            "start": 0,
            "end": 1,
            "quote": DRAFT[0],
            "body": "x",
        },
    )
    assert missing.status_code == 404
    assert ok(owner.client.get(thread_url(project, item["manuscript_id"])))["total"] == 1


def test_c2_threads_stay_bound_to_their_version(owner: Account):
    project, first, question = manuscript(owner)
    ok(add_thread(owner, project, first, "对照实验"), 201)
    second = ok(
        owner.client.put(
            f"/api/v1/projects/{project}/research-questions/{question}/manuscript",
            json={
                "title": "Collaboration draft",
                "outline": "Introduction",
                "draft": "第二版已经改写了句子，不再包含原来的词。",
                "citations": [],
                "expected_version": first["version_no"],
            },
        )
    )
    assert second["version_no"] == 2
    old = ok(owner.client.get(f"{thread_url(project, first['manuscript_id'])}?version_no=1"))
    new = ok(owner.client.get(f"{thread_url(project, first['manuscript_id'])}?version_no=2"))
    assert old["total"] == 1
    assert old["items"][0]["version_no"] == 1
    assert old["items"][0]["quote"] == "对照实验"
    assert new["total"] == 0
    everything = ok(owner.client.get(thread_url(project, first["manuscript_id"])))
    assert everything["items"][0]["version_no"] == 1


def test_c3_permissions_archived_and_private_headers(owner: Account, outsider: Account):
    project, item, _ = manuscript(owner)
    viewer = add_member(owner, "viewer")
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    listing = viewer.client.get(thread_url(project, item["manuscript_id"]))
    assert listing.status_code == 200
    assert listing.headers["cache-control"] == PRIVATE
    assert listing.json()["items"][0]["quote"] == "对照实验"
    assert viewer.client.post(
        thread_url(project, item["manuscript_id"]),
        json={
            "version_no": 1,
            "field": "draft",
            "start": 0,
            "end": 1,
            "quote": DRAFT[0],
            "body": "viewer cannot write",
        },
    ).status_code == 403
    assert outsider.client.get(thread_url(project, item["manuscript_id"])).status_code == 404
    assert outsider.client.post(
        f"/api/v1/projects/{project}/manuscripts/{made['manuscript_id']}/comments/"
        f"{made['id']}/replies",
        json={"body": "outside"},
    ).status_code == 404
    project_row = ok(owner.client.get(f"/api/v1/projects/{project}"))
    archived = owner.client.patch(
        f"/api/v1/projects/{project}",
        json={"expected_version": project_row["version"], "status": "archived"},
    )
    assert archived.status_code == 200, archived.text
    assert viewer.client.get(thread_url(project, item["manuscript_id"])).status_code == 200
    blocked = owner.client.post(
        f"/api/v1/projects/{project}/manuscripts/{item['manuscript_id']}/comments/"
        f"{made['id']}/replies",
        json={"body": "archived"},
    )
    assert blocked.status_code == 409 and code(blocked) == "project_archived"


# --- C4/C5: replies, resolve/reopen, author edit ----------------------------------------------


def test_c4_replies_resolve_and_reopen(owner: Account):
    project, item, _ = manuscript(owner)
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    url = f"{thread_url(project, item['manuscript_id'])}/{made['id']}"
    reply = ok(owner.client.post(f"{url}/replies", json={"body": "已补样本量"}), 201)
    assert reply["author_name"]
    resolved = ok(
        owner.client.patch(url, json={"status": "resolved", "expected_version": 1})
    )
    assert resolved["status"] == "resolved" and resolved["resolved_at"]
    blocked = owner.client.post(f"{url}/replies", json={"body": "again"})
    assert blocked.status_code == 409 and code(blocked) == "comment_thread_resolved"
    reopened = ok(
        owner.client.patch(url, json={"status": "open", "expected_version": 2})
    )
    assert reopened["status"] == "open" and reopened["resolved_at"] is None
    ok(owner.client.post(f"{url}/replies", json={"body": "再补充"}), 201)
    stale = owner.client.patch(url, json={"status": "resolved", "expected_version": 1})
    assert stale.status_code == 409 and code(stale) == "version_conflict"


def test_c4_resolved_thread_is_read_only_for_edits(owner: Account):
    project, item, _ = manuscript(owner)
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    url = f"{thread_url(project, item['manuscript_id'])}/{made['id']}"
    comment = made["comments"][0]
    edit_url = f"{url}/comments/{comment['id']}"
    ok(owner.client.patch(url, json={"status": "resolved", "expected_version": 1}))
    blocked = owner.client.patch(
        edit_url, json={"body": "解决后不能改", "expected_version": 1}
    )
    assert blocked.status_code == 409 and code(blocked) == "comment_thread_resolved"
    ok(owner.client.patch(url, json={"status": "open", "expected_version": 2}))
    edited = ok(owner.client.patch(edit_url, json={"body": "重开后可以改", "expected_version": 1}))
    assert edited["body"] == "重开后可以改"


def test_c5_only_the_author_edits_a_comment(owner: Account):
    project, item, _ = manuscript(owner)
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    colleague = add_member(owner, "member")
    comment = made["comments"][0]
    path = (
        f"{thread_url(project, item['manuscript_id'])}/{made['id']}/comments/"
        f"{comment['id']}"
    )
    edited = ok(
        owner.client.patch(path, json={"body": "改过的批注", "expected_version": 1})
    )
    assert edited["body"] == "改过的批注" and edited["edited_at"]
    forbidden = colleague.client.patch(
        path, json={"body": "not mine", "expected_version": 2}
    )
    assert forbidden.status_code == 403 and code(forbidden) == "comment_not_author"


# --- C7: UTC and bounds -----------------------------------------------------------------------


def test_c7_utc_and_input_bounds(owner: Account):
    project, item, _ = manuscript(owner)
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    assert made["created_at"].endswith(("+00:00", "Z"))
    nul = add_thread(owner, project, item, "对照实验", body="bad\x00body")
    assert nul.status_code == 422
    blank = add_thread(owner, project, item, "对照实验", body="   ")
    assert blank.status_code == 422
    too_long = add_thread(owner, project, item, "对照实验", body="x" * 5001)
    assert too_long.status_code == 422


def test_c7_reply_cap_counts_replies_not_the_initial_comment(owner: Account):
    project, item, _ = manuscript(owner)
    made = ok(add_thread(owner, project, item, "对照实验"), 201)
    replies_url = f"{thread_url(project, item['manuscript_id'])}/{made['id']}/replies"
    # The thread already has its initial comment; add 199 replies directly so the API
    # boundary can be exercised without 199 round trips.
    with get_engine().begin() as conn:
        for index in range(199):
            conn.execute(
                text(
                    "INSERT INTO manuscript_comments "
                    "(id, thread_id, project_id, author_id, body, version, created_at) "
                    "VALUES (:id, :thread, :project, :author, :body, 1, now())"
                ),
                {
                    "id": uuid.uuid4(),
                    "thread": uuid.UUID(made["id"]),
                    "project": uuid.UUID(project),
                    "author": uuid.UUID(owner.user["id"]),
                    "body": f"reply {index}",
                },
            )
    accepted = ok(owner.client.post(replies_url, json={"body": "reply 200"}), 201)
    assert accepted["body"] == "reply 200"
    blocked = owner.client.post(replies_url, json={"body": "reply 201"})
    assert blocked.status_code == 409 and code(blocked) == "reply_limit"


# --- C9/C10: event log, polling transport and bounds ------------------------------------------


def test_c9_events_are_bounded_and_pollable(owner: Account):
    project, item, _ = manuscript(owner)
    viewer = add_member(owner, "viewer")
    payload = base64.b64encode(b"\x00\x01yjs-update").decode()
    made = ok(
        owner.client.post(
            collab(project, item["manuscript_id"], "/events"),
            json={"kind": "update", "data": payload},
        ),
        201,
    )
    assert made["seq"] == 1 and made["data"] == payload
    listed = ok(
        viewer.client.get(collab(project, item["manuscript_id"], "/events?after=0"))
    )
    assert listed["transport"] == "poll"
    assert listed["truncated"] is False
    assert [event["seq"] for event in listed["events"]] == [1]
    assert viewer.client.post(
        collab(project, item["manuscript_id"], "/events"),
        json={"kind": "update", "data": payload},
    ).status_code == 403
    second = ok(
        owner.client.post(
            collab(project, item["manuscript_id"], "/events"),
            json={"kind": "awareness", "data": base64.b64encode(b"{\"name\":\"x\"}").decode()},
        ),
        201,
    )
    assert second["seq"] == 2
    tail = ok(
        viewer.client.get(collab(project, item["manuscript_id"], "/events?after=1"))
    )
    assert [event["seq"] for event in tail["events"]] == [2]
    assert tail["cursor"] == 2
    bad = owner.client.post(
        collab(project, item["manuscript_id"], "/events"),
        json={"kind": "update", "data": "not base64!"},
    )
    assert bad.status_code == 422 and code(bad) == "invalid_message"
    huge = owner.client.post(
        collab(project, item["manuscript_id"], "/events"),
        json={"kind": "update", "data": base64.b64encode(b"x" * (256 * 1024 + 1)).decode()},
    )
    assert huge.status_code == 413 and code(huge) == "collab_update_too_large"


def test_c10_full_resync_reports_truncated_after_trimming(owner: Account):
    project, item, _ = manuscript(owner)
    payload = base64.b64encode(b"event-bytes").decode()
    for _ in range(2):
        ok(
            owner.client.post(
                collab(project, item["manuscript_id"], "/events"),
                json={"kind": "update", "data": payload},
            ),
            201,
        )
    # Simulate the room dropping its oldest retained event while a client still has cursor 0.
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "DELETE FROM manuscript_collab_events "
                "WHERE manuscript_id = :id AND seq = 1"
            ),
            {"id": uuid.UUID(item["manuscript_id"])},
        )
    full = ok(owner.client.get(collab(project, item["manuscript_id"], "/events?after=0")))
    assert full["truncated"] is True
    assert [event["seq"] for event in full["events"]] == [2]
    covered = ok(owner.client.get(collab(project, item["manuscript_id"], "/events?after=1")))
    assert covered["truncated"] is False


def test_c9_event_identity_fields_are_accepted_and_ignored(owner: Account):
    project, item, _ = manuscript(owner)
    forged = str(uuid.uuid4())
    payload = base64.b64encode(b"identity").decode()
    made = ok(
        owner.client.post(
            collab(project, item["manuscript_id"], "/events"),
            json={
                "kind": "update",
                "data": payload,
                "actor_id": forged,
                "user_id": forged,
            },
        ),
        201,
    )
    assert made["actor_id"] == owner.user["id"]
    assert made["actor_id"] != forged


# --- C11: snapshots ---------------------------------------------------------------------------


def test_c11_snapshots_are_versioned_and_restorable(owner: Account):
    project, item, _ = manuscript(owner)
    viewer = add_member(owner, "viewer")
    raw = b"\x00yjs-state-bytes"
    payload = base64.b64encode(raw).decode()
    first = ok(
        owner.client.post(
            collab(project, item["manuscript_id"], "/snapshots"),
            json={"data": payload},
        ),
        201,
    )
    assert first["version_no"] == 1
    assert first["sha256"] == hashlib.sha256(raw).hexdigest()
    assert first["data"] is None
    listing = viewer.client.get(collab(project, item["manuscript_id"], "/snapshots"))
    assert listing.status_code == 200
    assert listing.json()["latest_version"] == 1
    single = ok(
        viewer.client.get(collab(project, item["manuscript_id"], "/snapshots/1"))
    )
    assert base64.b64decode(single["data"]) == raw
    assert viewer.client.post(
        collab(project, item["manuscript_id"], "/snapshots"),
        json={"data": payload},
    ).status_code == 403
    restored = ok(
        owner.client.post(
            collab(project, item["manuscript_id"], "/snapshots/1/restore")
        ),
        201,
    )
    assert restored["version_no"] == 2 and restored["sha256"] == first["sha256"]
    too_big = owner.client.post(
        collab(project, item["manuscript_id"], "/snapshots"),
        json={"data": base64.b64encode(b"x" * (1024 * 1024 + 1)).decode()},
    )
    assert too_big.status_code == 413 and code(too_big) == "collab_snapshot_too_large"
    # A base64 envelope slightly over 1 MiB raw is longer than 1,400,000 characters; it must
    # still reach the size check and return 413 instead of a schema 422.
    oversized = base64.b64encode(b"x" * (1024 * 1024 + 2000)).decode()
    assert len(oversized) > 1_400_000
    over_limit = owner.client.post(
        collab(project, item["manuscript_id"], "/snapshots"),
        json={"data": oversized},
    )
    assert over_limit.status_code == 413
    assert code(over_limit) == "collab_snapshot_too_large"


# --- C8/C9: WebSocket auth, identity, bounds and room isolation -------------------------------


def ws_url(project: str, manuscript_id: str) -> str:
    return collab(project, manuscript_id, "/ws")


def test_c8_websocket_requires_the_cookie_session(owner: Account):
    project, item, _ = manuscript(owner)
    anonymous = TestClient(app, raise_server_exceptions=False)
    with pytest.raises(WebSocketDisconnect) as failure:
        with anonymous.websocket_connect(ws_url(project, item["manuscript_id"])) as socket:
            socket.receive_json()
    assert failure.value.code == 4401

    other = sign_up()
    other_project, other_item, _ = manuscript(other)
    del other_project
    with pytest.raises(WebSocketDisconnect) as denied:
        with other.client.websocket_connect(ws_url(project, item["manuscript_id"])) as socket:
            socket.receive_json()
    assert denied.value.code == 4404
    del other_item


def test_c8_viewer_cannot_send_updates(owner: Account):
    project, item, _ = manuscript(owner)
    viewer = add_member(owner, "viewer")
    with viewer.client.websocket_connect(ws_url(project, item["manuscript_id"])) as socket:
        hello = socket.receive_json()
        assert hello["type"] == "sync" and hello["can_write"] is False
        socket.send_json(
            {"type": "update", "data": base64.b64encode(b"update").decode()}
        )
        assert socket.receive_json() == {"type": "error", "code": "forbidden"}


def test_c9_websocket_exchange_bounds_and_room_isolation(owner: Account):
    project, item, _ = manuscript(owner)
    other_project = owner.new_project("Other")["id"]
    question = ok(
        owner.client.post(
            f"/api/v1/projects/{other_project}/research-questions",
            json={"question": "Other manuscript"},
        ),
        201,
    )["id"]
    other = ok(
        owner.client.put(
            f"/api/v1/projects/{other_project}/research-questions/{question}/manuscript",
            json={
                "title": "Other",
                "outline": "Other",
                "draft": "Other draft",
                "citations": [],
                "expected_version": 0,
            },
        )
    )
    raw = b"\x00\x01client-yjs-update"
    payload = base64.b64encode(raw).decode()
    with owner.client.websocket_connect(ws_url(project, item["manuscript_id"])) as one:
        assert one.receive_json()["type"] == "sync"
        with owner.client.websocket_connect(ws_url(project, item["manuscript_id"])) as two:
            assert two.receive_json()["type"] == "sync"
            assert one.receive_json()["type"] == "presence"
            one.send_json(
                {
                    "type": "update",
                    "data": payload,
                    "actor_id": str(uuid.uuid4()),
                    "user_id": str(uuid.uuid4()),
                }
            )
            first = one.receive_json()
            second = two.receive_json()
            assert first["type"] == "event" and first["data"] == payload
            assert second["seq"] == first["seq"]
            assert first["actor"]["id"] == owner.user["id"]
            assert first["actor"]["id"] != str(uuid.uuid4())
            with owner.client.websocket_connect(
                ws_url(other_project, other["manuscript_id"])
            ) as isolated:
                assert isolated.receive_json()["type"] == "sync"
                isolated.send_json({"type": "ping"})
                # A ping is the very next message: no cross-room event leaked in.
                assert isolated.receive_json()["type"] == "pong"
            too_big = base64.b64encode(b"x" * (256 * 1024 + 1)).decode()
            one.send_json({"type": "update", "data": too_big})
            assert one.receive_json() == {
                "type": "error",
                "code": "update_too_large",
            }


def test_thread_listing_pages_with_a_true_total(owner: Account):
    project, item, _ = manuscript(owner)
    for index in range(3):
        assert add_thread(owner, project, item, "方法部分", body=f"note {index}").status_code == 201

    everything = ok(
        owner.client.get(
            thread_url(project, item["manuscript_id"]),
            params={"version_no": item["version_no"], "limit": 100},
        )
    )
    assert everything["total"] == 3
    expected = {thread["id"] for thread in everything["items"]}

    seen: set[str] = set()
    for offset in range(3):
        page = ok(
            owner.client.get(
                thread_url(project, item["manuscript_id"]),
                params={"version_no": item["version_no"], "limit": 1, "offset": offset},
            )
        )
        # The total describes the whole version, not just the one-row page.
        assert page["total"] == 3 and len(page["items"]) == 1
        seen.add(page["items"][0]["id"])
    assert seen == expected

    invalid = owner.client.get(
        thread_url(project, item["manuscript_id"]), params={"offset": -1}
    )
    assert invalid.status_code == 422
