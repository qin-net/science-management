"""Deterministic hyper-parameter search, AutoML and active-learning helpers (LAB-14..17).

Optuna is an optional dependency. When it imports, the adapter builds a real Optuna study
with TPE (single objective) or NSGA-II (multi-objective) and asks it for the next parameter
combination. When it does not, a documented deterministic grid is used and the caller marks
``engine="fallback"``. In neither branch is a metric invented: only evaluations supplied by
the caller (from the request or from recorded experiment runs) enter the ledger and the
analysis.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from typing import Any, cast

try:  # Optional dependency: the release venv does not have to ship Optuna.
    import optuna
except ImportError:  # pragma: no cover - exercised by the fallback tests
    optuna = None  # type: ignore[assignment]

MAX_COMBINATIONS = 1000
MAX_FALLBACK_POINTS = 100
FALLBACK_NUMERIC_SAMPLES = 5
WARNING_RATIO = 0.8
CRITICAL_RATIO = 1.0
AUTOML_ALGORITHMS: tuple[tuple[str, str], ...] = (
    ("logistic_regression", "逻辑回归"),
    ("random_forest", "随机森林"),
    ("gradient_boosting", "梯度提升"),
    ("linear_svm", "线性 SVM"),
    ("knn", "k 近邻"),
)
AUTOML_PIPELINE = (
    "validate_inputs",
    "prepare_features",
    "fit_candidate",
    "evaluate_candidate",
)


def engine_available() -> bool:
    """Whether the Optuna adapter can be used in this process."""
    return optuna is not None


def numeric_points(spec: dict[str, Any]) -> list[float]:
    """The bounded grid a numeric parameter contributes to the fallback search."""
    low = float(spec["low"])
    high = float(spec["high"])
    step = spec.get("step")
    if step is not None:
        step = float(step)
        count = int(math.floor((high - low) / step + 1e-9)) + 1
        count = max(1, min(count, MAX_FALLBACK_POINTS))
        return [round(low + index * step, 12) for index in range(count)]
    if spec.get("log") and low > 0:
        logs = [math.log(low), math.log(high)]
        return [round(math.exp(value), 12) for value in _linspace(logs[0], logs[1])]
    return [round(value, 12) for value in _linspace(low, high)]


def _linspace(low: float, high: float) -> list[float]:
    if low == high:
        return [low]
    return [
        low + (high - low) * index / (FALLBACK_NUMERIC_SAMPLES - 1)
        for index in range(FALLBACK_NUMERIC_SAMPLES)
    ]


def parameter_choices(spec: dict[str, Any]) -> list[float | str]:
    """Values tried by the deterministic grid for one space entry."""
    if spec["kind"] == "numeric":
        # list is invariant, so widen the numeric grid explicitly.
        return cast("list[float | str]", numeric_points(spec))
    return list(spec["values"])


def estimate_combinations(space: Sequence[dict[str, Any]]) -> int:
    total = 1
    for spec in space:
        total *= len(parameter_choices(spec))
        if total > MAX_COMBINATIONS:
            return total
    return total


def canonical_params(space: Sequence[dict[str, Any]], params: dict[str, Any]) -> tuple:
    """A stable key for matching an evaluation to a grid point."""
    key: list[tuple[str, str, float | str]] = []
    for spec in space:
        value = params[spec["name"]]
        if spec["kind"] == "numeric":
            key.append((spec["name"], "n", float(value)))
        else:
            key.append((spec["name"], "s", str(value)))
    return tuple(key)


def grid_points(space: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cartesian product, capped at MAX_COMBINATIONS by the API validation."""
    names = [spec["name"] for spec in space]
    choices = [parameter_choices(spec) for spec in space]
    return [
        dict(zip(names, combination, strict=True))
        for combination in itertools.product(*choices)
    ]


