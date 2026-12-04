"""Statistical comparison: offline reference values plus API permission and degenerate cases.

The first half needs no database and can be executed directly (for example with
``python -c "from tests.test_experiment_stats import test_...; test_...()"``). The API tests
use the shared PostgreSQL fixtures; the conftest helper is imported inside the test so that
importing this module stays cheap and database-free.

Reference p-values were cross-checked offline against a high-precision regularized incomplete
beta (mpmath 1.3, 40 digits) and against the closed forms for 1 and 2 degrees of freedom. The
Web tests never import scipy or mpmath.
"""

import math

import pytest

from researchos import experiment_stats as stats


# --- pure unit part: distributions -----------------------------------------------------


def test_regularized_incomplete_beta_matches_closed_forms():
    assert stats.regularized_incomplete_beta(1.0, 1.0, 0.0) == 0.0
    assert stats.regularized_incomplete_beta(1.0, 1.0, 1.0) == 1.0
    # Beta(1, 1) is the uniform distribution, so I_x(1, 1) == x.
    assert stats.regularized_incomplete_beta(1.0, 1.0, 0.25) == pytest.approx(0.25, abs=1e-15)
    # I_{1/2}(1/2, 1/2) is exactly 1/2.
    assert stats.regularized_incomplete_beta(0.5, 0.5, 0.5) == pytest.approx(0.5, abs=1e-12)
    # Symmetry: I_x(a, b) = 1 - I_{1-x}(b, a).
    left = stats.regularized_incomplete_beta(2.5, 4.0, 0.3)
    right = 1.0 - stats.regularized_incomplete_beta(4.0, 2.5, 0.7)
    assert left == pytest.approx(right, abs=1e-13)
    with pytest.raises(ValueError):
        stats.regularized_incomplete_beta(0.0, 1.0, 0.5)


@pytest.mark.parametrize(
    ("statistic", "df", "published"),
    [
        # Standard two-sided Student t table values.
        (2.0, 10.0, 0.07338803477074024),
        (1.0, 8.0, 0.34659350708733405),
        (2.5, 6.0, 0.046528232284167186),
        (10.0, 3.0, 0.0021283990584141477),
    ],
)
def test_student_t_two_sided_p_matches_published_tables(statistic, df, published):
    assert stats.student_t_two_sided_p(statistic, df) == pytest.approx(published, abs=1e-12)


@pytest.mark.parametrize("statistic", [0.5, 1.0, 2.0, 3.0])
def test_student_t_p_matches_exact_one_and_two_degree_closed_forms(statistic):
    # df=1: Student t is Cauchy; two-sided p = 1 - (2/pi) atan(|t|).
    assert stats.student_t_two_sided_p(statistic, 1.0) == pytest.approx(
        1.0 - 2.0 / math.pi * math.atan(statistic), abs=1e-12
    )
    # df=2: two-sided p = 1 - t / sqrt(2 + t^2).
    assert stats.student_t_two_sided_p(statistic, 2.0) == pytest.approx(
        1.0 - statistic / math.sqrt(2.0 + statistic * statistic), abs=1e-12
    )
    assert stats.student_t_two_sided_p(-statistic, 2.0) == pytest.approx(
        stats.student_t_two_sided_p(statistic, 2.0), abs=1e-12
    )


def test_student_t_zero_and_invalid_inputs_are_not_nan():
    assert stats.student_t_two_sided_p(0.0, 5.0) == 1.0
    assert stats.student_t_two_sided_p(1.0, 0.0) is None
    assert stats.student_t_two_sided_p(math.nan, 5.0) is None
    assert stats.student_t_two_sided_p(1.0, math.inf) is None


# --- pure unit part: sample tests --------------------------------------------------------


