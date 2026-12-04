"""Deterministic keyword overlap for team collaboration recommendations (TEAM-06).

Only shared, workspace-visible text is tokenized here. Callers must pass project names/goals,
paper titles or matrix cell text; this module never reads note bodies, manuscripts, experiment
records or private memories.
"""

import re
import unicodedata

MAX_TERMS = 48
MAX_TERM_CHARS = 48
MIN_ASCII_LENGTH = 3

# Function words and generic research words carry no shared interest. Keep this list small and
# stable: every removal changes recommendation output deterministically.
STOPWORDS = frozenset(
    {
        "and",
        "are",
        "as",
        "at",
        "based",
        "be",
        "been",
        "but",
        "by",
        "can",
        "do",
        "for",
        "from",
        "have",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "paper",
        "papers",
        "project",
        "projects",
        "research",
        "results",
        "so",
        "study",
        "such",
        "that",
        "the",
        "their",
        "this",
        "through",
        "to",
        "toward",
        "towards",
        "using",
        "via",
        "was",
        "we",
        "were",
        "will",
        "with",
        "within",
    }
)

# Chinese two-character chunks that mostly glue sentences together rather than name a topic.
CJK_STOPWORDS = frozenset(
    {
        "一个",
        "一种",
        "以及",
        "及其",
        "中的",
        "为了",
        "也可以",
        "关于",
        "分析",
        "可以",
        "同时",
        "我们",
        "数据",
        "本文",
        "模型",
        "研究",
        "结果",
        "进行",
        "通过",
        "问题",
    }
)

_ASCII_WORD = re.compile(r"[a-z][a-z0-9+#.-]*")
_CJK_RUN = re.compile(r"[一-鿿]+")


def normalize(text: str) -> str:
    """NFKC, case-fold and collapse whitespace. The output is stable across platforms."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def terms(text: str, *, limit: int = MAX_TERMS) -> tuple[str, ...]:
    """Return sorted, unique topic terms from visible text.

    English tokens are kept when they are at least three characters and not a stopword. Chinese
    runs contribute overlapping two-character chunks because the project has no tokenizer
    dependency. Sorting makes the order independent of dictionary or database order.
    """
    value = normalize(text)
    found: set[str] = set()
    for token in _ASCII_WORD.findall(value):
        token = token.strip(".-+#")
        if len(token) >= MIN_ASCII_LENGTH and token not in STOPWORDS:
            found.add(token[:MAX_TERM_CHARS])
    for run in _CJK_RUN.findall(value):
        for index in range(len(run) - 1):
            chunk = run[index : index + 2]
            if chunk not in CJK_STOPWORDS:
                found.add(chunk)
    return tuple(sorted(found)[:limit])
