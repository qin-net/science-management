"""Fixed evaluation templates and experiment-protocol consistency checks (LAB-04/05).

Only whitelisted pure functions run over user-supplied finite numeric arrays. Nothing here
executes user code, reads files, calls a model or touches the network. Results are template
checks, not experiment runs, and are never persisted.
"""

import math

from researchos.errors import ApiError

TEMPLATE_VERSION = "1.0.0"
MAX_SAMPLES = 1000
MAX_ABS_VALUE = 1e100

TEMPLATE_IDS = ("accuracy", "macro_f1", "mse", "mae", "r2")
OPTIMIZERS = ("sgd", "adam", "adamw", "rmsprop")
UNKNOWN_SECTIONS = (
    "objective",
    "hypothesis",
    "independent_variables",
    "dependent_variables",
    "controls",
    "dataset",
    "metrics",
    "statistical_method",
    "seeds",
    "compute_resources",
    "stopping_conditions",
    "ablation_plan",
)
SECTION_LABELS = {
    "objective": "研究目标",
    "hypothesis": "研究假设",
    "independent_variables": "自变量",
    "dependent_variables": "因变量",
    "controls": "对照或基线",
    "dataset": "数据集与划分",
    "metrics": "评价指标",
    "statistical_method": "统计方法",
    "seeds": "随机种子",
    "compute_resources": "计算资源",
    "stopping_conditions": "停止条件",
    "ablation_plan": "消融计划",
}

TEMPLATES: dict[str, dict] = {
    "accuracy": {
        "id": "accuracy",
        "version": TEMPLATE_VERSION,
        "label": "分类准确率",
        "kind": "classification",
        "definition": "准确率 = 预测值与真实标签相等的样本数 ÷ 样本总数。",
        "result_template": {
            "columns": [{"key": "accuracy", "label": "准确率", "unit": "比例"}],
            "aggregation": "mean",
            "unit": "ratio",
        },
    },
    "macro_f1": {
        "id": "macro_f1",
        "version": TEMPLATE_VERSION,
        "label": "宏平均 F1",
        "kind": "classification",
        "definition": (
            "宏平均 F1 = 对真实与预测标签并集中的每个类别分别计算 "
            "F1 = 2PR/(P+R)（分母为 0 时该类别 F1 记 0），再取算术平均。"
        ),
        "result_template": {
            "columns": [{"key": "macro_f1", "label": "宏平均 F1", "unit": "比例"}],
            "aggregation": "mean",
            "unit": "ratio",
        },
    },
    "mse": {
        "id": "mse",
        "version": TEMPLATE_VERSION,
        "label": "均方误差",
        "kind": "regression",
        "definition": "均方误差 MSE = (1/n) Σ (y − ŷ)²。",
        "result_template": {
            "columns": [{"key": "mse", "label": "均方误差", "unit": "平方单位"}],
            "aggregation": "mean",
            "unit": "squared",
        },
    },
    "mae": {
        "id": "mae",
        "version": TEMPLATE_VERSION,
        "label": "平均绝对误差",
        "kind": "regression",
        "definition": "平均绝对误差 MAE = (1/n) Σ |y − ŷ|。",
        "result_template": {
            "columns": [{"key": "mae", "label": "平均绝对误差", "unit": "原单位"}],
            "aggregation": "mean",
            "unit": "same",
        },
    },
    "r2": {
        "id": "r2",
        "version": TEMPLATE_VERSION,
        "label": "决定系数",
        "kind": "regression",
        "definition": "决定系数 R² = 1 − SS_res/SS_tot；SS_tot 为 0 时无定义。",
        "result_template": {
            "columns": [{"key": "r2", "label": "决定系数", "unit": "无量纲"}],
            "aggregation": "identity",
            "unit": "ratio",
        },
    },
}


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_protocol", message)


def template_definitions() -> list[dict]:
    """The fixed definitions shown in the UI; no functions are serialized."""
    return [
        {
            "id": item["id"],
            "version": item["version"],
            "label": item["label"],
            "kind": item["kind"],
            "definition": item["definition"],
            "result_template": item["result_template"],
        }
        for item in TEMPLATES.values()
    ]


def _metric(template: dict, value: float | None, note: str | None = None) -> dict:
    column = template["result_template"]["columns"][0]
    return {
        "template_id": template["id"],
        "template_version": template["version"],
        "definition": template["definition"],
        "metrics": [
            {
                "name": column["key"],
                "label": column["label"],
                "value": value,
                "unit": column["unit"],
            }
        ],
        "result_template": template["result_template"],
        "note": note,
        "template_check": True,
        "persisted": False,
    }


def _accuracy(y_true: list[float], y_pred: list[float]) -> float:
    correct = sum(1 for truth, guess in zip(y_true, y_pred, strict=True) if truth == guess)
    return correct / len(y_true)


