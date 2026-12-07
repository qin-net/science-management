"""Deterministic detection of formula-like spans in PDF blocks (specs/read-formula-detect).

This is a reader aid, not a LaTeX OCR engine: it finds text-layer formulas such as ``y = W_q x + b``
and keeps their exact block offsets. The same text always yields the same spans, so the API can
serve stable location evidence without a table or a model call.
"""

import re
from dataclasses import dataclass

MAX_FORMULA_CHARS = 400
MAX_FORMULAS_PER_BLOCK = 5
MAX_FORMULAS = 60

# Display delimiters are strong evidence. Bounded so a stray dollar cannot swallow a page.
_LATEX_PATTERNS = (
    re.compile(r"\$\$[^$]{1,398}\$\$"),
    re.compile(r"(?<!\\)\$[^$\n]{1,398}(?<!\\)\$"),
    re.compile(r"\\\([^)]{1,398}\\\)"),
    re.compile(r"\\\[[^\]]{1,398}\\\]"),
    re.compile(
        r"\\begin\{(?:equation|align|gather|multline|eqnarray)\*?\}"
        r".{1,360}?"
        r"\\end\{(?:equation|align|gather|multline|eqnarray)\*?\}",
        re.S,
    ),
)

_RELATION_RE = re.compile(
    r"(?:\\approx|\\leq|\\geq|:=|≈|≃|≤|≥|≠|∝|→|←|↔|=)"
)

_GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")
_OPERATORS = set("×÷·±∑∏∫∂∇→←↔√∞")
_EXTRA = set("_^{}()[]+-*/<>|=≈≃≤≥≠∝→←↔·×÷±∑∏∫∂∇,.'\\%|−∼√∞") | _GREEK
_FUNCTIONS = re.compile(
    r"(?i)\b(?:sin|cos|tan|log|ln|exp|max|min|softmax|argmax|sum|prod|det|tr|norm)\s*\("
)
_PROSE_TOKEN = re.compile(r"^[A-Za-z]{2,}$")
_URLISH = re.compile(r"://|//|\bdoi\s*:|@|\bwww\.", re.I)


@dataclass(frozen=True)
class DetectedRegion:
    """One exact formula span inside one block."""

    start: int
    end: int
    text: str
    kind: str
    confidence: str
    signals: tuple[str, ...]


def formula_id(block_id, start: int, end: int) -> str:
    """The stable, human-readable key a client sends back to explain one region."""
    return f"{block_id}:{start}:{end}"


def _math_char(char: str) -> bool:
    if char in " \t":
        return True
    if char.isascii() and char.isalnum():
        return True
    return char in _EXTRA


def _prose(token: str) -> bool:
    return bool(_PROSE_TOKEN.match(token.strip(".,;:!?()[]{}'\"“”‘’")))





def _tokens(text: str, start: int, end: int) -> list[tuple[int, int, str]]:
    return [
        (start + match.start(), start + match.end(), match.group())
        for match in re.finditer(r"\S+", text[start:end])
    ]


def _trim_to_operands(
    tokens: list[tuple[int, int, str]],
) -> tuple[int, int] | None:
    """Drop prose at both ends but keep one operand on each side of the relation."""
    relation_indexes = [
        index
        for index, (_, _, token) in enumerate(tokens)
        if _RELATION_RE.search(token)
    ]
    if not relation_indexes:
        return None
    first, last = relation_indexes[0], relation_indexes[-1]
    first_match = _RELATION_RE.search(tokens[first][2])
    last_match = _RELATION_RE.search(tokens[last][2])
    assert first_match is not None and last_match is not None

    left_limit: int | None = None
    for index in range(first - 1, -1, -1):
        if not _prose(tokens[index][2]):
            left_limit = index
            break
    if left_limit is None:
        if first_match.start() > 0:
            # ``y=x``: the left operand shares the relation's token.
            left_limit = first
        elif first > 0:
            left_limit = first - 1
    if left_limit is None:
        return None

    right_limit: int | None = None
    for index in range(len(tokens) - 1, last, -1):
        if not _prose(tokens[index][2]):
            right_limit = index
            break
    if right_limit is None:
        if last_match.end() < len(tokens[last][2]):
            # ``y=x``: the right operand shares the relation's token.
            right_limit = last
        elif last + 1 < len(tokens):
            right_limit = last + 1
    if right_limit is None:
        return None
    return left_limit, right_limit


