"""Version-level bilingual payload (specs/read-bilingual, B1-B9). Real PostgreSQL and parsed
PDFs; the language model is the local fake, so these check alignment, reuse and honest states."""

import json
import uuid
from datetime import datetime, timedelta

import defusedxml.ElementTree as ET
import pytest
from sqlalchemy import text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import message_reply
from tests.pdf_samples import text_pdf
from tests.test_translations import (
    calls_in_db,
    current_blocks,
    paper_with_lines,
    reply,
    sent,
    stored,
)


def url(where: tuple[str, str, str]) -> str:
    project, paper, version = where
    return f"/api/v1/projects/{project}/papers/{paper}/versions/{version}/bilingual"


def bilingual(account: Account, where: tuple[str, str, str], **params):
    return account.client.get(url(where), params=params)


def generate(account: Account, where: tuple[str, str, str], **body):
    return account.client.post(url(where), json={"language": "zh", **body})


def add_term(account: Account, project_id: str, source: str, target: str, language: str = "zh"):
    return account.client.post(
        f"/api/v1/projects/{project_id}/glossary",
        json={"language": language, "source": source, "target": target},
    )


def by_id(data: dict) -> dict[str, dict]:
    return {item["block_id"]: item for item in data["items"]}


def sent_blocks(model_api, index: int = -1):
    """The <blocks> element the fake received, even when a <glossary> precedes it."""
    content = model_api.calls[index].body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    blocks = root.find("blocks")
    assert blocks is not None
    return blocks


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.fixture
def setup(owner: Account):
    """A parsed paper whose blocks read "alpha 1", "alpha 2", "alpha 3", then a random line."""
    project = owner.new_project()["id"]
    paper, version, blocks = paper_with_lines(owner, project, "alpha")
    return project, (project, paper, version), blocks


# --- B1: alignment, ordering and no invented text ----------------------------------------------


def test_b1_blocks_are_aligned_in_order_and_missing_text_stays_missing(owner: Account, setup):
    _, where, blocks = setup
    response = bilingual(owner, where)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    data = response.json()

    assert data["version_id"] == where[2]
    assert data["parse_job_id"] is not None and data["parsed"] is True
    assert data["language"] == "zh"
    assert [item["block_id"] for item in data["items"]] == [block["id"] for block in blocks]
    assert [item["seq"] for item in data["items"]] == [block["seq"] for block in blocks]
    assert [item["source"] for item in data["items"]] == [block["text"] for block in blocks]
    for item in data["items"]:
        assert item["translation"] is None and item["model"] is None
        assert item["created_at"] is None and item["state"] == "untranslated"
        assert item["stale"] is False
    assert data["progress"] == {
        "blocks": len(blocks),
        "translatable": len(blocks),
        "current": 0,
        "stale": 0,
        "untranslated": len(blocks),
        "no_text": 0,
    }
    assert data["complete"] is False
    assert data["missing"] == [] and data["model"] is None and data["usage"] is None


# --- B2: roles, 404 and switching between versions ---------------------------------------------


