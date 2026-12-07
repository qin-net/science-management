"""BRAIN-11..14: deterministic checks plus server-verified cross-paper candidates.

The language model is the local fake. Every candidate quote is checked against a real parsed
block, and nothing is stored: these tests read the same API twice to prove the result is
recomputed from saved versions and immutable run records.
"""

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import text

from researchos.api import conflicts as conflicts_api
from researchos.db import get_engine
from researchos.models import Paper
from tests.conftest import add_member
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import parsed_paper


def make_question(owner, project_id: str) -> str:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Does the result hold?"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def save_manuscript(owner, project_id: str, question_id: str, draft: str, citations=None, **extra):
    payload = {
        "title": "结果章节",
        "outline": "大纲",
        "draft": draft,
        "citations": citations or [],
        "expected_version": extra.pop("expected_version", 0),
        **extra,
    }
    response = owner.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def record_run(owner, project_id: str, *, title: str, metrics: list[dict], **overrides):
    body = {
        "title": title,
        "commit": "a" * 40,
        "dataset_version": "eval-v1",
        "environment": "CPU · Python 3.12",
        "seed": 0,
        "parameters": "batch=4",
        "result": "observed",
        "outcome": "completed",
        "metrics": metrics,
        **overrides,
    }
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs", json=body
    )
    assert response.status_code == 201, response.text
    return response.json()


def conflicts(account, project_id: str, **params):
    return account.client.get(f"/api/v1/projects/{project_id}/conflicts", params=params)


def by_type(report: dict) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for item in report["findings"]:
        grouped.setdefault(item["type"], []).append(item)
    return grouped


def candidates(account, project_id: str, paper_ids: list[str]):
    return account.client.post(
        f"/api/v1/projects/{project_id}/conflict-candidates",
        json={"paper_ids": paper_ids},
    )


# --- BRAIN-13: manuscript numbers against recorded runs --------------------------------------


def test_numeric_claims_report_match_mismatch_and_unverifiable_with_locations(owner, outsider):
    project = owner.new_project()["id"]
    question = make_question(owner, project)
    viewer = add_member(owner, "viewer")
    match_run = record_run(
        owner,
        project,
        title="Match run",
        metrics=[
            {"name": "Accuracy", "unit": "%", "value": 87.5},
            {"name": "F1", "unit": "", "value": 0.8},
            {"name": "n", "unit": "", "value": 1000},
        ],
    )
    record_run(
        owner,
        project,
        title="Failed recall run",
        outcome="failed",
        metrics=[{"name": "召回率", "unit": "%", "value": 55.0}],
    )
    save_manuscript(
        owner,
        project,
        question,
        "Accuracy 87.5% and F1 0.9.\n样本数 1000。\n召回率 55%。\n表 2 汇总结果。",
    )

    response = conflicts(viewer, project)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    generated = datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00"))
    assert generated.tzinfo == UTC
    assert body["bounds"] == {
        "max_papers": 10,
        "max_claims": 200,
        "max_findings": 50,
        "max_runs": 200,
    }

    numeric = {
        (item["claim"]["metric_name"], item["status"]): item
        for item in by_type(body).get("numeric_claim", [])
    }
    matched = numeric[("Accuracy", "match")]
    assert matched["severity"] == "info"
    assert matched["claim"]["value"] == 87.5
    assert matched["claim"]["metric_unit"] == "%"
    assert matched["location"]["section"] == "draft"
    assert matched["location"]["char_start"] == 0
    assert "Accuracy 87.5%" in matched["location"]["sentence"]
    assert matched["recorded"][0]["value"] == 87.5
    assert str(match_run["id"]) in matched["source_ids"]

    mismatch = numeric[("F1", "mismatch")]
    assert mismatch["severity"] == "high"
    assert mismatch["claim"]["value"] == 0.9
    assert mismatch["recorded"][0]["value"] == 0.8
    assert mismatch["reasons"] == ["value_mismatch"]

    sample = numeric[("n", "match")]
    assert sample["claim"]["kind"] == "sample_size"

    recall = numeric[("召回率", "unverifiable")]
    assert recall["recorded"] == []
    assert recall["source_ids"]
    assert recall["reasons"] == ["no_completed_run"]
    assert recall["claim"]["value"] == 55.0

    table = by_type(body)["table_reference"][0]
    assert table["status"] == "unverifiable"
    assert table["claim"]["value"] == 2.0
    assert table["reasons"] == ["no_table_or_figure_source"]
    assert body["claims_extracted"] >= 4

    assert outsider.client.get(f"/api/v1/projects/{project}/conflicts").status_code == 404


