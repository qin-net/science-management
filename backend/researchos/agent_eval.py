"""Deterministic agent-evaluation scoring, aggregation and comparison (AUDIT-09).

The server never calls a model and never invents an observation. It hashes frozen case
inputs, checks submitted observations against the frozen sources and expected values, and
compares a baseline with a candidate on the same dataset revision. See
specs/agent-evaluation.md.
"""

import hashlib
import json
import math
from collections.abc import Iterable
from typing import Any

from researchos import trace_export

TASK_KIND_LABELS = {
    "retrieval_qa": "文献检索/问答",
    "matrix_writing": "矩阵与写作",
    "experiment_repro": "实验与复现",
    "ppt_meeting": "PPT 与会议",
    "agent_flow": "完整 Agent 流程",
}

# name -> (Chinese label, direction). A higher value is better unless direction is "lower".
QUALITY_METRICS: dict[str, tuple[str, str]] = {
    "citation_locatability": ("引用可定位率", "higher"),
    "quote_verbatim_rate": ("引用逐字一致率", "higher"),
    "evidence_recall": ("证据召回率", "higher"),
    "unsupported_claim_rate": ("无依据引用率", "lower"),
    "no_answer_accuracy": ("无答案判定正确率", "higher"),
    "numeric_accuracy": ("数值检查通过率", "higher"),
    "field_accuracy": ("字段检查通过率", "higher"),
    "artifact_presence": ("必需产物齐全率", "higher"),
    "task_completion_rate": ("任务完成率", "higher"),
    "tool_errors_within_budget": ("工具错误在预算内", "higher"),
    "retries_within_budget": ("重试次数在预算内", "higher"),
    "latency_within_budget": ("延迟在预算内", "higher"),
    "tokens_within_budget": ("Token 在预算内", "higher"),
    "cost_within_budget": ("费用在预算内", "higher"),
}

COST_METRIC_LABELS = {
    "avg_latency_ms": "平均延迟（毫秒）",
    "total_tokens": "Token 总数",
    "total_cost": "费用合计",
}

EPSILON = 1e-9

# Hard bounds mirror the request schemas. They also protect the pure scoring functions when
# they are handed results from an external store that bypassed those schemas. A value over a
# bound is scored on its deterministic prefix and the bound is named in ``unverifiable``;
# a structurally malformed value is reported as invalid and never scored.
MAX_CITATIONS = 100
MAX_NUMBERS = 50
MAX_FIELDS = 50
MAX_ARTIFACTS = 50
MAX_FROZEN_SOURCES = 50
MAX_EXPECTED_EVIDENCE = 50
MAX_EXPECTED_NUMBERS = 20
MAX_EXPECTED_FIELDS = 20
MAX_CASES = 100
MAX_OBSERVED_OUTPUT_CHARS = 20_000

RESULT_KEYS = frozenset(
    {
        "observed_output",
        "observed_output_chars",
        "observed_output_truncated",
        "citations",
        "numbers",
        "fields",
        "artifacts",
        "no_answer_claimed",
        "completed",
        "tool_calls",
        "tool_errors",
        "retries",
        "latency_ms",
        "tokens",
        "cost",
    }
)

CAVEATS = [
    "只对已显式提交的结果做确定性检查，不做语义评分，也不生成综合质量分或验收概率。",
    "未提交结果的用例标记为不可验证，不按完成或通过处理。",
    "数值、字段、引用、产物和预算检查由服务端逐项计算；模型判断不计入。",
    "MLflow 追踪为可选后端：启用且 SDK 可用时记录参数、确定性指标与 JSON 产物；"
    "未启用或不可用时报告明确状态，不伪造运行 id。",
    "trace 导出接缝与 MLflow 追踪相互独立；本切片仍不上传原始轨迹。",
]


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def case_input_sha(document: dict) -> str:
    """Hash exactly the frozen references and expectations, never the case key alone."""

    return sha256_hex(document)


def revision_input_sha(task_kind: str, cases: Iterable[dict]) -> str:
    return sha256_hex(
        {
            "task_kind": task_kind,
            "cases": [
                {"case_key": item["case_key"], "input_sha256": item["input_sha256"]}
                for item in cases
            ],
        }
    )


