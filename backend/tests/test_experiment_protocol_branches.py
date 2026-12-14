"""Every validation branch in the protocol content checker, without HTTP."""

import copy

import pytest

from researchos import experiment_protocols as protocols
from researchos.errors import ApiError
from tests.test_experiment_protocols import content


def _rejects(mutate) -> str:
    data = copy.deepcopy(content())
    mutate(data)
    with pytest.raises(ApiError) as caught:
        protocols.validate_content(data)
    assert caught.value.code == "invalid_protocol"
    return caught.value.message


def test_unknown_sections_and_required_text():
    _rejects(lambda data: data.update(unknowns=["bogus"]))
    _rejects(lambda data: data.update(objective=""))
    _rejects(lambda data: data.update(independent_variables=[""]))
    _rejects(lambda data: data.update(independent_variables=["x" * 501]))
    _rejects(lambda data: data.update(unknowns=["independent_variables"]))
    _rejects(lambda data: data.update(dependent_variables=[]))
    _rejects(lambda data: data.update(unknowns=["controls"]))
    _rejects(lambda data: data.update(stopping_conditions=[]))


def test_seed_validation():
    _rejects(lambda data: data.update(seeds=[1.5]))
    _rejects(lambda data: data.update(seeds=[True]))
    _rejects(lambda data: data.update(unknowns=["seeds"]))
    _rejects(lambda data: data.update(seeds=[]))


def test_dataset_validation():
    _rejects(lambda data: data.update(dataset=None))
    _rejects(lambda data: data.update(unknowns=["dataset"]))
    _rejects(lambda data: data["dataset"].update(name=""))
    _rejects(lambda data: data["dataset"].update(split_protocol=""))
    _rejects(lambda data: data["dataset"]["split"].update(future_free=False))
    _rejects(lambda data: data["dataset"]["split"]["ratios"].update(train=50))
    _rejects(lambda data: data.update(dataset=None, unknowns=[]))
    data = copy.deepcopy(content())
    data["unknowns"] = ["dataset"]
    data["dataset"] = None
    protocols.validate_content(data)


def test_metric_validation():
    _rejects(lambda data: data.update(metrics=[]))
    _rejects(lambda data: data.update(unknowns=["metrics"]))
    _rejects(lambda data: data["metrics"][0].update(name=""))
    _rejects(lambda data: data["metrics"][0].update(definition=""))
    _rejects(lambda data: data["metrics"][0].update(direction="sideways"))
    _rejects(lambda data: data["metrics"].append(dict(data["metrics"][0])))


def test_ablation_validation():
    _rejects(lambda data: data.update(ablation_plan=[]))
    _rejects(lambda data: data.update(unknowns=["ablation_plan"]))
    _rejects(lambda data: data["ablation_plan"][0].update(name=""))
    _rejects(lambda data: data["ablation_plan"][0].update(change=""))
    _rejects(lambda data: data["ablation_plan"][0].update(expected_effect=""))


def test_config_validation():
    _rejects(lambda data: data["config"]["hyperparameters"][0].update(name=""))
    _rejects(
        lambda data: data["config"]["hyperparameters"].append(
            dict(data["config"]["hyperparameters"][0])
        )
    )
    _rejects(lambda data: data["config"]["hyperparameters"][0].update(minimum=1, maximum=0))


def test_template_evaluation_covers_every_template():
    true = [1.0, 0.0, 1.0, 1.0]
    pred = [1.0, 0.0, 0.0, 1.0]
    for template in ("accuracy", "macro_f1", "mse", "mae", "r2"):
        result = protocols.evaluate_template(template, true, pred)
        assert result["template_id"] == template
        assert result["metrics"][0]["value"] is not None
    with pytest.raises(ApiError) as unknown:
        protocols.evaluate_template("missing", true, pred)
    assert unknown.value.code == "invalid_protocol"


def test_r2_constant_targets_report_a_note():
    result = protocols.evaluate_template("r2", [1.0, 1.0, 1.0], [1.0, 1.0, 1.0])
    assert result["note"]


def test_fully_unknown_sections_are_allowed():
    data = copy.deepcopy(content())
    data["unknowns"] = ["seeds", "metrics", "ablation_plan", "independent_variables"]
    data["seeds"] = []
    data["metrics"] = []
    data["ablation_plan"] = []
    data["independent_variables"] = []
    protocols.validate_content(data)
