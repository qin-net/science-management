"""Meeting proposals and answer diagnosis (MEET-10, MEET-13). Real PostgreSQL and the local fake
language model; no test reaches the real API."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.api.meeting_intelligence import PRIVATE
from researchos.db import get_engine
from researchos.meeting_intelligence import (
    DIAGNOSIS_PROMPT_VERSION,
    DIMENSION_LABELS,
    DISCLAIMER,
    EXTRACTION_PROMPT_VERSION,
    RUBRIC_VERSION,
    TRANSCRIPT_MAX_CHARS,
)
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply

TRANSCRIPT = (
    "导师：建议本周先固定数据划分，再补一组消融实验。\n"
    "任务：小王在下周五前整理数据集 v2，并跑一次基线。\n"
    "决定：我们采用统一的随机种子 42。\n"
    "问题：是否需要加入外部对照数据集？"
)

QA_TRANSCRIPT = (
    "问：你的方法在哪些数据集上验证过？\n"
    "答：我们只在自建数据集上做了实验，没有与公开基准比较。"
)


def meeting_url(project_id: str, meeting_id: str, suffix: str) -> str:
    return f"/api/v1/projects/{project_id}/meetings/{meeting_id}/{suffix}"


def make_meeting(account: Account, project_id: str, title: str = "组会") -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={
            "title": title,
            "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def extract(account: Account, project_id: str, meeting_id: str, transcript: str):
    return account.client.post(
        meeting_url(project_id, meeting_id, "extract"), json={"transcript": transcript}
    )


def diagnose(account: Account, project_id: str, meeting_id: str, **body):
    return account.client.post(meeting_url(project_id, meeting_id, "diagnose"), json=body)


def reply_extract(model_api, *, suggestions=None, tasks=None, decisions=None, questions=None, **kw):
    payload = {
        "advisor_suggestions": suggestions or [],
        "experiment_tasks": tasks or [],
        "research_decisions": decisions or [],
        "open_questions": questions or [],
    }
    model_api.queue_reply(message_reply(text=json.dumps(payload), **kw))


def item(text: str, quote: str) -> dict:
    return {"text": text, "quote": quote}


def task(text: str, quote: str, owner: str = "", due: str = "") -> dict:
    return {"text": text, "quote": quote, "owner": owner, "due": due}


def reply_diagnose(model_api, findings: list[dict], **kw):
    model_api.queue_reply(message_reply(text=json.dumps({"findings": findings}), **kw))


def finding(
    dimension: str = "missing_comparison",
    severity: str = "high",
    quote: str = "没有与公开基准比较",
    rationale: str = "回答只报告了自建数据上的结果。",
    suggestion: str = "",
    experiment_ids: list[str] | None = None,
    dataset_ids: list[str] | None = None,
) -> dict:
    return {
        "dimension": dimension,
        "severity": severity,
        "rationale": rationale,
        "quote": quote,
        "suggestion": suggestion,
        "experiment_ids": experiment_ids or [],
        "dataset_ids": dataset_ids or [],
    }


def count(table: str) -> int:
    with get_engine().connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def code(response) -> str:
    return response.json()["error"]["code"]


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    done = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


def make_dataset(account: Account, project_id: str) -> str:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-input-versions",
        json={"kind": "dataset", "name": "Leaf images", "version": "v2", "source": "local"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def make_run(account: Account, project_id: str, dataset_id: str) -> str:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": "Baseline run",
            "commit": "a" * 40,
            "dataset_input_id": dataset_id,
            "environment": "Python 3.12",
            "seed": 42,
            "result": "0.81 accuracy",
            "outcome": "completed",
            "metrics": [{"name": "accuracy", "unit": "", "value": 0.81}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --- MEET-10 -----------------------------------------------------------------------------------


def test_m10_permissions_isolation_and_missing_meeting(owner: Account, model_api):
    project = owner.new_project()
    other = owner.new_project("Other")
    meeting = make_meeting(owner, project["id"])
    foreign_meeting = make_meeting(owner, other["id"])
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    assert extract(viewer, project["id"], meeting["id"], TRANSCRIPT).status_code == 403
    assert extract(outsider, project["id"], meeting["id"], TRANSCRIPT).status_code == 404
    assert extract(owner, project["id"], str(uuid.uuid4()), TRANSCRIPT).status_code == 404
    refused = extract(owner, project["id"], foreign_meeting["id"], TRANSCRIPT)
    assert refused.status_code == 404 and code(refused) == "not_found"
    assert model_api.calls == [] and count("tasks") == 0 and count("decisions") == 0

    reply_extract(model_api, suggestions=[item("先固定数据划分", "建议本周先固定数据划分")])
    response = extract(member, project["id"], meeting["id"], TRANSCRIPT)
    assert response.status_code == 200, response.text


def test_m10_quote_validation_and_owner_due_non_invention(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    reply_extract(
        model_api,
        suggestions=[
            item("先固定数据划分", "建议本周先固定数据划分"),
            item("没有出处的建议", "记录里没有这句话"),
        ],
        tasks=[
            task(
                "整理数据集 v2 并跑基线",
                "小王在下周五前整理数据集 v2",
                owner="小王",
                due="下周五",
            ),
            task(
                "补一组消融实验",
                "再补一组消融实验",
                owner="小李",  # never stated
                due="2030-01-01",  # never stated
            ),
        ],
        decisions=[item("统一随机种子 42", "我们采用统一的随机种子 42")],
        questions=[item("是否加入外部对照", "是否需要加入外部对照数据集")],
    )
    response = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["meeting_id"] == meeting["id"] and body["project_id"] == project["id"]
    assert body["prompt_version"] == EXTRACTION_PROMPT_VERSION
    assert body["dropped_unsupported"] == 1  # only the suggestion whose quote is not there
    assert body["dropped_owner"] == 1 and body["dropped_due"] == 1
    kinds = [entry["kind"] for entry in body["items"]]
    assert kinds == [
        "advisor_suggestion",
        "experiment_task",
        "experiment_task",
        "research_decision",
        "open_question",
    ]

    tasks = [entry for entry in body["items"] if entry["kind"] == "experiment_task"]
    first_task, second_task = tasks
    assert first_task["owner"] == "小王" and first_task["due"] == "下周五"
    assert first_task["needs_confirmation"] is False
    assert first_task["quote"] == "小王在下周五前整理数据集 v2"
    assert first_task["proposal_id"] and len(first_task["proposal_id"]) == 16
    # The unstated owner and due are cleared, and the item asks for confirmation.
    assert second_task["owner"] is None and second_task["due"] is None
    assert second_task["needs_confirmation"] is True

    # Only the stated quote survives; nothing was written.
    assert count("tasks") == 0 and count("decisions") == 0
    assert "舍弃" in body["warnings"][0] and "待确认" in "".join(body["warnings"])
    assert response.headers["Cache-Control"] == PRIVATE
    assert body["generated_at"].endswith("Z") or "+00:00" in body["generated_at"]


def test_m10_unstated_owner_and_due_are_null_and_need_confirmation(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    reply_extract(
        model_api,
        tasks=[task("补一组消融实验", "再补一组消融实验")],
    )
    body = extract(owner, project["id"], meeting["id"], TRANSCRIPT).json()
    entry = body["items"][0]
    assert entry["owner"] is None and entry["due"] is None
    assert entry["needs_confirmation"] is True
    assert body["dropped_owner"] == 0 and body["dropped_due"] == 0


def test_m10_proposal_ids_are_stable_across_runs(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    payload = task("补一组消融实验", "再补一组消融实验", owner="小王")
    reply_extract(model_api, tasks=[payload])
    first = extract(owner, project["id"], meeting["id"], TRANSCRIPT).json()
    reply_extract(model_api, tasks=[payload])
    second = extract(owner, project["id"], meeting["id"], TRANSCRIPT).json()
    assert first["items"][0]["proposal_id"] == second["items"][0]["proposal_id"]


def test_m10_apply_uses_existing_endpoints_and_keeps_their_rules(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    reply_extract(
        model_api,
        tasks=[task("整理数据集 v2 并跑基线", "小王在下周五前整理数据集 v2", owner="小王")],
        decisions=[item("统一随机种子 42", "我们采用统一的随机种子 42")],
    )
    body = extract(owner, project["id"], meeting["id"], TRANSCRIPT).json()
    assert count("tasks") == 0 and count("decisions") == 0

    task_proposal = next(entry for entry in body["items"] if entry["kind"] == "experiment_task")
    decision = next(entry for entry in body["items"] if entry["kind"] == "research_decision")

    due = (datetime.now(UTC) + timedelta(days=7)).date().isoformat()
    created = owner.client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json={
            "title": task_proposal["text"][:200],
            "description": "组会记录原文：" + task_proposal["quote"],
            "assignee_id": owner.user["id"],
            "due_date": due,
            "origin": "ai_draft",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["origin"] == "ai_draft"

    decision_response = owner.client.post(
        f"/api/v1/projects/{project['id']}/decisions",
        json={
            "title": decision["text"][:200],
            "decision": decision["text"],
            "rationale": "组会记录原文：" + decision["quote"],
        },
    )
    assert decision_response.status_code == 201, decision_response.text

    # A viewer may not apply, and an archived project refuses both apply flows with 409.
    viewer = add_member(owner, "viewer")
    refused = viewer.client.post(
        f"/api/v1/projects/{project['id']}/tasks", json={"title": "x"}
    )
    assert refused.status_code == 403
    archive(owner, project["id"])
    for response in (
        owner.client.post(f"/api/v1/projects/{project['id']}/tasks", json={"title": "x"}),
        owner.client.post(
            f"/api/v1/projects/{project['id']}/decisions",
            json={"title": "x", "decision": "y"},
        ),
    ):
        assert response.status_code == 409 and code(response) == "project_archived"


def test_m10_an_archived_project_can_still_be_analysed(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    archive(owner, project["id"])
    reply_extract(model_api, suggestions=[item("先固定数据划分", "建议本周先固定数据划分")])
    response = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert response.status_code == 200, response.text


def test_m10_bounds_and_errors(owner: Account, model_api, settings):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    url = meeting_url(project["id"], meeting["id"], "extract")

    for bad in (
        {"transcript": ""},
        {"transcript": "   "},
        {"transcript": "x" * (TRANSCRIPT_MAX_CHARS + 1)},
        {},
    ):
        response = owner.client.post(url, json=bad)
        assert response.status_code == 422, response.text

    settings.set(anthropic_api_key="")
    missing = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert missing.status_code == 503 and code(missing) == "model_not_configured"
    assert model_api.calls == []

    settings.set(anthropic_api_key="test-key")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    upstream = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert upstream.status_code == 502 and code(upstream) == "model_unavailable"

    model_api.queue_reply(message_reply(text="not json"))
    malformed = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert malformed.status_code == 502 and code(malformed) == "model_bad_output"

    model_api.queue_reply(
        message_reply(text=json.dumps({"advisor_suggestions": "wrong"}), stop_reason="max_tokens")
    )
    cut = extract(owner, project["id"], meeting["id"], TRANSCRIPT)
    assert cut.status_code == 502 and code(cut) == "model_bad_output"


# --- MEET-13 -----------------------------------------------------------------------------------


def test_m13_rubric_evidence_and_ai_label(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    dataset_id = make_dataset(owner, project["id"])
    run_id = make_run(owner, project["id"], dataset_id)
    unknown = str(uuid.uuid4())

    reply_diagnose(
        model_api,
        [
            finding(
                dimension="missing_comparison",
                quote="没有与公开基准比较",
                suggestion="在公开基准上复现一次并报告同一数据划分，可复用现有数据集与运行记录。",
                experiment_ids=[run_id, unknown],
                dataset_ids=[dataset_id],
            ),
            finding(
                dimension="completeness",
                severity="medium",
                quote="只在自建数据集上",
                rationale="回答没有说明数据规模与划分。",
            ),
            finding(dimension="weak_argument", quote="这句话不在问答文本里"),
        ],
    )
    response = diagnose(owner, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["meeting_id"] == meeting["id"] and body["project_id"] == project["id"]
    assert body["ai_simulated"] is True
    assert body["disclaimer"] == DISCLAIMER and "AI 模拟" in body["disclaimer"]
    assert "不代表任何真实导师" in body["disclaimer"]
    assert body["rubric_version"] == RUBRIC_VERSION
    assert body["prompt_version"] == DIAGNOSIS_PROMPT_VERSION
    assert body["dropped_unsupported"] == 1
    assert body["dropped_references"] == 1
    assert [entry["dimension"] for entry in body["findings"]] == [
        "missing_comparison",
        "completeness",
    ]
    comparison = body["findings"][0]
    assert comparison["dimension_label"] == "缺失对照/证据"
    assert comparison["severity"] == "high"
    assert comparison["quote"] == "没有与公开基准比较"
    assert comparison["experiment_ids"] == [run_id]
    assert comparison["dataset_ids"] == [dataset_id]
    assert set(body["findings_by_dimension"]) == set(DIMENSION_LABELS)
    assert "score" not in body and "评分" not in json.dumps(body, ensure_ascii=False)
    assert count("tasks") == 0 and count("decisions") == 0
    assert response.headers["Cache-Control"] == PRIVATE
    assert body["generated_at"].endswith("Z") or "+00:00" in body["generated_at"]

    # The prompt showed the real experiment and dataset ids, and asked for no scores.
    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert run_id in prompt and dataset_id in prompt
    system = model_api.calls[0].body["system"]
    assert "Do not give numeric scores" in system


def test_m13_structured_qa_pairs(owner: Account, model_api):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    reply_diagnose(
        model_api,
        [finding(quote="没有与公开基准比较")],
    )
    response = diagnose(
        owner,
        project["id"],
        meeting["id"],
        qa_pairs=[
            {
                "question": "你的方法在哪些数据集上验证过？",
                "answer": "我们只做了自建数据，没有与公开基准比较。",
            },
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["findings"][0]["quote"] == "没有与公开基准比较"
    assert body["findings_by_dimension"]["missing_comparison"] == 1
    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert "<qa>" in prompt and "<pair n=\"1\">" in prompt

    # A quote that only exists by joining the question and answer is not evidence from either.
    reply_diagnose(model_api, [finding(quote="beta\ngamma")])
    spanning = diagnose(
        owner,
        project["id"],
        meeting["id"],
        qa_pairs=[{"question": "alpha beta", "answer": "gamma delta"}],
    )
    assert spanning.status_code == 200, spanning.text
    assert spanning.json()["findings"] == []
    assert spanning.json()["dropped_unsupported"] == 1

    for bad in (
        {"transcript": QA_TRANSCRIPT, "qa_pairs": [{"question": "q", "answer": "a"}]},
        {},
        {"qa_pairs": []},
        {  # over the 40000-char bound: 10k + 20k + 10k + 1
            "qa_pairs": [
                {"question": "q" * 10_000, "answer": "a" * 20_000},
                {"question": "q" * 10_000, "answer": "a"},
            ]
        },
    ):
        assert diagnose(owner, project["id"], meeting["id"], **bad).status_code == 422


def test_m13_permissions_archived_and_isolation(owner: Account, model_api):
    project = owner.new_project()
    other = owner.new_project("Other")
    meeting = make_meeting(owner, project["id"])
    foreign_meeting = make_meeting(owner, other["id"])
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    viewer_diag = diagnose(viewer, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert viewer_diag.status_code == 403
    outsider_diag = diagnose(outsider, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert outsider_diag.status_code == 404
    assert (
        diagnose(owner, project["id"], foreign_meeting["id"], transcript=QA_TRANSCRIPT).status_code
        == 404
    )
    assert model_api.calls == []

    reply_diagnose(model_api, [finding()])
    member_diag = diagnose(member, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert member_diag.status_code == 200

    archive(owner, project["id"])
    reply_diagnose(model_api, [finding()])
    owner_diag = diagnose(owner, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert owner_diag.status_code == 200


def test_m13_bounds_and_errors(owner: Account, model_api, settings):
    project = owner.new_project()
    meeting = make_meeting(owner, project["id"])
    too_long = "x" * (TRANSCRIPT_MAX_CHARS + 1)
    assert diagnose(owner, project["id"], meeting["id"], transcript=too_long).status_code == 422
    assert diagnose(owner, project["id"], meeting["id"], transcript="   ").status_code == 422

    settings.set(anthropic_api_key="")
    missing = diagnose(owner, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert missing.status_code == 503 and code(missing) == "model_not_configured"
    assert model_api.calls == []

    settings.set(anthropic_api_key="test-key")
    model_api.queue_reply(ModelReply(529, {"type": "error"}, headers={"retry-after": "7"}))
    busy = diagnose(owner, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert busy.status_code == 503 and code(busy) == "model_busy"
    assert busy.json()["error"]["details"]["retry_after"] == 7

    model_api.queue_reply(message_reply(text=json.dumps({"findings": [{"dimension": "nope"}]})))
    malformed = diagnose(owner, project["id"], meeting["id"], transcript=QA_TRANSCRIPT)
    assert malformed.status_code == 502 and code(malformed) == "model_bad_output"