def _rate(hits: int, total: int) -> float | None:
    return None if total <= 0 else hits / total


def _budget_check(value: float, limit: float | None) -> float | None:
    if limit is None:
        return None
    return 1.0 if value <= limit + EPSILON else 0.0


def _is_number(value: Any) -> bool:
    """True for finite real numbers only: bools, strings and NaN/Inf are not numbers.

    Python ints of unbounded size are accepted here; ``_finite_float`` decides whether a
    value can also be represented as a float for averaging and JSON output.
    """

    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _finite_float(value: Any) -> float | None:
    """Convert a finite number to float, returning None for unrepresentable integers."""

    if not _is_number(value):
        return None
    try:
        converted = float(value)
    except (OverflowError, ValueError):
        return None
    return converted if math.isfinite(converted) else None


def _bounded_items(
    value: Any, limit: int, name: str, errors: list[str], truncated: list[str]
) -> list[Any]:
    """Return a deterministic prefix of a list and name a malformed or truncated value."""

    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        errors.append(f"invalid_{name}_type")
        return []
    items = list(value)
    if len(items) > limit:
        truncated.append(f"{name}_max_{limit}")
        items = items[:limit]
    return items


def _normalise_result(result: dict) -> tuple[dict | None, list[str], list[str], list[str]]:
    """Validate one externally supplied result payload without trusting its shape.

    Returns ``(normalised, errors, truncated, extra_fields)``. When ``errors`` is non-empty
    the payload is structurally invalid and must not be scored at all: returning a partial
    score would silently change a denominator based on which entries happened to parse.
    """

    errors: list[str] = []
    truncated: list[str] = []
    extra = sorted(str(key) for key in result if key not in RESULT_KEYS)

    citations = _bounded_items(
        result.get("citations"), MAX_CITATIONS, "citations", errors, truncated
    )
    for index, item in enumerate(citations):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("source_id"), str)
            or not isinstance(item.get("quote"), str)
        ):
            errors.append(f"invalid_citations_entry_{index}")

    numbers = _bounded_items(result.get("numbers"), MAX_NUMBERS, "numbers", errors, truncated)
    for index, item in enumerate(numbers):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or _finite_float(item.get("value")) is None
        ):
            errors.append(f"invalid_numbers_entry_{index}")

    fields = _bounded_items(result.get("fields"), MAX_FIELDS, "fields", errors, truncated)
    for index, item in enumerate(fields):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("value"), str)
        ):
            errors.append(f"invalid_fields_entry_{index}")

    artifacts = _bounded_items(
        result.get("artifacts"), MAX_ARTIFACTS, "artifacts", errors, truncated
    )
    if any(not isinstance(item, str) for item in artifacts):
        errors.append("invalid_artifacts_entry")

    booleans: dict[str, bool] = {}
    for name in ("no_answer_claimed", "completed"):
        value = result.get(name, False)
        if not isinstance(value, bool):
            errors.append(f"invalid_{name}_type")
            value = False
        booleans[name] = value

    counters: dict[str, int] = {}
    for name in ("tool_calls", "tool_errors", "retries", "latency_ms", "tokens"):
        value = result.get(name, 0)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 0
            or _finite_float(value) is None
        ):
            errors.append(f"invalid_{name}_value")
            value = 0
        counters[name] = value

    cost = result.get("cost", 0.0)
    cost_value = _finite_float(cost)
    if cost_value is None or cost_value < 0:
        errors.append("invalid_cost_value")
        cost_value = 0.0

    if "observed_output" in result:
        output = result["observed_output"]
        if not isinstance(output, str):
            errors.append("invalid_observed_output_type")
            output = ""
        output_chars = len(output)
    else:
        stored_chars = result.get("observed_output_chars")
        output_chars = (
            stored_chars
            if isinstance(stored_chars, int)
            and not isinstance(stored_chars, bool)
            and stored_chars >= 0
            else 0
        )
    output_truncated = output_chars > MAX_OBSERVED_OUTPUT_CHARS
    if output_truncated:
        truncated.append(f"observed_output_max_{MAX_OBSERVED_OUTPUT_CHARS}")

    if errors:
        return None, errors, truncated, extra

    return (
        {
            "citations": citations,
            "numbers": numbers,
            "fields": fields,
            "artifacts": artifacts,
            "no_answer_claimed": booleans["no_answer_claimed"],
            "completed": booleans["completed"],
            **counters,
            "cost": cost_value,
            "observed_output_chars": output_chars,
            "observed_output_truncated": output_truncated,
        },
        errors,
        truncated,
        extra,
    )


