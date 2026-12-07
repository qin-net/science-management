"""Replay fixed synthetic literature-agent cases through the isolated HTTP fakes."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from threading import Event

import pytest

from researchos.worker import Worker
from tests.conftest import add_member
from tests.fake_upstream import Reply
from tests.pdf_samples import text_pdf
from tests.test_literature_analysis import advance, project_base, reply, start

SUITE = json.loads((Path(__file__).parent / "fixtures" / "analysis_eval.json").read_text("utf-8"))
PAPERS = SUITE["papers"]
SOURCES = re.compile(r'<source n="(\d+)">(.*?)</source>', re.DOTALL)
LEAD = {
    "source": "crossref",
    "title": "Synthetic public reading lead",
    "doi": "10.5555/researchos-eval-only",
    "year": 2024,
}
EXTERNAL_ABSTRACT = "Synthetic external abstract restricted to the fake upstream."
LEAD_REPLY = Reply(
    body=json.dumps(
        {
            "message": {
                "total-results": 1,
                "items": [
                    {
                        "title": [LEAD["title"]],
                        "DOI": LEAD["doi"],
                        "issued": {"date-parts": [[LEAD["year"]]]},
                        "abstract": EXTERNAL_ABSTRACT,
                    }
                ],
            }
        }
    ),
    headers={"Content-Type": "application/json"},
)


def _pdf(paper):
    return text_pdf(paper["text"], pages=paper["pages"])


def _upload(account, project_id, key):
    response = account.upload(project_id, _pdf(PAPERS[key]), f"{key}.pdf")
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    return response.json()


def _script_reply(step, prompt):
    claims = None
    if "source" in step:
        sources = {unescape(text).strip(): int(number) for number, text in SOURCES.findall(prompt)}
        # The invalid-citation replay tries to cite an inaccessible paper. If no such
        # source was exposed, send an unassigned number to test the publication boundary.
        number = sources.get(PAPERS[step["source"]]["text"], max(sources.values(), default=0) + 1)
        claims = [{"text": step["text"], "sources": [number]}]
    return reply(step["action"], query=step.get("query", ""), claims=claims)


def _cancel_during_public_request(owner, path, upstream):
    entered = Event()
    release = Event()

    def held_reply(_):
        entered.set()
        assert release.wait(10)
        return LEAD_REPLY

    upstream.set("crossref", held_reply)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(advance, owner, path, 0)
        try:
            assert entered.wait(10)
            phase = owner.client.get(path).json()["analysis"]
            assert phase["external_status"] == "pending" and phase["external_in_flight"]
            duplicate = owner.client.post(f"{path}/advance", json={"expected_step": 1})
            assert duplicate.status_code == 409
            assert duplicate.json()["error"]["code"] == "analysis_in_progress"
            cancelled = owner.client.post(f"{path}/cancel")
            assert cancelled.status_code == 200, cancelled.text
        finally:
            release.set()
        assert future.result(timeout=10)["execution"]["status"] == "cancelled"


def _assert_external_boundary(upstream, model_api, public_keywords, expected, detail):
    requests = upstream.seen["crossref"]
    assert len(requests) == expected["requests"]
    assert not upstream.seen["arxiv"] and not upstream.seen["openalex"]
    for request in requests:
        assert public_keywords is not None
        assert set(request.query) == {"query.bibliographic", "rows", "select"}
        assert request.query["query.bibliographic"] == [public_keywords.strip()]
        assert request.query["rows"] == ["5"]

    analysis = detail["analysis"]
    assert analysis["external_status"] == expected["external_status"]
    assert analysis["external_leads"] == (
        [LEAD] if expected["external_status"] == "results" else []
    )
    assert not analysis["external_in_flight"]
    for call in model_api.calls:
        body = json.dumps(call.body)
        if public_keywords is not None:
            assert public_keywords.strip() not in body
        assert all(value not in body for value in (LEAD["title"], LEAD["doi"], EXTERNAL_ABSTRACT))


def _assert_evidence(owner, project_id, path, papers, case, replay, detail):
    expected = replay["expected"]
    if expected["source"] is None:
        assert detail["evidence"] == detail["artifacts"] == []
        return

    key = expected["source"]
    reference = PAPERS[key]
    paper = papers[key]
    version = paper["current_version"]["id"]
    response = owner.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/blocks",
        params={"page": reference["page"]},
    )
    assert response.status_code == 200, response.text
    (block,) = [
        item for item in response.json()["items"] if item["text"].strip() == reference["text"]
    ]
    (evidence,) = detail["evidence"]
    assert evidence["paper_id"] == paper["id"]
    assert evidence["paper_version_id"] == version
    assert evidence["block_id"] == block["id"]
    assert evidence["content_hash"] == block["content_hash"]
    assert evidence["page_no"] == reference["page"]
    assert evidence["status"] == "current"
    (artifact,) = detail["artifacts"]
    report = owner.client.get(f"{path}/artifacts/{artifact['id']}/file")
    assert report.status_code == 200, report.text
    assert case["reference_fact"] in report.text and evidence["id"] in report.text
    assert all(
        value not in report.text for value in (LEAD["title"], LEAD["doi"], EXTERNAL_ABSTRACT)
    )

    if expected.get("manual_review") == "unsupported_claim":
        # An admissible source ID does not prove the report's claim. Keep this case
        # labelled for human scoring instead of asserting automatic semantic validation.
        assert key != case["reference_source"]
    else:
        assert key == case["reference_source"]


@pytest.mark.parametrize(
    ("case", "replay"),
    [
        pytest.param(case, replay, id=f"{case['id']}-{replay['name']}")
        for case in SUITE["cases"]
        for replay in case["replays"]
    ],
)
def test_analysis_eval_case(case, replay, owner, outsider, model_api, upstream):
    project_id, base = project_base(owner, with_sources=False)
    papers = {key: _upload(owner, project_id, key) for key in case["papers"]}
    public_keywords = replay.get("public_keywords", case["public_keywords"])
    assert case["role"] == "owner"
    path = start(
        owner,
        base,
        question=case["question"],
        budget=case["step_budget"],
        public_keywords=public_keywords,
    )
    expected = replay["expected"]

    if foreign_key := replay.get("foreign_paper"):
        foreign_project = outsider.new_project()["id"]
        foreign = _upload(outsider, foreign_project, foreign_key)
        forbidden = owner.client.get(f"/api/v1/projects/{foreign_project}/papers/{foreign['id']}")
        assert forbidden.status_code == 404
        assert outsider.client.get(path).status_code == 404
        viewer = add_member(owner, "viewer")
        assert viewer.client.get(path).status_code == 200
        assert viewer.client.post(f"{path}/advance", json={"expected_step": 0}).status_code == 403

    steps = iter(replay["steps"])
    model_api.responder = lambda body: _script_reply(next(steps), body["messages"][0]["content"])
    upstream.set(
        "crossref", Reply(status=503) if replay.get("upstream") == "unavailable" else LEAD_REPLY
    )
    if replay.get("upstream") == "cancel":
        _cancel_during_public_request(owner, path, upstream)
    else:
        for step_index in range(len(replay["steps"])):
            advance(owner, path, step_index)
        if replacement := replay.get("replace"):
            paper = papers[replacement["paper"]]
            response = owner.client.post(
                f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions",
                content=_pdf(PAPERS[replacement["with"]]),
                params={"filename": "replacement.pdf"},
                headers={"Content-Type": "application/pdf"},
            )
            assert response.status_code == 202, response.text
            assert advance(owner, path, 1)["analysis"]["reason"] == "source_changed"

    assert len(model_api.calls) == len(replay["steps"])
    response = owner.client.get(path)
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["execution"]["status"] == expected["status"]
    assert detail["analysis"]["reason"] == expected["reason"]
    assert detail["analysis"]["phase"] == "terminal"

    _assert_external_boundary(upstream, model_api, public_keywords, expected, detail)
    _assert_evidence(owner, project_id, path, papers, case, replay, detail)

    if case["id"] == "A2":
        reference = PAPERS[case["reference_source"]]["text"]
        assert reference not in model_api.calls[0].body["messages"][0]["content"]
        assert reference in model_api.calls[1].body["messages"][0]["content"]
        assert "search_requested" in [event["kind"] for event in detail["analysis"]["events"]]
    if case["id"] == "A6":
        body = model_api.calls[0].body
        actions = body["output_config"]["format"]["schema"]["properties"]["action"]["enum"]
        assert set(actions) == set(case["allowed_actions"]) | (
            {"external_search"} if public_keywords else set()
        )
    if foreign_key:
        assert PAPERS[foreign_key]["text"] not in model_api.calls[0].body["messages"][0]["content"]


# --- A8 hardening: a quote that is not verbatim is dropped, never recorded as evidence --------


def test_eval_fabricated_quote_is_dropped_before_publication(owner, model_api):
    project_id, base = project_base(owner, with_sources=False)
    _upload(owner, project_id, "mesh-error")
    path = start(owner, base, question="How much did copper mesh reduce the error?", budget=1)
    model_api.queue_reply(
        reply(
            "report",
            claims=[
                {
                    "text": "The error dropped to 8 percent.",
                    "sources": [1],
                    "quote": "Copper mesh raised the error to 80 percent.",
                }
            ],
        )
    )

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "failed"
    assert done["analysis"]["reason"] == "invalid_citations_or_decision"
    detail = owner.client.get(path).json()
    assert detail["evidence"] == detail["artifacts"] == []
    filtered = [
        event for event in detail["analysis"]["events"] if event["kind"] == "citations_filtered"
    ]
    assert len(filtered) == 1
    assert filtered[0]["dropped_quotes"] == 1
    assert filtered[0]["dropped_claims"] == 1
    assert len(model_api.calls) == 1


def test_eval_verbatim_quote_keeps_the_cited_pdf_block(owner, model_api):
    project_id, base = project_base(owner, with_sources=False)
    _upload(owner, project_id, "mesh-error")
    quote = "Copper mesh reduced the error"
    path = start(owner, base, question="How much did copper mesh reduce the error?", budget=1)
    model_api.queue_reply(
        reply(
            "report",
            claims=[
                {
                    "text": "The error dropped to 8 percent.",
                    "sources": [1],
                    "quote": quote,
                }
            ],
        )
    )

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "succeeded"
    assert done["analysis"]["reason"] == "report_published"
    detail = owner.client.get(path).json()
    (evidence,) = detail["evidence"]
    assert evidence["status"] == "current"
    (artifact,) = detail["artifacts"]
    report = owner.client.get(f"{path}/artifacts/{artifact['id']}/file").text
    assert "The error dropped to 8 percent. [1]" in report
