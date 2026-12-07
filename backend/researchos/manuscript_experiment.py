"""Deterministic manuscript/experiment consistency engine (WRITE-10).

The engine is independent of the database and HTTP layer. It receives one saved manuscript
version as plain text plus immutable experiment-run snapshots and returns findings, so the
same inputs always produce the same stable IDs and order. It never fills in a missing value or
picks one ambiguous run: anything that cannot be resolved uniquely is reported as
``unverifiable``. An optional model pass is only a source of candidate qualitative findings;
every quote is checked against the named section of the same version.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from math import isfinite

MAX_FINDINGS = 200
MAX_CLAIMS = 200
MAX_RUNS = 200
MAX_TABLES = 50
MAX_RECORDED = 5
MAX_QUOTE_CHARS = 600
MAX_REASON_CHARS = 1000
MAX_FIX_CHARS = 500
MAX_LINE_CHARS = 600

SAMPLE_METRIC_NAMES = frozenset({"n", "samples", "sample_size", "样本数", "样本量"})
CROSS_SECTIONS = ("abstract", "introduction", "results", "conclusion")
SECTION_ORDER = {"outline": 0, "draft": 1}
CATEGORY_ORDER = {"numeric": 0, "table": 1, "cross_section": 2, "numbering": 3, "model": 4}
SEVERITY_ORDER = {"high": 0, "warning": 1, "info": 2}
SOURCE_ORDER = {"rule": 0, "model": 1}

_HEADING = re.compile(r"^(#{1,6})\s*(.*)$")
_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_NUMBERED_ITEM = re.compile(r"^\s*(?:\[\d+\]|\d+[.)、])")
_NUMBER = re.compile(r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_WHITESPACE = re.compile(r"\s+")

_CANONICAL_ALIASES = (
    ("abstract", ("摘要", "abstract")),
    ("introduction", ("引言", "绪论", "introduction", "intro")),
    ("results", ("结果", "实验结果", "results", "experiment", "evaluation", "experiments")),
    ("conclusion", ("结论", "总结", "conclusions", "conclusion")),
)

_SAMPLE_PATTERNS = (
    re.compile(r"(?:样本(?:数|量)?)\s*(?:为|是|约|[:：=])?\s*([0-9][0-9,]*)"),
    re.compile(r"(?<![A-Za-z])n\s*[:=]\s*([0-9][0-9,]*)", re.IGNORECASE),
    re.compile(r"([0-9][0-9,]*)\s*个?\s*样本"),
)

_SEPARATOR = re.compile(r"\s*(?:为|是|等于|达到|达到了|[:：=＝])\s*")
_DELTA = re.compile(
    r"^\s*(?:提升|降低|增加|减少|提高|上升|下降|improve[sd]?|increase[sd]?|decrease[sd]?)",
    re.IGNORECASE,
)
_OPERATOR = re.compile(
    r"^(?P<op>>=|≥|=>|≧|大于等于|不少于|至少|"
    r"<=|≤|=<|≦|小于等于|不超过|至多|最多|"
    r"≈|~=|约等于|大约为?|约为?|近似|between|介于|"
    r">|＞|大于|高于|超过|多于|"
    r"<|＜|小于|低于|少于|"
    r"=|＝)",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    r"^(?:between|介于)\s*(?P<a>[-+]?\d[\d,]*(?:\.\d+)?)\s*"
    r"(?:and|和|与|至|到|~|～|–|—|-)\s*"
    r"(?P<b>[-+]?\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_RANGE = re.compile(
    r"^(?P<a>[-+]?\d[\d,]*(?:\.\d+)?)\s*(?:到|至|~|～|–|—)\s*"
    r"(?P<b>[-+]?\d[\d,]*(?:\.\d+)?)",
)

_ORDER_TERMS = (
    (
        re.compile(r"优于|好于|强于|胜过|outperform\w*|better\s+than|surpass\w*|beat\w*", re.I),
        "better",
    ),
    (re.compile(r"差于|不如|弱于|underperform\w*|worse\s+than", re.I), "worse"),
    (re.compile(r"高于|大于|超过|多于|greater\s+than|higher\s+than", re.I), "greater"),
    (re.compile(r"低于|小于|少于|less\s+than|lower\s+than", re.I), "less"),
    (re.compile(r"≈|约等于|相近|相当|comparable|similar", re.I), "approx"),
    (re.compile(r">|＞"), "greater"),
    (re.compile(r"<|＜"), "less"),
)

_CAPTION = re.compile(
    r"^\s*(?P<label>图|表|Figure|Fig\.?|Table)\s*(?P<number>\d{1,4})\s*"
    r"(?:[.．:：、\-—]\s*|\s+)(?P<title>\S.*)$",
    re.IGNORECASE,
)
_FIGURE = re.compile(r"(?P<label>图|表|Figure|Fig\.?|Table)\s*(?P<number>\d{1,4})", re.IGNORECASE)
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
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
_HEADER_UNIT = re.compile(r"^(?P<name>.+?)\s*[（(]\s*(?P<unit>[^)）]+?)\s*[)）]\s*$")
_SORT = re.compile(
    r"(?:按|sorted\s+by|sort\s+by)\s*(?P<metric>[^，,。;；]+?)\s*"
    r"(?P<direction>降序|升序|descending|ascending|desc|asc|↓|↑)",
    re.IGNORECASE,
)
_META_COLUMNS = frozenset(
    {"dataset", "数据集", "data", "method", "方法", "model", "模型", "seed", "种子",
     "rank", "排名", "#", "setting", "设置"}
)

_OURS_TERMS = frozenset(
    {"ours", "our", "our method", "our approach", "our model", "我们", "我们的",
     "本文", "本文方法", "本方法", "该方法", "proposed", "proposed method"}
)
_BASELINE_TERMS = frozenset(
    {"baseline", "the baseline", "baseline method", "基线", "对照", "对照组"}
)
_LOWER_BETTER = re.compile(
    r"loss|error|\berr\b|latency|perplex|rmse|mae|mse|wer|cer|time|cost|failure|fid|"
    r"distance|耗时|错误|误差|损失|延迟|时间|成本",
    re.IGNORECASE,
)
_HIGHER_BETTER = re.compile(
    r"acc|accuracy|f1|auc|precision|recall|bleu|rouge|score|throughput|"
    r"准确|精确|召回|分数|得分|吞吐|成功",
    re.IGNORECASE,
)


def _norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _norm_unit(value: str) -> str:
    unit = unicodedata.normalize("NFKC", value).strip().casefold()
    return "percent" if unit in {"%", "％", "percent", "percentage", "百分比"} else unit


def _round_places(value: float, places: int) -> float:
    quantum = Decimal(1).scaleb(-places)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _number(text: str) -> float:
    return float(text.replace(",", "").strip())


def _precision(text: str) -> int:
    cleaned = text.replace(",", "").strip()
    return len(cleaned.split(".", 1)[1]) if "." in cleaned else 0


def _clip(text: str, limit: int) -> str:
    return text.strip()[:limit]


def _canonical(title: str) -> str:
    value = _norm(title)
    value = re.sub(r"^[\d\s._、。:：\-]+", "", value)
    for key, aliases in _CANONICAL_ALIASES:
        for alias in aliases:
            if value == alias or value.startswith(alias + " ") or value.startswith(alias + "：") \
                    or value.startswith(alias + ":"):
                return key
    return "body"


def _stable_id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:20]
    return f"{prefix}-{digest}"


# --- input/output data --------------------------------------------------------------


@dataclass(frozen=True)
class Metric:
    run_id: str
    run_title: str
    method: str
    dataset: str
    dataset_key: str
    metric_name: str
    metric_unit: str
    value: float
    outcome: str
    seed: int


@dataclass(frozen=True)
class Run:
    run_id: str
    title: str
    method: str
    dataset: str
    dataset_key: str
    seed: int
    outcome: str
    metrics: tuple[Metric, ...]


@dataclass(frozen=True)
class Location:
    section: str
    canonical: str
    path: tuple[str, ...]
    paragraph: int
    char_start: int
    char_end: int
    sentence: str


@dataclass(frozen=True)
class Claim:
    kind: str
    metric_name: str
    metric_unit: str | None
    operator: str
    value: float
    value_end: float | None
    precision: int
    location: Location
    left_label: str | None = None
    right_label: str | None = None
    left_method: str | None = None
    right_method: str | None = None
    dataset_key: str | None = None
    ambiguous_method: bool = False


@dataclass(frozen=True)
class Evidence:
    section: str
    section_title: str
    quote: str
    offset_start: int
    offset_end: int
    note: str | None


@dataclass(frozen=True)
class TableCellRef:
    index: int
    number: int | None
    caption: str | None
    row: int
    column: int
    row_label: str
    column_label: str
    cell_value: float | None


@dataclass(frozen=True)
class TableInfo:
    index: int
    number: int | None
    caption: str | None
    section: str
    paragraph: int
    rows: int
    columns: int
    cells_checked: int
    mismatches: int


@dataclass(frozen=True)
class Finding:
    id: str
    source: str
    category: str
    type: str
    status: str
    severity: str
    message: str
    why_uncertain: str
    location: Location | None
    claim: Claim | None
    recorded: tuple[Metric, ...]
    table: TableCellRef | None
    evidence: tuple[Evidence, ...]
    source_ids: tuple[str, ...]
    reasons: tuple[str, ...]
    suggested_fix: str | None
    ai_assisted: bool


@dataclass(frozen=True)
class Coverage:
    rule: str
    label: str
    status: str
    findings: int
    note: str | None


@dataclass(frozen=True)
class ModelCandidate:
    category: str
    severity: str
    reason: str
    suggested_fix: str
    section_id: str
    section_title: str
    quote: str


@dataclass(frozen=True)
class ConsistencyResult:
    findings: tuple[Finding, ...]
    total_findings: int
    truncated: bool
    counts: dict[str, object]
    coverage: tuple[Coverage, ...]
    tables: tuple[TableInfo, ...]
    claims_extracted: int
    runs_considered: int
    dropped_model_findings: int
    empty_reasons: tuple[str, ...]


@dataclass(frozen=True)
class _Line:
    section: str
    index: int
    start: int
    text: str
    path: tuple[str, ...]
    level: int | None
    title: str | None
    canonical: str


@dataclass(frozen=True)
class _Table:
    index: int
    number: int | None
    caption: str | None
    section: str
    header: _Line
    columns: tuple[str, ...]
    rows: tuple[tuple[_Line, tuple[str, ...]], ...]
    cells_checked: int = 0
    mismatches: int = 0


# --- parsing ------------------------------------------------------------------------


def _parse_source(section: str, label: str, text: str) -> list[_Line]:
    lines: list[_Line] = []
    stack: list[tuple[int, str, str]] = []
    paragraph = 0
    offset = 0
    for raw in text.splitlines():
        if raw.strip():
            heading = _HEADING.match(raw)
            if heading:
                level = len(heading.group(1))
                title = heading.group(2).strip()
                while stack and stack[-1][0] >= level:
                    stack.pop()
                canonical = _canonical(title) if title else (stack[-1][2] if stack else "body")
                path = (label, *(item for _, item, _ in stack))
                lines.append(
                    _Line(section, paragraph, offset, raw.strip(), path, level, title, canonical)
                )
                stack.append((level, title, canonical))
            else:
                path = (label, *(item for _, item, _ in stack))
                canonical = stack[-1][2] if stack else "body"
                lines.append(
                    _Line(section, paragraph, offset, raw.strip(), path, None, None, canonical)
                )
            paragraph += 1
        offset += len(raw) + 1
    return lines


def _sentences(line: _Line):
    if line.level is not None or _NUMBERED_ITEM.match(line.text):
        return
    for match in _SENTENCE.finditer(line.text):
        raw = match.group()
        left = len(raw) - len(raw.lstrip())
        right = len(raw.rstrip())
        if right <= left:
            continue
        start = line.start + match.start() + left
        end = line.start + match.start() + right
        yield start, end, line.text[match.start() : match.start() + right].strip()


def _location(line: _Line, start: int, end: int, sentence: str) -> Location:
    return Location(
        section=line.section,
        canonical=line.canonical,
        path=line.path,
        paragraph=line.index,
        char_start=start,
        char_end=end,
        sentence=_clip(sentence, MAX_LINE_CHARS),
    )


def _metric_variants(runs: Sequence[Run]) -> list[tuple[str, str]]:
    variants: dict[str, str] = {}
    for run in runs:
        for metric in run.metrics:
            name = metric.metric_name.strip()
            key = _norm(name)
            if key and key not in variants and key not in SAMPLE_METRIC_NAMES:
                variants[key] = name
    return sorted(
        ((name, key) for key, name in variants.items()),
        key=lambda item: (-len(item[0]), item[0]),
    )


def _find_metrics(sentence: str, variants: Sequence[tuple[str, str]]) -> list[tuple[int, int, str]]:
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, int, str]] = []
    for name, _key in variants:
        for match in re.finditer(re.escape(name), sentence, re.IGNORECASE):
            if any(match.start() < right and left < match.end() for left, right in taken):
                continue
            taken.append((match.start(), match.end()))
            found.append((match.start(), match.end(), name))
    return sorted(found)


def _unit_after(sentence: str, index: int) -> str | None:
    tail = sentence[index : index + 16].lstrip()
    if tail[:1] in {"%", "％"}:
        return "percent"
    match = re.match(r"(?:percent|percentage|百分比)", tail, re.IGNORECASE)
    return "percent" if match else None


def _number_at(sentence: str, index: int) -> tuple[float, int, str, int] | None:
    tail = sentence[index : index + 40]
    match = _NUMBER.match(tail.lstrip())
    if match is None:
        return None
    token = match.group()
    return _number(token), _precision(token), token, index + (len(tail) - len(tail.lstrip()))


def _extract_numeric_claims(
    lines: Sequence[_Line], variants: Sequence[tuple[str, str]], table_lines: set[tuple[str, int]]
) -> tuple[list[Claim], bool]:
    claims: list[Claim] = []
    for line in lines:
        if (line.section, line.index) in table_lines:
            continue
        for start, end, sentence in _sentences(line) or ():
            location = _location(line, start, end, sentence)
            for _name_start, name_end, name in _find_metrics(sentence, variants):
                tail = sentence[name_end : name_end + 80]
                leading = len(tail) - len(tail.lstrip())
                window = tail.lstrip()
                between = _BETWEEN.match(window)
                if between:
                    a, b = between.group("a"), between.group("b")
                    if len(claims) >= MAX_CLAIMS:
                        return claims, True
                    claims.append(
                        Claim(
                            kind="metric",
                            metric_name=name,
                            metric_unit=_unit_after(sentence, name_end + leading + between.end()),
                            operator="between",
                            value=_number(a),
                            value_end=_number(b),
                            precision=max(_precision(a), _precision(b)),
                            location=location,
                        )
                    )
                    continue
                range_match = _RANGE.match(window)
                if range_match:
                    a, b = range_match.group("a"), range_match.group("b")
                    if len(claims) >= MAX_CLAIMS:
                        return claims, True
                    claims.append(
                        Claim(
                            kind="metric",
                            metric_name=name,
                            metric_unit=_unit_after(
                                sentence, name_end + leading + range_match.end()
                            ),
                            operator="between",
                            value=_number(a),
                            value_end=_number(b),
                            precision=max(_precision(a), _precision(b)),
                            location=location,
                        )
                    )
                    continue
                if _DELTA.match(window):
                    continue
                separator = _SEPARATOR.match(window)
                offset = separator.end() if separator else 0
                operator_match = _OPERATOR.match(window[offset:])
                operator: str | None = "="
                number_offset = offset
                if operator_match:
                    raw = operator_match.group("op")
                    operator = {
                        ">=": ">=", "≥": ">=", "=>": ">=", "≧": ">=", "＞=": ">=",
                        "<=": "<=", "≤": "<=", "=<": "<=", "≦": "<=", "＜=": "<=",
                        ">": ">", "＞": ">",
                        "<": "<", "＜": "<",
                        "＝": "=",
                        "大于": ">", "高于": ">", "超过": ">", "多于": ">",
                        "小于": "<", "低于": "<", "少于": "<",
                        "大于等于": ">=", "不少于": ">=", "至少": ">=",
                        "小于等于": "<=", "不超过": "<=", "至多": "<=", "最多": "<=",
                        "≈": "approx", "~=": "approx", "约等于": "approx",
                        "大约": "approx", "大约为": "approx", "约": "approx", "约为": "approx",
                        "近似": "approx",
                    }.get(raw, "=" if raw.startswith("=") else None)
                    if operator is None:
                        continue
                    number_offset = offset + operator_match.end()
                    # Approximation markers are matched by _OPERATOR, not _SEPARATOR, so
                    # "约等于"/"约为" become approx instead of being consumed as separators.
                assert operator is not None
                number = _number_at(window, number_offset)
                if number is None:
                    continue
                value, precision, token, number_start = number
                unit = _unit_after(window, number_start + len(token))
                if len(claims) >= MAX_CLAIMS:
                    return claims, True
                claims.append(
                    Claim(
                        kind="metric",
                        metric_name=name,
                        metric_unit=unit,
                        operator=operator,
                        value=value,
                        value_end=None,
                        precision=precision,
                        location=location,
                    )
                )
            for pattern in _SAMPLE_PATTERNS:
                found = pattern.search(sentence)
                if not found:
                    continue
                token = found.group(1)
                if len(claims) >= MAX_CLAIMS:
                    return claims, True
                claims.append(
                    Claim(
                        kind="sample_size",
                        metric_name="n",
                        metric_unit=None,
                        operator="=",
                        value=_number(token),
                        value_end=None,
                        precision=_precision(token),
                        location=location,
                    )
                )
                break
    return claims, False


def _method_aliases(runs: Sequence[Run]) -> list[tuple[str, str]]:
    aliases: dict[str, str] = {}
    for run in runs:
        key = _norm(run.method) or _norm(run.title)
        if not key:
            continue
        candidates = {_norm(run.title), key}
        for separator in (":", "：", " - ", "—", "-"):
            if separator in run.title:
                candidates.add(_norm(run.title.split(separator, 1)[0]))
        for alias in candidates:
            if len(alias) >= 2:
                aliases.setdefault(alias, key)
    return sorted(
        ((alias, key) for alias, key in aliases.items()),
        key=lambda item: (-len(item[0]), item[0]),
    )


def _deictic_keys(runs: Sequence[Run], kind: str) -> set[str]:
    terms = _OURS_TERMS if kind == "ours" else _BASELINE_TERMS
    output: set[str] = set()
    for run in runs:
        key = _norm(run.method) or _norm(run.title)
        if not key:
            continue
        if key in terms:
            output.add(key)
        elif kind == "ours" and any(
            token in key for token in ("ours", "proposed", "我们", "本文")
        ):
            output.add(key)
        elif kind == "baseline" and any(token in key for token in ("baseline", "基线", "对照")):
            output.add(key)
    return output


def _resolve_entity(text: str, runs: Sequence[Run]) -> tuple[str, str] | None:
    folded = _norm(text)
    explicit: dict[str, str] = {}
    for alias, key in _method_aliases(runs):
        if alias in folded:
            explicit[key] = alias
    if len(explicit) == 1:
        key = next(iter(explicit))
        return key, explicit[key]
    if len(explicit) > 1:
        return None
    found: set[str] = set()
    for kind in ("ours", "baseline"):
        terms = _OURS_TERMS if kind == "ours" else _BASELINE_TERMS
        if any(term in folded for term in terms):
            found |= _deictic_keys(runs, kind)
    if len(found) == 1:
        return next(iter(found)), ""
    return None


def _entity_mentions(sentence: str, runs: Sequence[Run]) -> set[str]:
    folded = _norm(sentence)
    found: set[str] = set()
    for alias, key in _method_aliases(runs):
        if alias in folded:
            found.add(key)
    for kind in ("ours", "baseline"):
        terms = _OURS_TERMS if kind == "ours" else _BASELINE_TERMS
        if any(term in folded for term in terms):
            found |= _deictic_keys(runs, kind)
    return found


def _dataset_aliases(runs: Sequence[Run]) -> list[tuple[str, str]]:
    aliases: dict[str, str] = {}
    for run in runs:
        label = _norm(run.dataset)
        if len(label) >= 2:
            aliases.setdefault(label, run.dataset_key)
    return sorted(
        ((alias, key) for alias, key in aliases.items()),
        key=lambda item: (-len(item[0]), item[0]),
    )


def _extract_ordering_claims(
    lines: Sequence[_Line],
    runs: Sequence[Run],
    variants: Sequence[tuple[str, str]],
    table_lines: set[tuple[str, int]],
) -> tuple[list[Claim], bool]:
    claims: list[Claim] = []
    completed = [run for run in runs if run.outcome == "completed"]
    datasets = _dataset_aliases(completed)
    for line in lines:
        if (line.section, line.index) in table_lines:
            continue
        for start, end, sentence in _sentences(line) or ():
            metrics = _find_metrics(sentence, variants)
            if not metrics:
                continue
            name_start, name_end, name = metrics[0]
            unit = _unit_after(sentence, name_end)
            explicit_datasets = {
                key for alias, key in datasets if alias in _norm(sentence)
            }
            dataset_key = next(iter(explicit_datasets)) if len(explicit_datasets) == 1 else None
            events: list[tuple[int, int, str]] = []
            for pattern, relation in _ORDER_TERMS:
                for match in pattern.finditer(sentence):
                    events.append((match.start(), match.end(), relation))
            ambiguous_relation: str | None = None
            for match_start, match_end, relation in sorted(events):
                left = _resolve_entity(sentence[max(0, match_start - 40) : match_start], completed)
                right = _resolve_entity(sentence[match_end : match_end + 40], completed)
                if left is None or right is None or left[0] == right[0]:
                    # A bare number after the relation is a numeric comparison, already handled
                    # by the numeric rules; only a method-like operand is an ordering ambiguity.
                    if ambiguous_relation is None and _number_at(sentence, match_end) is None:
                        ambiguous_relation = relation
                    continue
                if len(claims) >= MAX_CLAIMS:
                    return claims, True
                claims.append(
                    Claim(
                        kind="metric",
                        metric_name=name,
                        metric_unit=unit,
                        operator=relation,
                        value=0.0,
                        value_end=None,
                        precision=0,
                        location=_location(line, start, end, sentence),
                        left_label=left[1] or left[0],
                        right_label=right[1] or right[0],
                        left_method=left[0],
                        right_method=right[0],
                        dataset_key=dataset_key,
                    )
                )
                ambiguous_relation = None
                break
            if ambiguous_relation is not None:
                if len(claims) >= MAX_CLAIMS:
                    return claims, True
                claims.append(
                    Claim(
                        kind="metric",
                        metric_name=name,
                        metric_unit=unit,
                        operator=ambiguous_relation,
                        value=0.0,
                        value_end=None,
                        precision=0,
                        location=_location(line, start, end, sentence),
                        left_method="",
                        right_method="",
                        dataset_key=dataset_key,
                        ambiguous_method=True,
                    )
                )
    return claims, False


# --- comparison ---------------------------------------------------------------------


def _finding(
    *,
    ident: str,
    source: str,
    category: str,
    type_: str,
    status: str,
    severity: str,
    message: str,
    why: str,
    location: Location | None = None,
    claim: Claim | None = None,
    recorded: Sequence[Metric] = (),
    table: TableCellRef | None = None,
    evidence: Sequence[Evidence] = (),
    source_ids: Sequence[str] = (),
    reasons: Sequence[str] = (),
    suggested_fix: str | None = None,
    ai_assisted: bool = False,
) -> Finding:
    return Finding(
        id=ident,
        source=source,
        category=category,
        type=type_,
        status=status,
        severity=severity,
        message=message,
        why_uncertain=why,
        location=location,
        claim=claim,
        recorded=tuple(recorded[:MAX_RECORDED]),
        table=table,
        evidence=tuple(evidence),
        source_ids=tuple(dict.fromkeys(source_ids)),
        reasons=tuple(dict.fromkeys(reasons)),
        suggested_fix=suggested_fix,
        ai_assisted=ai_assisted,
    )


def _recorded(records: Sequence[Metric]) -> tuple[Metric, ...]:
    seen: set[tuple[str, str, str, float]] = set()
    output: list[Metric] = []
    for item in records:
        key = (item.run_id, _norm(item.metric_name), _norm_unit(item.metric_unit), item.value)
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
        if len(output) >= MAX_RECORDED:
            break
    return tuple(output)


def _completed_records(runs: Sequence[Run]) -> list[Metric]:
    return [
        metric
        for run in runs
        if run.outcome == "completed"
        for metric in run.metrics
    ]


def _metric_direction(name: str) -> str | None:
    lower = bool(_LOWER_BETTER.search(name))
    higher = bool(_HIGHER_BETTER.search(name))
    if higher and not lower:
        return "higher"
    if lower and not higher:
        return "lower"
    return None


def _satisfied(operator: str, recorded: float, claim: Claim) -> bool:
    value = claim.value
    tolerance = 1e-9 * max(1.0, abs(value))
    if operator == "=":
        return _round_places(recorded, claim.precision) == _round_places(value, claim.precision)
    if operator == ">":
        return recorded > value + tolerance
    if operator == ">=":
        return recorded >= value - tolerance
    if operator == "<":
        return recorded < value - tolerance
    if operator == "<=":
        return recorded <= value + tolerance
    if operator == "approx":
        return abs(recorded - value) <= max(0.5 * 10 ** (-claim.precision), abs(value) * 1e-3)
    if operator == "between":
        low, high = sorted((value, claim.value_end if claim.value_end is not None else value))
        rounded = _round_places(recorded, claim.precision)
        return (
            _round_places(low, claim.precision)
            <= rounded
            <= _round_places(high, claim.precision)
        )
    if operator in {"better", "worse"}:
        direction = _metric_direction(claim.metric_name)
        if direction is None:
            return False
        wants_higher = operator == "better"
        if direction == "lower":
            wants_higher = not wants_higher
        return recorded > value + tolerance if wants_higher else recorded < value - tolerance
    return False


def _unknown_direction(claim: Claim) -> bool:
    return claim.operator in {"better", "worse"} and _metric_direction(claim.metric_name) is None


def _claim_records(claim: Claim, runs: Sequence[Run]) -> list[Metric]:
    records = _completed_records(runs)
    if claim.kind == "sample_size":
        return [item for item in records if _norm(item.metric_name) in SAMPLE_METRIC_NAMES]
    key = _norm(claim.metric_name)
    return [item for item in records if _norm(item.metric_name) == key]


def _scope_scalar(
    claim: Claim,
    runs: Sequence[Run],
) -> tuple[list[Metric] | None, list[str], str | None]:
    """Return (records, reasons, unverifiable_reason). ``None`` means do not compare."""
    records = _claim_records(claim, runs)
    if not records:
        return None, ["no_completed_run"], "no_completed_run"
    units = {_norm_unit(item.metric_unit) for item in records if item.metric_unit.strip()}
    if claim.metric_unit is None and len(units) > 1:
        return None, ["unit_ambiguous"], "unit_ambiguous"
    compatible = (
        records
        if claim.metric_unit is None
        else [item for item in records if _norm_unit(item.metric_unit) == _norm(claim.metric_unit)]
    )
    if not compatible:
        return None, ["unit_mismatch"], "unit_mismatch"

    mentions = _entity_mentions(claim.location.sentence, runs)
    if len(mentions) > 1:
        return None, ["method_ambiguous"], "method_ambiguous"
    if len(mentions) == 1:
        wanted = next(iter(mentions))
        compatible = [item for item in compatible if _norm(item.method) == wanted]
        if not compatible:
            return None, ["method_no_record"], "no_record_for_scope"
    else:
        methods = {_norm(item.method) for item in compatible}
        if len(methods) > 1:
            return None, ["method_ambiguous"], "method_ambiguous"

    datasets = _dataset_aliases(runs)
    explicit = {key for alias, key in datasets if alias in _norm(claim.location.sentence)}
    if len(explicit) > 1:
        return None, ["dataset_ambiguous"], "dataset_ambiguous"
    if len(explicit) == 1:
        wanted = next(iter(explicit))
        compatible = [item for item in compatible if item.dataset_key == wanted]
        if not compatible:
            return None, ["dataset_no_record"], "no_record_for_scope"
    else:
        keys = {item.dataset_key for item in compatible}
        if len(keys) > 1:
            return None, ["dataset_ambiguous"], "dataset_ambiguous"
        if keys == {""} and len({item.run_id for item in compatible}) > 1:
            return None, ["dataset_unverified"], "dataset_unverified"
    return compatible, [], None


def _evaluate_scalar(version_id: str, claim: Claim, runs: Sequence[Run]) -> Finding | None:
    ident = _stable_id(
        "ec", version_id, "numeric", claim.location.section, claim.location.char_start,
        claim.kind, _norm(claim.metric_name), claim.operator, claim.value,
    )
    label = "样本量" if claim.kind == "sample_size" else claim.metric_name
    records, reasons, unavailable = _scope_scalar(claim, runs)
    if records is None:
        candidates = _claim_records(claim, runs)
        messages = {
            "no_completed_run": f"无法核对「{label}」：没有已完成的运行记录。",
            "unit_ambiguous": f"无法核对「{label}」：登记值有多个单位，稿件没有写单位。",
            "unit_mismatch": f"无法核对「{label}」：稿件单位与登记单位不一致。",
            "method_ambiguous": f"无法核对「{label}」：多个方法都有该指标，稿件没有指明方法。",
            "dataset_ambiguous": f"无法核对「{label}」：多个数据集都有该指标，稿件没有指明数据集。",
            "dataset_unverified": f"无法核对「{label}」：候选运行没有可确认的数据集标识。",
            "no_record_for_scope": f"无法核对「{label}」：指定的方法或数据集没有已完成记录。",
        }
        return _finding(
            ident=ident,
            source="rule",
            category="numeric",
            type_="metric_comparison",
            status="unverifiable",
            severity="warning",
            message=messages.get(unavailable or "", f"无法核对「{label}」。"),
            why="缺少可唯一确定的记录时不补值、不猜运行；请人工核对实验条件。",
            location=claim.location,
            claim=claim,
            recorded=_recorded(candidates),
            source_ids=[item.run_id for item in candidates],
            reasons=reasons,
        )
    if _unknown_direction(claim):
        return _finding(
            ident=ident,
            source="rule",
            category="numeric",
            type_="metric_comparison",
            status="unverifiable",
            severity="warning",
            message=f"无法核对「{label}」：无法判断该指标“更好”的方向。",
            why="方向不明时不推断优劣；请人工确认或改用明确的大小比较。",
            location=claim.location,
            claim=claim,
            recorded=_recorded(records),
            source_ids=[item.run_id for item in records],
            reasons=["direction_ambiguous"],
        )
    results = [_satisfied(claim.operator, item.value, claim) for item in records]
    if all(results):
        status, severity, reason = "match", "info", []
        message = f"「{label}」稿件断言 {claim.operator} {claim.value} 与已登记运行一致。"
        why = "只核对数值、单位和方向，不判断实验条件是否等价。"
        shown = records
    elif not any(results):
        status, severity, reason = "mismatch", "high", ["value_mismatch"]
        message = f"「{label}」稿件断言 {claim.operator} {claim.value} 与已登记运行不一致。"
        why = "不一致不等于稿件错误：可能引用了未登记运行、不同数据集或不同舍入口径。"
        shown = records
    else:
        status, severity, reason = "unverifiable", "warning", ["values_disagree"]
        message = f"「{label}」的已登记运行对该断言有不同结论，无法给出单一判断。"
        why = "多个运行/种子给出的值不一致；不挑选其中一个当作结论。"
        shown = records
    return _finding(
        ident=ident,
        source="rule",
        category="numeric",
        type_="metric_comparison",
        status=status,
        severity=severity,
        message=message,
        why=why,
        location=claim.location,
        claim=claim,
        recorded=_recorded(shown),
        source_ids=[item.run_id for item in shown],
        reasons=reason,
    )


def _ordering_pair_satisfied(claim: Claim, left: float, right: float) -> bool:
    tolerance = 1e-9 * max(1.0, abs(left), abs(right))
    if claim.operator == "greater":
        return left > right + tolerance
    if claim.operator == "less":
        return left < right - tolerance
    if claim.operator == "approx":
        return abs(left - right) <= max(abs(left) * 1e-3, 1e-9)
    direction = _metric_direction(claim.metric_name)
    if direction is None:
        return False
    wants_higher = claim.operator == "better"
    if direction == "lower":
        wants_higher = not wants_higher
    return left > right + tolerance if wants_higher else left < right - tolerance


def _evaluate_ordering(version_id: str, claim: Claim, runs: Sequence[Run]) -> Finding | None:
    ident = _stable_id(
        "ec", version_id, "numeric", claim.location.section, claim.location.char_start,
        "ordering", _norm(claim.metric_name), claim.left_method, claim.right_method, claim.operator,
    )
    label = claim.metric_name
    if claim.ambiguous_method:
        return _finding(
            ident=ident,
            source="rule",
            category="numeric",
            type_="metric_comparison",
            status="unverifiable",
            severity="warning",
            message=f"无法核对「{label}」的方法比较：无法唯一确定比较双方的方法。",
            why="方法不唯一时不猜测比较对象；请写明方法名或使用 ours/基线 指代。",
            location=claim.location,
            claim=claim,
            reasons=["method_ambiguous"],
        )
    if _unknown_direction(claim):
        return _finding(
            ident=ident,
            source="rule",
            category="numeric",
            type_="metric_comparison",
            status="unverifiable",
            severity="warning",
            message=f"无法核对「{label}」的方法优劣：无法判断该指标“更好”的方向。",
            why="方向不明时不推断优劣；请改用大于/小于或人工核对。",
            location=claim.location,
            claim=claim,
            reasons=["direction_ambiguous"],
        )
    records = [
        item
        for item in _completed_records(runs)
        if _norm(item.metric_name) == _norm(label)
    ]
    units = {_norm_unit(item.metric_unit) for item in records if item.metric_unit.strip()}
    if claim.metric_unit is None and len(units) > 1:
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」：登记值有多个单位，稿件没有写单位。",
            why="单位不明确时不比较。", location=claim.location, claim=claim,
            reasons=["unit_ambiguous"],
        )
    if claim.metric_unit is not None:
        records = [
            item
            for item in records
            if _norm_unit(item.metric_unit) == _norm(claim.metric_unit)
        ]
    left = [item for item in records if _norm(item.method) == claim.left_method]
    right = [item for item in records if _norm(item.method) == claim.right_method]
    if not left or not right:
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」的方法比较：至少一方没有已完成的同指标记录。",
            why="没有记录就不比较，不补值。", location=claim.location, claim=claim,
            reasons=["no_completed_run"],
        )
    if claim.dataset_key is not None:
        left = [item for item in left if item.dataset_key == claim.dataset_key]
        right = [item for item in right if item.dataset_key == claim.dataset_key]
    common = {item.dataset_key for item in left} & {item.dataset_key for item in right}
    if not common:
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」的方法比较：双方没有共同的数据集标识。",
            why="数据集不同或无法确认时不能比较优劣。", location=claim.location, claim=claim,
            recorded=_recorded([*left, *right]),
            source_ids=[item.run_id for item in [*left, *right]],
            reasons=["dataset_mismatch"],
        )
    if len(common) > 1:
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」的方法比较：双方在多个数据集上都有记录，稿件没有指明数据集。",
            why="数据集有歧义时不做单一结论。", location=claim.location, claim=claim,
            recorded=_recorded([*left, *right]),
            source_ids=[item.run_id for item in [*left, *right]],
            reasons=["dataset_ambiguous"],
        )
    dataset_key = next(iter(common))
    if dataset_key == "" and (
        len({item.run_id for item in left}) > 1 or len({item.run_id for item in right}) > 1
    ):
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」的方法比较：记录没有可确认的数据集标识。",
            why="无法确认是否同一数据集时不比较。", location=claim.location, claim=claim,
            recorded=_recorded([*left, *right]),
            source_ids=[item.run_id for item in [*left, *right]],
            reasons=["dataset_unverified"],
        )
    left = [item for item in left if item.dataset_key == dataset_key]
    right = [item for item in right if item.dataset_key == dataset_key]
    pairs = [(a.value, b.value) for a in left for b in right]
    if not pairs:
        return _finding(
            ident=ident, source="rule", category="numeric", type_="metric_comparison",
            status="unverifiable", severity="warning",
            message=f"无法核对「{label}」的方法比较：指定的数据集没有双方记录。",
            why="没有可比记录时不判断优劣。", location=claim.location, claim=claim,
            reasons=["no_completed_run"],
        )
    results = [_ordering_pair_satisfied(claim, a, b) for a, b in pairs]
    if all(results):
        status, severity, reason = "match", "info", []
    elif not any(results):
        status, severity, reason = "mismatch", "high", ["ordering_violated"]
    else:
        status, severity, reason = "unverifiable", "warning", ["values_disagree"]
    message = (
        f"「{label}」：{claim.left_label} 与 {claim.right_label} 的登记值关系"
        f"{'符合' if status == 'match' else '不符合' if status == 'mismatch' else '不一致'}"
        "稿件断言。"
    )
    why = "只比较数值方向，不判断方法差异是否显著，也不做统计检验。"
    return _finding(
        ident=ident,
        source="rule",
        category="numeric",
        type_="metric_comparison",
        status=status,
        severity=severity,
        message=message,
        why=why,
        location=claim.location,
        claim=claim,
        recorded=_recorded([*left, *right]),
        source_ids=[item.run_id for item in [*left, *right]],
        reasons=reason,
    )


# --- tables -------------------------------------------------------------------------


def _cells(text: str) -> tuple[str, ...]:
    value = text.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return tuple(cell.strip() for cell in value.split("|"))


def _is_separator(text: str) -> bool:
    cells = _cells(text)
    return bool(cells) and all(_SEPARATOR_CELL.match(cell) for cell in cells)


def _table_kind(label: str) -> str:
    return "table" if label.casefold() in {"表", "table"} else "figure"


def _looks_like_reference(remainder: str) -> bool:
    folded = remainder.casefold()
    return folded.startswith(_REFERENCE_VERBS)


def _parse_tables(
    lines: Sequence[_Line],
) -> tuple[list[_Table], set[tuple[str, int]], bool]:
    tables: list[_Table] = []
    table_lines: set[tuple[str, int]] = set()
    truncated = False
    index = 0
    position = 0
    by_position = {(line.section, line.index): line for line in lines}
    while position < len(lines):
        line = lines[position]
        if not line.text.lstrip().startswith("|") or position + 1 >= len(lines):
            position += 1
            continue
        separator = lines[position + 1]
        if separator.section != line.section or not _is_separator(separator.text):
            position += 1
            continue
        body: list[_Line] = []
        cursor = position + 2
        while cursor < len(lines):
            candidate = lines[cursor]
            if candidate.section != line.section or not candidate.text.lstrip().startswith("|"):
                break
            if _is_separator(candidate.text):
                break
            body.append(candidate)
            cursor += 1
        if len(tables) >= MAX_TABLES:
            truncated = True
            break
        index += 1
        caption_line = by_position.get((line.section, line.index - 1))
        caption = None
        number = None
        if caption_line is not None:
            matched = _CAPTION.match(caption_line.text)
            if matched and _table_kind(matched.group("label")) == "table":
                number = int(matched.group("number"))
                caption = _clip(matched.group("title"), 200)
        tables.append(
            _Table(
                index=index,
                number=number,
                caption=caption,
                section=line.section,
                header=line,
                columns=_cells(line.text),
                rows=tuple((row, _cells(row.text)) for row in body),
            )
        )
        table_lines.add((line.section, line.index))
        table_lines.add((separator.section, separator.index))
        for row in body:
            table_lines.add((row.section, row.index))
        position = cursor
    return tables, table_lines, truncated


def _header_metric(header: str) -> tuple[str, str | None]:
    value = header.strip()
    unit_match = _HEADER_UNIT.match(value)
    if unit_match:
        return unit_match.group("name").strip(), _norm_unit(unit_match.group("unit"))
    return value, None


def _registered_metric_name(value: str, runs: Sequence[Run]) -> str | None:
    key = _norm(value)
    for run in runs:
        for metric in run.metrics:
            if _norm(metric.metric_name) == key:
                return metric.metric_name
    return None


def _method_from_label(label: str, runs: Sequence[Run]) -> str | None:
    resolved = _resolve_entity(label, runs)
    if resolved is not None:
        return resolved[0]
    shortened = re.sub(r"[（(].*?[)）]", "", label).strip()
    if shortened and shortened != label:
        resolved = _resolve_entity(shortened, runs)
        if resolved is not None:
            return resolved[0]
    return None


def _cell_number(value: str) -> tuple[float, int, str | None] | None:
    stripped = value.strip()
    if not stripped or stripped.casefold() in {"—", "-", "–", "n/a", "na", "nan", "none"}:
        return None
    match = _NUMBER.search(stripped)
    if match is None:
        return None
    token = match.group()
    if not isfinite(_number(token)):
        return None
    return _number(token), _precision(token), _unit_after(stripped, match.end())


def _table_location(table: _Table, row_line: _Line, sentence: str) -> Location:
    return _location(row_line, row_line.start, row_line.start + len(row_line.text), sentence)


def _table_ref(table: _Table, row: int, column: int, row_label: str, column_label: str,
               value: float | None) -> TableCellRef:
    return TableCellRef(
        index=table.index,
        number=table.number,
        caption=table.caption,
        row=row,
        column=column,
        row_label=_clip(row_label, 120),
        column_label=_clip(column_label, 120),
        cell_value=value,
    )


def _evaluate_tables(
    version_id: str, tables: Sequence[_Table], runs: Sequence[Run]
) -> tuple[list[Finding], list[TableInfo]]:
    findings: list[Finding] = []
    infos: list[TableInfo] = []
    completed = _completed_records(runs)
    datasets = _dataset_aliases(runs)
    for table in tables:
        start = len(findings)
        checked = 0
        metric_columns: dict[int, tuple[str, str | None]] = {}
        dataset_column: int | None = None
        for column, header in enumerate(table.columns):
            if column == 0:
                continue
            name, unit = _header_metric(header)
            if not name:
                continue
            if _norm(name) in _META_COLUMNS:
                if _norm(name) in {"dataset", "数据集", "data"}:
                    dataset_column = column
                continue
            registered = _registered_metric_name(name, runs)
            if registered is None:
                findings.append(
                    _finding(
                        ident=_stable_id("ec", version_id, "table", table.index, 0, column,
                                         "column", _norm(name)),
                        source="rule",
                        category="table",
                        type_="table_column",
                        status="unverifiable",
                        severity="warning",
                        message=f"表格列「{name}」没有在实验记录中登记。",
                        why="列名无法对应到已登记指标，不能推断这一列的数据来源。",
                        location=_table_location(table, table.header, table.header.text),
                        table=_table_ref(table, 0, column, "", header, None),
                        reasons=["column_not_registered"],
                    )
                )
                continue
            metric_columns[column] = (registered, unit)
            if dataset_column is not None:
                continue
        caption_text = table.caption or ""
        for row_number, (row_line, cells) in enumerate(table.rows, start=1):
            if not cells or not cells[0]:
                continue
            row_label = cells[0]
            method = _method_from_label(row_label, runs)
            if method is None:
                findings.append(
                    _finding(
                        ident=_stable_id("ec", version_id, "table", table.index, row_number, 0,
                                         "row", _norm(row_label)),
                        source="rule",
                        category="table",
                        type_="table_row",
                        status="unverifiable",
                        severity="warning",
                        message=f"表格行「{row_label}」没有匹配到已登记的运行方法。",
                        why="方法名无法唯一对应到运行标题；不猜测这一行属于哪个实验。",
                        location=_table_location(table, row_line, row_line.text),
                        table=_table_ref(table, row_number, 0, row_label, "", None),
                        reasons=["row_not_registered"],
                    )
                )
                continue
            explicit_dataset: str | None = None
            if dataset_column is not None and dataset_column < len(cells):
                label = _norm(cells[dataset_column])
                matches = {key for alias, key in datasets if alias and alias in label}
                if len(matches) == 1:
                    explicit_dataset = next(iter(matches))
                elif len(matches) > 1:
                    explicit_dataset = "__ambiguous__"
                elif label:
                    explicit_dataset = "__missing__"
            if explicit_dataset is None:
                matches = {key for alias, key in datasets if alias in _norm(caption_text)}
                if len(matches) == 1:
                    explicit_dataset = next(iter(matches))
            for column, (metric_name, header_unit) in metric_columns.items():
                if column >= len(cells):
                    continue
                parsed = _cell_number(cells[column])
                if parsed is None:
                    continue
                value, precision, cell_unit = parsed
                checked += 1
                unit = cell_unit or header_unit
                ref = _table_ref(table, row_number, column, row_label, table.columns[column], value)
                ident = _stable_id(
                    "ec", version_id, "table", table.index, row_number, column, "cell"
                )
                if explicit_dataset == "__ambiguous__":
                    findings.append(
                        _finding(
                            ident=ident, source="rule", category="table", type_="table_cell",
                            status="unverifiable", severity="warning",
                            message=f"表格单元格「{row_label} / {metric_name}」的数据集有歧义。",
                            why="数据集无法唯一确定时不比较单元格数值。",
                            location=_table_location(table, row_line, row_line.text),
                            table=ref, reasons=["dataset_ambiguous"],
                        )
                    )
                    continue
                if explicit_dataset == "__missing__":
                    findings.append(
                        _finding(
                            ident=ident, source="rule", category="table", type_="table_cell",
                            status="unverifiable", severity="warning",
                            message=(
                                f"表格单元格「{row_label} / {metric_name}」"
                                "引用了未登记的数据集。"
                            ),
                            why="没有对应数据集记录时不补值。",
                            location=_table_location(table, row_line, row_line.text),
                            table=ref, reasons=["dataset_no_record"],
                        )
                    )
                    continue
                records = [
                    item
                    for item in completed
                    if _norm(item.metric_name) == _norm(metric_name)
                    and _norm(item.method) == method
                ]
                if explicit_dataset is not None:
                    records = [item for item in records if item.dataset_key == explicit_dataset]
                if not records:
                    findings.append(
                        _finding(
                            ident=ident, source="rule", category="table", type_="table_cell",
                            status="unverifiable", severity="warning",
                            message=(
                                f"表格单元格「{row_label} / {metric_name}」"
                                "没有已完成的同指标记录。"
                            ),
                            why="没有记录时不补值、不猜来源。",
                            location=_table_location(table, row_line, row_line.text),
                            table=ref, reasons=["no_completed_run"],
                        )
                    )
                    continue
                units = {
                    _norm_unit(item.metric_unit)
                    for item in records
                    if item.metric_unit.strip()
                }
                if unit is None and len(units) > 1:
                    findings.append(
                        _finding(
                            ident=ident, source="rule", category="table", type_="table_cell",
                            status="unverifiable", severity="warning",
                            message=(
                                f"表格单元格「{row_label} / {metric_name}」"
                                "没有写单位，登记值有多个单位。"
                            ),
                            why="单位不明确时不比较。",
                            location=_table_location(table, row_line, row_line.text),
                            table=ref, reasons=["unit_ambiguous"],
                        )
                    )
                    continue
                if unit is not None:
                    records = [
                        item
                        for item in records
                        if _norm_unit(item.metric_unit) == _norm(unit)
                    ]
                    if not records:
                        findings.append(
                            _finding(
                                ident=ident, source="rule", category="table", type_="table_cell",
                                status="unverifiable", severity="warning",
                                message=(
                                    f"表格单元格「{row_label} / {metric_name}」"
                                    "的单位与登记记录不一致。"
                                ),
                                why="单位不一致时不做换算。",
                                location=_table_location(table, row_line, row_line.text),
                                table=ref, reasons=["unit_mismatch"],
                            )
                        )
                        continue
                if explicit_dataset is None:
                    keys = {item.dataset_key for item in records}
                    if len(keys) > 1:
                        findings.append(
                            _finding(
                                ident=ident, source="rule", category="table", type_="table_cell",
                                status="unverifiable", severity="warning",
                                message=(
                                    f"表格单元格「{row_label} / {metric_name}」"
                                    "在多个数据集上都有记录。"
                                ),
                                why="数据集有歧义时不比较单元格数值。",
                                location=_table_location(table, row_line, row_line.text),
                                table=ref, recorded=_recorded(records),
                                source_ids=[item.run_id for item in records],
                                reasons=["dataset_ambiguous"],
                            )
                        )
                        continue
                    if keys == {""} and len({item.run_id for item in records}) > 1:
                        findings.append(
                            _finding(
                                ident=ident, source="rule", category="table", type_="table_cell",
                                status="unverifiable", severity="warning",
                                message=(
                                    f"表格单元格「{row_label} / {metric_name}」"
                                    "没有可确认的数据集标识。"
                                ),
                                why="无法确认是否同一数据集时不比较。",
                                location=_table_location(table, row_line, row_line.text),
                                table=ref, recorded=_recorded(records),
                                source_ids=[item.run_id for item in records],
                                reasons=["dataset_unverified"],
                            )
                        )
                        continue
                results = [
                    _round_places(item.value, precision) == _round_places(value, precision)
                    for item in records
                ]
                if all(results):
                    continue
                status = "mismatch" if not any(results) else "unverifiable"
                severity = "high" if status == "mismatch" else "warning"
                reasons = ["value_mismatch"] if status == "mismatch" else ["values_disagree"]
                findings.append(
                    _finding(
                        ident=ident, source="rule", category="table", type_="table_cell",
                        status=status, severity=severity,
                        message=(
                            f"表格「{table.caption or table.index}」的单元格 "
                            f"「{row_label} / {metric_name}」为 {value}，登记记录不一致。"
                        ),
                        why=(
                            "只比较数值与单位；不同运行/种子或不同数据集都可能造成差异，"
                            "需人工核对表格来源。"
                        ),
                        location=_table_location(table, row_line, row_line.text),
                        table=ref, recorded=_recorded(records),
                        source_ids=[item.run_id for item in records], reasons=reasons,
                    )
                )
        sort_match = _SORT.search(caption_text)
        if sort_match and metric_columns:
            direction = sort_match.group("direction").casefold()
            ascending = direction in {"升序", "asc", "ascending", "↑"}
            sort_name = _header_metric(sort_match.group("metric").strip())[0]
            sort_column = next(
                (
                    column
                    for column, (name, _unit) in metric_columns.items()
                    if _norm(name) == _norm(sort_name) or _norm(sort_name) in _norm(name)
                ),
                None,
            )
            if sort_column is None:
                findings.append(
                    _finding(
                        ident=_stable_id("ec", version_id, "table", table.index, "sort", "column"),
                        source="rule", category="table", type_="table_sorting",
                        status="unverifiable", severity="warning",
                        message=f"表格声明按「{sort_name}」排序，但没有找到对应指标列。",
                        why="无法定位排序列时不推断顺序。",
                        location=_table_location(table, table.header, table.header.text),
                        table=_table_ref(table, 0, 0, "", table.header.text, None),
                        reasons=["sort_metric_missing"],
                    )
                )
            else:
                metric_name = metric_columns[sort_column][0]
                order: list[tuple[int, float]] = []
                sortable = True
                for row_number, (_row_line, cells) in enumerate(table.rows, start=1):
                    if sort_column >= len(cells):
                        sortable = False
                        break
                    method = _method_from_label(cells[0], runs) if cells else None
                    if method is None:
                        sortable = False
                        break
                    values = [
                        item.value
                        for item in completed
                        if _norm(item.metric_name) == _norm(metric_name)
                        and _norm(item.method) == method
                    ]
                    if not values or len(set(values)) > 1:
                        sortable = False
                        break
                    order.append((row_number, values[0]))
                if not sortable or len(order) < 2:
                    findings.append(
                        _finding(
                            ident=_stable_id("ec", version_id, "table", table.index, "sort"),
                            source="rule", category="table", type_="table_sorting",
                            status="unverifiable", severity="warning",
                            message=f"表格声明按「{metric_name}」排序，但无法唯一核对每行的记录值。",
                            why="行或记录有歧义时不判断排序是否正确。",
                            location=_table_location(table, table.header, table.header.text),
                            table=_table_ref(
                                table, 0, sort_column, "", table.columns[sort_column], None
                            ),
                            reasons=["sort_unverifiable"],
                        )
                    )
                else:
                    expected = sorted(order, key=lambda item: item[1], reverse=not ascending)
                    actual_rows = [item[0] for item in order]
                    expected_rows = [item[0] for item in expected]
                    if actual_rows != expected_rows:
                        first = next(
                            index
                            for index, (actual, wanted) in enumerate(
                                zip(actual_rows, expected_rows, strict=False)
                            )
                            if actual != wanted
                        )
                        row_number, cell_value = order[first]
                        row_line = table.rows[row_number - 1][0]
                        findings.append(
                            _finding(
                                ident=_stable_id("ec", version_id, "table", table.index, "sort",
                                                 "mismatch"),
                                source="rule", category="table", type_="table_sorting",
                                status="mismatch", severity="warning",
                                message=(
                                    f"表格声明按「{metric_name}」"
                                    f"{'升序' if ascending else '降序'}"
                                    "排序，但与登记记录顺序不一致。"
                                ),
                                why="排序断言必须与已登记值一致；这里不判断差异是否显著。",
                                location=_table_location(table, row_line, row_line.text),
                                table=_table_ref(
                                    table, row_number, sort_column,
                                    table.rows[row_number - 1][1][0],
                                    table.columns[sort_column], cell_value,
                                ),
                                reasons=["sorting_mismatch"],
                            )
                        )
        mismatches = len(findings) - start
        infos.append(
            TableInfo(
                index=table.index,
                number=table.number,
                caption=table.caption,
                section=table.section,
                paragraph=table.header.index,
                rows=len(table.rows),
                columns=len(table.columns),
                cells_checked=checked,
                mismatches=mismatches,
            )
        )
    return findings, infos


# --- cross-section numbers ----------------------------------------------------------


def _section_title(location: Location) -> str:
    if location.path:
        return location.path[-1]
    return "草稿" if location.section == "draft" else "大纲"


def _evaluate_cross_section(version_id: str, claims: Sequence[Claim]) -> list[Finding]:
    grouped: dict[tuple[str, str, str], list[Claim]] = {}
    for claim in claims:
        if claim.operator != "=" or claim.left_method is not None:
            continue
        if claim.location.canonical not in CROSS_SECTIONS:
            continue
        key = (claim.kind, _norm(claim.metric_name), _norm_unit(claim.metric_unit or ""))
        grouped.setdefault(key, []).append(claim)
    findings: list[Finding] = []
    for (kind, metric_key, unit_key), items in grouped.items():
        per_section: dict[str, Claim] = {}
        for item in items:
            per_section.setdefault(item.location.canonical, item)
        if len(per_section) < 2:
            continue
        precision = max(item.precision for item in per_section.values())
        rounded = {
            section: _round_places(claim.value, precision)
            for section, claim in per_section.items()
        }
        if len(set(rounded.values())) <= 1:
            continue
        ordered = [per_section[section] for section in CROSS_SECTIONS if section in per_section]
        second = ordered[1]
        label = "样本量" if kind == "sample_size" else second.metric_name
        detail = "、".join(
            f"{section} {_round_places(per_section[section].value, precision)}"
            for section in CROSS_SECTIONS
            if section in per_section
        )
        evidence = tuple(
            Evidence(
                section=claim.location.section,
                section_title=_section_title(claim.location),
                quote=claim.location.sentence,
                offset_start=claim.location.char_start,
                offset_end=claim.location.char_end,
                note=f"{claim.location.canonical} 中的数值",
            )
            for claim in ordered
        )
        findings.append(
            _finding(
                ident=_stable_id("ec", version_id, "cross", kind, metric_key, unit_key),
                source="rule",
                category="cross_section",
                type_="cross_section_number",
                status="mismatch",
                severity="high",
                message=f"「{label}」在不同章节出现不一致的数值：{detail}。",
                why=(
                    "不同章节可能引用了不同实验设置、数据集或版本；这里只指出数字不一致，"
                    "不判断哪个正确。"
                ),
                location=second.location,
                claim=second,
                evidence=evidence,
                reasons=["cross_section_mismatch"],
            )
        )
    return findings


# --- figure/table numbering ---------------------------------------------------------


def _evaluate_numbering(version_id: str, lines: Sequence[_Line]) -> tuple[list[Finding], int]:
    definitions: dict[tuple[str, int], list[_Line]] = {}
    references: list[tuple[tuple[str, int], _Line]] = []
    distinct_refs: set[tuple[str, int]] = set()
    for line in lines:
        caption = _CAPTION.match(line.text)
        caption_start: int | None = None
        if caption and not _looks_like_reference(caption.group("title")):
            pair = (_table_kind(caption.group("label")), int(caption.group("number")))
            definitions.setdefault(pair, []).append(line)
            caption_start = caption.start("label")
        local: list[tuple[str, int]] = []
        for match in _FIGURE.finditer(line.text):
            if caption_start is not None and match.start() == caption_start:
                continue
            kind = _table_kind(match.group("label"))
            number = int(match.group("number"))
            references.append(((kind, number), line))
            local.append((kind, number))
            distinct_refs.add((kind, number))
        if not local:
            continue
    findings: list[Finding] = []
    for (kind, number), rows in definitions.items():
        for line in rows[1:]:
            findings.append(
                _finding(
                    ident=_stable_id("ec", version_id, "number", kind, number, "dup",
                                     line.section, line.index),
                    source="rule",
                    category="numbering",
                    type_="figure_table_numbering",
                    status="mismatch",
                    severity="warning",
                    message=f"{'表' if kind == 'table' else '图'} {number} 的标题重复。",
                    why="重复编号会让正文引用无法唯一对应；请合并或重新编号。",
                    location=_location(line, line.start, line.start + len(line.text), line.text),
                    reasons=["duplicate_caption"],
                )
            )
    reported: set[tuple[str, int]] = set()
    for pair, line in references:
        if pair in definitions or pair in reported:
            continue
        reported.add(pair)
        findings.append(
            _finding(
                ident=_stable_id("ec", version_id, "number", pair[0], pair[1], "missing",
                                 line.section, line.index),
                source="rule",
                category="numbering",
                type_="figure_table_numbering",
                status="mismatch",
                severity="warning",
                message=(
                    f"正文引用了{'表' if pair[0] == 'table' else '图'} {pair[1]}，"
                    "但当前版本没有对应标题。"
                ),
                why="没有标题就无法核对引用内容；请补充图注/表注或修正编号。",
                location=_location(line, line.start, line.start + len(line.text), line.text),
                reasons=["missing_caption"],
            )
        )
    for kind in ("figure", "table"):
        numbers = sorted(number for (item_kind, number) in definitions if item_kind == kind)
        if not numbers:
            continue
        anchor = definitions[(kind, numbers[0])][0]
        for number in range(1, min(numbers[-1], MAX_FINDINGS + 1) + 1):
            if number in numbers:
                continue
            findings.append(
                _finding(
                    ident=_stable_id("ec", version_id, "number", kind, number, "gap"),
                    source="rule",
                    category="numbering",
                    type_="figure_table_numbering",
                    status="mismatch",
                    severity="info",
                    message=f"{'表' if kind == 'table' else '图'}编号不连续：缺少 {number}。",
                    why="断号可能来自删除或漏贴；断号本身不是数据错误。",
                    location=_location(anchor, anchor.start, anchor.start + len(anchor.text),
                                       anchor.text),
                    reasons=["numbering_gap"],
                )
            )
    return findings, len(distinct_refs)


# --- optional model evidence ---------------------------------------------------------


def _collapse_whitespace(text: str) -> tuple[str, list[int]]:
    output: list[str] = []
    mapping: list[int] = []
    in_space = False
    for index, char in enumerate(text):
        if char.isspace():
            if not in_space and output:
                output.append(" ")
                mapping.append(index)
            in_space = True
            continue
        in_space = False
        output.append(char)
        mapping.append(index)
    return "".join(output), mapping


def _quote_span(text: str, quote: str) -> tuple[int, int] | None:
    cleaned = quote.strip()
    if not cleaned or len(cleaned) > MAX_QUOTE_CHARS:
        return None
    index = text.find(cleaned)
    if index >= 0:
        return index, index + len(cleaned)
    collapsed, mapping = _collapse_whitespace(text)
    wanted = " ".join(cleaned.split())
    position = collapsed.find(wanted)
    if position < 0 or not mapping:
        return None
    start = mapping[position]
    end = mapping[min(position + len(wanted) - 1, len(mapping) - 1)] + 1
    return start, min(end, len(text))


def validate_model_findings(
    version_id: str,
    candidates: Sequence[ModelCandidate],
    sections: dict[str, str],
    titles: dict[str, str],
) -> tuple[list[Finding], int, bool]:
    findings: list[Finding] = []
    dropped = 0
    seen: set[tuple[str, int, str]] = set()
    truncated = len(candidates) > MAX_CLAIMS
    for candidate in list(candidates)[:MAX_CLAIMS]:
        if candidate.category != "qualitative_inconsistency":
            dropped += 1
            continue
        if candidate.severity not in {"high", "medium", "low"}:
            dropped += 1
            continue
        section_id = candidate.section_id.strip()
        if section_id not in sections or not sections[section_id].strip():
            dropped += 1
            continue
        if candidate.section_title.strip() != titles[section_id]:
            dropped += 1
            continue
        reason = _clip(candidate.reason, MAX_REASON_CHARS)
        fix = _clip(candidate.suggested_fix, MAX_FIX_CHARS)
        if not reason or not fix:
            dropped += 1
            continue
        span = _quote_span(sections[section_id], candidate.quote)
        if span is None:
            dropped += 1
            continue
        start, end = span
        key = (section_id, start, reason)
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        quote = sections[section_id][start:end]
        severity = {"high": "high", "medium": "warning", "low": "info"}[candidate.severity]
        findings.append(
            _finding(
                ident=_stable_id("em", version_id, section_id, start, reason),
                source="model",
                category="model",
                type_="model_qualitative",
                status="unverifiable",
                severity=severity,
                message=f"AI 辅助定性矛盾：{reason}",
                why=(
                    "模型意见只是候选，不是事实；服务端只核对引文确实出现在该章节，"
                    "不证明推理正确。"
                ),
                location=Location(
                    section=section_id,
                    canonical="body",
                    path=(titles[section_id],),
                    paragraph=_paragraph_at(sections[section_id], start),
                    char_start=start,
                    char_end=end,
                    sentence=_clip(quote, MAX_LINE_CHARS),
                ),
                evidence=(
                    Evidence(
                        section=section_id,
                        section_title=titles[section_id],
                        quote=quote,
                        offset_start=start,
                        offset_end=end,
                        note="模型意见的原文证据，已由服务端在当前版本核对",
                    ),
                ),
                reasons=["model_candidate"],
                suggested_fix=fix,
                ai_assisted=True,
            )
        )
    return findings, dropped, truncated


def _paragraph_at(text: str, offset: int) -> int:
    return text[:offset].count("\n")


# --- result assembly ----------------------------------------------------------------


def _sort_key(finding: Finding) -> tuple:
    location = finding.location
    table = finding.table
    return (
        CATEGORY_ORDER.get(finding.category, 9),
        SEVERITY_ORDER.get(finding.severity, 9),
        SOURCE_ORDER.get(finding.source, 9),
        SECTION_ORDER.get(location.section, 9) if location else 9,
        location.paragraph if location else -1,
        location.char_start if location else -1,
        table.row if table else -1,
        table.column if table else -1,
        finding.id,
    )


def _counts(findings: Sequence[Finding]) -> dict[str, object]:
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for finding in findings:
        by_status[finding.status] = by_status.get(finding.status, 0) + 1
        by_type[finding.type] = by_type.get(finding.type, 0) + 1
        by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
    return {
        "total": len(findings),
        "numeric": sum(item.category == "numeric" for item in findings),
        "table": sum(item.category == "table" for item in findings),
        "cross_section": sum(item.category == "cross_section" for item in findings),
        "numbering": sum(item.category == "numbering" for item in findings),
        "model": sum(item.category == "model" for item in findings),
        "by_status": dict(sorted(by_status.items())),
        "by_type": dict(sorted(by_type.items())),
        "by_severity": dict(sorted(by_severity.items())),
    }


def _coverage(
    *,
    has_text: bool,
    has_metrics: bool,
    tables: Sequence[_Table],
    cross_claims: int,
    numbering_refs: int,
    include_model: bool,
    has_sections: bool,
    findings: Sequence[Finding],
) -> tuple[Coverage, ...]:
    def count(category: str) -> int:
        return sum(item.category == category for item in findings)

    return (
        Coverage(
            rule="numeric_comparison",
            label="数字与排序断言",
            status="ran" if has_text and has_metrics else "not_checkable",
            findings=count("numeric"),
            note=None if has_text and has_metrics else "没有可核对的已登记指标",
        ),
        Coverage(
            rule="table_consistency",
            label="表格与实验记录",
            status="ran" if tables else "not_checkable",
            findings=count("table"),
            note=None if tables else "当前版本没有可解析的 GFM 管道表格",
        ),
        Coverage(
            rule="cross_section_numbers",
            label="跨章节数字",
            status="ran" if has_text and cross_claims else "not_checkable",
            findings=count("cross_section"),
            note=None if cross_claims else "没有摘要/引言/结果/结论中的可比数字",
        ),
        Coverage(
            rule="figure_table_numbering",
            label="图表编号",
            status="ran" if numbering_refs else "not_checkable",
            findings=count("numbering"),
            note=None if numbering_refs else "当前版本没有图表编号引用",
        ),
        Coverage(
            rule="model_qualitative",
            label="AI 辅助定性矛盾",
            status="ran" if include_model and has_sections else "not_checkable",
            findings=count("model"),
            note=(
                None
                if include_model and has_sections
                else "未启用模型" if not include_model else "当前版本没有可发送的正文"
            ),
        ),
    )


def assess(
    *,
    version_id: str,
    title: str,
    outline: str,
    draft: str,
    runs: Sequence[Run],
    model_findings: Sequence[ModelCandidate] = (),
    include_model: bool = False,
) -> ConsistencyResult:
    lines = [
        *_parse_source("outline", "大纲", outline),
        *_parse_source("draft", "草稿", draft),
    ]
    tables, table_lines, tables_truncated = _parse_tables(lines)
    variants = _metric_variants(runs)
    numeric_claims, numeric_truncated = _extract_numeric_claims(lines, variants, table_lines)
    ordering_claims, ordering_truncated = _extract_ordering_claims(
        lines, runs, variants, table_lines
    )
    claims = numeric_claims + ordering_claims
    truncated_claims = (
        numeric_truncated or ordering_truncated or len(claims) > MAX_CLAIMS
    )
    claims = claims[:MAX_CLAIMS]

    findings: list[Finding] = []
    for claim in claims:
        if claim.left_method is not None:
            result = _evaluate_ordering(version_id, claim, runs)
        else:
            result = _evaluate_scalar(version_id, claim, runs)
        if result is not None:
            findings.append(result)
    findings.extend(_evaluate_cross_section(version_id, claims))
    numbering, numbering_refs = _evaluate_numbering(version_id, lines)
    findings.extend(numbering)
    table_findings, table_infos = _evaluate_tables(version_id, tables, runs)
    findings.extend(table_findings)

    sections = {"outline": outline, "draft": draft}
    titles = {"outline": "大纲", "draft": "草稿"}
    active_sections = {key: value for key, value in sections.items() if value.strip()}
    dropped_model = 0
    if include_model and active_sections:
        model_findings_out, dropped_model, model_truncated = validate_model_findings(
            version_id, model_findings, active_sections, titles
        )
        findings.extend(model_findings_out)
    else:
        model_truncated = False

    deduped: list[Finding] = []
    seen: set[str] = set()
    for finding in findings:
        if finding.id in seen:
            continue
        seen.add(finding.id)
        deduped.append(finding)
    deduped.sort(key=_sort_key)
    total_findings = len(deduped)
    truncated = (
        total_findings > MAX_FINDINGS
        or truncated_claims
        or model_truncated
        or tables_truncated
    )
    output = deduped[:MAX_FINDINGS]

    has_text = bool(outline.strip() or draft.strip())
    cross_claims = sum(
        claim.location.canonical in CROSS_SECTIONS and claim.operator == "="
        for claim in claims
    )
    empty_reasons: list[str] = []
    if not has_text:
        empty_reasons.append("no_text")
    if not runs:
        empty_reasons.append("no_experiment_runs")
    if not claims:
        empty_reasons.append("no_numeric_claims")
    if not tables:
        empty_reasons.append("no_tables")
    if not cross_claims:
        empty_reasons.append("no_cross_section_numbers")
    if not numbering_refs:
        empty_reasons.append("no_figure_table_numbering")
    if not output:
        empty_reasons.append("no_findings")

    return ConsistencyResult(
        findings=tuple(output),
        total_findings=total_findings,
        truncated=truncated,
        counts=_counts(output),
        coverage=_coverage(
            has_text=has_text,
            has_metrics=bool(variants),
            tables=tables,
            cross_claims=cross_claims,
            numbering_refs=numbering_refs,
            include_model=include_model,
            has_sections=bool(active_sections),
            findings=output,
        ),
        tables=tuple(table_infos),
        claims_extracted=len(claims),
        runs_considered=len(runs),
        dropped_model_findings=dropped_model,
        empty_reasons=tuple(empty_reasons),
    )