def evaluate_params(
    space: Sequence[dict[str, Any]], params: dict[str, Any]
) -> dict[str, float | str]:
    """Validate one parameter dictionary against the space and normalise its values."""
    expected = {spec["name"] for spec in space}
    if set(params) != expected:
        raise ValueError("parameter names do not match the search space")
    clean: dict[str, float | str] = {}
    for spec in space:
        value = params[spec["name"]]
        if spec["kind"] == "numeric":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{spec['name']} must be a number")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"{spec['name']} must be finite")
            if number < spec["low"] or number > spec["high"]:
                raise ValueError(f"{spec['name']} is outside the search range")
            step = spec.get("step")
            if step is not None:
                ratio = (number - spec["low"]) / step
                if not math.isclose(ratio, round(ratio), rel_tol=0, abs_tol=1e-6):
                    raise ValueError(f"{spec['name']} is not on the step grid")
            clean[spec["name"]] = number
        else:
            if not isinstance(value, str) or value not in spec["values"]:
                raise ValueError(f"{spec['name']} is not an allowed value")
            clean[spec["name"]] = value
    return clean


def _finished(trial: dict[str, Any]) -> bool:
    return trial.get("status") == "completed"


def _complete_readings(
    objectives: Sequence[dict[str, Any]], trial: dict[str, Any]
) -> list[float] | None:
    if not _finished(trial):
        return None
    values = []
    for objective in objectives:
        value = trial.get("readings", {}).get(objective["name"])
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        values.append(number)
    return values


def _dominates(
    objectives: Sequence[dict[str, Any]], left: list[float], right: list[float]
) -> bool:
    better_or_equal = True
    strictly_better = False
    for objective, a, b in zip(objectives, left, right, strict=True):
        if objective["direction"] == "maximize":
            if a < b:
                better_or_equal = False
            if a > b:
                strictly_better = True
        else:
            if a > b:
                better_or_equal = False
            if a < b:
                strictly_better = True
    return better_or_equal and strictly_better


def pareto_numbers(
    objectives: Sequence[dict[str, Any]], trials: Sequence[dict[str, Any]]
) -> list[int]:
    """Deterministic non-dominated front; ties are resolved by trial number."""
    points: list[tuple[int, list[float]]] = []
    for trial in trials:
        readings = _complete_readings(objectives, trial)
        if readings is not None:
            points.append((int(trial["number"]), readings))
    front: list[int] = []
    for number, values in points:
        dominated = any(
            other_number != number
            and _dominates(objectives, other_values, values)
            for other_number, other_values in points
        )
        if not dominated:
            front.append(number)
    return sorted(front)


def best_number(
    objectives: Sequence[dict[str, Any]], trials: Sequence[dict[str, Any]]
) -> int | None:
    """Best completed trial. With several objectives the lowest-numbered Pareto point wins."""
    front = pareto_numbers(objectives, trials)
    if not front:
        return None
    if len(objectives) > 1:
        return front[0]
    objective = objectives[0]
    candidates = []
    for trial in trials:
        readings = _complete_readings(objectives, trial)
        if readings is None:
            continue
        score = readings[0] if objective["direction"] == "maximize" else -readings[0]
        candidates.append((-score, int(trial["number"])))
    if not candidates:
        return None
    return min(candidates)[1]


def next_fallback_params(
    space: Sequence[dict[str, Any]], trials: Sequence[dict[str, Any]]
) -> dict[str, Any] | None:
    """First deterministic grid point with no recorded evaluation, never a result."""
    seen = {
        canonical_params(space, trial["params"])
        for trial in trials
        if isinstance(trial.get("params"), dict)
    }
    for point in grid_points(space):
        if canonical_params(space, point) not in seen:
            return point
    return None


def _optuna_distributions(space: Sequence[dict[str, Any]], module: Any) -> dict[str, Any]:
    distributions: dict[str, Any] = {}
    for spec in space:
        if spec["kind"] == "numeric":
            distributions[spec["name"]] = module.distributions.FloatDistribution(
                spec["low"],
                spec["high"],
                step=spec.get("step"),
                log=bool(spec.get("log")),
            )
        else:
            distributions[spec["name"]] = module.distributions.CategoricalDistribution(
                choices=list(spec["values"])
            )
    return distributions