def test_welch_t_test_reference_examples():
    # Equal variances and equal n: t = 1, df = 8, two-sided p = 0.3465935...
    equal = stats.welch_t_test([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    assert equal.statistic == pytest.approx(1.0, abs=1e-15)
    assert equal.df == pytest.approx(8.0, abs=1e-15)
    assert equal.p_value == pytest.approx(0.34659350708733405, abs=1e-12)
    assert equal.status == "ok"

    # Unequal variances and unequal n: Welch-Satterthwaite df is fractional (6.9807...).
    unequal = stats.welch_t_test([10, 12, 14, 16, 18], [20, 22, 24, 26])
    assert unequal.statistic == pytest.approx(4.700096710803842, abs=1e-12)
    assert unequal.df == pytest.approx(6.980769230769232, abs=1e-12)
    assert unequal.p_value == pytest.approx(0.0022246033488996387, abs=1e-12)
    assert unequal.status == "ok"


def test_welch_degenerate_samples_are_explicit():
    assert stats.welch_t_test([1], [2]).status == "insufficient"
    assert stats.welch_t_test([1], [2]).p_value is None
    zero = stats.welch_t_test([1, 1, 1], [2, 2, 2])
    assert zero.status == "degenerate"
    assert zero.statistic is None and zero.p_value is None
    non_finite = stats.welch_t_test([1, math.nan, 3], [2, 3, 4])
    assert non_finite.status == "non_finite"
    assert non_finite.p_value is None


def test_cohens_d_pooled_reference_values():
    assert stats.cohens_d([1, 2, 3, 4, 5], [2, 3, 4, 5, 6]) == pytest.approx(
        0.6324555320336759, abs=1e-12
    )
    assert stats.cohens_d([10, 12, 14, 16, 18], [20, 22, 24, 26]) == pytest.approx(
        3.0740852297878796, abs=1e-12
    )
    # Sign follows candidate - baseline.
    assert stats.cohens_d([2, 3, 4, 5, 6], [1, 2, 3, 4, 5]) == pytest.approx(
        -0.6324555320336759, abs=1e-12
    )
    assert stats.cohens_d([1], [2]) is None
    assert stats.cohens_d([1, 1, 1], [2, 2, 2]) is None


def test_bootstrap_ci_is_deterministic_and_order_independent():
    first = stats.bootstrap_mean_difference_ci([1, 2, 3, 4, 5], [2, 3, 4, 5, 6], seed=7)
    second = stats.bootstrap_mean_difference_ci([5, 4, 3, 2, 1], [6, 5, 4, 3, 2], seed=7)
    assert first == second
    assert first is not None
    low, high = first
    assert low <= 1.0 <= high
    # A different seed may move the interval, but must never return NaN.
    other = stats.bootstrap_mean_difference_ci([1, 2, 3, 4, 5], [2, 3, 4, 5, 6], seed=8)
    assert other is not None
    assert all(math.isfinite(value) for value in (*first, *other))
    assert stats.bootstrap_mean_difference_ci([1], [2]) is None
    assert stats.bootstrap_mean_difference_ci([1, math.inf], [2, 3]) is None


def test_mann_whitney_u_normal_approximation_and_tie_correction():
    separated = stats.mann_whitney_u([1, 2, 3], [4, 5, 6])
    assert separated.statistic == 0.0
    assert separated.p_value == pytest.approx(0.08085559837005228, abs=1e-12)
    # The exact permutation p for this fully separated 3-vs-3 sample is 2/20 = 0.1.
    # The normal approximation deliberately differs; only the approximation is claimed.
    assert separated.tie_count == 0

    tied = stats.mann_whitney_u([1, 2, 2], [2, 3, 4])
    assert tied.statistic == 1.0
    assert tied.tie_count == 3
    assert tied.p_value == pytest.approx(0.16415972847851523, abs=1e-12)
    # Exact two-sided permutation p here is 6/20 = 0.3; document the approximation limit.
    assert tied.p_value != pytest.approx(0.3, abs=1e-6)

    complete_tie = stats.mann_whitney_u([1, 1, 1], [1, 1, 1])
    assert complete_tie.status == "degenerate"
    assert complete_tie.p_value is None
    assert stats.mann_whitney_u([1], [2]).status == "insufficient"


def test_compare_samples_guards_return_statuses_not_nan_or_inf():
    tiny = stats.compare_samples([80], [87])
    assert tiny.status == "descriptive"
    assert tiny.difference == 7.0
    assert tiny.p_value is None and tiny.ci_low is None
    assert "样本量不足，仅描述" in tiny.warnings

    zero = stats.compare_samples([1, 1, 1], [2, 2, 2])
    assert zero.status == "descriptive"
    assert zero.p_value is None
    assert "方差为零" in zero.warnings
    assert zero.ci_low == 1.0 and zero.ci_high == 1.0

    identical = stats.compare_samples([1, 2, 3], [1, 2, 3])
    assert identical.p_value == 1.0
    assert "两组样本完全相同" in identical.warnings

    bad = stats.compare_samples([1, math.nan, 3], [1, 2, 3])
    assert bad.status == "non_finite"
    assert bad.difference is None and bad.p_value is None and bad.effect_size is None
    assert stats.compare_samples([1, 2], [3, 4], method="mann_whitney").p_value is not None
    with pytest.raises(ValueError):
        stats.compare_samples([1, 2], [3, 4], method="not-a-test")


# --- API part ----------------------------------------------------------------------------


def _record(client, path: str, title: str, metrics: list[dict], outcome: str = "completed") -> str:
    response = client.post(
        path,
        json={
            "title": title,
            "commit": "a" * 40,
            "seed": 0,
            "result": "observed outside ResearchOS",
            "dataset_version": "frozen sample v1",
            "environment": "Python CPU",
            "outcome": outcome,
            "metrics": metrics,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_holm_bonferroni_is_monotone_and_skips_missing_values():
    assert stats.holm_bonferroni([0.01, 0.04, None, 0.03]) == pytest.approx(
        [0.03, 0.06, None, 0.06]
    )
    assert stats.holm_bonferroni([None, None]) == [None, None]
    assert stats.holm_bonferroni([0.5]) == [0.5]


def _statistics_params(baseline_ids, candidate_ids, **extra):
    params = [("baseline_id", item) for item in baseline_ids]
    params += [("candidate_id", item) for item in candidate_ids]
    params += list(extra.items())
    return params


def test_statistics_permissions_selection_single_sample_and_archived(owner, outsider):
    from tests.conftest import add_member

    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    endpoint = f"{runs}/statistics"
    metric = {"name": "Accuracy", "unit": "%", "value": 80}
    baseline = _record(owner.client, runs, "Baseline", [metric])
    candidate = _record(owner.client, runs, "Candidate", [{**metric, "value": 87}])

    params = _statistics_params([baseline], [candidate])
    response = viewer.client.get(endpoint, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["baseline_ids"] == [baseline] and body["candidate_ids"] == [candidate]
    assert body["method"] == "welch" and body["seed"] == stats.DEFAULT_BOOTSTRAP_SEED
    assert body["excluded_failed_ids"] == []
    assert not any("Holm" in warning for warning in body["warnings"])
    (row,) = body["metrics"]
    assert row["name"] == "Accuracy" and row["unit"] == "%"
    assert row["baseline"]["run_ids"] == [baseline] and row["baseline"]["n"] == 1
    assert row["candidate"]["run_ids"] == [candidate] and row["candidate"]["n"] == 1
    assert row["baseline"]["mean"] == 80 and row["baseline"]["sd"] is None
    assert row["candidate"]["mean"] == 87 and row["candidate"]["sd"] is None
    assert row["difference"] == 7
    assert row["ci_low"] is None and row["ci_high"] is None
    assert row["p_value"] is None and row["effect_size"] is None
    assert "样本量不足，仅描述" in row["warnings"]
    assert row["status"] == "descriptive"

    # Read-only endpoint is open to viewers, hidden from outsiders, and still readable once
    # the project is archived.
    assert outsider.client.get(endpoint, params=params).status_code == 404
    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    assert viewer.client.get(endpoint, params=params).status_code == 200

    # Same run on both sides, duplicates within a group, and unknown runs are rejected.
    assert (
        viewer.client.get(endpoint, params=_statistics_params([baseline], [baseline])).status_code
        == 422
    )
    assert (
        viewer.client.get(
            endpoint, params=_statistics_params([baseline, baseline], [candidate])
        ).status_code
        == 422
    )
    missing = "00000000-0000-0000-0000-000000000000"
    assert (
        viewer.client.get(
            endpoint, params=_statistics_params([baseline], [missing])
        ).status_code
        == 404
    )
    # A run from another project is not visible even to its owner.
    other = owner.new_project()["id"]
    foreign_path = f"/api/v1/projects/{other}/experiment-runs"
    foreign = _record(owner.client, foreign_path, "Foreign", [metric])
    foreign_params = _statistics_params([baseline], [foreign])
    assert viewer.client.get(endpoint, params=foreign_params).status_code == 404


def test_statistics_missing_metrics_zero_variance_failed_runs_and_method(owner):
    pid = owner.new_project()["id"]
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    endpoint = f"{runs}/statistics"
    error = {"name": "Error", "unit": "%", "value": 1.0}
    accuracy = {"name": "Accuracy", "unit": "%", "value": 80}

    left_one = _record(owner.client, runs, "Left one", [error, accuracy])
    left_two = _record(owner.client, runs, "Left two", [error])
    right_one = _record(owner.client, runs, "Right one", [{**error, "value": 2.0}])
    right_two = _record(owner.client, runs, "Right two", [{**error, "value": 2.0}])
    failed = _record(owner.client, runs, "Failed", [{**error, "value": 99.0}], outcome="failed")

    params = _statistics_params([left_one, left_two], [right_one, right_two])
    body = owner.client.get(endpoint, params=params).json()
    rows = {row["name"]: row for row in body["metrics"]}
    assert set(rows) == {"Accuracy", "Error"}

    error_row = rows["Error"]
    assert error_row["baseline"]["n"] == 2 and error_row["baseline"]["mean"] == 1.0
    assert error_row["baseline"]["sd"] == 0.0
    assert error_row["candidate"]["n"] == 2 and error_row["candidate"]["mean"] == 2.0
    assert error_row["difference"] == 1.0
    assert error_row["ci_low"] == 1.0 and error_row["ci_high"] == 1.0
    # Both groups have zero variance: no p-value is fabricated.
    assert error_row["p_value"] is None
    assert error_row["statistic"] is None and error_row["df"] is None
    assert "方差为零" in error_row["warnings"]

    # A metric registered on one side only stays visible but is not tested.
    accuracy_row = rows["Accuracy"]
    assert accuracy_row["baseline"]["n"] == 1 and accuracy_row["candidate"]["n"] == 0
    assert accuracy_row["difference"] is None and accuracy_row["p_value"] is None
    assert "样本量不足，仅描述" in accuracy_row["warnings"]

    # Failed records are excluded and explicitly reported; their 99 is never a sample.
    failed_body = owner.client.get(
        endpoint, params=_statistics_params([left_one], [right_one, failed])
    ).json()
    assert failed_body["excluded_failed_ids"] == [failed]
    failed_error = next(row for row in failed_body["metrics"] if row["name"] == "Error")
    assert failed_error["candidate"]["values"] == [2.0]
    assert failed_error["candidate"]["run_ids"] == [right_one]
    assert "已排除失败记录，不参与统计" in failed_body["warnings"]

    # Mann-Whitney is selectable and labelled. Unlike Welch it is rank based and does not
    # divide by a pooled variance, so within-group zero variance still yields an approximate
    # p-value, while the explicit warning is kept. The seed is echoed for reproducibility.
    mann_params = _statistics_params(
        [left_one, left_two], [right_one, right_two], method="mann_whitney", seed=11
    )
    mann = owner.client.get(endpoint, params=mann_params).json()
    assert mann["method"] == "mann_whitney"
    assert "Mann" in mann["method_label"] and mann["seed"] == 11
    mann_error = next(row for row in mann["metrics"] if row["name"] == "Error")
    assert mann_error["p_value"] == pytest.approx(0.1939308522824107, abs=1e-12)
    assert "方差为零" in mann_error["warnings"]

    bogus = _statistics_params([left_one], [right_one], method="bogus")
    assert owner.client.get(endpoint, params=bogus).status_code == 422
