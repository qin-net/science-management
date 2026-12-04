"""Deterministic submission-checklist rules (specs/write-submission, WRITE-14).

Nothing here calls a model, reads the clock or looks at unsaved editor text. The same
requirements and manuscript version always produce byte-identical results. Unknown facts stay
unknown: a page limit is reported as not checkable rather than guessed.
"""

import json
import re

WORD = re.compile(
    r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*|[㐀-䶿一-鿿豈-﫿]"
)
IMAGE = re.compile(r"!\[[^\]\n]*\]\([^)\n]+\)")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*$", re.MULTILINE)

PAGE_NOTE = "保存的稿件版本没有分页信息，无法确定页数；请人工核对。"


def count_words(text: str) -> int:
    """Latin/number words plus one count per CJK character: a stable reference value."""
    return len(WORD.findall(text))


def count_figures(text: str) -> int:
    return len(IMAGE.findall(text))


def heading_titles(text: str) -> list[str]:
    return [match.group(2).strip().casefold() for match in HEADING.finditer(text)]


def _line_spans(text: str):
    offset = 0
    for raw in text.splitlines(keepends=True):
        end = offset + len(raw)
        yield offset, end, raw.rstrip("\r\n")
        offset = end


def paragraph_index(text: str, position: int) -> int:
    """Zero-based ordinal of the non-empty line containing `position`."""
    count = -1
    for start, end, line in _line_spans(text):
        if not line.strip():
            continue
        count += 1
        if start <= position < end or position >= len(text) and end >= len(text):
            return count
    return max(count, 0)


def section_path(text: str, position: int) -> str:
    """Markdown ATX heading path in effect at `position`, e.g. `4 Results / 4.2 Ablations`."""
    stack: list[str] = []
    for start, end, line in _line_spans(text):
        if start > position:
            break
        match = HEADING.match(line)
        if match:
            level = len(match.group(1))
            stack = stack[: level - 1] + [match.group(2).strip()]
        if start <= position < end:
            break
    return " / ".join(stack)


def find_unique(text: str, quote: str) -> int | None:
    """The start offset when `quote` appears verbatim exactly once, else None."""
    start = text.find(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return None
    return start


def manuscript_evidence(text: str, quote: str, section: str = "") -> dict | None:
    start = find_unique(text, quote)
    if start is None:
        return None
    end = start + len(quote)
    return {
        "start": start,
        "end": end,
        "start_paragraph": paragraph_index(text, start),
        "end_paragraph": paragraph_index(text, end - 1),
        "section": section.strip()[:200] or section_path(text, start),
    }


def experiment_text(record: dict) -> str:
    """Canonical JSON text of a run record; one of the two accepted quote sources."""
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _string_values(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [item for child in value.values() for item in _string_values(child)]
    if isinstance(value, list):
        return [item for child in value for item in _string_values(child)]
    return []


def experiment_quote_present(record: dict, quote: str) -> bool:
    """True when the quote is verbatim in the canonical JSON or in a string value."""
    return quote in experiment_text(record) or any(
        quote in value for value in _string_values(record)
    )


def _text(content: dict) -> str:
    return "\n".join(str(content.get(name) or "") for name in ("title", "outline", "draft"))


def _result(requirement: dict, status: str, observed, expected, note=None) -> dict:
    return {
        "key": requirement["key"],
        "kind": requirement["kind"],
        "label": requirement["label"],
        "status": status,
        "observed": observed,
        "expected": expected,
        "note": note,
    }


def evaluate(requirements: list[dict], content: dict) -> dict:
    """Run every requirement and return the checklist plus deterministic counts."""
    text = _text(content)
    headings = heading_titles(text)
    citations = content.get("citations") or []
    keys = {
        item.get("key")
        for item in citations
        if isinstance(item, dict) and isinstance(item.get("key"), str)
    }
    items = []
    for requirement in requirements:
        kind = requirement["kind"]
        if kind == "word_limit":
            observed = count_words(text)
            status = "satisfied" if observed <= requirement["limit"] else "missing"
            items.append(_result(requirement, status, observed, requirement["limit"]))
        elif kind == "page_limit":
            items.append(
                _result(requirement, "not_checkable", None, requirement["limit"], PAGE_NOTE)
            )
        elif kind == "required_section":
            wanted = requirement["heading"].strip().casefold()
            found = wanted in headings
            items.append(
                _result(
                    requirement,
                    "satisfied" if found else "missing",
                    1 if found else 0,
                    requirement["heading"],
                    None
                    if found
                    else (
                        "在大纲或草稿中未找到 Markdown 标题"
                        f"「{requirement['heading']}」。"
                    ),
                )
            )
        elif kind == "min_references":
            observed = len(keys)
            minimum = requirement["minimum"]
            items.append(
                _result(
                    requirement,
                    "satisfied" if observed >= minimum else "missing",
                    observed,
                    minimum,
                    None
                    if observed >= minimum
                    else (
                        f"已保存的引用只有 {observed} 条，"
                        f"少于要求的 {minimum} 条。"
                    ),
                )
            )
        elif kind == "min_figures":
            observed = count_figures(text)
            minimum = requirement["minimum"]
            items.append(
                _result(
                    requirement,
                    "satisfied" if observed >= minimum else "missing",
                    observed,
                    minimum,
                    None
                    if observed >= minimum
                    else f"Markdown 图片只有 {observed} 个，少于要求的 {minimum} 个。",
                )
            )
        elif kind == "anonymization":
            folded = text.casefold()
            hits = sum(
                1 for term in requirement["terms"] if term.strip().casefold() in folded
            )
            items.append(
                _result(
                    requirement,
                    "satisfied" if hits == 0 else "missing",
                    hits,
                    0,
                    None
                    if hits == 0
                    else f"发现 {hits} 个匿名化敏感词；请人工核对。",
                )
            )
        else:  # pragma: no cover - the schema rejects unknown kinds first
            raise ValueError(f"unknown requirement kind {kind!r}")
    summary = {
        "satisfied": sum(1 for item in items if item["status"] == "satisfied"),
        "missing": sum(1 for item in items if item["status"] == "missing"),
        "not_checkable": sum(1 for item in items if item["status"] == "not_checkable"),
    }
    summary["ready"] = summary["missing"] == 0
    return {"items": items, **summary}