def _suggest(module: Any, trial: Any, space: Sequence[dict[str, Any]]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for spec in space:
        if spec["kind"] == "numeric":
            kwargs = {"log": bool(spec.get("log"))}
            if spec.get("step") is not None:
                kwargs["step"] = spec["step"]
            params[spec["name"]] = trial.suggest_float(
                spec["name"], spec["low"], spec["high"], **kwargs
            )
        else:
            params[spec["name"]] = trial.suggest_categorical(
                spec["name"], list(spec["values"])
            )
    return params


def optuna_analysis(
    space: Sequence[dict[str, Any]],
    objectives: Sequence[dict[str, Any]],
    trials: Sequence[dict[str, Any]],
    seed: int,
    module: Any,
) -> dict[str, Any]:
    """Feed recorded trials to Optuna and ask it for the next combination.

    ``module`` is the real ``optuna`` package or a test double with the same small surface.
    The suggestion is a proposal, not a trial result; failed trials are kept in the local
    ledger but are not added to the study.
    """
    distributions = _optuna_distributions(space, module)
    directions = [objective["direction"] for objective in objectives]
    if len(directions) == 1:
        sampler = module.samplers.TPESampler(seed=seed)
    else:
        sampler = module.samplers.NSGAIISampler(seed=seed)
    study = module.create_study(directions=directions, sampler=sampler)
    for trial in trials:
        readings = _complete_readings(objectives, trial)
        if readings is None:
            continue
        study.add_trial(
            module.trial.create_trial(
                params=dict(trial["params"]),
                distributions=distributions,
                values=readings,
            )
        )
    pending = study.ask()
    try:
        suggestion = _suggest(module, pending, space)
    finally:
        study.tell(pending, state=module.trial.TrialState.FAIL)
    return {
        "engine": "optuna",
        "sampler": "TPESampler" if len(directions) == 1 else "NSGAIISampler",
        "suggested_params": suggestion,
        "optuna_version": getattr(module, "__version__", "unknown"),
    }


def analyse(
    space: Sequence[dict[str, Any]],
    objectives: Sequence[dict[str, Any]],
    trials: Sequence[dict[str, Any]],
    seed: int,
    force_fallback: bool = False,
) -> dict[str, Any]:
    """Run the selected engine and merge its proposal with the deterministic ledger view."""
    fallback_reason: str | None = None
    if force_fallback:
        fallback_reason = "study selected the deterministic fallback"
        report = _fallback_analysis(space, trials)
    elif optuna is not None:
        try:
            report = optuna_analysis(space, objectives, trials, seed, optuna)
        except Exception as exc:  # Optional engine must never break the ledger.
            fallback_reason = f"optuna failed: {type(exc).__name__}"
            report = _fallback_analysis(space, trials)
    else:
        fallback_reason = "optuna is not installed"
        report = _fallback_analysis(space, trials)
    report["best_trial_number"] = best_number(objectives, trials)
    report["pareto_trial_numbers"] = pareto_numbers(objectives, trials)
    report["evaluated_trials"] = sum(1 for trial in trials if _finished(trial))
    if fallback_reason and report["engine"] == "fallback":
        report["fallback_reason"] = fallback_reason
    return report


def _fallback_analysis(
    space: Sequence[dict[str, Any]], trials: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "engine": "fallback",
        "sampler": "deterministic_grid",
        "suggested_params": next_fallback_params(space, trials),
        "grid_size": estimate_combinations(space),
    }


def automl_candidates(
    space: Sequence[dict[str, Any]],
    algorithms: Sequence[str] | None,
    max_candidates: int,
) -> list[dict[str, Any]]:
    """Fixed-priority candidate specs. Nothing is fitted or trained."""
    known = dict(AUTOML_ALGORITHMS)
    wanted = list(algorithms) if algorithms is not None else [name for name, _ in AUTOML_ALGORITHMS]
    if len(set(wanted)) != len(wanted):
        raise ValueError("algorithms must be unique")
    for name in wanted:
        if name not in known:
            raise ValueError(f"unknown algorithm: {name}")
    ordered = [name for name, _ in AUTOML_ALGORITHMS if name in wanted]
    params: dict[str, Any] = {}
    for spec in space:
        choices = parameter_choices(spec)
        params[spec["name"]] = (
            choices[len(choices) // 2] if spec["kind"] == "numeric" else choices[0]
        )
    candidates = []
    for rank, name in enumerate(ordered[:max_candidates], start=1):
        candidates.append(
            {
                "rank": rank,
                "algorithm": name,
                "display_name": known[name],
                "params": dict(params),
                "pipeline": [
                    {"name": step, "executed": False} for step in AUTOML_PIPELINE
                ],
                "score": rank,
                "selected": True,
            }
        )
    return candidates


def active_learning_queue(
    strategy: str, items: Sequence[dict[str, Any]], limit: int
) -> list[dict[str, Any]]:
    """Rank unlabeled items with deterministic heuristics. No model is trained."""
    remaining = list(items)
    selected: list[dict[str, Any]] = []
    covered: set[str] = set()
    while remaining and len(selected) < limit:
        if strategy == "uncertainty":
            remaining.sort(key=lambda item: (-item["uncertainty"], item["key"]))
            choice = remaining.pop(0)
            label = "high_uncertainty" if choice["uncertainty"] >= 0.5 else "low_uncertainty"
            score = choice["uncertainty"]
        else:
            def coverage_key(item: dict[str, Any]) -> tuple:
                new_tags = len(set(item["tags"]) - covered)
                return (-new_tags, item["key"], -item["uncertainty"])

            remaining.sort(key=coverage_key)
            choice = remaining.pop(0)
            new_tags = sorted(set(choice["tags"]) - covered)
            label = "representative" if new_tags else "low_coverage_gain"
            score = float(len(new_tags))
            covered.update(choice["tags"])
        selected.append(
            {
                "key": choice["key"],
                "rank": len(selected) + 1,
                "score": score,
                "uncertainty": choice["uncertainty"],
                "tags": list(choice["tags"]),
                "heuristic_label": label,
                "label_source": "heuristic",
            }
        )
    return selected


def budget_measurements(trials: Iterable[dict[str, Any]]) -> dict[str, float]:
    """Real ledger sums only. Missing cost fields are zero, never guessed."""
    totals = {"trials": 0.0, "seconds": 0.0, "tokens": 0.0, "gpu_seconds": 0.0}
    for trial in trials:
        totals["trials"] += 1
        totals["seconds"] += float(trial.get("duration_seconds") or 0)
        totals["tokens"] += float(trial.get("tokens") or 0)
        totals["gpu_seconds"] += float(trial.get("gpu_seconds") or 0)
    return totals


def budget_limits(budget: dict[str, Any]) -> dict[str, float | None]:
    return {
        "trials": float(budget["max_trials"]),
        "seconds": None if budget.get("max_seconds") is None else float(budget["max_seconds"]),
        "tokens": None if budget.get("max_tokens") is None else float(budget["max_tokens"]),
        "gpu_seconds": (
            None
            if budget.get("max_gpu_seconds") is None
            else float(budget["max_gpu_seconds"])
        ),
    }


def budget_alerts(
    budget: dict[str, Any], trials: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Threshold crossings computed from the recorded ledger, deterministic and deduplicated."""
    totals = budget_measurements(trials)
    limits = budget_limits(budget)
    warning_ratio = float(budget.get("warning_ratio", WARNING_RATIO))
    alerts = []
    for resource, limit in limits.items():
        if limit is None or limit <= 0:
            continue
        measured = totals[resource]
        ratio = measured / limit
        if ratio >= CRITICAL_RATIO:
            severity, threshold = "critical", CRITICAL_RATIO
        elif ratio >= warning_ratio:
            severity, threshold = "warning", warning_ratio
        else:
            continue
        alerts.append(
            {
                "resource": resource,
                "severity": severity,
                "measured": measured,
                "limit": limit,
                "ratio": ratio,
                "threshold": threshold,
            }
        )
    return alerts


def preflight_denial(
    budget: dict[str, Any],
    existing: Iterable[dict[str, Any]],
    incoming: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the first cap that would be exceeded before any trial is written."""
    totals = budget_measurements(existing)
    extra = budget_measurements(incoming)
    limits = budget_limits(budget)
    for resource, limit in limits.items():
        if limit is None or limit <= 0:
            continue
        projected = totals[resource] + extra[resource]
        if projected > limit + 1e-9:
            return {
                "resource": resource,
                "used": totals[resource],
                "requested": extra[resource],
                "limit": limit,
            }
    return None