def test_manuscript_version_binding_recomputes_the_current_version(owner):
    project = owner.new_project()["id"]
    question = make_question(owner, project)
    record_run(
        owner,
        project,
        title="Accuracy run",
        metrics=[{"name": "accuracy", "unit": "%", "value": 90.0}],
    )
    first = save_manuscript(owner, project, question, "accuracy 80%")
    report = conflicts(owner, project).json()
    assert report["manuscripts"][0]["version_no"] == 1
    finding = by_type(report)["numeric_claim"][0]
    assert finding["status"] == "mismatch"
    assert str(finding["manuscript"]["version_id"]) == str(first["id"])

    second = save_manuscript(
        owner, project, question, "accuracy 90%", expected_version=1
    )
    report = conflicts(owner, project).json()
    assert report["manuscripts"][0]["version_no"] == 2
    finding = by_type(report)["numeric_claim"][0]
    assert finding["status"] == "match"
    assert str(finding["manuscript"]["version_id"]) == str(second["id"])
    assert str(second["id"]) != str(first["id"])


def test_claims_are_bounded_and_findings_are_truncated_deterministically(owner):
    project = owner.new_project()["id"]
    question = make_question(owner, project)
    record_run(
        owner,
        project,
        title="Accuracy run",
        metrics=[{"name": "accuracy", "unit": "%", "value": 90.0}],
    )
    draft = "\n".join(f"accuracy 90% sentence {index}" for index in range(220))
    save_manuscript(owner, project, question, draft)

    first = conflicts(owner, project).json()
    second = conflicts(owner, project).json()
    assert first["claims_extracted"] == 200
    assert first["truncated"] is True
    assert len(first["findings"]) == 50
    assert [item["id"] for item in first["findings"]] == [
        item["id"] for item in second["findings"]
    ]
    assert datetime.fromisoformat(first["generated_at"].replace("Z", "+00:00")).tzinfo == UTC


# --- BRAIN-14: assertions with missing or unusable citations --------------------------------


def test_missing_and_unsupported_citations_are_distinguished(owner):
    project = owner.new_project()["id"]
    question = make_question(owner, project)
    paper_id, blocks = parsed_paper(owner, project, "alpha")
    matrix = owner.client.put(
        f"/api/v1/projects/{project}/literature-matrix/{paper_id}/method",
        json={"text": "人工填写，没有原文出处", "expected_version": 0},
    )
    assert matrix.status_code == 200, matrix.text
    save_manuscript(
        owner,
        project,
        question,
        "该方法显著优于基线 [[cite:source1]]。\n"
        "我们的实验证明该方法在所有数据集上都显著优于基线。",
        citations=[{"key": "source1", "block_id": blocks[0]["id"]}],
    )

    body = conflicts(owner, project).json()
    grouped = by_type(body)
    unsupported = grouped["unsupported_citation"][0]
    assert unsupported["status"] == "unsupported_citation"
    assert unsupported["reasons"] == ["matrix_cell_without_evidence"]
    assert unsupported["severity"] == "warning"
    assert unsupported["why_uncertain"]
    missing = grouped["missing_citation"][0]
    assert missing["status"] == "missing_citation"
    assert missing["reasons"] == ["no_citation_marker"]
    assert missing["severity"] == "info"

    assert owner.client.delete(f"/api/v1/projects/{project}/papers/{paper_id}").status_code == 204
    body = conflicts(owner, project).json()
    stale = by_type(body)["unsupported_citation"][0]
    assert stale["reasons"] == ["stale_source"]
    assert stale["source_ids"] == [str(paper_id)]


