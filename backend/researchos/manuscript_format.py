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