def _macro_f1(y_true: list[float], y_pred: list[float]) -> float:
    labels = set(y_true) | set(y_pred)
    scores: list[float] = []
    for label in labels:
        true_positive = sum(
            1
            for truth, guess in zip(y_true, y_pred, strict=True)
            if truth == label and guess == label
        )
        false_positive = sum(
            1
            for truth, guess in zip(y_true, y_pred, strict=True)
            if truth != label and guess == label
        )
        false_negative = sum(
            1
            for truth, guess in zip(y_true, y_pred, strict=True)
            if truth == label and guess != label
        )
        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 0.0
        )
        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        )
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        scores.append(f1)
    return sum(scores) / len(scores) if scores else 0.0


def _mse(y_true: list[float], y_pred: list[float]) -> float:
    return sum((truth - guess) ** 2 for truth, guess in zip(y_true, y_pred, strict=True)) / len(
        y_true
    )


def _mae(y_true: list[float], y_pred: list[float]) -> float:
    return sum(abs(truth - guess) for truth, guess in zip(y_true, y_pred, strict=True)) / len(
        y_true
    )


def _r2(y_true: list[float], y_pred: list[float]) -> tuple[float | None, str | None]:
    mean = sum(y_true) / len(y_true)
    ss_res = sum((truth - guess) ** 2 for truth, guess in zip(y_true, y_pred, strict=True))
    ss_tot = sum((truth - mean) ** 2 for truth in y_true)
    if ss_tot == 0:
        return None, "真实值方差为零（SS_tot = 0），R² 无定义；未返回 NaN。"
    return 1 - ss_res / ss_tot, None


def validate_samples(y_true: list[float], y_pred: list[float]) -> None:
    for name, values in (("真实标签", y_true), ("预测值", y_pred)):
        if not values:
            raise _invalid(f"{name}不能为空数组。")
        if len(values) > MAX_SAMPLES:
            raise _invalid(f"{name}最多 {MAX_SAMPLES} 个值，当前 {len(values)} 个。")
        for value in values:
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise _invalid(f"{name}只能包含有限数值，不能包含 NaN 或 Inf。")
            if abs(value) > MAX_ABS_VALUE:
                raise _invalid(f"{name}中的数值绝对值不能超过 1e100。")
    if len(y_true) != len(y_pred):
        raise _invalid(f"真实标签与预测值的长度必须一致（{len(y_true)} 与 {len(y_pred)}）。")


def evaluate_template(
    template_id: str, y_true: list[float], y_pred: list[float]
) -> dict:
    template = TEMPLATES.get(template_id)
    if template is None:
        raise _invalid(f"未知的评价模板：{template_id}。")
    validate_samples(y_true, y_pred)
    if template_id == "accuracy":
        return _metric(template, _accuracy(y_true, y_pred))
    if template_id == "macro_f1":
        return _metric(template, _macro_f1(y_true, y_pred))
    if template_id == "mse":
        return _metric(template, _mse(y_true, y_pred))
    if template_id == "mae":
        return _metric(template, _mae(y_true, y_pred))
    value, note = _r2(y_true, y_pred)
    return _metric(template, value, note)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _require_text(data: dict, key: str, unknowns: set[str]) -> None:
    value = _text(data.get(key))
    if key in unknowns:
        if value:
            raise _invalid(f"已填写的小节不能标记为未知：{key}。")
        return
    if not value:
        raise _invalid(f"{SECTION_LABELS[key]}不能为空；若尚未确定，请在 unknowns 中声明 {key}。")


def _require_text_list(data: dict, key: str, unknowns: set[str]) -> None:
    values = data.get(key) or []
    cleaned = [_text(item) for item in values]
    if any(not item for item in cleaned):
        raise _invalid(f"{SECTION_LABELS[key]}中的条目不能为空。")
    if any(len(item) > 500 for item in cleaned):
        raise _invalid(f"{SECTION_LABELS[key]}的单个条目不能超过 500 字。")
    if key in unknowns:
        if values:
            raise _invalid(f"已填写的小节不能标记为未知：{key}。")
        return
    if not values:
        raise _invalid(f"{SECTION_LABELS[key]}不能为空；若尚未确定，请在 unknowns 中声明 {key}。")


def _require_seeds(data: dict, unknowns: set[str]) -> None:
    values = data.get("seeds") or []
    if any(not isinstance(item, int) or isinstance(item, bool) for item in values):
        raise _invalid("随机种子必须是整数。")
    if "seeds" in unknowns:
        if values:
            raise _invalid("已填写的小节不能标记为未知：seeds。")
        return
    if not values:
        raise _invalid("随机种子不能为空；若尚未确定，请在 unknowns 中声明 seeds。")