def test_citation_key_missing_from_saved_references_is_flagged(owner):
    project = owner.new_project()["id"]
    question = make_question(owner, project)
    _paper_id, blocks = parsed_paper(owner, project, "alpha")
    saved = save_manuscript(
        owner,
        project,
        question,
        "方法显著优于基线 [[cite:ghost]]",
        citations=[{"key": "ghost", "block_id": blocks[0]["id"]}],
    )
    # The write API refuses this state, so make it the way an imported or hand-edited version
    # would look: the text retains a marker whose saved source is gone.
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE manuscript_versions SET content = jsonb_set(content, '{citations}', "
                "CAST('[]' AS jsonb)) WHERE id = :id"
            ),
            {"id": saved["id"]},
        )
    body = conflicts(owner, project).json()
    finding = by_type(body)["unsupported_citation"][0]
    assert finding["reasons"] == ["nonexistent_reference"]
    assert finding["severity"] == "high"


# --- BRAIN-12: run conflicts and incomparability --------------------------------------------


def test_compatible_runs_conflict_and_rounding_is_documented(owner):
    project = owner.new_project()["id"]
    first = record_run(
        owner,
        project,
        title="Run A",
        metrics=[{"name": "accuracy", "unit": "", "value": 0.8}],
    )
    second = record_run(
        owner,
        project,
        title="Run B",
        seed=7,
        metrics=[{"name": "accuracy", "unit": "", "value": 0.8001}],
    )
    body = conflicts(owner, project).json()
    assert body["rounding"]["method"] == "half_up"
    assert body["rounding"]["run_conflict_significant_digits"] == 6
    finding = by_type(body)["run_conflict"][0]
    assert finding["status"] == "conflict"
    assert set(finding["source_ids"]) == {str(first["id"]), str(second["id"])}
    assert {item["value"] for item in finding["recorded"]} == {0.8, 0.8001}
    assert {item["seed"] for item in finding["recorded"]} == {0, 7}
    assert finding["why_uncertain"]

    same = record_run(
        owner,
        project,
        title="Run C",
        seed=9,
        metrics=[{"name": "accuracy", "unit": "", "value": 0.8000001}],
    )
    body = conflicts(owner, project).json()
    pair = {str(first["id"]), str(same["id"])}
    assert not [
        item
        for item in by_type(body).get("run_conflict", [])
        if set(item["source_ids"]) == pair
    ]


def test_different_protocol_is_incomparable_and_different_dataset_is_not_paired(owner):
    project = owner.new_project()["id"]
    record_run(
        owner,
        project,
        title="Baseline",
        metrics=[{"name": "accuracy", "unit": "", "value": 0.8}],
    )
    record_run(
        owner,
        project,
        title="Other parameters",
        parameters="batch=8",
        metrics=[{"name": "accuracy", "unit": "", "value": 0.9}],
    )
    body = conflicts(owner, project).json()
    incomparable = by_type(body)["run_incomparable"][0]
    assert incomparable["status"] == "incomparable"
    assert incomparable["reasons"] == ["parameters"]
    assert "不能直接比较" in incomparable["message"]
    assert not by_type(body).get("run_conflict")

    other = owner.new_project("Other dataset")["id"]
    record_run(
        owner,
        other,
        title="Eval v1",
        metrics=[{"name": "accuracy", "unit": "", "value": 0.8}],
    )
    record_run(
        owner,
        other,
        title="Eval v2",
        dataset_version="eval-v2",
        metrics=[{"name": "accuracy", "unit": "", "value": 0.9}],
    )
    dataset = [
        item
        for item in conflicts(owner, other).json()["findings"]
        if item["category"] == "experiment_run"
    ]
    assert [item["type"] for item in dataset] == ["run_incomparable"]
    assert dataset[0]["reasons"] == ["dataset"]
    assert "不能直接比较" in dataset[0]["message"]