def test_b2_viewers_read_strangers_and_other_versions_see_nothing(owner: Account, setup):
    project, where, blocks = setup
    _, paper, version = where
    viewer, outsider = add_member(owner, "viewer"), sign_up()

    assert bilingual(viewer, where).status_code == 200
    assert generate(viewer, where).status_code == 403
    assert bilingual(outsider, where).status_code == 404
    assert generate(outsider, where).status_code == 404
    assert bilingual(owner, (project, paper, str(uuid.uuid4()))).status_code == 404

    replacement = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper}/versions",
        content=text_pdf("New source"),
        params={"filename": "replacement.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert replacement.status_code == 202, replacement.text
    assert Worker().run_once() is True
    new_version, fresh = current_blocks(owner, project, paper)
    assert new_version != version

    old = bilingual(owner, where).json()
    new = bilingual(owner, (project, paper, new_version)).json()
    assert [item["block_id"] for item in old["items"]] == [block["id"] for block in blocks]
    assert [item["block_id"] for item in new["items"]] == [block["id"] for block in fresh]
    assert [item["source"] for item in new["items"]] == [block["text"] for block in fresh]

    # A version id only counts under its own paper.
    other_paper, other_version, _ = paper_with_lines(owner, project, "beta", lines=1)
    assert other_paper != paper
    assert bilingual(owner, (project, paper, other_version)).status_code == 404
    assert bilingual(owner, (project, other_paper, other_version)).status_code == 200


# --- B3: generation fills the whole version, then costs nothing --------------------------------


def test_b3_generation_is_numbered_stored_and_reused(owner: Account, model_api, setup):
    project, where, blocks = setup
    reply(
        model_api,
        [(1, "甲"), (2, "乙"), (3, "丙"), (4, "丁")],
        input_tokens=60,
        output_tokens=18,
    )

    response = generate(owner, where)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    data = response.json()
    assert data["model"] == "claude-sonnet-5-5"
    assert data["usage"] == {"input_tokens": 60, "output_tokens": 18}
    assert data["missing"] == [] and data["complete"] is True
    assert data["progress"]["current"] == len(blocks)
    assert data["progress"]["untranslated"] == 0
    assert [item["translation"] for item in data["items"]] == ["甲", "乙", "丙", "丁"]
    assert [item["source"] for item in data["items"]] == [block["text"] for block in blocks]
    assert all(item["state"] == "current" and item["model"] for item in data["items"])
    assert all(utc(item["created_at"]).utcoffset() == timedelta(0) for item in data["items"])

    area = sent(model_api)
    assert area.get("target") == "Simplified Chinese"
    assert [(block.get("n"), block.text) for block in area] == [
        (str(index), block["text"]) for index, block in enumerate(blocks, start=1)
    ]
    [call] = calls_in_db()
    assert call["kind"] == "translate" and call["status"] == "succeeded"
    assert {row["content_hash"] for row in stored()} == {block["content_hash"] for block in blocks}

    # The same payload again makes no call, and a plain GET never does.
    again = generate(owner, where).json()
    assert again["model"] is None and again["usage"] is None
    assert [item["translation"] for item in again["items"]] == ["甲", "乙", "丙", "丁"]
    assert len(model_api.calls) == len(calls_in_db()) == 1
    assert bilingual(owner, where).json()["model"] is None


def test_b3_a_new_parse_reuses_translations_by_content(owner: Account, model_api, setup):
    project, where, blocks = setup
    reply(model_api, [(1, "甲"), (2, "乙"), (3, "丙"), (4, "丁")])
    assert generate(owner, where).status_code == 200

    again = owner.client.post(
        f"/api/v1/projects/{project}/papers/{where[1]}/versions/{where[2]}/parse"
    )
    assert again.status_code == 202, again.text
    assert Worker().run_once() is True
    _, fresh = current_blocks(owner, project, where[1])
    assert {block["id"] for block in fresh}.isdisjoint({block["id"] for block in blocks})

    data = bilingual(owner, where).json()
    assert [item["block_id"] for item in data["items"]] == [block["id"] for block in fresh]
    assert [item["translation"] for item in data["items"]] == ["甲", "乙", "丙", "丁"]
    assert all(item["state"] == "current" for item in data["items"])
    assert data["complete"] is True
    assert len(model_api.calls) == 1


# --- B4: the glossary reuses the same cache and marks only affected blocks stale ----------------


def test_b4_glossary_terms_are_reused_and_changes_mark_blocks_stale(
    owner: Account, model_api, setup
):
    project, where, blocks = setup
    created = add_term(owner, project, "alpha 1", "阿尔法一")
    assert created.status_code == 201, created.text
    reply(model_api, [(1, "阿尔法一"), (2, "乙"), (3, "丙"), (4, "丁")])
    first = generate(owner, where).json()
    assert by_id(first)[blocks[0]["id"]]["state"] == "current"
    assert len(model_api.calls) == 1

    # Unchanged terms: the cache still answers and nothing is sent.
    assert generate(owner, where).json()["model"] is None
    assert len(model_api.calls) == 1

    term_id = created.json()["id"]
    changed = owner.client.patch(
        f"/api/v1/projects/{project}/glossary/{term_id}", json={"target": "小叶网"}
    )
    assert changed.status_code == 200, changed.text
    stale = bilingual(owner, where).json()
    affected = by_id(stale)[blocks[0]["id"]]
    assert affected["state"] == "stale" and affected["stale"] is True
    assert affected["translation"] == "阿尔法一"  # the old wording stays visible
    assert stale["progress"]["stale"] == 1 and stale["complete"] is False
    assert by_id(stale)[blocks[1]["id"]]["state"] == "current"

    reply(model_api, [(1, "小叶网一")])
    refreshed = generate(owner, where).json()
    [only] = list(sent_blocks(model_api))
    assert only.text == blocks[0]["text"]  # only the affected block goes out
    assert by_id(refreshed)[blocks[0]["id"]]["state"] == "current"
    assert by_id(refreshed)[blocks[0]["id"]]["translation"] == "小叶网一"
    assert refreshed["complete"] is True
    assert len(model_api.calls) == 2


# --- B5: partial failures and unusable output are surfaced, not hidden -------------------------


def test_b5_a_partial_reply_reports_the_blocks_it_missed(owner: Account, model_api, setup):
    _, where, blocks = setup
    reply(model_api, [(1, "甲")])  # the model only answers block 1 of four
    data = generate(owner, where).json()

    assert data["progress"]["current"] == 1
    assert data["progress"]["untranslated"] == len(blocks) - 1
    assert data["complete"] is False
    assert data["missing"] == [block["id"] for block in blocks[1:]]
    assert by_id(data)[blocks[0]["id"]]["state"] == "current"
    assert by_id(data)[blocks[1]["id"]]["state"] == "untranslated"
    assert by_id(data)[blocks[1]["id"]]["translation"] is None
    assert calls_in_db()[0]["status"] == "succeeded"

    # A wholly unusable answer is an error and stores nothing.
    model_api.queue_reply(message_reply(text=json.dumps({"translations": []})))
    failed = generate(owner, where)
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "model_bad_output"
    assert [row["text"] for row in stored()] == ["甲"]


# --- B6: empty payloads, unparsed versions and blank blocks ------------------------------------


def test_b6_unparsed_empty_and_blank_blocks_have_honest_states(owner: Account, model_api):
    project = owner.new_project()["id"]
    uploaded = owner.upload(project, text_pdf("Unparsed"))
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    version = paper["current_version"]["id"]
    waiting = bilingual(owner, (project, paper["id"], version)).json()
    assert waiting["parsed"] is False
    assert waiting["items"] == [] and waiting["progress"]["blocks"] == 0
    assert waiting["complete"] is False

    assert Worker().run_once() is True
    version, blocks = current_blocks(owner, project, paper["id"])
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE paper_blocks SET text = '   ' WHERE id = :id"),
            {"id": blocks[1]["id"]},
        )
    data = bilingual(owner, (project, paper["id"], version)).json()
    blank = by_id(data)[blocks[1]["id"]]
    assert blank["state"] == "no_text" and blank["translation"] is None
    assert blank["source"] == "   "
    assert data["progress"]["no_text"] == 1
    assert data["progress"]["translatable"] == len(blocks) - 1

    reply(model_api, [(1, "一"), (2, "二"), (3, "三")])
    filled = generate(owner, (project, paper["id"], version)).json()
    assert len(sent(model_api)) == len(blocks) - 1  # the blank block is not sent
    assert blocks[1]["text"] not in [block.text for block in sent(model_api)]
    assert by_id(filled)[blocks[1]["id"]]["state"] == "no_text"
    assert filled["progress"]["current"] == len(blocks) - 1
    assert filled["complete"] is True


