import os
from dataclasses import replace

import pytest

from researchos.literature import ranking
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