# --- BRAIN-11: model candidates are verified and never promoted to facts ---------------------


def test_candidate_prompt_caps_each_paper_at_6000_chars():
    paper = Paper(id=uuid.uuid4(), title="Two-block paper")
    blocks = [
        conflicts_api.CandidateBlock(uuid.uuid4(), 1, 1, "A" * 6000),
        conflicts_api.CandidateBlock(uuid.uuid4(), 1, 2, "B" * 6000),
    ]
    corpus = [
        conflicts_api.CandidatePaper(
            paper=paper, version_id=uuid.uuid4(), blocks=blocks, matrix=[]
        )
    ]
    prompt = conflicts_api._candidate_prompt(
        corpus, SimpleNamespace(model_context_chars=120_000)
    )
    excerpt = prompt.split("<excerpt>", 1)[1].split("</excerpt>", 1)[0]
    # The second block cannot add another 6000 characters for the same paper.
    assert excerpt.count("A") == 6000
    assert "B" not in excerpt


def candidate_reply(papers: dict[str, list[dict]], *, same_paper: bool = False) -> str:
    first_id = next(iter(papers))
    second_id = next(reversed(papers)) if not same_paper else first_id
    first_quote = papers[first_id][0]["text"]
    second_quote = papers[second_id][0]["text"]
    return json.dumps(
        {
            "candidates": [
                {
                    "topic": "相同任务上的相反结论",
                    "claim_a": {"paper_id": first_id, "quote": first_quote},
                    "claim_b": {"paper_id": second_id, "quote": second_quote},
                    "why_uncertain": "两篇论文的数据划分可能不同，需要人工核对。",
                },
                {
                    "topic": "伪造引文",
                    "claim_a": {"paper_id": first_id, "quote": "This quote is not in any paper."},
                    "claim_b": {"paper_id": second_id, "quote": second_quote},
                    "why_uncertain": "模型编造了引文。",
                },
            ]
        }
    )


def test_candidates_keep_only_verified_quotes_and_mark_pending_review(owner, model_api):
    project = owner.new_project()["id"]
    first_id, first_blocks = parsed_paper(owner, project, "alpha", title="Alpha")
    second_id, second_blocks = parsed_paper(owner, project, "beta", title="Beta")
    viewer = add_member(owner, "viewer")
    model_api.queue_reply(
        message_reply(
            text=candidate_reply({first_id: first_blocks, second_id: second_blocks})
        )
    )

    assert candidates(viewer, project, [first_id, second_id]).status_code == 403
    assert model_api.calls == []
    response = candidates(owner, project, [first_id, second_id])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["status"] == "completed" and body["empty_reason"] is None
    assert body["dropped_quotes"] == 1
    # A quote failure is counted only as dropped_quotes; dropped_candidates is reserved for
    # two claims drawn from the same paper.
    assert body["dropped_candidates"] == 0
    assert len(body["candidates"]) == 1
    candidate = body["candidates"][0]
    assert candidate["confirmation_status"] == "pending_review"
    assert candidate["certainty"] == "candidate"
    assert candidate["severity"] == "warning"
    assert candidate["why_uncertain"] == "两篇论文的数据划分可能不同，需要人工核对。"
    assert candidate["claim_a"]["quote"] == first_blocks[0]["text"]
    assert candidate["claim_a"]["block_id"] == first_blocks[0]["id"]
    assert candidate["claim_a"]["page_no"] == first_blocks[0]["page_no"]
    assert candidate["claim_b"]["quote"] == second_blocks[0]["text"]
    assert candidate["claim_a"]["paper_id"] != candidate["claim_b"]["paper_id"]

    sent = model_api.calls[0].body["messages"][0]["content"]
    assert f'<paper id="{first_id}"' in sent and f'<paper id="{second_id}"' in sent