def _observed_output_metadata(result: dict) -> dict:
    """Report output size without copying a possibly huge observation into the report."""

    if "observed_output" in result:
        output = result["observed_output"]
        chars = len(output) if isinstance(output, str) else 0
    else:
        stored = result.get("observed_output_chars")
        chars = (
            stored
            if isinstance(stored, int) and not isinstance(stored, bool) and stored >= 0
            else 0
        )
    return {
        "observed_output_chars": chars,
        "observed_output_truncated": chars > MAX_OBSERVED_OUTPUT_CHARS,
    }


def score_case(case: dict, result: dict | None) -> dict:
    """Score one case. Missing data stays None and is named in ``unverifiable``.

    ``case`` is the frozen view assembled from the dataset revision. ``result`` is the
    explicitly submitted observation or None. No value is inferred from the observed text.
    Malformed external payloads are reported as invalid instead of being partially scored.
    """

    metrics: dict[str, float | None] = {name: None for name in QUALITY_METRICS}
    unverifiable: list[str] = []
    numeric_checks: list[dict] = []
    field_checks: list[dict] = []

    if not isinstance(case, dict):
        case = {}
    case_key = case.get("case_key")
    if not isinstance(case_key, str):
        case_key = str(case_key) if case_key is not None else ""
    input_sha = case.get("input_sha256")
    if not isinstance(input_sha, str):
        input_sha = ""

    if result is None:
        return {
            "case_key": case_key,
            "input_sha256": input_sha,
            "submitted": False,
            "status": "unverifiable",
            "metrics": metrics,
            "numeric_checks": [],
            "field_checks": [],
            "unverifiable": ["result_not_submitted"],
            "observed": {},
        }

    if not isinstance(result, dict):
        return {
            "case_key": case_key,
            "input_sha256": input_sha,
            "submitted": True,
            "status": "unverifiable",
            "metrics": metrics,
            "numeric_checks": [],
            "field_checks": [],
            "unverifiable": ["invalid_result_payload", "invalid_result_payload_type"],
            "observed": {},
        }

    normalised, result_errors, truncated, extra = _normalise_result(result)
    if normalised is None or result_errors:
        invalid = ["invalid_result_payload", *result_errors, *truncated]
        if extra:
            invalid.append("ignored_extra_result_fields")
        return {
            "case_key": case_key,
            "input_sha256": input_sha,
            "submitted": True,
            "status": "unverifiable",
            "metrics": metrics,
            "numeric_checks": [],
            "field_checks": [],
            "unverifiable": invalid,
            "observed": {
                **_observed_output_metadata(result),
                "ignored_extra_fields": extra,
            },
        }

    case_issues: list[str] = []
    case_truncated: list[str] = []

    sources: dict[str, str] = {}
    for item in _bounded_items(
        case.get("frozen_sources"),
        MAX_FROZEN_SOURCES,
        "frozen_sources",
        case_issues,
        case_truncated,
    ):
        if (
            isinstance(item, dict)
            and isinstance(item.get("source_id"), str)
            and isinstance(item.get("text"), str)
        ):
            sources[item["source_id"]] = item["text"]
        else:
            case_issues.append("invalid_frozen_source_entry")

    expected_evidence: list[dict] = []
    for item in _bounded_items(
        case.get("expected_evidence"),
        MAX_EXPECTED_EVIDENCE,
        "expected_evidence",
        case_issues,
        case_truncated,
    ):
        if (
            isinstance(item, dict)
            and isinstance(item.get("source_id"), str)
            and isinstance(item.get("quote"), str)
        ):
            expected_evidence.append(item)
        else:
            case_issues.append("invalid_expected_evidence_entry")

    expected_numbers: list[dict] = []
    for item in _bounded_items(
        case.get("expected_numbers"),
        MAX_EXPECTED_NUMBERS,
        "expected_numbers",
        case_issues,
        case_truncated,
    ):
        tolerance = item.get("tolerance") if isinstance(item, dict) else None
        if (
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and _finite_float(item.get("value")) is not None
            and (
                tolerance is None
                or (_finite_float(tolerance) is not None and tolerance >= 0)
            )
        ):
            expected_numbers.append(item)
        else:
            case_issues.append("invalid_expected_number_entry")

    expected_fields: list[dict] = []
    for item in _bounded_items(
        case.get("expected_fields"),
        MAX_EXPECTED_FIELDS,
        "expected_fields",
        case_issues,
        case_truncated,
    ):
        if (
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("value"), str)
        ):
            expected_fields.append(item)
        else:
            case_issues.append("invalid_expected_field_entry")

    raw_limits = case.get("limits")
    if raw_limits is None:
        limits: dict = {}
    elif isinstance(raw_limits, dict):
        limits = raw_limits
    else:
        case_issues.append("invalid_limits_type")
        limits = {}
    bounded_artifacts = _bounded_items(
        limits.get("required_artifacts"),
        20,
        "required_artifacts",
        case_issues,
        case_truncated,
    )
    required_artifacts: list[str] = []
    for item in bounded_artifacts:
        if isinstance(item, str):
            required_artifacts.append(item)
        else:
            case_issues.append("invalid_required_artifact_entry")

    citations = normalised["citations"]
    locatable = 0
    verbatim = 0
    for citation in citations:
        source = sources.get(citation["source_id"])
        if source is not None and citation["quote"]:
            locatable += 1
            if citation["quote"] in source:
                verbatim += 1
    submitted_citations = len(citations)

    metrics["citation_locatability"] = _rate(locatable, submitted_citations)
    metrics["quote_verbatim_rate"] = _rate(verbatim, submitted_citations)
    if submitted_citations == 0:
        unverifiable.append("no_submitted_citations")

    matched_evidence = sum(
        1
        for expected in expected_evidence
        if any(
            citation["source_id"] == expected["source_id"]
            and citation["quote"] == expected["quote"]
            for citation in citations
        )
    )
    if expected_evidence:
        metrics["evidence_recall"] = _rate(matched_evidence, len(expected_evidence))
    else:
        unverifiable.append("no_expected_evidence")

    if submitted_citations:
        metrics["unsupported_claim_rate"] = _rate(
            submitted_citations - verbatim, submitted_citations
        )

    if case.get("no_answer"):
        metrics["no_answer_accuracy"] = (
            1.0 if normalised["no_answer_claimed"] else 0.0
        )
    else:
        unverifiable.append("case_is_answerable")

    submitted_numbers = {item["name"]: item["value"] for item in normalised["numbers"]}
    numeric_hits = 0
    for expected in expected_numbers:
        observed = submitted_numbers.get(expected["name"])
        observed_value = _finite_float(observed)
        expected_value = _finite_float(expected["value"])
        tolerance = expected.get("tolerance")
        tolerance_value = _finite_float(tolerance) if tolerance is not None else None
        passed = (
            observed_value is not None
            and expected_value is not None
            and abs(observed_value - expected_value) <= (tolerance_value or 0.0) + EPSILON
        )
        numeric_hits += 1 if passed else 0
        numeric_checks.append(
            {
                "name": expected["name"],
                "expected": expected["value"],
                "observed": observed,
                "tolerance": tolerance,
                "passed": passed,
            }
        )
    if expected_numbers:
        metrics["numeric_accuracy"] = _rate(numeric_hits, len(expected_numbers))
    else:
        unverifiable.append("no_expected_numbers")

    submitted_fields = {item["name"]: item["value"] for item in normalised["fields"]}
    field_hits = 0
    for expected in expected_fields:
        observed = submitted_fields.get(expected["name"])
        passed = observed == expected["value"]
        field_hits += 1 if passed else 0
        field_checks.append(
            {
                "name": expected["name"],
                "expected": expected["value"],
                "observed": observed,
                "passed": passed,
            }
        )
    if expected_fields:
        metrics["field_accuracy"] = _rate(field_hits, len(expected_fields))
    else:
        unverifiable.append("no_expected_fields")

    if required_artifacts:
        present = set(normalised["artifacts"])
        metrics["artifact_presence"] = _rate(
            sum(1 for item in required_artifacts if item in present),
            len(required_artifacts),
        )
    else:
        unverifiable.append("no_required_artifacts")

    # Completion is the explicit boolean the caller submitted; absence of a result is
    # already handled above and never becomes a silent success.
    metrics["task_completion_rate"] = 1.0 if normalised["completed"] else 0.0

    def limit_value(name: str) -> float | None:
        value = limits.get(name)
        if value is None:
            return None
        converted = _finite_float(value)
        if converted is None or converted < 0:
            case_issues.append(f"invalid_limit_{name}")
            return None
        return converted

    budget_checks = (
        (
            "tool_errors_within_budget",
            normalised["tool_errors"],
            limit_value("max_tool_errors"),
        ),
        ("retries_within_budget", normalised["retries"], limit_value("max_retries")),
        ("latency_within_budget", normalised["latency_ms"], limit_value("max_latency_ms")),
        ("tokens_within_budget", normalised["tokens"], limit_value("max_tokens")),
        ("cost_within_budget", normalised["cost"], limit_value("max_cost")),
    )
    for name, value, limit in budget_checks:
        metrics[name] = _budget_check(value, limit)
        if limit is None:
            unverifiable.append(f"no_{name.removesuffix('_within_budget')}_budget")

    # A scored prefix is still a score, but the caller must know which lists were bounded.
    unverifiable.extend(truncated)
    unverifiable.extend(case_issues)
    unverifiable.extend(case_truncated)
    if extra:
        unverifiable.append("ignored_extra_result_fields")

    observed = {
        "tool_calls": normalised["tool_calls"],
        "tool_errors": normalised["tool_errors"],
        "retries": normalised["retries"],
        "latency_ms": normalised["latency_ms"],
        "tokens": normalised["tokens"],
        "cost": normalised["cost"],
        "artifacts": list(normalised["artifacts"]),
        "completed": normalised["completed"],
        "no_answer_claimed": normalised["no_answer_claimed"],
        "observed_output_chars": normalised["observed_output_chars"],
        "observed_output_truncated": normalised["observed_output_truncated"],
        "ignored_extra_fields": extra,
    }
    if truncated:
        observed["truncated"] = truncated
    return {
        "case_key": case_key,
        "input_sha256": input_sha,
        "submitted": True,
        "status": "scored",
        "metrics": metrics,
        "numeric_checks": numeric_checks,
        "field_checks": field_checks,
        "unverifiable": unverifiable,
        "observed": observed,
    }


