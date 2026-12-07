"""WRITE-14: submission targets, frozen checklist attempts and reviewer responses.

Real PostgreSQL and the local fake language model. Requirements are person-entered, the
checklist is deterministic, every evidence quote is verified verbatim, and the response letter
contains no invented acceptance state. Spec: specs/write-submission.md, S1-S8.
"""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import message_reply
from tests.pdf_samples import text_pdf

DRAFT = "# Results\nWe report gains.\nWe add an ablation."
SATISFIED = [
    {"key": "words", "kind": "word_limit", "label": "正文不超过一万词", "limit": 10000},
    {"key": "pages", "kind": "page_limit", "label": "最多八页", "limit": 8},
    {
        "key": "sections",
        "kind": "required_section",
        "label": "需要方法章节",
        "heading": "Methods",
    },
    {"key": "refs", "kind": "min_references", "label": "至少一条引用", "minimum": 1},
    {"key": "figs", "kind": "min_figures", "label": "至少一张图", "minimum": 1},
    {
        "key": "anon",
        "kind": "anonymization",
        "label": "不出现作者机构",
        "terms": ["Acme University"],
    },
]
MISSING = [
    {"key": "words", "kind": "word_limit", "label": "正文不超过一词", "limit": 1},
    {"key": "pages", "kind": "page_limit", "label": "最多八页", "limit": 8},
    {
        "key": "sections",
        "kind": "required_section",
        "label": "需要讨论章节",
        "heading": "Discussion",
    },
    {"key": "refs", "kind": "min_references", "label": "至少九条引用", "minimum": 9},
    {"key": "figs", "kind": "min_figures", "label": "至少五张图", "minimum": 5},
    {
        "key": "anon",
        "kind": "anonymization",
        "label": "不出现标题词",
        "terms": ["Results"],
    },
]


def endpoints(project_id: str, manuscript_id: str) -> str:
    return f"/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/submission-targets"