# --- B7: bounded page sizes and bounded model batches ------------------------------------------


def test_b7_pages_are_bounded_and_batches_leave_the_rest_for_next_time(
    owner: Account, model_api, setup, settings
):
    _, where, blocks = setup
    first = bilingual(owner, where, limit=2).json()
    assert [item["block_id"] for item in first["items"]] == [b["id"] for b in blocks[:2]]
    assert first["total"] == len(blocks) and first["offset"] == 0 and first["limit"] == 2
    assert first["progress"]["untranslated"] == len(blocks)  # progress covers the version
    second = bilingual(owner, where, offset=2, limit=2).json()
    assert [item["block_id"] for item in second["items"]] == [b["id"] for b in blocks[2:]]
    assert bilingual(owner, where, offset=99, limit=2).json()["items"] == []
    for params in ({"limit": 0}, {"limit": 501}, {"offset": -1}, {"language": "fr"}):
        assert bilingual(owner, where, **params).status_code == 422

    # Each generate call sends at most what the output allowance covers, and says so.
    settings.set(model_max_output_tokens=15)
    reply(model_api, [(1, "一"), (2, "二")])
    partial = generate(owner, where).json()
    assert [block.text for block in sent(model_api)] == [blocks[0]["text"], blocks[1]["text"]]
    assert partial["progress"]["current"] == 2
    assert partial["progress"]["untranslated"] == len(blocks) - 2
    assert partial["complete"] is False and partial["missing"] == []

    reply(model_api, [(1, "三")])
    more = generate(owner, where).json()
    assert [block.text for block in sent(model_api)] == [blocks[2]["text"]]
    assert more["progress"]["current"] == 3 and more["progress"]["untranslated"] == 1


# --- B8: the two languages are separate payloads -----------------------------------------------


def test_b8_languages_are_separate(owner: Account, model_api, setup):
    _, where, blocks = setup
    reply(model_api, [(1, "甲"), (2, "乙"), (3, "丙"), (4, "丁")])
    assert generate(owner, where, language="zh").status_code == 200
    reply(model_api, [(1, "one"), (2, "two"), (3, "three"), (4, "four")])
    english = generate(owner, where, language="en").json()
    assert english["language"] == "en"
    assert [item["translation"] for item in english["items"]] == ["one", "two", "three", "four"]
    assert sent(model_api).get("target") == "English"

    chinese = bilingual(owner, where, language="zh").json()
    assert [item["translation"] for item in chinese["items"]] == ["甲", "乙", "丙", "丁"]
    assert len(model_api.calls) == 2
    assert len(stored()) == 2 * len(blocks)


# --- B9: archived projects still translate, and the endpoint stays private ---------------------


def test_b9_an_archived_project_still_translates_privately(owner: Account, model_api):
    project = owner.new_project()
    paper, version, blocks = paper_with_lines(owner, project["id"], "alpha")
    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text

    where = (project["id"], paper, version)
    assert bilingual(owner, where).headers["Cache-Control"] == "private, no-store"
    reply(model_api, [(1, "一"), (2, "二"), (3, "三"), (4, "四")])
    response = generate(owner, where)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    data = response.json()
    assert data["complete"] is True and data["progress"]["current"] == len(blocks)
    assert all(utc(item["created_at"]).utcoffset() == timedelta(0) for item in data["items"])
