"""Deterministic manuscript format linting (WRITE-11).

The engine is deliberately independent of the database and HTTP layer: it takes the text
saved in one manuscript version and returns findings, so the same input always produces the
same result. It never calls a model and makes no semantic judgement about the writing.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Severity = Literal["info", "warning"]
RuleStatus = Literal["ran", "not_checkable"]

MAX_FINDINGS = 200
EXCERPT_LIMIT = 120

RULES: tuple[tuple[str, str], ...] = (
    ("heading_hierarchy", "标题层级"),
    ("placeholders", "占位标记"),
    ("figure_table_numbering", "图表编号"),
    ("empty_sections", "空章节"),
    ("unresolved_citation_keys", "未解析引用键"),
)
RULE_LABELS = dict(RULES)

CITE = re.compile(r"\[\[cite:([a-zA-Z0-9_-]{1,32})\]\]")
CITE_START = "[[cite:"
_HEADING = re.compile(r"^(#{1,6})\s*(.*)$")
_PLACEHOLDER = re.compile(r"\b(?:TODO|TBD|XXX|FIXME)\b|待补|\?\?\?", re.IGNORECASE)
_FIGURE = re.compile(r"(图|表|Figure|Fig\.?|Table)\s*(\d{1,4})", re.IGNORECASE)
_CAPTION = re.compile(
    r"^\s*(图|表|Figure|Fig\.?|Table)\s*(\d{1,4})\s*(?:[.．:：、\-—]\s*|\s+)(\S.*)$",
    re.IGNORECASE,
)
_REFERENCE_VERBS = (
    "显示",
    "展示",
    "给出",
    "说明",
    "描述",
    "表示",
    "show",
    "illustrat",
    "present",
    "depict",
    "give",
)
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    path: tuple[str, ...]
    paragraph_index: int
    excerpt: str
    message: str


@dataclass(frozen=True)
class RuleCoverage:
    rule: str
    label: str
    status: RuleStatus
    findings: int
    note: str | None = None


@dataclass(frozen=True)
class LintResult:
    findings: tuple[Finding, ...]
    total_findings: int
    truncated: bool
    coverage: tuple[RuleCoverage, ...]


@dataclass(frozen=True)
class _Line:
    source: str
    source_label: str
    index: int
    text: str
    path: tuple[str, ...]
    level: int | None
    title: str | None


def _excerpt(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()[:EXCERPT_LIMIT]


def _line_path(line: _Line) -> tuple[str, ...]:
    """Path of the line itself; a heading includes its own title."""
    if line.level is not None and line.title:
        return (*line.path, line.title)
    return line.path


def _parse_source(source: str, label: str, text: str) -> list[_Line]:
    lines: list[_Line] = []
    stack: list[tuple[int, str]] = []
    paragraph = 0
    for raw in text.splitlines():
        if not raw.strip():
            continue
        heading = _HEADING.match(raw)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            path = (label, *(item for _, item in stack))
            lines.append(_Line(source, label, paragraph, raw.strip(), path, level, title))
            stack.append((level, title))
        else:
            path = (label, *(item for _, item in stack))
            lines.append(_Line(source, label, paragraph, raw.strip(), path, None, None))
        paragraph += 1
    return lines


def _heading_findings(
    parsed: dict[str, list[_Line]], chapters: Sequence[Mapping[str, object]]
) -> tuple[list[Finding], bool]:
    findings: list[Finding] = []
    structure = bool(chapters)
    for source in ("outline", "draft"):
        previous_level: int | None = None
        seen: set[tuple[int, str]] = set()
        for line in parsed[source]:
            if line.level is None:
                continue
            structure = True
            title = line.title or ""
            path = _line_path(line)
            if not title:
                findings.append(
                    Finding(
                        "heading_hierarchy",
                        "warning",
                        path,
                        line.index,
                        _excerpt(line.text),
                        f"标题层级 H{line.level} 没有标题",
                    )
                )
            if previous_level is not None and line.level > previous_level + 1:
                findings.append(
                    Finding(
                        "heading_hierarchy",
                        "warning",
                        path,
                        line.index,
                        _excerpt(line.text),
                        f"标题层级从 H{previous_level} 跳到 H{line.level}",
                    )
                )
            key = (line.level, title.casefold())
            if title and key in seen:
                findings.append(
                    Finding(
                        "heading_hierarchy",
                        "warning",
                        path,
                        line.index,
                        _excerpt(line.text),
                        f"重复的 H{line.level} 标题「{title}」",
                    )
                )
            if title:
                seen.add(key)
            previous_level = line.level
    seen_titles: set[str] = set()
    for index, chapter in enumerate(chapters):
        raw = chapter.get("title") if isinstance(chapter, Mapping) else None
        title = raw.strip() if isinstance(raw, str) else ""
        if not title:
            findings.append(
                Finding(
                    "heading_hierarchy",
                    "warning",
                    ("章节列表",),
                    index,
                    _excerpt("（空标题）"),
                    "章节标题为空",
                )
            )
            continue
        if title.casefold() in seen_titles:
            findings.append(
                Finding(
                    "heading_hierarchy",
                    "warning",
                    ("章节列表", title),
                    index,
                    _excerpt(title),
                    f"重复的章节标题「{title}」",
                )
            )
        seen_titles.add(title.casefold())
    return findings, structure


def _placeholder_findings(all_lines: list[_Line]) -> list[Finding]:
    findings = []
    for line in all_lines:
        for match in _PLACEHOLDER.finditer(line.text):
            findings.append(
                Finding(
                    "placeholders",
                    "warning",
                    _line_path(line),
                    line.index,
                    _excerpt(line.text),
                    f"发现占位标记「{match.group(0)}」",
                )
            )
    return findings


def _kind(label: str) -> str:
    return "表" if label.casefold() in {"表", "table"} else "图"


def _looks_like_reference(remainder: str) -> bool:
    folded = remainder.casefold()
    return folded.startswith(_REFERENCE_VERBS)


def _figure_findings(all_lines: list[_Line]) -> tuple[list[Finding], bool]:
    definitions: dict[tuple[str, int], list[_Line]] = {}
    references: list[tuple[tuple[str, int], _Line]] = []
    for line in all_lines:
        caption = _CAPTION.match(line.text)
        caption_start: int | None = None
        if caption and not _looks_like_reference(caption.group(3)):
            pair = (_kind(caption.group(1)), int(caption.group(2)))
            definitions.setdefault(pair, []).append(line)
            caption_start = caption.start(1)
        for match in _FIGURE.finditer(line.text):
            if caption_start is not None and match.start() == caption_start:
                continue
            references.append(((_kind(match.group(1)), int(match.group(2))), line))

    if not definitions:
        return [], False

    findings: list[Finding] = []
    for pair, rows in definitions.items():
        for line in rows[1:]:
            findings.append(
                Finding(
                    "figure_table_numbering",
                    "warning",
                    _line_path(line),
                    line.index,
                    _excerpt(line.text),
                    f"图注编号重复：「{pair[0]} {pair[1]}」",
                )
            )
    for kind in ("图", "表"):
        numbers = sorted(number for (item_kind, number) in definitions if item_kind == kind)
        if not numbers:
            continue
        anchor = definitions[(kind, numbers[0])][0]
        # The published result is capped, so never expand a pathological gap sequence.
        for number in range(1, min(numbers[-1], MAX_FINDINGS + 1) + 1):
            if number in numbers:
                continue
            findings.append(
                Finding(
                    "figure_table_numbering",
                    "info",
                    _line_path(anchor),
                    anchor.index,
                    _excerpt(f"{kind} {number}"),
                    f"图注编号不连续：缺少「{kind} {number}」",
                )
            )
    reported: set[tuple[str, int]] = set()
    for pair, line in references:
        if pair in definitions or pair in reported:
            continue
        reported.add(pair)
        findings.append(
            Finding(
                "figure_table_numbering",
                "warning",
                _line_path(line),
                line.index,
                _excerpt(line.text),
                f"正文引用了「{pair[0]} {pair[1]}」，但没有对应图注",
            )
        )
    return findings, True


def _empty_section_findings(
    parsed: dict[str, list[_Line]],
    chapters: Sequence[Mapping[str, object]],
    all_lines: list[_Line],
) -> tuple[list[Finding], RuleStatus, str | None]:
    findings: list[Finding] = []
    headings = [line for source in ("outline", "draft") for line in parsed[source] if line.level]
    if headings:
        for source in ("outline", "draft"):
            lines = parsed[source]
            positions = [index for index, line in enumerate(lines) if line.level is not None]
            for offset, position in enumerate(positions):
                line = lines[position]
                next_position = positions[offset + 1] if offset + 1 < len(positions) else len(lines)
                following = lines[next_position] if next_position < len(lines) else None
                has_child = (
                    following is not None
                    and following.level is not None
                    and following.level > (line.level or 0)
                )
                content = lines[position + 1 : next_position]
                if content or has_child:
                    continue
                title = line.title or ""
                findings.append(
                    Finding(
                        "empty_sections",
                        "warning",
                        _line_path(line),
                        line.index,
                        _excerpt(line.text),
                        f"章节「{title}」没有正文内容" if title else "空章节没有标题和正文",
                    )
                )
        return findings, "ran", None
    if chapters:
        return (
            findings,
            "not_checkable",
            "章节只保存标题，没有独立正文，无法判断空章节",
        )
    if not all_lines:
        findings.append(
            Finding(
                "empty_sections",
                "warning",
                ("稿件",),
                0,
                "",
                "稿件没有正文内容",
            )
        )
    return findings, "ran", "未检测到 Markdown 标题，只检查了全文是否为空"


def _citation_findings(all_lines: list[_Line], bound_keys: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    for line in all_lines:
        for match in CITE.finditer(line.text):
            key = match.group(1)
            if key not in bound_keys:
                findings.append(
                    Finding(
                        "unresolved_citation_keys",
                        "warning",
                        _line_path(line),
                        line.index,
                        _excerpt(line.text),
                        f"引用键「{key}」未绑定项目内来源",
                    )
                )
        if CITE_START in CITE.sub("", line.text):
            findings.append(
                Finding(
                    "unresolved_citation_keys",
                    "warning",
                    _line_path(line),
                    line.index,
                    _excerpt(line.text),
                    "引用标记格式无效，应为 [[cite:键]]",
                )
            )
    return findings


# --- deterministic citation support (WRITE-08) -------------------------------------------
#
# This is lexical support, not a semantic proof. It deliberately has no model dependency:
# a citation claim is compared only with the words in the cited paper's stored metadata and
# parsed text. The thresholds are fixed so the same version and sources give the same result.

ClaimStatus = Literal["supported", "weak", "unsupported"]
MAX_CLAIM_RECORDS = 100
MAX_CLAIM_SENTENCE_CHARS = 1000
MAX_EVIDENCE_TERMS = 8
# Long Latin terms and CJK bigrams are the only content terms; short function words are noise.
_CLAIM_LATIN = re.compile(r"[a-z0-9]{4,}")
_CLAIM_CJK = re.compile(r"[一-鿿]{2,}")
_CLAIM_STOP = frozenset(
    """
    that this with from have been were which their there these those also into using
    based study paper method methods approach result results data dataset our we they
    than such more can may not does did was are is the and for
    """.split()
)
_CLAIM_CJK_STOP = frozenset(
    "我们 本文 研究 方法 结果 数据 问题 一个 以及 可以 通过 进行 相关 不同 这些 那些 "
    "因此 但是 而且 如果 由于 对于 其中 这种".split()
)


@dataclass(frozen=True)
class EvidenceTerm:
    term: str
    start: int
    end: int


@dataclass(frozen=True)
class CitationClaim:
    section: str
    section_title: str
    sentence_index: int
    key: str
    sentence: str
    start: int
    end: int
    status: ClaimStatus
    matched_terms: tuple[str, ...]
    claim_term_count: int
    coverage: float
    evidence: tuple[EvidenceTerm, ...]
    reason: str | None
    truncated: bool


@dataclass(frozen=True)
class ClaimCheckResult:
    claims: tuple[CitationClaim, ...]
    total_claims: int
    truncated: bool
    note: str


def split_claim_sentences(text: str) -> list[tuple[str, int, int]]:
    """Sentence text with half-open offsets in ``text``; citation markers stay in place."""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"[。！？!?；;]|\n|(?<=\.)(?=\s)", text):
        spans.append((start, match.end()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    rows: list[tuple[str, int, int]] = []
    for left, right in spans:
        raw = text[left:right]
        stripped = raw.strip()
        if not stripped:
            continue
        lead = len(raw) - len(raw.lstrip())
        trail = len(raw) - len(raw.rstrip())
        rows.append((stripped, left + lead, right - trail))
    return rows


def claim_terms(text: str) -> list[str]:
    """Deterministic content terms, de-duplicated in first-occurrence order."""
    folded = CITE.sub(" ", text).casefold()
    terms: list[str] = []
    seen: set[str] = set()
    for term in _CLAIM_LATIN.findall(folded):
        if term in _CLAIM_STOP or term in seen:
            continue
        seen.add(term)
        terms.append(term)
    for run in _CLAIM_CJK.findall(folded):
        for index in range(len(run) - 1):
            term = run[index : index + 2]
            if term in _CLAIM_CJK_STOP or term in seen:
                continue
            seen.add(term)
            terms.append(term)
    return terms


def _evidence(support: str, terms: Sequence[str]) -> tuple[list[str], list[EvidenceTerm]]:
    folded = support.casefold()
    matched: list[str] = []
    evidence: list[EvidenceTerm] = []
    for term in terms:
        start = folded.find(term)
        if start < 0:
            continue
        matched.append(term)
        if len(evidence) < MAX_EVIDENCE_TERMS:
            evidence.append(EvidenceTerm(term=term, start=start, end=start + len(term)))
    return matched, evidence


def _claim_status(
    matched: int, total: int, support_present: bool
) -> tuple[ClaimStatus, float, str | None]:
    if not support_present:
        return "unsupported", 0.0, "source_unavailable"
    if total == 0:
        return "unsupported", 0.0, "no_content_terms"
    coverage = matched / total
    if matched >= 2 and coverage >= 0.6:
        return "supported", coverage, None
    if matched >= 1 and coverage >= 0.25:
        return "weak", coverage, None
    return "unsupported", coverage, "no_term_overlap"


def check_citation_support(
    outline: str,
    draft: str,
    keys: Mapping[str, Mapping[str, object]],
    support: Mapping[str, str],
    limit: int = MAX_CLAIM_RECORDS,
) -> ClaimCheckResult:
    """Check every ``[[cite:key]]`` claim sentence against lexically overlapping source text.

    ``keys`` maps citation keys to the stored citation record; ``support`` maps keys to the
    bounded title/abstract/parsed text of that paper. Unbound keys and unavailable sources are
    reported explicitly and never given invented evidence.
    """
    rows: list[CitationClaim] = []
    for section, section_title, text in (
        ("outline", "大纲", outline if isinstance(outline, str) else ""),
        ("draft", "草稿", draft if isinstance(draft, str) else ""),
    ):
        for index, (sentence, start, end) in enumerate(split_claim_sentences(text)):
            markers = list(CITE.finditer(sentence))
            if not markers:
                continue
            truncated = len(sentence) > MAX_CLAIM_SENTENCE_CHARS
            analyzed = sentence[:MAX_CLAIM_SENTENCE_CHARS]
            terms = claim_terms(analyzed)
            for marker in markers:
                key = marker.group(1)
                bound = key in keys
                source_text = support.get(key, "") if bound else ""
                matched, evidence = _evidence(source_text, terms)
                status, coverage, reason = _claim_status(
                    len(matched), len(terms), bool(source_text.strip())
                )
                if not bound:
                    status, reason = "unsupported", "unbound_key"
                rows.append(
                    CitationClaim(
                        section=section,
                        section_title=section_title,
                        sentence_index=index,
                        key=key,
                        sentence=sentence,
                        start=start,
                        end=end,
                        status=status,
                        matched_terms=tuple(matched),
                        claim_term_count=len(terms),
                        coverage=round(coverage, 4),
                        evidence=tuple(evidence),
                        reason=reason,
                        truncated=truncated,
                    )
                )
    cap = max(0, limit)
    return ClaimCheckResult(
        claims=tuple(rows[:cap]),
        total_claims=len(rows),
        truncated=len(rows) > cap,
        note=(
            "按引用句与文献标题、摘要及已解析原文的词项重叠做确定性检查；"
            "这不是模型语义判断，也不证明原文支持该论断。"
        ),
    )


def lint_manuscript(
    title: str,
    outline: str,
    draft: str,
    chapters: Sequence[Mapping[str, object]] | None = None,
    bound_keys: set[str] | None = None,
    limit: int = MAX_FINDINGS,
) -> LintResult:
    """Lint one saved manuscript version; the result is a pure function of the arguments."""
    del title  # kept in the signature so callers pass the whole version explicitly
    chapter_rows = chapters or ()
    keys = set(bound_keys or ())
    parsed = {
        "outline": _parse_source("outline", "大纲", outline if isinstance(outline, str) else ""),
        "draft": _parse_source("draft", "草稿", draft if isinstance(draft, str) else ""),
    }
    all_lines = parsed["outline"] + parsed["draft"]

    heading, heading_structure = _heading_findings(parsed, chapter_rows)
    placeholder = _placeholder_findings(all_lines)
    figure, figure_checkable = _figure_findings(all_lines)
    empty, empty_status, empty_note = _empty_section_findings(parsed, chapter_rows, all_lines)
    citation = _citation_findings(all_lines, keys)

    per_rule = {
        "heading_hierarchy": heading,
        "placeholders": placeholder,
        "figure_table_numbering": figure,
        "empty_sections": empty,
        "unresolved_citation_keys": citation,
    }
    statuses: dict[str, tuple[RuleStatus, str | None]] = {
        "heading_hierarchy": (
            ("ran", None)
            if heading_structure
            else ("not_checkable", "未检测到 Markdown 标题或章节，无法检查层级")
        ),
        "placeholders": ("ran", None),
        "figure_table_numbering": (
            ("ran", None)
            if figure_checkable
            else ("not_checkable", "未检测到图注或表注，编号规则无法检查")
        ),
        "empty_sections": (empty_status, empty_note),
        "unresolved_citation_keys": ("ran", None),
    }

    ordered = [finding for rule, _ in RULES for finding in per_rule[rule]]
    cap = max(0, limit)
    coverage = tuple(
        RuleCoverage(rule, label, statuses[rule][0], len(per_rule[rule]), statuses[rule][1])
        for rule, label in RULES
    )
    return LintResult(
        findings=tuple(ordered[:cap]),
        total_findings=len(ordered),
        truncated=len(ordered) > cap,
        coverage=coverage,
    )