def aggregate(case_scores: list[dict], results: list[dict | None]) -> tuple[list[dict], dict]:
    """Aggregate per-case values. Metrics with no comparable case remain None.

    Scores and results are bounded to ``MAX_CASES`` so a caller cannot inflate the average
    by appending duplicate observations. Invalid entries are excluded and counted; they never
    become zero-valued measurements.
    """

    scores = [score for score in case_scores if isinstance(score, dict)]
    if len(scores) > MAX_CASES:
        scores = scores[:MAX_CASES]
    total = len(scores)

    metrics: list[dict] = []
    for name, (label, direction) in QUALITY_METRICS.items():
        values = []
        for score in scores:
            per_case = score.get("metrics")
            value = per_case.get(name) if isinstance(per_case, dict) else None
            converted = _finite_float(value)
            if converted is not None:
                values.append(converted)
        metrics.append(
            {
                "name": name,
                "label_zh": label,
                "direction": direction,
                "kind": "quality",
                "value": sum(values) / len(values) if values else None,
                "count": len(values),
                "unverifiable": total - len(values),
                "status": "available" if values else "unverifiable",
            }
        )

    raw_results = list(results) if isinstance(results, (list, tuple)) else []
    truncated_results = max(0, len(raw_results) - MAX_CASES)
    bounded_results = raw_results[:MAX_CASES]
    invalid_payloads = sum(
        1 for item in bounded_results if item is not None and not isinstance(item, dict)
    )
    submitted = [item for item in bounded_results if isinstance(item, dict)]

    counter_names = (
        "tool_calls",
        "tool_errors",
        "retries",
        "latency_ms",
        "tokens",
        "cost",
    )
    valid = [
        item
        for item in submitted
        if all(
            (_value := _finite_float(item.get(key, 0))) is not None and _value >= 0
            for key in counter_names
        )
    ]
    invalid_payloads += len(submitted) - len(valid)

    latencies = [float(item.get("latency_ms", 0)) for item in valid]
    tokens = [float(item.get("tokens", 0)) for item in valid]
    costs = [float(item.get("cost", 0.0)) for item in valid]
    cost = {
        "measured_cases": len(valid),
        "avg_latency_ms": sum(latencies) / len(latencies) if latencies else None,
        "max_latency_ms": max(latencies) if latencies else None,
        "total_tokens": sum(tokens) if tokens else None,
        "total_cost": sum(costs) if costs else None,
        "total_tool_calls": (
            sum(int(item.get("tool_calls", 0)) for item in valid) if valid else None
        ),
        "total_tool_errors": (
            sum(int(item.get("tool_errors", 0)) for item in valid) if valid else None
        ),
        "total_retries": sum(int(item.get("retries", 0)) for item in valid) if valid else None,
        "truncated_results": truncated_results,
        "invalid_result_payloads": invalid_payloads,
    }
    return metrics, cost