def save_manuscript(
    account: Account,
    *,
    draft: str = DRAFT,
    title: str = "Results",
    outline: str = "# Methods\n研究大纲 [[cite:source1]]\n![fig](https://example.org/fig.png)",
):
    project = account.new_project()
    project_id = project["id"]
    qbase = f"/api/v1/projects/{project_id}/research-questions"
    question = account.client.post(qbase, json={"question": "How to submit?"}).json()["id"]
    uploaded = account.upload(project_id, text_pdf())
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    assert Worker().run_once() is True
    version = paper["current_version"]["id"]
    block = account.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/blocks"
    ).json()["items"][0]
    base = f"{qbase}/{question}/manuscript"
    saved = account.client.put(
        base,
        json={
            "title": title,
            "outline": outline,
            "draft": draft,
            "citations": [{"key": "source1", "block_id": block["id"]}],
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    data = saved.json()
    return project, base, data, block["id"]


def append_version(account: Account, base: str, expected: int, block_id: str, draft: str):
    response = account.client.put(
        base,
        json={
            "title": "Results",
            "outline": "# Methods\n研究大纲 [[cite:source1]]\n![fig](https://example.org/fig.png)",
            "draft": draft,
            "citations": [{"key": "source1", "block_id": block_id}],
            "expected_version": expected,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def make_target(
    account: Account,
    project_id: str,
    manuscript_id: str,
    requirements: list[dict],
    *,
    venue: str = "NeurIPS 2030",
    status: str = "preparing",
):
    response = account.client.post(
        endpoints(project_id, manuscript_id),
        json={
            "venue": venue,
            "deadline_at": "2030-06-01T09:30:00+08:00",
            "timezone": "Asia/Shanghai",
            "requirements": requirements,
            "status": status,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_attempt(account: Account, project_id: str, manuscript_id: str, target_id: str, no: int):
    response = account.client.post(
        f"{endpoints(project_id, manuscript_id)}/{target_id}/attempts",
        json={"manuscript_version_no": no},
    )
    return response


def make_comment(
    account: Account,
    project_id: str,
    manuscript_id: str,
    target_id: str,
    body: str,
    *,
    severity: str = "major",
    mapping: dict | None = None,
):
    payload: dict = {"body": body, "severity": severity}
    if mapping is not None:
        payload["mapping"] = mapping
    return account.client.post(
        f"{endpoints(project_id, manuscript_id)}/{target_id}/review-comments",
        json=payload,
    )


def comments_path(project_id: str, manuscript_id: str, target_id: str) -> str:
    return f"{endpoints(project_id, manuscript_id)}/{target_id}/review-comments"


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def assert_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0)
    return parsed


# --- S1: who may see and change what ---------------------------------------------------------


def test_s1_permissions_isolation_and_private_headers(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()
    base = endpoints(pid, mid)
    target = make_target(member, pid, mid, [])
    attempt = make_attempt(member, pid, mid, target["id"], 1)
    assert attempt.status_code == 201, attempt.text
    comment = make_comment(member, pid, mid, target["id"], "Please clarify.")
    assert comment.status_code == 201, comment.text
    other = owner.new_project("Other")["id"]

    for path in (
        base,
        f"{base}/{target['id']}/attempts",
        f"{base}/{target['id']}/review-comments",
        f"{base}/{target['id']}/response-letter",
    ):
        listed = viewer.client.get(path)
        assert listed.status_code == 200, listed.text
        assert listed.headers["cache-control"] == "private, no-store"
        assert outsider.client.get(path).status_code == 404

    body = {
        "venue": "ICML 2031",
        "deadline_at": "2031-01-01T00:00:00Z",
        "timezone": "UTC",
        "requirements": [],
    }
    assert viewer.client.post(base, json=body).status_code == 403
    assert (
        viewer.client.patch(
            f"{base}/{target['id']}", json={"expected_version": 1}
        ).status_code
        == 403
    )
    assert viewer.client.post(
        f"{base}/{target['id']}/attempts", json={"manuscript_version_no": 1}
    ).status_code == 403
    assert viewer.client.post(
        comments_path(pid, mid, target["id"]), json={"body": "x", "severity": "minor"}
    ).status_code == 403
    assert outsider.client.post(base, json=body).status_code == 404

    assert member.client.get(base).status_code == 200
    assert member.client.get(f"{base}/{target['id']}/attempts").status_code == 200

    # The same target path under another project never reveals the manuscript.
    assert owner.client.get(endpoints(other, mid)).status_code == 404
    assert owner.client.get(
        f"{endpoints(other, saved['manuscript_id'])}/{target['id']}/attempts"
    ).status_code == 404


def test_s1_archived_projects_are_read_only(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, [])
    comment = make_comment(owner, pid, mid, target["id"], "Needs a baseline.").json()
    archive(owner, pid)

    assert owner.client.get(endpoints(pid, mid)).status_code == 200
    assert owner.client.get(
        comments_path(pid, mid, target["id"])
    ).headers["cache-control"] == "private, no-store"
    assert owner.client.post(
        endpoints(pid, mid),
        json={
            "venue": "x",
            "deadline_at": "2030-01-01T00:00:00Z",
            "timezone": "UTC",
            "requirements": [],
        },
    ).status_code == 409
    assert owner.client.patch(
        f"{endpoints(pid, mid)}/{target['id']}", json={"expected_version": 1}
    ).status_code == 409
    assert make_attempt(owner, pid, mid, target["id"], 1).status_code == 409
    assert make_comment(owner, pid, mid, target["id"], "x").status_code == 409
    assert owner.client.patch(
        f"{comments_path(pid, mid, target['id'])}/{comment['id']}",
        json={"expected_version": 1, "status": "rejected", "reject_reason": "out of scope"},
    ).status_code == 409


# --- S2: targets and human-entered requirements ----------------------------------------------


def test_s2_target_validation_and_utc_deadline(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    item = make_target(owner, pid, mid, SATISFIED)
    assert item["requirements"] == SATISFIED
    assert assert_utc(item["deadline_at"]) == datetime(2030, 6, 1, 1, 30, tzinfo=UTC)
    assert assert_utc(item["created_at"]).tzinfo == UTC
    assert item["attempt_count"] == 0 and item["editable"] is True

    common = {
        "deadline_at": "2030-06-01T09:30:00+08:00",
        "timezone": "Asia/Shanghai",
        "requirements": [],
    }
    for payload in (
        {**common, "venue": ""},
        {**common, "venue": "x" * 201},
        {**common, "venue": "ok", "deadline_at": "2030-06-01T09:30:00"},
        {**common, "venue": "ok", "timezone": "Not/AZone"},
        {**common, "venue": "ok", "unknown": True},
        {
            **common,
            "venue": "ok",
            "requirements": [{"key": "w", "kind": "word_limit", "label": "words"}],
        },
        {
            **common,
            "venue": "ok",
            "requirements": [
                {"key": "w", "kind": "word_limit", "label": "a", "limit": 1},
                {"key": "w", "kind": "word_limit", "label": "b", "limit": 2},
            ],
        },
        {
            **common,
            "venue": "ok",
            "requirements": [
                {"key": f"r{i}", "kind": "min_references", "label": "refs", "minimum": 1}
                for i in range(101)
            ],
        },
    ):
        response = owner.client.post(endpoints(pid, mid), json=payload)
        assert response.status_code == 422, response.text

    stale = owner.client.patch(
        f"{endpoints(pid, mid)}/{item['id']}",
        json={"expected_version": 99, "venue": "renamed"},
    )
    assert stale.status_code == 409
    updated = owner.client.patch(
        f"{endpoints(pid, mid)}/{item['id']}",
        json={"expected_version": 1, "status": "submitted"},
    )
    assert updated.status_code == 200 and updated.json()["version"] == 2
    assert updated.json()["status"] == "submitted"


# --- S3: deterministic checklist -------------------------------------------------------------


def test_s3_checklist_is_deterministic_and_never_guesses(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, SATISFIED)

    first = make_attempt(owner, pid, mid, target["id"], 1)
    second = make_attempt(owner, pid, mid, target["id"], 1)
    assert first.status_code == second.status_code == 201
    one, two = first.json(), second.json()
    assert one["checklist"] == two["checklist"]
    assert (one["satisfied"], one["missing"], one["not_checkable"], one["ready"]) == (5, 0, 1, True)
    by_key = {item["key"]: item for item in one["checklist"]}
    assert by_key["words"]["observed"] > 0 and by_key["words"]["status"] == "satisfied"
    assert by_key["sections"]["status"] == "satisfied"
    assert by_key["refs"]["observed"] == 1
    assert by_key["figs"]["observed"] == 1
    assert by_key["anon"]["status"] == "satisfied"
    assert by_key["pages"]["status"] == "not_checkable"
    assert by_key["pages"]["observed"] is None
    assert "没有分页信息" in by_key["pages"]["note"]

    failing = make_target(owner, pid, mid, MISSING, venue="Workshop")
    bad = make_attempt(owner, pid, mid, failing["id"], 1).json()
    result = {item["key"]: item["status"] for item in bad["checklist"]}
    assert result == {
        "words": "missing",
        "pages": "not_checkable",
        "sections": "missing",
        "refs": "missing",
        "figs": "missing",
        "anon": "missing",
    }
    assert (bad["satisfied"], bad["missing"], bad["not_checkable"], bad["ready"]) == (
        0,
        5,
        1,
        False,
    )


# --- S4: attempts are frozen and version-bound -----------------------------------------------


def test_s4_attempts_bind_the_version_and_transition_once(owner: Account):
    project, base, saved, block_id = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, SATISFIED)
    original = make_attempt(owner, pid, mid, target["id"], 1).json()

    append_version(owner, base, 1, block_id, "# Results\nWe report different gains.")
    listed = owner.client.get(
        f"{endpoints(pid, mid)}/{target['id']}/attempts"
    ).json()["items"]
    [unchanged] = listed
    assert unchanged["id"] == original["id"]
    assert unchanged["manuscript_version_no"] == 1
    assert unchanged["checklist"] == original["checklist"]

    newer = make_attempt(owner, pid, mid, target["id"], 2).json()
    assert newer["manuscript_version_no"] == 2

    url = f"{endpoints(pid, mid)}/{target['id']}/attempts/{original['id']}"
    submitted = owner.client.patch(url, json={"status": "submitted"})
    assert submitted.status_code == 200 and submitted.json()["status"] == "submitted"
    assert owner.client.patch(url, json={"status": "withdrawn"}).status_code == 409
    assert owner.client.patch(
        url, json={"status": "accepted"}
    ).status_code == 422


# --- S5: verbatim comment mapping ------------------------------------------------------------


def test_s5_mapping_requires_unique_verbatim_evidence(owner: Account):
    project, base, saved, block_id = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, [])
    comment = make_comment(owner, pid, mid, target["id"], "Add an ablation.").json()
    url = f"{comments_path(pid, mid, target['id'])}/{comment['id']}"

    missing = owner.client.patch(
        url,
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "manuscript",
                "version_no": 1,
                "field": "draft",
                "quote": "This text is absent.",
            },
        },
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "submission_evidence_mismatch"

    ambiguous = owner.client.patch(
        url,
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "manuscript",
                "version_no": 1,
                "field": "draft",
                "quote": "e",
            },
        },
    )
    assert ambiguous.status_code == 422
    assert ambiguous.json()["error"]["code"] == "submission_evidence_ambiguous"

    no_version = owner.client.patch(
        url,
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "manuscript",
                "version_no": 99,
                "field": "draft",
                "quote": "We add an ablation.",
            },
        },
    )
    assert no_version.status_code == 404

    assert owner.client.patch(
        url, json={"expected_version": 1, "status": "addressed"}
    ).json()["error"]["code"] == "submission_mapping_required"

    mapped = owner.client.patch(
        url,
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "manuscript",
                "version_no": 1,
                "field": "draft",
                "quote": "We add an ablation.",
            },
        },
    )
    assert mapped.status_code == 200, mapped.text
    evidence = mapped.json()["mapping"]
    assert evidence["quote"] == "We add an ablation."
    assert evidence["start"] is not None and evidence["end"] == evidence["start"] + len(
        "We add an ablation."
    )
    assert evidence["section"] == "Results"
    assert evidence["start_paragraph"] == 2 and evidence["end_paragraph"] == 2
    assert evidence["stale"] is False

    # Experiment evidence is accepted only from this project's run and verbatim records.
    run = owner.client.post(
        f"/api/v1/projects/{pid}/experiment-runs",
        json={
            "title": "Ablation run",
            "commit": "a" * 40,
            "dataset_version": "v1",
            "environment": "Python",
            "seed": 0,
            "result": "accuracy improved",
            "outcome": "completed",
            "metrics": [{"name": "accuracy", "unit": "%", "value": 91.0}],
        },
    )
    assert run.status_code == 201, run.text
    second = make_comment(owner, pid, mid, target["id"], "Report the metric.").json()
    second_url = f"{comments_path(pid, mid, target['id'])}/{second['id']}"
    experiment = owner.client.patch(
        second_url,
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "experiment",
                "experiment_run_id": run.json()["id"],
                "quote": "91.0",
            },
        },
    )
    assert experiment.status_code == 200, experiment.text
    assert experiment.json()["mapping"]["experiment_title"] == "Ablation run"
    assert experiment.json()["mapping"]["experiment_run_id"] == run.json()["id"]

    bad_run = owner.client.patch(
        second_url,
        json={
            "expected_version": 2,
            "mapping": {
                "evidence_kind": "experiment",
                "experiment_run_id": run.json()["id"],
                "quote": "not in the record",
            },
        },
    )
    assert bad_run.status_code == 422