def test_candidates_same_paper_and_empty_corpus_do_not_become_findings(owner, model_api):
    project = owner.new_project()["id"]
    first_id, first_blocks = parsed_paper(owner, project, "alpha")
    second_id, second_blocks = parsed_paper(owner, project, "beta")
    model_api.queue_reply(
        message_reply(
            text=candidate_reply(
                {first_id: first_blocks, second_id: second_blocks}, same_paper=True
            )
        )
    )
    body = candidates(owner, project, [first_id, second_id]).json()
    assert body["candidates"] == []
    assert body["empty_reason"] == "no_valid_candidates"
    # One same-paper candidate; the forged-quote candidate is only a dropped_quotes count.
    assert body["dropped_candidates"] == 1
    assert body["dropped_quotes"] == 1

    pending = owner.new_project("Pending")["id"]
    one = owner.upload(pending, text_pdf("one"))
    two = owner.upload(pending, text_pdf("two"))
    assert one.status_code == two.status_code == 202
    before = len(model_api.calls)
    body = candidates(owner, pending, [one.json()["id"], two.json()["id"]]).json()
    assert body["status"] == "empty"
    assert body["empty_reason"] == "not_enough_parsed_papers"
    assert len(model_api.calls) == before


def test_candidate_request_bounds_permissions_and_model_errors(
    owner, outsider, model_api, settings
):
    project = owner.new_project()["id"]
    first_id, first_blocks = parsed_paper(owner, project, "alpha")
    second_id, second_blocks = parsed_paper(owner, project, "beta")
    third, _ = parsed_paper(owner, project, "gamma")
    foreign_project = owner.new_project("Foreign")["id"]
    foreign, _ = parsed_paper(owner, foreign_project, "foreign")

    assert candidates(owner, project, [first_id]).status_code == 422
    assert candidates(owner, project, [first_id, second_id, first_id]).status_code == 422
    assert candidates(owner, project, [str(uuid.uuid4())]).status_code == 422
    assert candidates(owner, project, [first_id, foreign]).status_code == 404
    assert candidates(outsider, project, [first_id, second_id]).status_code == 404
    too_many = [first_id, second_id, third] + [str(uuid.uuid4()) for _ in range(8)]
    assert candidates(owner, project, too_many).status_code == 422
    assert model_api.calls == []

    settings.set(anthropic_api_key="")
    missing = candidates(owner, project, [first_id, second_id])
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == []

    settings.set(anthropic_api_key="test-key-not-a-secret")
    model_api.queue_reply(message_reply(text="{not json"))
    malformed = candidates(owner, project, [first_id, second_id])
    assert malformed.status_code == 502
    assert malformed.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = candidates(owner, project, [first_id, second_id])
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(ModelReply(529, {"type": "error"}))
    busy = candidates(owner, project, [first_id, second_id])
    assert busy.status_code == 503
    assert busy.json()["error"]["code"] == "model_busy"
    assert first_blocks and second_blocks


# --- empty state and isolation --------------------------------------------------------------


def test_empty_project_is_explicit_and_cross_project_question_is_not_found(owner, outsider):
    project = owner.new_project("Empty")["id"]
    response = conflicts(owner, project)
    assert response.status_code == 200
    body = response.json()
    assert body["findings"] == []
    assert "no_manuscript" in body["empty_reasons"]
    assert "no_experiment_runs" in body["empty_reasons"]
    assert body["counts"]["total"] == 0

    question = make_question(owner, project)
    other = owner.new_project("Other")["id"]
    foreign_question = make_question(owner, other)
    assert conflicts(owner, project, question_id=foreign_question).status_code == 404
    assert conflicts(owner, other, question_id=question).status_code == 404
    assert conflicts(outsider, project).status_code == 404