def _plain_region(text: str, match: re.Match[str]) -> DetectedRegion | None:
    left = match.start()
    while left > 0 and _math_char(text[left - 1]):
        left -= 1
    right = match.end()
    while right < len(text) and _math_char(text[right]):
        right += 1

    tokens = _tokens(text, left, right)
    limits = _trim_to_operands(tokens)
    if limits is None:
        return None
    left_limit, right_limit = limits
    start, end = tokens[left_limit][0], tokens[right_limit][1]
    while start < end and text[start] in ".,;:，。；\t ":
        start += 1
    while end > start and text[end - 1] in ".,;:，。；\t ":
        end -= 1
    if not 3 <= end - start <= MAX_FORMULA_CHARS:
        return None
    region = text[start:end]
    if not region.strip() or _URLISH.search(region):
        return None

    relations = _RELATION_RE.findall(region)
    signals: list[str] = []
    if relations:
        signals.append("relation")
    if "_" in region or "^" in region:
        signals.append("sub_sup")
    if any(char in _GREEK for char in region):
        signals.append("greek")
    if any(char in _OPERATORS for char in region):
        signals.append("operator")
    if _FUNCTIONS.search(region):
        signals.append("function")
    if re.search(r"\d", region):
        signals.append("number")
    if "\\" in region:
        signals.append("latex_command")
    if len(relations) > 1:
        signals.append("multi_relation")

    score = 2 * bool(relations)
    score += 2 * ("latex_command" in signals)
    score += sum(
        name in signals
        for name in ("sub_sup", "greek", "operator", "function", "number", "multi_relation")
    )
    word_count = len(re.findall(r"[A-Za-z]{2,}", region))
    if score < 3 and not (relations and len(region) <= 80 and word_count <= 6):
        return None

    confidence = "high" if score >= 5 else "medium" if score >= 3 else "low"
    stripped = text.strip()
    kind = (
        "display"
        if stripped and len(stripped) <= MAX_FORMULA_CHARS and len(region) / len(stripped) >= 0.7
        else "inline"
    )
    return DetectedRegion(
        start=start,
        end=end,
        text=region,
        kind=kind,
        confidence=confidence,
        signals=tuple(signals),
    )


def _latex_regions(text: str) -> list[DetectedRegion]:
    found: list[DetectedRegion] = []
    for pattern in _LATEX_PATTERNS:
        for match in pattern.finditer(text):
            if match.end() - match.start() > MAX_FORMULA_CHARS:
                continue
            found.append(
                DetectedRegion(
                    start=match.start(),
                    end=match.end(),
                    text=match.group(),
                    kind="latex",
                    confidence="high",
                    signals=("latex",),
                )
            )
    return found


def detect_formulas(text: str) -> tuple[list[DetectedRegion], bool]:
    """Formula-like spans of one block, sorted by position.

    The second value is true when the per-block cap actually dropped a region, so the API can
    report ``truncated`` for a single crowded block and not only for the per-version cap.
    """
    if not text or not text.strip():
        return [], False
    found = _latex_regions(text)
    for match in _RELATION_RE.finditer(text):
        region = _plain_region(text, match)
        if region is not None:
            found.append(region)

    # Higher-confidence and longer spans win; equal spans cannot repeat.
    found.sort(key=lambda item: (item.start, -(item.end - item.start)))
    unique: list[DetectedRegion] = []
    for region in found:
        overlapping = any(
            region.start < kept.end and kept.start < region.end for kept in unique
        )
        if not overlapping:
            unique.append(region)
    unique.sort(key=lambda item: item.start)
    return unique[:MAX_FORMULAS_PER_BLOCK], len(unique) > MAX_FORMULAS_PER_BLOCK