def _validate_dataset(data: dict, unknowns: set[str]) -> None:
    dataset = data.get("dataset")
    if dataset is None:
        if "dataset" not in unknowns:
            raise _invalid(
                "数据集与划分不能为空；若尚未确定，请在 unknowns 中声明 dataset。"
            )
        return
    name = _text(dataset.get("name"))
    split_protocol = _text(dataset.get("split_protocol"))
    if "dataset" in unknowns:
        if name or split_protocol:
            raise _invalid("已填写的小节不能标记为未知：dataset。")
    else:
        if not name:
            raise _invalid(
                "数据集名称不能为空；若尚未确定，请在 unknowns 中声明 dataset。"
            )
        if not split_protocol:
            raise _invalid(
                "数据划分说明不能为空；若尚未确定，请在 unknowns 中声明 dataset。"
            )

    split = dataset.get("split") or {}
    if split.get("future_free") is not True:
        raise _invalid("数据划分必须保证不使用未来信息（future_free 必须为 true）。")
    ratios = split.get("ratios") or {}
    total = float(ratios.get("train", 0)) + float(ratios.get("validation", 0)) + float(
        ratios.get("test", 0)
    )
    if "dataset" not in unknowns and abs(total - 100.0) > 1e-6:
        raise _invalid(f"数据划分比例之和必须为 100%，当前为 {total:g}%。")


def _validate_metrics(data: dict, unknowns: set[str]) -> None:
    metrics = data.get("metrics") or []
    if "metrics" in unknowns:
        if metrics:
            raise _invalid("已填写的小节不能标记为未知：metrics。")
        return
    if not metrics:
        raise _invalid("评价指标不能为空；若尚未确定，请在 unknowns 中声明 metrics。")
    seen: set[str] = set()
    for metric in metrics:
        name = _text(metric.get("name"))
        definition = _text(metric.get("definition"))
        if not name:
            raise _invalid("指标名称不能为空。")
        if not definition:
            raise _invalid(f"指标 {name} 的定义不能为空。")
        if metric.get("direction") not in ("higher_is_better", "lower_is_better"):
            raise _invalid(f"指标 {name} 的方向必须是 higher_is_better 或 lower_is_better。")
        key = name.casefold()
        if key in seen:
            raise _invalid(f"指标名称重复：{name}。")
        seen.add(key)


def _validate_ablations(data: dict, unknowns: set[str]) -> None:
    ablations = data.get("ablation_plan") or []
    if "ablation_plan" in unknowns:
        if ablations:
            raise _invalid("已填写的小节不能标记为未知：ablation_plan。")
        return
    if not ablations:
        raise _invalid("消融计划不能为空；若尚未确定，请在 unknowns 中声明 ablation_plan。")
    seen: set[str] = set()
    for ablation in ablations:
        name = _text(ablation.get("name"))
        if not name:
            raise _invalid("消融名称不能为空。")
        if not _text(ablation.get("change")):
            raise _invalid(f"消融 {name} 的变更说明不能为空。")
        if not _text(ablation.get("expected_effect")):
            raise _invalid(f"消融 {name} 的预期影响不能为空。")
        key = name.casefold()
        if key in seen:
            raise _invalid(f"消融名称重复：{name}。")
        seen.add(key)


def _validate_config(data: dict) -> None:
    config = data.get("config") or {}
    seen: set[str] = set()
    for item in config.get("hyperparameters") or []:
        name = _text(item.get("name"))
        if not name:
            raise _invalid("超参数名称不能为空。")
        key = name.casefold()
        if key in seen:
            raise _invalid(f"超参数名称重复：{name}。")
        seen.add(key)
        minimum = item.get("minimum")
        maximum = item.get("maximum")
        if minimum is None or maximum is None or float(minimum) > float(maximum):
            raise _invalid(f"超参数 {name} 的最小值不能大于最大值。")


def validate_content(data: dict) -> None:
    """Reject internally inconsistent protocols with Chinese 422 messages."""
    unknowns = {str(item) for item in (data.get("unknowns") or [])}
    if unknowns - set(UNKNOWN_SECTIONS):
        raise _invalid(f"未知的小节键：{', '.join(sorted(unknowns - set(UNKNOWN_SECTIONS)))}。")
    for key in ("objective", "hypothesis", "statistical_method", "compute_resources"):
        _require_text(data, key, unknowns)
    _validate_dataset(data, unknowns)
    _validate_metrics(data, unknowns)
    for key in (
        "independent_variables",
        "dependent_variables",
        "controls",
        "stopping_conditions",
    ):
        _require_text_list(data, key, unknowns)
    _require_seeds(data, unknowns)
    _validate_ablations(data, unknowns)
    _validate_config(data)
