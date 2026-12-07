"""Deterministic manuscript quality rules and report consolidation (WRITE-09, WRITE-13).

The engine works on one saved manuscript version and has no database or HTTP dependency, so the
same input produces the same report. Deterministic rules cover section structure, repeated
claims, citation/reference consistency, heading/terminology wording and numeric cross-references.
Optional model claims are accepted only when their quote is an exact substring of the named
section in this version; anything else is dropped and counted. No rule emits a score, a
probability or an acceptance likelihood.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Severity = Literal["high", "medium", "low"]
Category = Literal["structure", "logic", "innovation", "consistency", "expression"]
Source = Literal["rule", "model"]
RuleStatus = Literal["ran", "not_checkable"]

MAX_ISSUES = 200
MAX_MODEL_CLAIMS = 40
MAX_REASON_CHARS = 500
MAX_FIX_CHARS = 500
MAX_MODEL_QUOTE_CHARS = 1000
EXCERPT_LIMIT = 160
MIN_CLAIM_CHARS = 12

CATEGORY_ORDER: tuple[Category, ...] = (
    "structure",
    "logic",
    "innovation",
    "consistency",
    "expression",
)
CATEGORY_LABELS: dict[str, str] = {
    "structure": "结构",
    "logic": "逻辑",
    "innovation": "创新论证",
    "consistency": "全文一致性",
    "expression": "表达",
}
SEVERITY_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2}
SEVERITY_LABELS: dict[str, str] = {"high": "高", "medium": "中", "low": "低"}

# rule -> (category, Chinese label). Deterministic rules first, then the optional model rules.
RULES: tuple[tuple[str, Category, str], ...] = (
    ("missing_sections", "structure", "章节结构"),
    ("heading_levels", "structure", "标题层级"),
    ("duplicated_claims", "logic", "重复论断"),
    ("citation_reference_consistency", "consistency", "引用与参考文献"),
    ("numeric_cross_reference", "consistency", "数字交叉引用"),
    ("heading_inconsistency", "consistency", "标题一致性"),
    ("terminology_inconsistency", "expression", "术语一致性"),
    ("model_logic", "logic", "AI 逻辑审查"),
    ("model_innovation", "innovation", "AI 创新论证审查"),
)
RULE_META: dict[str, tuple[Category, str]] = {
    rule: (category, label) for rule, category, label in RULES
}
DETERMINISTIC_RULES: tuple[str, ...] = tuple(rule for rule, _, _ in RULES[:7])
MODEL_RULES: tuple[str, ...] = ("model_logic", "model_innovation")

_CITE = re.compile(r"\[\[cite:([a-zA-Z0-9_-]{1,32})\]\]")
_CITE_ANY = re.compile(r"\[\[cite:[^\]]*\]\]")
_CITE_START = "[[cite:"
_HEADING = re.compile(r"^(#{1,6})\s*(.*)$")
_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;])|(?<=\.)(?=\s)")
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
_NUMBER_PREFIX = re.compile(
    r"^\s*(?:第\s*)?(?:[0-9]{1,3}(?:\.[0-9]{1,3})*|[一二三四五六七八九十百]+)"
    r"(?:\s*[.、:：)）]|\s+|章|节)\s*"
)
_HEADING_PUNCT = re.compile(r"[\s:：.。、,，\-—_()（）\[\]【】]+")
_NUMBERED_HEADING = re.compile(r"^\s*([0-9]{1,3}(?:\.[0-9]{1,3})*)\s*[.、:：\s]")
_CHINESE_NUMBERED_HEADING = re.compile(r"^\s*第\s*([0-9]+)\s*[章节]")
_CHINESE_SECTION_REF = re.compile(r"第\s*([0-9]{1,3})\s*[节章]")
_ENGLISH_SECTION_REF = re.compile(
    r"\bSection\s+([0-9]{1,3}(?:\.[0-9]{1,3})*)\b", re.IGNORECASE
)

# Deterministic, deliberately coarse section expectations. Matching is a case-folded substring
# against heading titles so numbering like "3 方法" still counts.
_EXPECTED_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("摘要/Abstract", ("摘要", "abstract")),
    ("方法/Methods", ("方法", "method", "approach", "方法设计")),
    ("结果/Results", ("结果", "result", "experiment", "evaluation", "实验", "评估")),
    ("结论/Conclusion", ("结论", "conclusion", "discussion", "总结", "讨论")),
)


@dataclass(frozen=True)
class Evidence:
    """One verifiable slice of this version. Empty quote means a structural absence."""

    section: str
    section_title: str
    quote: str
    offset_start: int | None
    offset_end: int | None
    note: str | None = None


@dataclass(frozen=True)
class Location:
    section: str
    path: tuple[str, ...]
    paragraph_index: int
    offset_start: int | None
    offset_end: int | None


@dataclass(frozen=True)
class Issue:
    id: str
    source: Source
    category: Category
    rule: str
    severity: Severity
    location: Location
    reason: str
    evidence: tuple[Evidence, ...]
    suggested_fix: str
    ai_assisted: bool
    dropped_evidence: int = 0


@dataclass(frozen=True)
class Coverage:
    rule: str
    category: Category
    label: str
    status: RuleStatus
    issues: int
    note: str | None


@dataclass(frozen=True)
class QualityResult:
    checkable: bool
    reason: str | None
    issues: tuple[Issue, ...]
    total_issues: int
    truncated: bool
    coverage: tuple[Coverage, ...]
    severity_counts: dict[str, int]
    category_counts: dict[str, int]
    dropped_model_claims: int


@dataclass(frozen=True)
class ModelClaim:
    """A raw model claim before server-side evidence validation."""

    category: str
    severity: str
    reason: str
    suggested_fix: str
    section_id: str
    section_title: str
    quote: str


@dataclass(frozen=True)
class _Line:
    source: str
    source_label: str
    index: int
    start: int
    text: str
    stripped: str
    path: tuple[str, ...]
    level: int | None
    title: str | None


def _excerpt(text: str) -> str:
    return _WS.sub(" ", text).strip()[:EXCERPT_LIMIT]


def _line_path(line: _Line) -> tuple[str, ...]:
    if line.level is not None and line.title:
        return (*line.path, line.title)
    return line.path


def _parse(source: str, label: str, text: str) -> list[_Line]:
    lines: list[_Line] = []
    stack: list[tuple[int, str]] = []
    paragraph = 0
    position = 0
    for raw in text.split("\n"):
        stripped = raw.strip()
        if stripped:
            heading = _HEADING.match(raw)
            if heading:
                level = len(heading.group(1))
                title = heading.group(2).strip()
                while stack and stack[-1][0] >= level:
                    stack.pop()
                path = (label, *(item for _, item in stack))
                lines.append(
                    _Line(source, label, paragraph, position, raw, stripped, path, level, title)
                )
                stack.append((level, title))
            else:
                path = (label, *(item for _, item in stack))
                lines.append(
                    _Line(source, label, paragraph, position, raw, stripped, path, None, None)
                )
            paragraph += 1
        position += len(raw) + 1
    return lines


def _det_id(rule: str, line: _Line, offset: int, extra: str) -> str:
    raw = f"{rule}|{line.source}|{line.index}|{offset}|{extra}".encode()
    return f"det-{hashlib.sha1(raw, usedforsecurity=False).hexdigest()[:12]}"


def _model_id(category: str, section: str, offset: int, quote: str, reason: str) -> str:
    raw = f"{category}|{section}|{offset}|{quote}|{reason}".encode()
    return f"ai-{hashlib.sha1(raw, usedforsecurity=False).hexdigest()[:12]}"


def _evidence(line: _Line, start: int | None, end: int | None, note: str | None = None) -> Evidence:
    if start is None or end is None:
        return Evidence(line.source, line.source_label, _excerpt(line.stripped), None, None, note)
    return Evidence(
        line.source,
        line.source_label,
        line.text[start:end],
        line.start + start,
        line.start + end,
        note,
    )


def _issue(
    *,
    rule: str,
    severity: Severity,
    line: _Line,
    start: int,
    end: int,
    extra: str,
    reason: str,
    suggested_fix: str,
    evidence: tuple[Evidence, ...] | None = None,
    source: Source = "rule",
    category: Category | None = None,
    ai_assisted: bool = False,
) -> Issue:
    rule_category = category or RULE_META[rule][0]
    return Issue(
        id=_det_id(rule, line, start, extra),
        source=source,
        category=rule_category,
        rule=rule,
        severity=severity,
        location=Location(
            line.source,
            _line_path(line),
            line.index,
            line.start + start,
            line.start + end,
        ),
        reason=reason,
        evidence=evidence or (_evidence(line, start, end),),
        suggested_fix=suggested_fix,
        ai_assisted=ai_assisted,
    )


def _structure_issues(
    parsed: dict[str, list[_Line]], chapters: Sequence[Mapping[str, object]]
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    draft_headings = [line for line in parsed["draft"] if line.level is not None]
    outline_headings = [line for line in parsed["outline"] if line.level is not None]
    chosen = draft_headings if draft_headings else outline_headings
    if not chosen and not chapters:
        available_lines = parsed["draft"] or parsed["outline"]
        anchor = available_lines[0] if available_lines else None
        if anchor is not None:
            findings.append(
                _issue(
                    rule="missing_sections",
                    severity="high",
                    line=anchor,
                    start=0,
                    end=0,
                    extra="no-structure",
                    reason="稿件没有 Markdown 标题，也没有保存章节列表，无法核对章节结构。",
                    suggested_fix="用 #、## 标题标出章节，或在大纲中列出计划章节后再复查。",
                    evidence=(
                        Evidence(
                            anchor.source,
                            anchor.source_label,
                            "",
                            None,
                            None,
                            "本版本没有可识别的章节标题",
                        ),
                    ),
                )
            )
        return findings, "ran", "未检测到 Markdown 标题或章节列表"
    if not chosen:
        return findings, "ran", "只有章节标题，没有 Markdown 标题；正文结构未按标题核对"
    if len(chosen) >= 2:
        titles = [line.title.casefold() for line in chosen if line.title]
        anchor = chosen[0]
        for label, aliases in _EXPECTED_SECTIONS:
            if any(alias.casefold() in title for title in titles for alias in aliases):
                continue
            findings.append(
                _issue(
                    rule="missing_sections",
                    severity="low",
                    line=anchor,
                    start=0,
                    end=0,
                    extra=f"expected:{label}",
                    reason=f"未检测到常见章节「{label}」的标题（启发式，按标题别名判断）。",
                    suggested_fix=f"如论文确实需要「{label}」，补充对应章节标题；若不需要可忽略。",
                    evidence=(
                        _evidence(
                            anchor,
                            None,
                            None,
                            f"已检测到的标题：{'、'.join(title for title in titles[:8])}",
                        ),
                    ),
                )
            )
        return findings, "ran", "按标题别名启发式核对常见章节"
    return findings, "ran", "标题少于两条，只核对是否缺失全部结构"


def _heading_level_issues(
    parsed: dict[str, list[_Line]],
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    found = False
    for source in ("outline", "draft"):
        previous: int | None = None
        for line in parsed[source]:
            if line.level is None:
                continue
            found = True
            if not (line.title or "").strip():
                findings.append(
                    _issue(
                        rule="heading_levels",
                        severity="medium",
                        line=line,
                        start=0,
                        end=len(line.text),
                        extra="empty-title",
                        reason=f"标题层级 H{line.level} 没有标题文字。",
                        suggested_fix="补上标题文字，或删除空标题。",
                    )
                )
            if previous is not None and line.level > previous + 1:
                findings.append(
                    _issue(
                        rule="heading_levels",
                        severity="medium",
                        line=line,
                        start=0,
                        end=len(line.text),
                        extra=f"skip:{previous}:{line.level}",
                        reason=f"标题层级从 H{previous} 跳到 H{line.level}，结构层级可能缺失。",
                        suggested_fix=f"补上中间层级的标题，或把当前标题调整为 H{previous + 1}。",
                    )
                )
            previous = line.level
    if not found:
        return findings, "not_checkable", "未检测到 Markdown 标题，无法检查层级"
    return findings, "ran", None


def _sentences(raw: str):
    cursor = 0
    for part in _SENTENCE_SPLIT.split(raw):
        if part:
            stripped = part.strip()
            if stripped:
                lead = len(part) - len(part.lstrip())
                start = cursor + lead
                yield stripped, start, start + len(stripped)
        cursor += len(part)


def _claim_key(text: str) -> str:
    normalised = _CITE_ANY.sub(" [[cite]] ", text)
    normalised = _WS.sub(" ", normalised).strip().casefold()
    return normalised.rstrip("。！？!?；;. ")


def _duplicated_claim_issues(
    parsed: dict[str, list[_Line]],
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    seen: dict[str, tuple[_Line, int, int, str]] = {}
    checked = False
    for source in ("outline", "draft"):
        for line in parsed[source]:
            if line.level is not None:
                continue
            for text, start, end in _sentences(line.text):
                key = _claim_key(text)
                if len(key) < MIN_CLAIM_CHARS:
                    continue
                checked = True
                first = seen.get(key)
                if first is None:
                    seen[key] = (line, start, end, text)
                    continue
                first_line, first_start, first_end, first_text = first
                findings.append(
                    _issue(
                        rule="duplicated_claims",
                        severity="medium",
                        line=line,
                        start=start,
                        end=end,
                        extra=key[:60],
                        reason=(
                            f"同一论断已在{first_line.source_label}第 "
                            f"{first_line.index + 1} 段出现：「{_excerpt(first_text)}」"
                        ),
                        suggested_fix="删除或合并重复论断，只保留一处；若两处含义不同，改写措辞并说明区别。",
                        evidence=(
                            _evidence(line, start, end, "重复出现的位置"),
                            _evidence(first_line, first_start, first_end, "首次出现的位置"),
                        ),
                    )
                )
    if not checked:
        return findings, "not_checkable", "未检测到足够长的正文句子，无法检查重复论断"
    return findings, "ran", None


def _citation_issues(
    all_lines: list[_Line], bound_keys: set[str]
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    for line in all_lines:
        for match in _CITE.finditer(line.text):
            key = match.group(1)
            if key in bound_keys:
                continue
            findings.append(
                _issue(
                    rule="citation_reference_consistency",
                    severity="high",
                    line=line,
                    start=match.start(),
                    end=match.end(),
                    extra=key,
                    reason=f"引用键「{key}」没有绑定到本项目当前版本的原文来源。",
                    suggested_fix="在写作工作区重新绑定该引用键，或删除这条引用标记。",
                )
            )
        if _CITE_START in _CITE.sub("", line.text):
            start = line.text.find(_CITE_START)
            findings.append(
                _issue(
                    rule="citation_reference_consistency",
                    severity="high",
                    line=line,
                    start=start,
                    end=min(len(line.text), start + len(_CITE_START)),
                    extra="invalid-marker",
                    reason="引用标记格式无效，应为 [[cite:键]]。",
                    suggested_fix=(
                        "把引用标记改成 [[cite:键]]，键只能包含字母、数字、下划线或连字符。"
                    ),
                )
            )
    return findings, "ran", None


def _kind(label: str) -> str:
    return "表" if label.casefold() in {"表", "table"} else "图"


def _looks_like_reference(remainder: str) -> bool:
    return remainder.casefold().startswith(_REFERENCE_VERBS)


def _numeric_cross_reference_issues(
    parsed: dict[str, list[_Line]], all_lines: list[_Line]
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    definitions: dict[tuple[str, int], list[_Line]] = {}
    references: list[tuple[tuple[str, int], _Line, int, int]] = []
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
            pair = (_kind(match.group(1)), int(match.group(2)))
            references.append((pair, line, match.start(), match.end()))

    reported: set[tuple[object, ...]] = set()
    for pair, line, start, end in references:
        if pair in definitions:
            continue
        marker = (pair, line.source, line.index, start)
        if marker in reported:
            continue
        reported.add(marker)
        findings.append(
            _issue(
                rule="numeric_cross_reference",
                severity="medium",
                line=line,
                start=start,
                end=end,
                extra=f"{pair[0]}:{pair[1]}",
                reason=f"正文引用了「{pair[0]} {pair[1]}」，但本版本没有对应图注或表注。",
                suggested_fix=f"补充「{pair[0]} {pair[1]}」的图注/表注，或改正引用编号。",
            )
        )

    numbered: set[str] = set()
    for source in ("outline", "draft"):
        for line in parsed[source]:
            if line.level is None or not line.title:
                continue
            heading_match = _NUMBERED_HEADING.match(
                line.title
            ) or _CHINESE_NUMBERED_HEADING.match(line.title)
            if heading_match:
                numbered.add(heading_match.group(1))

    section_findings: list[Issue] = []
    section_refs = 0
    for line in all_lines:
        if line.level is not None:
            continue
        for pattern in (_CHINESE_SECTION_REF, _ENGLISH_SECTION_REF):
            for match in pattern.finditer(line.text):
                section_refs += 1
                number = match.group(1)
                section_marker = ("section", number, line.source, line.index, match.start())
                if section_marker in reported:
                    continue
                if not numbered:
                    reported.add(section_marker)
                    section_findings.append(
                        _issue(
                            rule="numeric_cross_reference",
                            severity="medium",
                            line=line,
                            start=match.start(),
                            end=match.end(),
                            extra=f"section-unumbered:{number}",
                            reason=(
                                f"正文引用了第 {number} 节，但没有该编号的标题"
                                "（稿件标题没有编号）。"
                            ),
                            suggested_fix="给标题加编号（如「3 方法」），或把引用改成标题名称。",
                        )
                    )
                elif number not in numbered:
                    reported.add(section_marker)
                    section_findings.append(
                        _issue(
                            rule="numeric_cross_reference",
                            severity="medium",
                            line=line,
                            start=match.start(),
                            end=match.end(),
                            extra=f"section-missing:{number}",
                            reason=f"正文引用了第 {number} 节，但没有该编号的标题。",
                            suggested_fix=f"改正章节编号，或补上第 {number} 节的标题。",
                        )
                    )
    findings.extend(section_findings)

    if not definitions and not numbered and section_refs == 0 and not references:
        return findings, "not_checkable", "未检测到图注、表注或编号章节引用，数字交叉引用无法检查"
    return findings, "ran", "按图注/表注与带编号标题做启发式核对"


def _normalise_heading(title: str) -> str:
    without_number = _NUMBER_PREFIX.sub("", title.strip())
    return _HEADING_PUNCT.sub("", without_number).casefold()


def _heading_inconsistency_issues(
    parsed: dict[str, list[_Line]],
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    seen: dict[str, _Line] = {}
    found = False
    for source in ("outline", "draft"):
        for line in parsed[source]:
            if line.level is None or not (line.title or "").strip():
                continue
            found = True
            key = _normalise_heading(line.title or "")
            if not key:
                continue
            first = seen.get(key)
            if first is None:
                seen[key] = line
                continue
            if first.title == line.title and first.level == line.level:
                continue
            reason = (
                f"标题「{line.title}」与{first.source_label}第 {first.index + 1} 段的"
                f"「{first.title}」写法或层级不一致。"
            )
            findings.append(
                _issue(
                    rule="heading_inconsistency",
                    severity="low",
                    line=line,
                    start=0,
                    end=len(line.text),
                    extra=f"heading:{key}",
                    reason=reason,
                    suggested_fix="统一标题编号、标点和层级；同一章节只保留一种写法。",
                    evidence=(
                        _evidence(line, 0, len(line.text), "当前写法"),
                        _evidence(first, 0, len(first.text), "首次写法"),
                    ),
                )
            )
    if not found:
        return findings, "not_checkable", "未检测到 Markdown 标题，无法检查标题一致性"
    return findings, "ran", None


def _terminology_issues(
    all_lines: list[_Line], terms: Sequence[Mapping[str, object]]
) -> tuple[list[Issue], RuleStatus, str | None]:
    findings: list[Issue] = []
    usable = 0
    seen_terms: set[str] = set()
    for term in terms:
        source = term.get("source")
        if not isinstance(source, str) or len(source.strip()) < 2:
            continue
        canonical = source.strip()
        if canonical.casefold() in seen_terms:
            continue
        seen_terms.add(canonical.casefold())
        usable += 1
        # Whitespace inside a canonical term is allowed to vary, so "machine  learning"
        # is still recognised as a variant of the glossary term "machine learning".
        tokens = canonical.split()
        pattern = re.compile(r"\s+".join(re.escape(token) for token in tokens), re.IGNORECASE)
        variant: tuple[_Line, int, int, str] | None = None
        canonical_hit: tuple[_Line, int, int] | None = None
        for line in all_lines:
            for match in pattern.finditer(line.text):
                if match.group(0) == canonical:
                    if canonical_hit is None:
                        canonical_hit = (line, match.start(), match.end())
                elif variant is None:
                    variant = (line, match.start(), match.end(), match.group(0))
        if variant is None:
            continue
        line, start, end, actual = variant
        evidence = [_evidence(line, start, end, "当前写法")]
        if canonical_hit is not None:
            evidence.append(_evidence(*canonical_hit, "术语表写法"))
        findings.append(
            _issue(
                rule="terminology_inconsistency",
                severity="low",
                line=line,
                start=start,
                end=end,
                extra=canonical.casefold(),
                reason=f"术语「{actual}」与项目术语表的写法「{canonical}」大小写或空格不一致。",
                suggested_fix=f"按术语表统一写成「{canonical}」。",
                evidence=tuple(evidence),
            )
        )
    if not usable:
        return findings, "not_checkable", "项目术语表为空，无法检查术语一致性"
    return findings, "ran", None


def _section_titles() -> dict[str, str]:
    return {"outline": "大纲", "draft": "草稿"}


def _paragraph_index(text: str, offset: int) -> int:
    line_start = text.rfind("\n", 0, offset) + 1
    return sum(1 for raw in text[:line_start].split("\n") if raw.strip())


def _line_at(lines: list[_Line], offset: int) -> _Line | None:
    for line in lines:
        if line.start <= offset <= line.start + len(line.text):
            return line
    return lines[0] if lines else None


def validate_model_claims(
    claims: Sequence[ModelClaim],
    sections: Mapping[str, tuple[str, str]],
    parsed: dict[str, list[_Line]],
) -> tuple[list[Issue], int]:
    """Accept only claims whose quote is an exact substring of the named section.

    A claim is dropped (and counted) when its category, severity, text, section, title or quote
    cannot be checked against this version. Dropping one claim never removes the others.
    """
    issues: list[Issue] = []
    dropped = 0
    seen: set[str] = set()
    for claim in claims:
        category = claim.category.strip()
        severity = claim.severity.strip()
        reason = claim.reason.strip()[:MAX_REASON_CHARS]
        fix = claim.suggested_fix.strip()[:MAX_FIX_CHARS]
        section_id = claim.section_id.strip()
        quote = claim.quote.strip()
        section = sections.get(section_id)
        if (
            category not in {"logic", "innovation"}
            or severity not in SEVERITY_ORDER
            or not reason
            or not fix
            or section is None
            or claim.section_title.strip() != section[0]
            or not quote
            or len(quote) > MAX_MODEL_QUOTE_CHARS
        ):
            dropped += 1
            continue
        text = section[1]
        start = text.find(quote)
        if start < 0:
            dropped += 1
            continue
        end = start + len(quote)
        line = _line_at(parsed[section_id], start)
        if line is None:
            dropped += 1
            continue
        issue_id = _model_id(category, section_id, start, quote, reason)
        if issue_id in seen:
            dropped += 1
            continue
        seen.add(issue_id)
        rule = "model_logic" if category == "logic" else "model_innovation"
        issues.append(
            Issue(
                id=issue_id,
                source="model",
                category=category,  # type: ignore[arg-type]
                rule=rule,
                severity=severity,  # type: ignore[arg-type]
                location=Location(
                    section_id,
                    _line_path(line),
                    _paragraph_index(text, start),
                    start,
                    end,
                ),
                reason=reason,
                evidence=(
                    Evidence(
                        section_id,
                        section[0],
                        quote,
                        start,
                        end,
                        "模型意见的原文证据，已由服务端在本版本核对",
                    ),
                ),
                suggested_fix=fix,
                ai_assisted=True,
            )
        )
    return issues, dropped


def _not_checkable_coverage(note: str, include_model: bool) -> tuple[Coverage, ...]:
    return tuple(
        Coverage(
            rule,
            category,
            label,
            "not_checkable",
            0,
            note if not rule.startswith("model_") else (
                note if not include_model else "稿件无可检查内容，未调用模型"
            ),
        )
        for rule, category, label in RULES
    )


def _sort_key(issue: Issue):
    return (
        CATEGORY_ORDER.index(issue.category),
        SEVERITY_ORDER[issue.severity],
        ("outline", "draft", "chapters").index(
            issue.location.section if issue.location.section in {"outline", "draft"} else "chapters"
        )
        if issue.location.section in {"outline", "draft", "chapters"}
        else 9,
        issue.location.paragraph_index,
        issue.location.offset_start if issue.location.offset_start is not None else -1,
        issue.rule,
        issue.id,
    )


def assess_manuscript(
    title: str,
    outline: str,
    draft: str,
    chapters: Sequence[Mapping[str, object]] | None = None,
    bound_keys: set[str] | None = None,
    glossary_terms: Sequence[Mapping[str, object]] | None = None,
    model_claims: Sequence[ModelClaim] | None = None,
    include_model: bool = False,
    limit: int = MAX_ISSUES,
) -> QualityResult:
    """Build one version-bound report; a pure function of its arguments.

    `model_claims` are raw model items and are validated here. Passing `include_model=True` with
    no claims still marks the model rules as run with zero findings; `include_model=False` marks
    them not checkable. No argument ever carries a score or probability.
    """
    del title  # kept so callers pass the whole version explicitly
    outline_text = outline if isinstance(outline, str) else ""
    draft_text = draft if isinstance(draft, str) else ""
    chapter_rows = chapters or ()
    keys = set(bound_keys or ())
    terms = glossary_terms or ()

    if not outline_text.strip() and not draft_text.strip():
        reason = "当前稿件版本没有可检查的大纲或草稿"
        return QualityResult(
            checkable=False,
            reason=reason,
            issues=(),
            total_issues=0,
            truncated=False,
            coverage=_not_checkable_coverage(reason, include_model),
            severity_counts={"high": 0, "medium": 0, "low": 0},
            category_counts={category: 0 for category in CATEGORY_ORDER},
            dropped_model_claims=0,
        )

    parsed = {
        "outline": _parse("outline", "大纲", outline_text),
        "draft": _parse("draft", "草稿", draft_text),
    }
    all_lines = parsed["outline"] + parsed["draft"]

    structure, structure_status, structure_note = _structure_issues(parsed, chapter_rows)
    levels, levels_status, levels_note = _heading_level_issues(parsed)
    duplicates, duplicates_status, duplicates_note = _duplicated_claim_issues(parsed)
    citations, citations_status, citations_note = _citation_issues(all_lines, keys)
    numeric, numeric_status, numeric_note = _numeric_cross_reference_issues(parsed, all_lines)
    headings, headings_status, headings_note = _heading_inconsistency_issues(parsed)
    terminology, terminology_status, terminology_note = _terminology_issues(all_lines, terms)

    model_issues: list[Issue] = []
    dropped = 0
    if include_model and model_claims is not None:
        sections = {
            section_id: (_section_titles()[section_id], text)
            for section_id, text in (("outline", outline_text), ("draft", draft_text))
            if text.strip()
        }
        model_issues, dropped = validate_model_claims(model_claims, sections, parsed)
    model_by_rule = {
        "model_logic": [issue for issue in model_issues if issue.rule == "model_logic"],
        "model_innovation": [issue for issue in model_issues if issue.rule == "model_innovation"],
    }

    per_rule: dict[str, list[Issue]] = {
        "missing_sections": structure,
        "heading_levels": levels,
        "duplicated_claims": duplicates,
        "citation_reference_consistency": citations,
        "numeric_cross_reference": numeric,
        "heading_inconsistency": headings,
        "terminology_inconsistency": terminology,
    }
    statuses: dict[str, tuple[RuleStatus, str | None]] = {
        "missing_sections": (structure_status, structure_note),
        "heading_levels": (levels_status, levels_note),
        "duplicated_claims": (duplicates_status, duplicates_note),
        "citation_reference_consistency": (citations_status, citations_note),
        "numeric_cross_reference": (numeric_status, numeric_note),
        "heading_inconsistency": (headings_status, headings_note),
        "terminology_inconsistency": (terminology_status, terminology_note),
    }
    if include_model:
        note = (
            f"已丢弃 {dropped} 条无法在本版本核对的模型意见"
            if dropped
            else "模型意见引文已逐条用本版本原文核对"
        )
        statuses["model_logic"] = ("ran", note)
        statuses["model_innovation"] = ("ran", note)
        per_rule["model_logic"] = model_by_rule["model_logic"]
        per_rule["model_innovation"] = model_by_rule["model_innovation"]
    else:
        note = "未启用模型辅助，逻辑与创新论证未做模型审查"
        statuses["model_logic"] = ("not_checkable", note)
        statuses["model_innovation"] = ("not_checkable", note)
        per_rule["model_logic"] = []
        per_rule["model_innovation"] = []

    ordered = [issue for rule, _, _ in RULES for issue in per_rule[rule]]
    ordered.sort(key=_sort_key)
    total = len(ordered)
    cap = max(0, limit)
    shown = tuple(ordered[:cap])
    severity_counts = {
        name: sum(issue.severity == name for issue in ordered)
        for name in ("high", "medium", "low")
    }
    category_counts: dict[str, int] = {
        category: sum(issue.category == category for issue in ordered)
        for category in CATEGORY_ORDER
    }
    return QualityResult(
        checkable=True,
        reason=None,
        issues=shown,
        total_issues=total,
        truncated=total > cap,
        coverage=tuple(
            Coverage(
                rule,
                category,
                label,
                statuses[rule][0],
                len(per_rule[rule]),
                statuses[rule][1],
            )
            for rule, category, label in RULES
        ),
        severity_counts=severity_counts,
        category_counts=category_counts,
        dropped_model_claims=dropped,
    )
