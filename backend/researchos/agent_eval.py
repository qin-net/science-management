"""Deterministic agent-evaluation scoring, aggregation and comparison (AUDIT-09).

The server never calls a model and never invents an observation. It hashes frozen case
inputs, checks submitted observations against the frozen sources and expected values, and
compares a baseline with a candidate on the same dataset revision. See
specs/agent-evaluation.md.
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Any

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


def score_case(case: dict, result: dict | None) -> dict:
    """Score one case. Missing data stays None and is named in ``unverifiable``.

    ``case`` is the frozen view assembled from the dataset revision. ``result`` is the
    explicitly submitted observation or None. No value is inferred from the observed text.
    """

    metrics: dict[str, float | None] = {name: None for name in QUALITY_METRICS}
    unverifiable: list[str] = []
    numeric_checks: list[dict] = []
    field_checks: list[dict] = []

    if result is None:
        return {
            "case_key": case["case_key"],
            "input_sha256": case["input_sha256"],
            "submitted": False,
            "status": "unverifiable",
            "metrics": metrics,
            "numeric_checks": [],
            "field_checks": [],
            "unverifiable": ["result_not_submitted"],
            "observed": {},
        }

    sources = {item["source_id"]: item["text"] for item in case.get("frozen_sources", [])}
    expected_evidence = case.get("expected_evidence", [])
    citations = result.get("citations") or []

    locatable = 0
    verbatim = 0
    for citation in citations:
        source = sources.get(citation["source_id"])
        if source is not None and citation.get("quote"):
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
        metrics["no_answer_accuracy"] = 1.0 if result.get("no_answer_claimed") else 0.0
    else:
        unverifiable.append("case_is_answerable")

    submitted_numbers = {item["name"]: item["value"] for item in result.get("numbers") or []}
    expected_numbers = case.get("expected_numbers", [])
    numeric_hits = 0
    for expected in expected_numbers:
        observed = submitted_numbers.get(expected["name"])
        tolerance = expected.get("tolerance")
        passed = (
            observed is not None
            and abs(observed - expected["value"]) <= (tolerance or 0.0) + EPSILON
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

    submitted_fields = {item["name"]: item["value"] for item in result.get("fields") or []}
    expected_fields = case.get("expected_fields", [])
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

    limits = case.get("limits") or {}
    required_artifacts = limits.get("required_artifacts") or []
    if required_artifacts:
        present = set(result.get("artifacts") or [])
        metrics["artifact_presence"] = _rate(
            sum(1 for item in required_artifacts if item in present),
            len(required_artifacts),
        )
    else:
        unverifiable.append("no_required_artifacts")

    # Completion is the explicit boolean the caller submitted; absence of a result is
    # already handled above and never becomes a silent success.
    metrics["task_completion_rate"] = 1.0 if result.get("completed") else 0.0

    budget_checks = (
        ("tool_errors_within_budget", result.get("tool_errors", 0), limits.get("max_tool_errors")),
        ("retries_within_budget", result.get("retries", 0), limits.get("max_retries")),
        ("latency_within_budget", result.get("latency_ms", 0), limits.get("max_latency_ms")),
        ("tokens_within_budget", result.get("tokens", 0), limits.get("max_tokens")),
        ("cost_within_budget", result.get("cost", 0.0), limits.get("max_cost")),
    )
    for name, value, limit in budget_checks:
        metrics[name] = _budget_check(value, limit)
        if limit is None:
            unverifiable.append(f"no_{name.removesuffix('_within_budget')}_budget")

    return {
        "case_key": case["case_key"],
        "input_sha256": case["input_sha256"],
        "submitted": True,
        "status": "scored",
        "metrics": metrics,
        "numeric_checks": numeric_checks,
        "field_checks": field_checks,
        "unverifiable": unverifiable,
        "observed": {
            "tool_calls": result.get("tool_calls", 0),
            "tool_errors": result.get("tool_errors", 0),
            "retries": result.get("retries", 0),
            "latency_ms": result.get("latency_ms", 0),
            "tokens": result.get("tokens", 0),
            "cost": result.get("cost", 0.0),
            "artifacts": list(result.get("artifacts") or []),
            "completed": bool(result.get("completed")),
            "no_answer_claimed": bool(result.get("no_answer_claimed")),
        },
    }


def aggregate(case_scores: list[dict], results: list[dict | None]) -> tuple[list[dict], dict]:
    """Aggregate per-case values. Metrics with no comparable case remain None."""

    metrics: list[dict] = []
    total = len(case_scores)
    for name, (label, direction) in QUALITY_METRICS.items():
        values = [
            score["metrics"][name]
            for score in case_scores
            if score["metrics"].get(name) is not None
        ]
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

    submitted = [item for item in results if item is not None]
    latencies = [item["latency_ms"] for item in submitted]
    tokens = [item["tokens"] for item in submitted]
    costs = [item["cost"] for item in submitted]
    cost = {
        "measured_cases": len(submitted),
        "avg_latency_ms": sum(latencies) / len(latencies) if latencies else None,
        "max_latency_ms": max(latencies) if latencies else None,
        "total_tokens": sum(tokens) if tokens else None,
        "total_cost": sum(costs) if costs else None,
        "total_tool_calls": sum(item["tool_calls"] for item in submitted) if submitted else None,
        "total_tool_errors": sum(item["tool_errors"] for item in submitted) if submitted else None,
        "total_retries": sum(item["retries"] for item in submitted) if submitted else None,
    }
    return metrics, cost


def aggregate_values(metrics: list[dict], cost: dict) -> dict[str, float | None]:
    values = {item["name"]: item["value"] for item in metrics}
    values.update(
        {
            "avg_latency_ms": cost.get("avg_latency_ms"),
            "total_tokens": cost.get("total_tokens"),
            "total_cost": cost.get("total_cost"),
        }
    )
    return values


def compare(
    baseline_metrics: list[dict],
    baseline_cost: dict,
    candidate_metrics: list[dict],
    candidate_cost: dict,
) -> dict:
    """Compare two reports on the same revision. Quality must not fall to count a win."""

    baseline = aggregate_values(baseline_metrics, baseline_cost)
    candidate = aggregate_values(candidate_metrics, candidate_cost)

    quality: dict[str, dict] = {}
    regressions: list[str] = []
    quality_improved = False
    for name, (label, direction) in QUALITY_METRICS.items():
        before = baseline.get(name)
        after = candidate.get(name)
        if before is None or after is None:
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
        cost_delta = (
            cost_after - cost_before
            if cost_before is not None and cost_after is not None
            else None
        )
        cost[name] = {
            "label_zh": COST_METRIC_LABELS[name],
            "baseline": cost_before,
            "candidate": cost_after,
            "delta": cost_delta,
            "improved": cost_delta is not None and cost_delta < -EPSILON,
        }

    latency_improved = bool(cost["avg_latency_ms"]["improved"])
    cost_improved = bool(cost["total_cost"]["improved"])
    comparable = len(quality)

    if comparable == 0:
        verdict = "inconclusive"
        reason = "两次运行都没有可比较的质量指标数值，无法判断质量是否下降。"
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
    }


def trace_export_state(settings) -> dict:
    """Report the external trace-export seam without pretending to have uploaded anything."""

    adapter = (getattr(settings, "agent_eval_trace_adapter", "") or "").strip().lower()
    url = (getattr(settings, "agent_eval_trace_url", "") or "").strip()
    if adapter not in {"langfuse", "mlflow"}:
        return {
            "adapter": adapter or "none",
            "status": "unavailable",
            "uploaded": False,
            "detail": "未配置 Langfuse/MLflow 轨迹导出适配器；本次评测不上传任何轨迹。",
        }
    if not url:
        return {
            "adapter": adapter,
            "status": "unavailable",
            "uploaded": False,
            "detail": "已选择轨迹导出适配器，但未配置导出地址；本次评测不上传任何轨迹。",
        }
    return {
        "adapter": adapter,
        "status": "configured_not_sent",
        "uploaded": False,
        "detail": "轨迹导出地址已配置，但本切片不实现上传；报告中的轨迹导出状态不是已发送证明。",
    }
