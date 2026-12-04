"""Frequentist summaries for two registered metric samples.

This module is intentionally dependency free apart from the Python standard library. It never
runs an experiment, never guesses a missing value and never reports ``NaN`` or ``inf``: every
degenerate input returns an explicit status and warning instead. The only randomness is the
seeded bootstrap interval, so repeated calls with the same seed and samples are identical.

Limitations worth repeating where these numbers are displayed:

* Welch's t-test assumes the two samples are independent and approximately normal. It does not
  assume equal variances. With fewer than about three observations per side the p-value is
  fragile and is only reported alongside a warning.
* The bootstrap interval only describes the uncertainty of the arithmetic mean difference. It
  is not a hypothesis test and does not correct for multiple metrics.
* Mann-Whitney U is rank based and does not assume normality. The p-value here uses a normal
  approximation with a continuity correction and the standard tie correction; for very small
  samples and many ties it is approximate, not exact.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

DEFAULT_BOOTSTRAP_SEED = 20261203
DEFAULT_BOOTSTRAP_ITERATIONS = 2000
MIN_SAMPLE = 2
SMALL_SAMPLE = 3
# Pairs of float values within this relative tolerance are treated as equal when checking for
# identical samples. Zero variance itself is detected from the computed sample standard
# deviation, which is exactly zero for equal inputs.
_IDENTICAL_TOLERANCE = 1e-12

STATUS_OK = "ok"
STATUS_INSUFFICIENT = "insufficient"
STATUS_NON_FINITE = "non_finite"
STATUS_DESCRIPTIVE = "descriptive"

METHOD_WELCH = "welch"
METHOD_MANN_WHITNEY = "mann_whitney"
METHOD_LABELS = {
    METHOD_WELCH: "Welch t 检验",
    METHOD_MANN_WHITNEY: "Mann–Whitney U 检验（正态近似）",
}

WARNING_INSUFFICIENT = "样本量不足，仅描述"
WARNING_ZERO_VARIANCE = "方差为零"
WARNING_IDENTICAL = "两组样本完全相同"
WARNING_NON_FINITE = "样本含非有限值，未计算统计量"
WARNING_SMALL_SAMPLE = "样本量过小，检验结果仅供参考"
WARNING_MW_APPROXIMATE = "样本量较小，Mann–Whitney 正态近似可能不准确"
WARNING_NO_EFFECT_SIZE = "无法计算效应量"


@dataclass(frozen=True, slots=True)
class SampleSummary:
    """Descriptive statistics for one group. ``sd`` is the sample standard deviation."""

    values: tuple[float, ...]
    n: int
    mean: float | None
    sd: float | None
    status: str


@dataclass(frozen=True, slots=True)
class WelchResult:
    statistic: float | None
    df: float | None
    p_value: float | None
    status: str


@dataclass(frozen=True, slots=True)
class MannWhitneyResult:
    statistic: float | None
    p_value: float | None
    z_score: float | None
    tie_count: int
    status: str


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    method: str
    method_label: str
    baseline: SampleSummary
    candidate: SampleSummary
    difference: float | None
    ci_low: float | None
    ci_high: float | None
    statistic: float | None
    df: float | None
    p_value: float | None
    effect_size: float | None
    status: str
    warnings: tuple[str, ...]


def _finite(values: Iterable[float]) -> tuple[float, ...]:
    return tuple(float(value) for value in values)


def _all_finite(values: Sequence[float]) -> bool:
    return all(math.isfinite(value) for value in values)


def sample_summary(values: Iterable[float]) -> SampleSummary:
    """Describe one sample without ever producing NaN/inf.

    ``n`` counts every supplied value. A non-finite value makes the whole group unusable and
    yields ``status="non_finite"``; a single finite value yields a mean but no standard
    deviation and ``status="insufficient"``.
    """

    items = _finite(values)
    n = len(items)
    if not _all_finite(items):
        return SampleSummary(items, n, None, None, STATUS_NON_FINITE)
    if n == 0:
        return SampleSummary(items, 0, None, None, STATUS_INSUFFICIENT)
    try:
        mean = math.fsum(items) / n
    except (OverflowError, ValueError):
        return SampleSummary(items, n, None, None, STATUS_NON_FINITE)
    if not math.isfinite(mean):
        return SampleSummary(items, n, None, None, STATUS_NON_FINITE)
    if n < MIN_SAMPLE:
        return SampleSummary(items, n, mean, None, STATUS_INSUFFICIENT)
    try:
        variance = math.fsum((value - mean) ** 2 for value in items) / (n - 1)
        # fsum of non-negative terms is non-negative; the max only guards a -0.0 edge case.
        sd = math.sqrt(max(variance, 0.0))
    except (OverflowError, ValueError):
        return SampleSummary(items, n, None, None, STATUS_NON_FINITE)
    if not math.isfinite(sd):
        return SampleSummary(items, n, None, None, STATUS_NON_FINITE)
    return SampleSummary(items, n, mean, sd, STATUS_OK)


# --- regularized incomplete beta and Student t p-values -------------------------------


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Numerical Recipes 6.4)."""

    max_iterations = 300
    epsilon = 3.0e-14
    fp_min = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fp_min:
        d = fp_min
    d = 1.0 / d
    h = d
    for m in range(1, max_iterations + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fp_min:
            d = fp_min
        c = 1.0 + aa / c
        if abs(c) < fp_min:
            c = fp_min
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fp_min:
            d = fp_min
        c = 1.0 + aa / c
        if abs(c) < fp_min:
            c = fp_min
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return h


def regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """Return ``I_x(a, b)`` for positive a/b and x in [0, 1], using a continued fraction."""

    if a <= 0.0 or b <= 0.0:
        raise ValueError("a and b must be positive")
    if not math.isfinite(x):
        raise ValueError("x must be finite")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(log_beta + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def student_t_two_sided_p(statistic: float, df: float) -> float | None:
    """Two-sided p-value of a Student t statistic with ``df`` degrees of freedom."""

    if not math.isfinite(statistic) or not math.isfinite(df) or df <= 0.0:
        return None
    if statistic == 0.0:
        return 1.0
    x = df / (df + statistic * statistic)
    p = regularized_incomplete_beta(df / 2.0, 0.5, x)
    if not math.isfinite(p):
        return None
    return min(max(p, 0.0), 1.0)


# --- tests -----------------------------------------------------------------------------


def welch_t_test(baseline: Iterable[float], candidate: Iterable[float]) -> WelchResult:
    """Welch's unequal-variance t-test with Welch-Satterthwaite degrees of freedom.

    Returns ``status="insufficient"`` for n < 2 and ``"degenerate"`` when both groups have zero
    variance (the standard error is zero), rather than dividing by zero.
    """

    left = sample_summary(baseline)
    right = sample_summary(candidate)
    if left.status == STATUS_NON_FINITE or right.status == STATUS_NON_FINITE:
        return WelchResult(None, None, None, STATUS_NON_FINITE)
    if left.n < MIN_SAMPLE or right.n < MIN_SAMPLE or left.sd is None or right.sd is None:
        return WelchResult(None, None, None, STATUS_INSUFFICIENT)
    assert left.mean is not None and right.mean is not None
    left_term = left.sd**2 / left.n
    right_term = right.sd**2 / right.n
    standard_error_squared = left_term + right_term
    if standard_error_squared <= 0.0:
        return WelchResult(None, None, None, "degenerate")
    statistic = (right.mean - left.mean) / math.sqrt(standard_error_squared)
    if not math.isfinite(statistic):
        return WelchResult(None, None, None, "degenerate")
    denominator = left_term**2 / (left.n - 1) + right_term**2 / (right.n - 1)
    if denominator <= 0.0:
        return WelchResult(None, None, None, "degenerate")
    df = standard_error_squared**2 / denominator
    if not math.isfinite(df):
        return WelchResult(None, None, None, "degenerate")
    p_value = student_t_two_sided_p(statistic, df)
    if p_value is None:
        return WelchResult(statistic, df, None, "degenerate")
    return WelchResult(statistic, df, p_value, STATUS_OK)


def _average_ranks(values: Sequence[float]) -> tuple[list[float], int]:
    """Ranks with average ties, plus the number of values that share a rank with another."""

    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    tied = 0
    index = 0
    while index < len(values):
        end = index + 1
        while end < len(values) and values[order[end]] == values[order[index]]:
            end += 1
        average = (index + 1 + end) / 2.0
        for position in range(index, end):
            ranks[order[position]] = average
        if end - index > 1:
            tied += end - index
        index = end
    return ranks, tied


def mann_whitney_u(
    baseline: Iterable[float], candidate: Iterable[float]
) -> MannWhitneyResult:
    """Mann-Whitney U with a normal approximation, continuity and tie correction.

    The reported statistic is ``min(U_baseline, U_candidate)``. The p-value is approximate:
    exact tables are not used, and ties reduce the reliability of the approximation. For small
    samples the caller should prefer the warning over the p-value.
    """

    left = sample_summary(baseline)
    right = sample_summary(candidate)
    if left.status == STATUS_NON_FINITE or right.status == STATUS_NON_FINITE:
        return MannWhitneyResult(None, None, None, 0, STATUS_NON_FINITE)
    if left.n < 1 or right.n < 1:
        return MannWhitneyResult(None, None, None, 0, STATUS_INSUFFICIENT)
    combined = list(left.values) + list(right.values)
    ranks, tied = _average_ranks(combined)
    rank_sum_left = math.fsum(ranks[: left.n])
    u_left = rank_sum_left - left.n * (left.n + 1) / 2.0
    u_right = left.n * right.n - u_left
    statistic = min(u_left, u_right)
    if left.n < MIN_SAMPLE or right.n < MIN_SAMPLE:
        return MannWhitneyResult(statistic, None, None, tied, STATUS_INSUFFICIENT)
    total = left.n + right.n
    tie_correction = 0.0
    # Recompute the tie term from rank groups: sum(t^3 - t) / (N * (N - 1)).
    order = sorted(combined)
    index = 0
    while index < total:
        end = index + 1
        while end < total and order[end] == order[index]:
            end += 1
        size = end - index
        tie_correction += size**3 - size
        index = end
    variance = left.n * right.n / 12.0 * ((total + 1) - tie_correction / (total * (total - 1)))
    if variance <= 0.0:
        return MannWhitneyResult(statistic, None, None, tied, "degenerate")
    mean_u = left.n * right.n / 2.0
    # Continuity correction: the observed U is an integer. Clamp at zero so identical samples
    # give p = 1 instead of a z-score below the null mean.
    z_score = max((abs(u_left - mean_u) - 0.5) / math.sqrt(variance), 0.0)
    p_value = math.erfc(z_score / math.sqrt(2.0))
    if not math.isfinite(p_value):
        return MannWhitneyResult(statistic, None, None, tied, "degenerate")
    return MannWhitneyResult(statistic, min(max(p_value, 0.0), 1.0), z_score, tied, STATUS_OK)


def cohens_d(baseline: Iterable[float], candidate: Iterable[float]) -> float | None:
    """Pooled Cohen's d for ``candidate - baseline``; None when the pooled SD is zero."""

    left = sample_summary(baseline)
    right = sample_summary(candidate)
    if left.n < MIN_SAMPLE or right.n < MIN_SAMPLE:
        return None
    if left.sd is None or right.sd is None or left.mean is None or right.mean is None:
        return None
    pooled_variance = ((left.n - 1) * left.sd**2 + (right.n - 1) * right.sd**2) / (
        left.n + right.n - 2
    )
    if pooled_variance <= 0.0 or not math.isfinite(pooled_variance):
        return None
    effect = (right.mean - left.mean) / math.sqrt(pooled_variance)
    return effect if math.isfinite(effect) else None


def _percentile(sorted_values: Sequence[float], percent: float) -> float:
    if not sorted_values:
        raise ValueError("empty sample")
    position = (len(sorted_values) - 1) * percent / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] * (1.0 - fraction) + sorted_values[upper] * fraction


def bootstrap_mean_difference_ci(
    baseline: Iterable[float],
    candidate: Iterable[float],
    *,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    iterations: int = DEFAULT_BOOTSTRAP_ITERATIONS,
    confidence: float = 95.0,
) -> tuple[float, float] | None:
    """Deterministic percentile bootstrap CI for ``mean(candidate) - mean(baseline)``.

    Both samples are sorted before resampling so the result does not depend on row order. The
    caller supplies ``seed``; the same seed and samples always produce the same interval.
    Returns None for fewer than two observations per side or a non-finite input.
    """

    left = sample_summary(baseline)
    right = sample_summary(candidate)
    if left.status == STATUS_NON_FINITE or right.status == STATUS_NON_FINITE:
        return None
    if left.n < MIN_SAMPLE or right.n < MIN_SAMPLE:
        return None
    if left.mean is None or right.mean is None:
        return None
    if iterations < 1:
        raise ValueError("iterations must be positive")
    if not 0.0 < confidence < 100.0:
        raise ValueError("confidence must be between 0 and 100")
    ordered_left = tuple(sorted(left.values))
    ordered_right = tuple(sorted(right.values))
    generator = random.Random(seed)  # noqa: S311 - deterministic resampling, not security
    differences: list[float] = []
    try:
        for _ in range(iterations):
            left_mean = math.fsum(
                generator.choice(ordered_left) for _ in range(left.n)
            ) / left.n
            right_mean = math.fsum(
                generator.choice(ordered_right) for _ in range(right.n)
            ) / right.n
            differences.append(right_mean - left_mean)
    except (OverflowError, ValueError):
        return None
    if not all(math.isfinite(value) for value in differences):
        return None
    differences.sort()
    tail = (100.0 - confidence) / 2.0
    return _percentile(differences, tail), _percentile(differences, 100.0 - tail)


def _looks_identical(left: SampleSummary, right: SampleSummary) -> bool:
    if left.n != right.n:
        return False
    ordered_left = sorted(left.values)
    ordered_right = sorted(right.values)
    scale = max(1.0, max((abs(value) for value in ordered_left + ordered_right), default=0.0))
    return all(
        abs(a - b) <= _IDENTICAL_TOLERANCE * scale
        for a, b in zip(ordered_left, ordered_right, strict=True)
    )


def compare_samples(
    baseline: Iterable[float],
    candidate: Iterable[float],
    *,
    method: str = METHOD_WELCH,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    iterations: int = DEFAULT_BOOTSTRAP_ITERATIONS,
) -> ComparisonResult:
    """Full descriptive and inferential summary for two independent samples.

    ``status`` is ``"ok"`` when a p-value was computed, ``"descriptive"`` when only the means
    and difference are trustworthy, ``"insufficient"`` when fewer than two observations exist
    on either side, ``"non_finite"`` for bad input, and ``"degenerate"`` when a test statistic
    is undefined (for example zero variance in both groups).
    """

    if method not in METHOD_LABELS:
        raise ValueError(f"unknown method: {method}")
    left = sample_summary(baseline)
    right = sample_summary(candidate)
    warnings: list[str] = []

    if left.status == STATUS_NON_FINITE or right.status == STATUS_NON_FINITE:
        return ComparisonResult(
            method,
            METHOD_LABELS[method],
            left,
            right,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            STATUS_NON_FINITE,
            (WARNING_NON_FINITE,),
        )

    difference = (
        right.mean - left.mean
        if right.mean is not None and left.mean is not None
        else None
    )
    if difference is not None and not math.isfinite(difference):
        difference = None
    ci = bootstrap_mean_difference_ci(
        left.values, right.values, seed=seed, iterations=iterations
    )
    ci_low, ci_high = ci if ci is not None else (None, None)

    effect_size = cohens_d(left.values, right.values)
    if effect_size is None:
        warnings.append(WARNING_NO_EFFECT_SIZE)

    statistic: float | None = None
    df: float | None = None
    p_value: float | None = None
    test_status = STATUS_OK

    if left.n < MIN_SAMPLE or right.n < MIN_SAMPLE:
        warnings.append(WARNING_INSUFFICIENT)
        test_status = STATUS_INSUFFICIENT
    else:
        if method == METHOD_WELCH:
            welch = welch_t_test(left.values, right.values)
            statistic, df, p_value, test_status = (
                welch.statistic,
                welch.df,
                welch.p_value,
                welch.status,
            )
            if test_status == "degenerate":
                warnings.append(WARNING_ZERO_VARIANCE)
                test_status = STATUS_DESCRIPTIVE
        else:
            mann = mann_whitney_u(left.values, right.values)
            statistic, p_value, test_status = mann.statistic, mann.p_value, mann.status
            if test_status == "degenerate":
                warnings.append(WARNING_ZERO_VARIANCE)
                test_status = STATUS_DESCRIPTIVE
            if min(left.n, right.n) < 8:
                warnings.append(WARNING_MW_APPROXIMATE)
        if min(left.n, right.n) < SMALL_SAMPLE:
            warnings.append(WARNING_SMALL_SAMPLE)

    # A zero variance group is worth flagging even when the other group makes the test valid.
    zero_variance = (left.sd is not None and left.sd == 0.0) or (
        right.sd is not None and right.sd == 0.0
    )
    if zero_variance and WARNING_ZERO_VARIANCE not in warnings:
        warnings.append(WARNING_ZERO_VARIANCE)
    if _looks_identical(left, right):
        warnings.append(WARNING_IDENTICAL)

    if p_value is not None:
        status = STATUS_OK
    elif difference is not None and left.n >= 1 and right.n >= 1:
        status = STATUS_DESCRIPTIVE
    else:
        status = STATUS_INSUFFICIENT

    return ComparisonResult(
        method,
        METHOD_LABELS[method],
        left,
        right,
        difference,
        ci_low,
        ci_high,
        statistic,
        df,
        p_value,
        effect_size,
        status,
        tuple(warnings),
    )


def holm_bonferroni(p_values: Sequence[float | None]) -> list[float | None]:
    """Holm–Bonferroni adjusted p-values for one family of metrics.

    Missing p-values (insufficient or non-finite samples) stay missing and do not enter the
    family size. The step-down adjustment is monotone: an earlier rejection can never become
    less significant after adjusting a later, larger p-value.
    """
    present = [(index, value) for index, value in enumerate(p_values) if value is not None]
    adjusted: list[float | None] = [None] * len(p_values)
    if not present:
        return adjusted
    family = len(present)
    running = 0.0
    for rank, (index, value) in enumerate(sorted(present, key=lambda item: item[1]), start=1):
        candidate = min(1.0, value * (family - rank + 1))
        running = max(running, candidate)
        adjusted[index] = running
    return adjusted


def normal_two_sided_p(z_score: float) -> float:
    """Convenience two-sided normal p-value, used by callers and tests."""

    return math.erfc(abs(z_score) / math.sqrt(2.0))


__all__ = [
    "DEFAULT_BOOTSTRAP_ITERATIONS",
    "DEFAULT_BOOTSTRAP_SEED",
    "METHOD_LABELS",
    "METHOD_MANN_WHITNEY",
    "METHOD_WELCH",
    "ComparisonResult",
    "MannWhitneyResult",
    "SampleSummary",
    "WelchResult",
    "bootstrap_mean_difference_ci",
    "cohens_d",
    "compare_samples",
    "mann_whitney_u",
    "normal_two_sided_p",
    "regularized_incomplete_beta",
    "sample_summary",
    "student_t_two_sided_p",
    "welch_t_test",
]
