"""LAB-01/02/03: grounded directions, gaps, rubric-ranked questions and empty states.

Real PostgreSQL and real parsed PDFs; the language model is the local fake, so these check the
request we send, the reference validation, and every kind of reply. No paid model is called.
"""

import json
import uuid

import defusedxml.ElementTree as ET
from sqlalchemy import text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf

MIN = 3


def parsed_paper(
    account: Account, project_id: str, marker: str, *, year: int | None = None
) -> str:
    uploaded = account.upload(project_id, text_pdf(marker))
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    assert Worker().run_once() is True
    changes: dict[str, object] = {"title": f"Paper {marker}"}
    if year is not None:
        changes["year"] = year
    patched = account.client.patch(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}", json=changes
    )
    assert patched.status_code == 200, patched.text
    return paper["id"]


def set_cell(account: Account, project_id: str, paper_id: str, dimension: str, value: str):
    response = account.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper_id}/{dimension}",
        json={"text": value, "expected_version": 0},
    )
    assert response.status_code == 200, response.text


def corpus_ids(model_api) -> list[str]:
    content = model_api.calls[0].body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    return [paper.get("id") for paper in root.iter("paper")]


def queue_report(model_api, payload: dict) -> None:
    model_api.queue_reply(message_reply(text=json.dumps(payload)))


def calls_in_db() -> list[dict]:
    with get_engine().begin() as conn:
        rows = conn.execute(text("SELECT * FROM model_calls ORDER BY created_at")).mappings().all()
    return [dict(row) for row in rows]


def report_payload(
    ids: list[str], quote: str, *, evolution_year: int = 2020, extra_direction: dict | None = None
) -> dict:
    directions = [
        {
            "name": "受限样本下的鲁棒方法",
            "summary": "项目文献集中讨论小样本条件下的方法。",
            "paper_ids": ids[:2],
            "reasons": [{"paper_id": ids[0], "reason": "该文给出了可核对的原文片段。"}],
            "evolution": [
                {"paper_id": ids[0], "year": evolution_year, "contribution": "较早的工作"},
                {"paper_id": ids[1], "year": 2022, "contribution": "后续改进"},
            ],
        }
    ]
    if extra_direction is not None:
        directions.append(extra_direction)
    return {
        "directions": directions,
        "gaps": [
            {
                "description": "现有工作没有在同一数据划分下比较。",
                "kind": "missing_comparison",
                "evidence": [{"paper_id": ids[0], "quote": quote}],
            }
        ],
        "questions": [
            {
                "question": "在统一数据划分下，两种方法能否缩小差距？",
                "rationale": "空白来自缺少同条件比较。",
                "gap_index": 0,
                "evidence_paper_ids": ids[:2],
                "unknowns": ["缺少统一评价脚本"],
                "validation_path": "使用相同数据划分与随机种子复现两种方法。",
            }
        ],
        "risks": ["语料较小，结论需人工核对。"],
        "next_actions": ["补充同条件实验。"],
    }


def test_grounded_report_uses_real_ids_years_and_quotes(owner: Account, model_api):
    project = owner.new_project()["id"]
    first = parsed_paper(owner, project, "Alpha limitation one", year=2018)
    second = parsed_paper(owner, project, "Beta limitation two", year=2022)
    third = parsed_paper(owner, project, "Gamma limitation three", year=2023)
    set_cell(owner, project, first, "method", "Baseline method")
    set_cell(owner, project, first, "limitations", "Small sample size.")
    corpus = owner.client.get(f"/api/v1/projects/{project}/lab/corpus")
    assert corpus.status_code == 200
    assert corpus.headers["cache-control"] == "private, no-store"
    assert corpus.json()["ready"] is True
    assert corpus.json()["parsed_paper_count"] == MIN

    queue_report(
        model_api,
        report_payload([first, second, third], "Alpha limitation one", evolution_year=1999),
    )
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert response.headers["cache-control"] == "private, no-store"
    assert body["status"] == "ok" and body["empty"] is None
    assert body["scope"]["included_papers"] == MIN
    ids = {item["paper_id"] for item in corpus_from(body)}
    assert ids <= {first, second, third}
    direction = body["directions"][0]
    assert direction["representative_papers"][0]["paper_id"] == first
    assert direction["representative_papers"][0]["reason"]
    assert [item["year"] for item in direction["evolution"]] == [2018, 2022]
    assert direction["evolution"][0]["year"] != 1999
    gap = body["gaps"][0]
    assert gap["evidence"][0]["quote"] == "Alpha limitation one"
    assert gap["evidence"][0]["page_no"] == 1
    question = body["candidate_questions"][0]
    assert question["rank"] == 1
    assert question["novelty"]["score"] == 5
    assert question["novelty"]["status"] == "scored"
    assert question["feasibility"]["status"] == "scored"
    assert 1 <= question["feasibility"]["score"] <= 5
    assert question["novelty"]["inputs"]["gap_evidence_papers"] == 1
    assert question["feasibility"]["inputs"]["matrix_cells_total"] == 10
    assert body["rubric"]["version"] == "lab-rubric-v1"
    assert body["model"] and body["usage"]
    json.dumps(body, allow_nan=False)
    assert len(model_api.calls) == 1
    assert calls_in_db()[0]["status"] == "succeeded"
    assert calls_in_db()[0]["kind"] == "summary"