def aggregate_values(metrics: list[dict], cost: dict) -> dict[str, float | None]:
    values: dict[str, float | None] = {}
    for item in metrics if isinstance(metrics, (list, tuple)) else []:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        values[item["name"]] = _finite_float(item.get("value"))
    if isinstance(cost, dict):
        for name in ("avg_latency_ms", "total_tokens", "total_cost"):
            values[name] = _finite_float(cost.get(name))
    return values


def _all_cases_failed(cases: list[dict] | None) -> bool:
    """True only when cases were submitted and every one explicitly failed to complete."""

    if not isinstance(cases, (list, tuple)):
        return False
    completed: list[bool] = []
    for case in cases:
        if not isinstance(case, dict) or not case.get("submitted"):
            continue
        observed = case.get("observed")
        completed.append(bool(observed.get("completed")) if isinstance(observed, dict) else False)
    return bool(completed) and not any(completed)


def compare(
    baseline_metrics: list[dict],
    baseline_cost: dict,
    candidate_metrics: list[dict],
    candidate_cost: dict,
    *,
    baseline_cases: list[dict] | None = None,
    candidate_cases: list[dict] | None = None,
    baseline_status: str | None = None,
    candidate_status: str | None = None,
) -> dict:
    """Compare two reports on the same revision. Quality must not fall to count a win.

    A failed/unavailable run, a zero-sample side, or two all-failed sides yields an
    explicit ``inconclusive`` verdict: no cost improvement can turn missing quality evidence
    into a win.
    """

    baseline = aggregate_values(baseline_metrics, baseline_cost)
    candidate = aggregate_values(candidate_metrics, candidate_cost)

    quality: dict[str, dict] = {}
    regressions: list[str] = []
    quality_improved = False
    for name, (label, direction) in QUALITY_METRICS.items():
        before = baseline.get(name)
        after = candidate.get(name)
        if before is None or after is None or not (_is_number(before) and _is_number(after)):
            continue
        delta = after - before
        regressed = delta < -EPSILON if direction == "higher" else delta > EPSILON
        improved = delta > EPSILON if direction == "higher" else delta < -EPSILON
        quality[name] = {
            "label_zh": label,
            "direction": direction,
            "baseline": before,
            "candidate": after,
            "delta": delta,
            "regressed": regressed,
            "improved": improved,
        }
        if regressed:
            regressions.append(name)
        if improved:
            quality_improved = True

    cost: dict[str, dict] = {}
    for name in ("avg_latency_ms", "total_tokens", "total_cost"):
        cost_before = baseline.get(name)
        cost_after = candidate.get(name)
        if (
            cost_before is not None
            and cost_after is not None
            and _is_number(cost_before)
            and _is_number(cost_after)
        ):
            cost_delta = cost_after - cost_before
        else:
            cost_delta = None
        cost[name] = {
            "label_zh": COST_METRIC_LABELS[name],
            "baseline": cost_before if _is_number(cost_before) else None,
            "candidate": cost_after if _is_number(cost_after) else None,
            "delta": cost_delta,
            "improved": cost_delta is not None and cost_delta < -EPSILON,
        }

    latency_improved = bool(cost["avg_latency_ms"]["improved"])
    cost_improved = bool(cost["total_cost"]["improved"])
    comparable = len(quality)

    baseline_measured = (
        baseline_cost.get("measured_cases")
        if isinstance(baseline_cost, dict)
        and isinstance(baseline_cost.get("measured_cases"), int)
        and not isinstance(baseline_cost.get("measured_cases"), bool)
        else None
    )
    candidate_measured = (
        candidate_cost.get("measured_cases")
        if isinstance(candidate_cost, dict)
        and isinstance(candidate_cost.get("measured_cases"), int)
        and not isinstance(candidate_cost.get("measured_cases"), bool)
        else None
    )
    zero_sample = baseline_measured == 0 or candidate_measured == 0
    all_failed = _all_cases_failed(baseline_cases) and _all_cases_failed(candidate_cases)
    failed_run = baseline_status in {"failed", "unavailable"} or candidate_status in {
        "failed",
        "unavailable",
    }

    if failed_run:
        verdict = "inconclusive"
        reason = "基线或候选运行状态为 failed/unavailable，缺少可信的质量证据，不能计为收益。"
    elif zero_sample:
        verdict = "inconclusive"
        reason = "至少一侧没有已提交样本，无法比较质量或成本，不能计为收益。"
    elif comparable == 0:
        verdict = "inconclusive"
        reason = "两次运行都没有可比较的质量指标数值，无法判断质量是否下降。"
    elif all_failed:
        verdict = "inconclusive"
        reason = "两侧所有已提交用例均未完成，没有可比较的质量证据，不能因成本下降计为收益。"
    elif regressions:
        verdict = "quality_regressed"
        reason = "候选配置在质量指标上出现下降，按文档门槛不能计为收益。"
    elif latency_improved or cost_improved:
        verdict = "improved"
        reason = "质量指标没有下降，且延迟或费用有所改善。"
    else:
        verdict = "no_quality_gain"
        reason = "质量指标没有下降，但延迟与费用均未改善，按文档门槛不计为收益。"

    return {
        "verdict": verdict,
        "reason_zh": reason,
        "quality": quality,
        "cost": cost,
        "regressions": regressions,
        "quality_improved": quality_improved,
        "comparable_quality_metrics": comparable,
        "diagnostics": {
            "baseline_measured_cases": baseline_measured,
            "candidate_measured_cases": candidate_measured,
            "zero_sample": zero_sample,
            "all_cases_failed": all_failed,
            "baseline_status": baseline_status,
            "candidate_status": candidate_status,
        },
    }


def trace_export_state(settings, report=None, artifacts=None) -> dict:
    """Run the configured trace exporter and report an explicit three-state result.

    ``report``/``artifacts`` are optional so the existing report builder (which passes only
    settings) still works; in that case the adapter sends a metadata-only trace. Callers that
    already have the report can pass it to export the real content. Every result is one of
    ``sent``/``failed``/``configured_not_sent`` and never claims more than happened.
    """

    return trace_export.export(report, artifacts, settings).as_dict()
