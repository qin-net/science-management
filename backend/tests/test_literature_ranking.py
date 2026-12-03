import json
import os
from dataclasses import replace

import httpx
import pytest

from researchos.literature import embedding, ranking
from researchos.literature.merge import merge
from researchos.literature.types import Record


def candidates(positive: Record, negative: Record):
    return merge({"crossref": [negative, positive]})


POSITIVE = Record(
    source="crossref",
    doi="10.5555/attention",
    title="Attention Is All You Need",
    abstract=(
        "We propose the Transformer, a neural network architecture based solely on attention "
        "mechanisms. We evaluate it on English-to-German and English-to-French machine translation."
    ),
)
NEGATIVE = Record(
    source="crossref",
    doi="10.5555/biology",
    title="Visual signals and ultraviolet color patterns in birds",
    abstract="We survey ultraviolet plumage across bird species living in different habitats.",
)


def test_unconfigured_busy_and_unreadable_models_keep_all_results(tmp_path):
    rows = candidates(POSITIVE, NEGATIVE)
    expected = [(row, None) for row in rows]
    assert ranking.rerank("", 2, "transformer", rows) == ("disabled", expected)
    with ranking._slot:
        assert ranking.rerank(str(tmp_path), 2, "transformer", rows) == ("busy", expected)
    assert ranking.rerank(str(tmp_path), 2, "transformer", rows) == ("unavailable", expected)


@pytest.mark.skipif(not os.getenv("TEST_E5_MODEL_DIR"), reason="real E5 weights are optional")
@pytest.mark.parametrize(
    "query",
    [
        "self attention based transformer architecture for machine translation",
        "基于自注意力机制的 Transformer 神经网络和机器翻译",
        "用于机器翻译的自注意力神经网络架构",
    ],
)
def test_actual_e5_multilingual_relevance(query):
    rows = candidates(POSITIVE, NEGATIVE)
    # High citation counts on the weaker semantic result must not affect ordering.
    assert rows[0].doi == NEGATIVE.doi
    rows[0] = replace(rows[0], citations={"crossref": 999999})
    rows.append(replace(rows[-1], title=None, abstract=None, doi="10.5555/no-text"))
    status, scored = ranking.rerank(os.environ["TEST_E5_MODEL_DIR"], 12, query, rows)
    scores = [score for _, score in scored]
    print(query, scores)
    assert status == "semantic"
    assert [row.doi for row, _ in scored] == [POSITIVE.doi, NEGATIVE.doi, "10.5555/no-text"]
    assert scores[0] > scores[1]
    assert scores[-1] is None


@pytest.mark.skipif(not os.getenv("TEST_E5_MODEL_DIR"), reason="real E5 weights are optional")
def test_expired_semantic_budget_returns_unsorted_candidates():
    rows = candidates(POSITIVE, NEGATIVE)
    assert ranking.rerank(os.environ["TEST_E5_MODEL_DIR"], 1e-9, "transformer", rows) == (
        "budget_exceeded",
        [(row, None) for row in rows],
    )


def _vector(axis: int) -> list[float]:
    result = [0.0] * embedding.DIMENSIONS
    result[axis] = 1.0
    return result


def _mock_transport(monkeypatch, handle):
    client = httpx.Client

    def with_transport(**kwargs):
        return client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(embedding.httpx, "Client", with_transport)


def test_v1_remote_relevance_uses_indexes_and_keeps_unscored_records(monkeypatch):
    rows = candidates(POSITIVE, NEGATIVE)
    rows[0] = replace(rows[0], citations={"crossref": 999999})
    rows.append(replace(rows[-1], title=None, abstract=None, doi="10.5555/no-text"))
    query = "自注意力与机器翻译"
    observed = []

    def handle(request):
        observed.append(json.loads(request.content))
        assert request.url.path == "/v1/embeddings"
        assert request.headers["authorization"] == "Bearer unit-key"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 2, "embedding": _vector(0)},
                    {"index": 0, "embedding": _vector(0)},
                    {"index": 1, "embedding": _vector(1)},
                ]
            },
        )

    _mock_transport(monkeypatch, handle)
    status, ranked = embedding.rerank("http://127.0.0.1", "unit-key", 3, query, rows)
    assert status == "semantic"
    assert ranked == [(rows[1], 1.0), (rows[0], 0.0), (rows[2], None)]
    assert observed == [
        {
            "model": "bge-m3",
            "input": [
                query,
                f"{rows[0].title}\n{rows[0].abstract}",
                f"{rows[1].title}\n{rows[1].abstract}",
            ],
        }
    ]


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        ("missing", "unavailable"),
        ("duplicate", "unavailable"),
        ("dimension", "unavailable"),
        ("nonfinite", "unavailable"),
        ("zero", "unavailable"),
        ("redirect", "unavailable"),
        ("server_failure", "unavailable"),
        ("limited", "busy"),
        ("timeout", "budget_exceeded"),
        ("oversize", "budget_exceeded"),
    ],
)
def test_v3_remote_failure_preserves_the_complete_order(monkeypatch, failure, status):
    rows = candidates(POSITIVE, NEGATIVE)
    calls = []

    def handle(request):
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("fixture timeout")
        if failure == "limited":
            return httpx.Response(429)
        if failure == "server_failure":
            return httpx.Response(500)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/redirected"})
        data = [{"index": i, "embedding": _vector(i)} for i in range(3)]
        if failure == "missing":
            data.pop()
        if failure == "duplicate":
            data[2]["index"] = 1
        if failure == "dimension":
            data[2]["embedding"].pop()
        if failure == "nonfinite":
            data[2]["embedding"][0] = float("nan")
        if failure == "zero":
            data[2]["embedding"][2] = 0.0
        return httpx.Response(200, content=json.dumps({"data": data}))

    _mock_transport(monkeypatch, handle)
    if failure == "oversize":
        monkeypatch.setattr(embedding, "MAX_RESPONSE_BYTES", 8)
    assert embedding.rerank("http://127.0.0.1", "unit-key", 3, "topic", rows) == (
        status,
        [(row, None) for row in rows],
    )
    assert len(calls) == 1