def corpus_from(body: dict) -> list[dict]:
    refs = list(body["candidate_questions"][0]["evidence"])
    for direction in body["directions"]:
        refs += direction["representative_papers"]
        refs += direction["evolution"]
    for gap in body["gaps"]:
        refs += gap["evidence"]
    return refs


def test_overlong_quote_is_truncated_not_rejected(owner: Account, model_api):
    project = owner.new_project()["id"]
    first = parsed_paper(owner, project, "x" * 700)
    second = parsed_paper(owner, project, "Short two", year=2020)
    third = parsed_paper(owner, project, "Short three", year=2021)
    queue_report(model_api, report_payload([first, second, third], "x" * 601))

    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    evidence = body["gaps"][0]["evidence"][0]
    assert evidence["paper_id"] == first
    # Spec 047 §3.5: the server truncates the quote before returning it.
    assert evidence["quote"] == "x" * 600
    assert calls_in_db()[0]["status"] == "succeeded"


def test_invented_ids_quotes_and_years_are_dropped(owner: Account, model_api):
    project = owner.new_project()["id"]
    first = parsed_paper(owner, project, "Valid evidence one", year=2017)
    second = parsed_paper(owner, project, "Valid evidence two", year=2020)
    parsed_paper(owner, project, "Valid evidence three", year=2021)
    fake = str(uuid.uuid4())
    payload = report_payload([first, second], "Valid evidence one", evolution_year=1990)
    payload["directions"][0]["paper_ids"] = [first, fake]
    payload["directions"][0]["reasons"].append({"paper_id": fake, "reason": "不存在"})
    payload["directions"][0]["evolution"].append(
        {"paper_id": fake, "year": 2001, "contribution": "不存在"}
    )
    payload["gaps"][0]["evidence"].append({"paper_id": second, "quote": "not in this paper"})
    payload["questions"][0]["evidence_paper_ids"] = [first, fake]
    queue_report(model_api, payload)

    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dropped_references"] >= 3
    referenced = {item["paper_id"] for item in corpus_from(body)}
    assert fake not in referenced
    assert referenced <= {first, second}
    assert len(body["gaps"][0]["evidence"]) == 1
    assert all(item["year"] >= 2017 for item in body["directions"][0]["evolution"])


def test_all_unsupported_references_fail_without_a_report(owner: Account, model_api):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"Unsourced {marker}")
    fake = str(uuid.uuid4())
    payload = {
        "directions": [
            {
                "name": "不存在的方向",
                "summary": "没有任何真实引用。",
                "paper_ids": [fake],
                "reasons": [{"paper_id": fake, "reason": "不存在"}],
                "evolution": [],
            }
        ],
        "gaps": [
            {
                "description": "无法追溯的空白",
                "kind": "stated_limitation",
                "evidence": [{"paper_id": fake, "quote": "whatever"}],
            }
        ],
        "questions": [
            {
                "question": "无法追溯的问题？",
                "rationale": "没有真实论文。",
                "gap_index": 0,
                "evidence_paper_ids": [fake],
                "unknowns": [],
                "validation_path": "无法验证。",
            }
        ],
        "risks": [],
        "next_actions": [],
    }
    queue_report(model_api, payload)
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "lab_unsupported_output"
    assert calls_in_db()[0]["status"] == "failed"