# --- S6: model suggestions are candidates only -----------------------------------------------


def test_s6_ai_suggestions_drop_invalid_quotes_and_are_labelled(owner: Account, model_api):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, [])
    comment = make_comment(owner, pid, mid, target["id"], "Explain the gains.").json()
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "suggestions": [
                        {"field": "draft", "quote": "We report gains."},
                        {"field": "draft", "quote": "Not in this manuscript."},
                        {"field": "draft", "quote": "We report gains."},
                    ]
                }
            ),
            input_tokens=50,
            output_tokens=10,
        )
    )
    response = owner.client.post(
        f"{comments_path(pid, mid, target['id'])}/{comment['id']}/suggestion",
        json={"version_no": 1},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["label"] == "AI 建议"
    assert data["dropped"] == 2
    assert data["version_no"] == 1
    [suggestion] = data["suggestions"]
    assert suggestion["quote"] == "We report gains."
    assert suggestion["field"] == "draft"
    assert suggestion["start_paragraph"] == 1
    assert data["model"] == "claude-sonnet-5-5"

    # The suggestion is not persisted; the comment still has no mapping.
    listed = owner.client.get(comments_path(pid, mid, target["id"])).json()["items"]
    assert listed[0]["mapping"] is None
    assert [row["kind"] for row in calls()] == ["translate"]


def calls() -> list[dict]:
    with get_engine().begin() as conn:
        rows = conn.execute(
            text("SELECT kind, status FROM model_calls ORDER BY created_at")
        ).mappings().all()
    return [dict(row) for row in rows]


# --- S7: response letter assembly ------------------------------------------------------------


def test_s7_response_letter_uses_mappings_and_never_fakes_acceptance(owner: Account):
    project, base, saved, block_id = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, [])
    first = make_comment(owner, pid, mid, target["id"], "Add the ablation results.").json()
    second = make_comment(
        owner, pid, mid, target["id"], "The scope is wrong.", severity="critical"
    ).json()
    open_comment = make_comment(
        owner, pid, mid, target["id"], "Please clarify the baseline choice."
    ).json()

    append_version(
        owner,
        base,
        1,
        block_id,
        "# Results\nWe report gains.\nWe add an ablation on the full dataset.",
    )
    mapped = owner.client.patch(
        f"{comments_path(pid, mid, target['id'])}/{first['id']}",
        json={
            "expected_version": 1,
            "mapping": {
                "evidence_kind": "manuscript",
                "version_no": 2,
                "field": "draft",
                "quote": "We add an ablation on the full dataset.",
            },
            "status": "addressed",
        },
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["mapping"]["stale"] is False
    assert mapped.json()["mapping_origin"] == "manual"

    rejected = owner.client.patch(
        f"{comments_path(pid, mid, target['id'])}/{second['id']}",
        json={
            "expected_version": 1,
            "status": "rejected",
            "reject_reason": "The venue scope excludes this study.",
        },
    )
    assert rejected.status_code == 200, rejected.text

    no_reason = owner.client.patch(
        f"{comments_path(pid, mid, target['id'])}/{open_comment['id']}",
        json={"expected_version": 1, "status": "rejected"},
    )
    assert no_reason.status_code == 422
    assert no_reason.json()["error"]["code"] == "submission_reject_reason_required"

    letter = owner.client.get(
        f"{endpoints(pid, mid)}/{target['id']}/response-letter"
    )
    assert letter.status_code == 200
    assert letter.headers["cache-control"] == "private, no-store"
    data = letter.json()
    assert (data["addressed"], data["rejected"], data["pending"]) == (1, 1, 1)
    assert [item["comment_id"] for item in data["items"]] == [second["id"], first["id"]]
    assert data["items"][1]["diff_reference"] == "v1→v2"
    markdown = data["markdown"]
    assert "Add the ablation results." in markdown
    assert "We add an ablation on the full dataset." in markdown
    assert "v1→v2" in markdown
    assert "The venue scope excludes this study." in markdown
    assert "Please clarify the baseline choice." not in markdown
    assert "已录用" not in markdown and "accepted" not in markdown.lower()

    exported = owner.client.get(
        f"{endpoints(pid, mid)}/{target['id']}/response-letter?format=markdown"
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/markdown")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.headers["cache-control"] == "private, no-store"
    assert "Add the ablation results." in exported.text
    assert "We add an ablation on the full dataset." in exported.text
    assert "v1→v2" in exported.text
    assert "已录用" not in exported.text


# --- S8: bounds, UTC and archived reads ------------------------------------------------------


def test_s8_bounds_and_utc(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    target = make_target(owner, pid, mid, [])
    attempt = make_attempt(owner, pid, mid, target["id"], 1).json()
    assert_utc(attempt["created_at"])
    assert_utc(attempt["updated_at"])
    assert assert_utc(target["deadline_at"]) == datetime(2030, 6, 1, 1, 30, tzinfo=UTC)

    with get_engine().begin() as conn:
        for _ in range(200):
            conn.execute(
                text(
                    "INSERT INTO review_comments (id, project_id, target_id, body, severity, "
                    "status, reject_reason, mapping, mapping_origin, version, created_by, "
                    "created_at, updated_at) VALUES (gen_random_uuid(), :p, :t, 'filler', "
                    "'minor', 'open', NULL, NULL, 'manual', 1, :u, now(), now())"
                ),
                {"p": pid, "t": target["id"], "u": owner.user["id"]},
            )
    limited = make_comment(owner, pid, mid, target["id"], "the 201st")
    assert limited.status_code == 409
    assert limited.json()["error"]["code"] == "submission_comment_limit"

    too_many = owner.client.post(
        endpoints(pid, mid),
        json={
            "venue": "Too many requirements",
            "deadline_at": "2030-06-01T09:30:00+08:00",
            "timezone": "Asia/Shanghai",
            "requirements": [
                {"key": f"r{i}", "kind": "min_references", "label": "refs", "minimum": 1}
                for i in range(101)
            ],
        },
    )
    assert too_many.status_code == 422


def test_target_listing_pages_with_a_true_total(owner: Account):
    project, _, saved, _ = save_manuscript(owner)
    pid, mid = project["id"], saved["manuscript_id"]
    for index in range(3):
        make_target(owner, pid, mid, SATISFIED, venue=f"Venue {index}")

    everything = owner.client.get(endpoints(pid, mid)).json()
    assert everything["total"] == 3 and len(everything["items"]) == 3
    expected = {item["id"] for item in everything["items"]}

    seen: set[str] = set()
    for offset in range(3):
        page = owner.client.get(endpoints(pid, mid), params={"limit": 1, "offset": offset})
        assert page.status_code == 200, page.text
        body = page.json()
        # The total covers every target, not just this one-row page.
        assert body["total"] == 3 and len(body["items"]) == 1
        seen.add(body["items"][0]["id"])
    assert seen == expected

    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert owner.client.get(endpoints(pid, mid), params=params).status_code == 422
