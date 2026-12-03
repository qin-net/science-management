"""Exercise the actual pinned SDK behind ResearchOS authorization and model accounting."""

import socket
from importlib.metadata import version
from importlib.util import find_spec

import pytest

from researchos import paperqa_adapter
from tests.conftest import add_member
from tests.test_ask import ask, calls_in_db, parsed_paper, reply_with, sent_blocks


def test_paperqa_uses_only_authorized_sources_and_the_configured_gateway(
    owner, settings, model_api, monkeypatch
):
    if not find_spec("paperqa"):
        pytest.skip("install the paperqa extra")
    assert version("paper-qa") == "2026.8.12"
    dns = socket.getaddrinfo
    attempted = []

    def loopback_only(host, *args, **kwargs):
        if host not in (None, "127.0.0.1", "::1", "localhost"):
            attempted.append(host)
            raise AssertionError("unexpected PaperQA2 network request")
        return dns(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", loopback_only)
    sdk = paperqa_adapter._sdk()
    docs = sdk.Docs
    evidence = docs.aget_evidence
    query = docs.aquery
    steps = []

    async def gather(self, *args, **kwargs):
        steps.append("evidence")
        return await evidence(self, *args, **kwargs)

    async def synthesize(self, *args, **kwargs):
        steps.append("answer")
        return await query(self, *args, **kwargs)

    def no_default_model(self):
        raise AssertionError("PaperQA2 attempted a default model")

    monkeypatch.setattr(docs, "aget_evidence", gather)
    monkeypatch.setattr(docs, "aquery", synthesize)
    for name in ("get_llm", "get_embedding_model", "get_summary_llm"):
        monkeypatch.setattr(sdk.Settings, name, no_default_model)
    settings.set(paperqa_enabled=True)

    project = owner.new_project()["id"]
    wanted, blocks = parsed_paper(owner, project, "The Orion trial reported 71%.")
    another, _ = parsed_paper(owner, project, "A second paper reports a different trial.")
    viewer = add_member(owner, "viewer")
    assert ask(viewer, project, paper_ids=[wanted]).status_code == 403
    assert steps == [] and calls_in_db() == []

    reply_with(model_api, [{"text": "71%", "block_numbers": [1, 999]}])
    response = ask(owner, project, paper_ids=[wanted])
    assert response.status_code == 200, response.text
    assert steps == ["evidence", "answer"]
    assert [block.text for block in sent_blocks(model_api)] == [block["text"] for block in blocks]
    result = response.json()
    assert result["dropped_citations"] == 1
    [source] = result["segments"][0]["evidence"]
    assert source["paper_id"] == wanted and source["block_id"] == blocks[0]["id"]
    assert source["paper_id"] != another
    assert len(model_api.calls) == 1
    assert calls_in_db()[0]["status"] == "succeeded"
    assert attempted == []


def test_unavailable_paperqa_has_no_model_call_or_charge(owner, settings, model_api, monkeypatch):
    project = owner.new_project()["id"]
    parsed_paper(owner, project, "A PDF with evidence")
    settings.set(paperqa_enabled=True)

    def unavailable():
        raise ImportError("private runtime environment path")

    monkeypatch.setattr(paperqa_adapter, "_sdk", unavailable)
    response = ask(owner, project)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "paperqa_unavailable"
    assert "path" not in response.text
    assert model_api.calls == [] and calls_in_db() == []