def test_too_small_and_empty_projects_do_not_call_the_model(owner: Account, model_api):
    empty = owner.new_project("Empty")["id"]
    response = owner.client.post(f"/api/v1/projects/{empty}/lab/opportunity-report", json={})
    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_corpus"
    assert response.json()["empty"]["code"] == "no_papers"
    assert response.json()["directions"] == [] and response.json()["candidate_questions"] == []

    small = owner.new_project("Small")["id"]
    parsed_paper(owner, small, "Only paper")
    response = owner.client.post(f"/api/v1/projects/{small}/lab/opportunity-report", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "insufficient_corpus"
    assert body["empty"]["code"] == "corpus_too_small"
    assert body["empty"]["required_parsed_papers"] == MIN
    assert body["empty"]["available_parsed_papers"] == 1
    assert body["model"] is None and body["usage"] is None
    assert model_api.calls == [] and calls_in_db() == []
    readiness = owner.client.get(f"/api/v1/projects/{small}/lab/corpus").json()
    assert readiness["ready"] is False
    assert readiness["unavailable"] == []


def test_unparsed_papers_are_reported_and_not_counted(owner: Account, model_api):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"Parsed {marker}")
    owner.upload(project, text_pdf("never parsed"))
    corpus = owner.client.get(f"/api/v1/projects/{project}/lab/corpus").json()
    assert corpus["parsed_paper_count"] == 3
    assert {item["reason"] for item in corpus["unavailable"]} == {"not_parsed"}


def test_malformed_model_output_is_an_error(owner: Account, model_api):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"Malformed {marker}")
    model_api.queue_reply(message_reply(text="{not json"))
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_bad_output"
    assert calls_in_db()[0]["status"] == "failed"


def test_extra_fields_are_rejected_by_the_strict_schema(owner: Account, model_api):
    project = owner.new_project()["id"]
    ids = [parsed_paper(owner, project, f"Strict {marker}") for marker in ("One", "Two", "Three")]
    payload = report_payload(ids, "Strict One")
    payload["directions"][0]["invented_field"] = True
    queue_report(model_api, payload)
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_bad_output"


def test_permissions_and_archived_projects(owner: Account, outsider: Account, model_api):
    project = owner.new_project()["id"]
    ids = [parsed_paper(owner, project, f"Perm {marker}") for marker in ("One", "Two", "Three")]
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    root = f"/api/v1/projects/{project}/lab/corpus"
    report = f"/api/v1/projects/{project}/lab/opportunity-report"

    assert viewer.client.get(root).status_code == 200
    assert viewer.client.post(report, json={}).status_code == 403
    assert outsider.client.get(root).status_code == 404
    assert outsider.client.post(report, json={}).status_code == 404
    assert model_api.calls == []

    queue_report(model_api, report_payload(ids, "Perm One"))
    assert member.client.post(report, json={}).status_code == 200
    assert len(model_api.calls) == 1

    archived = owner.client.patch(
        f"/api/v1/projects/{project}",
        json={"status": "archived", "expected_version": owner.client.get(
            f"/api/v1/projects/{project}"
        ).json()["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert viewer.client.get(root).status_code == 200
    assert owner.client.post(report, json={}).status_code == 409
    assert len(model_api.calls) == 1


def test_viewer_cannot_trigger_the_model_even_with_enough_corpus(owner: Account, model_api):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"Viewer {marker}")
    viewer = add_member(owner, "viewer")
    response = viewer.client.post(
        f"/api/v1/projects/{project}/lab/opportunity-report", json={}
    )
    assert response.status_code == 403
    assert model_api.calls == [] and calls_in_db() == []


def test_missing_model_configuration_is_reported(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"NoConfig {marker}")
    settings.set(anthropic_api_key="")
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == []


def test_model_failure_keeps_the_error_contract(owner: Account, model_api):
    project = owner.new_project()["id"]
    for marker in ("One", "Two", "Three"):
        parsed_paper(owner, project, f"Down {marker}")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    response = owner.client.post(f"/api/v1/projects/{project}/lab/opportunity-report", json={})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_unavailable"
    assert calls_in_db()[0]["status"] == "failed"
