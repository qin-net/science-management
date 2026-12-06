"""Hand-authored method templates for READ-19.

The language model never produces geometry: it fills a field configuration, and these
functions own the node coordinates, edges and playback steps. Adding a template means adding
a field list, validators and builders here, not accepting free-form model output.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

Language = Literal["zh", "en"]
FieldKind = Literal["int", "float", "enum", "enum_list", "string"]

_INT_RE = re.compile(r"^[+-]?\d{1,9}$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_TOKEN_RE = re.compile(r"[,;，、/\s]+")


@dataclass(frozen=True)
class FieldSpec:
    key: str
    kind: FieldKind
    label_zh: str
    label_en: str
    required: bool = True
    minimum: float | None = None
    maximum: float | None = None
    values: tuple[str, ...] = ()
    unit_zh: str = ""
    unit_en: str = ""


@dataclass(frozen=True)
class TemplateSpec:
    id: str
    title_zh: str
    title_en: str
    description_zh: str
    description_en: str
    fields: tuple[FieldSpec, ...]
    validate: Callable[[dict[str, Any]], list[dict[str, str]]]
    build_diagram: Callable[[dict[str, Any], str], dict[str, Any]]
    build_steps: Callable[[dict[str, Any], str], list[dict[str, Any]]]


class FieldValueError(ValueError):
    """A model-provided value that the selected template cannot accept."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _issue(field: str, code: str, message: str) -> dict[str, str]:
    return {"field": field, "code": code, "message": message}


def _normalize_token(value: str) -> str:
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def coerce_value(spec: FieldSpec, raw: str) -> Any:
    """Turn one model string into the field's declared type, or refuse it."""
    text = raw.strip()
    if not text:
        raise FieldValueError("blank_value", f"{spec.key} is blank")
    if spec.kind == "int":
        if not _INT_RE.match(text):
            raise FieldValueError("not_integer", f"{spec.key} must be an integer")
        value: int | float = int(text)
    elif spec.kind == "float":
        if not _FLOAT_RE.match(text):
            raise FieldValueError("not_number", f"{spec.key} must be a number")
        value = float(text)
    elif spec.kind == "enum":
        normalized = _normalize_token(text)
        if normalized not in spec.values:
            raise FieldValueError(
                "not_allowed", f"{spec.key} must be one of {', '.join(spec.values)}"
            )
        return normalized
    elif spec.kind == "enum_list":
        tokens = [token for token in _TOKEN_RE.split(text) if token]
        values = [_normalize_token(token) for token in tokens]
        if not values:
            raise FieldValueError("blank_value", f"{spec.key} is blank")
        unknown = [value for value in values if value not in spec.values]
        if unknown:
            raise FieldValueError(
                "not_allowed", f"{spec.key} contains unknown step {unknown[0]}"
            )
        return list(dict.fromkeys(values))
    else:
        if len(text) > 200:
            raise FieldValueError("too_long", f"{spec.key} is too long")
        return text
    if spec.minimum is not None and value < spec.minimum:
        raise FieldValueError("out_of_range", f"{spec.key} is below its minimum")
    if spec.maximum is not None and value > spec.maximum:
        raise FieldValueError("out_of_range", f"{spec.key} is above its maximum")
    return value


_ENUM_ZH = {
    "sgd": "SGD",
    "momentum": "动量 SGD",
    "adam": "Adam",
    "adamw": "AdamW",
    "rmsprop": "RMSprop",
    "forward": "前向传播",
    "loss": "计算损失",
    "backward": "反向传播",
    "optimizer_step": "优化器更新",
    "evaluate": "评估",
    "cross_entropy": "交叉熵",
    "mse": "均方误差",
    "mae": "平均绝对误差",
    "custom": "自定义损失",
    "bubble_sort": "冒泡排序",
    "insertion_sort": "插入排序",
    "selection_sort": "选择排序",
    "merge_sort": "归并排序",
    "quick_sort": "快速排序",
    "ascending": "升序",
    "descending": "降序",
    "first": "首元素",
    "last": "末元素",
    "middle": "中间元素",
    "median_of_three": "三数取中",
}


def _enum_label(value: str, language: str) -> str:
    if language == "zh":
        return _ENUM_ZH.get(value, value)
    return value.replace("_", " ")


def label(spec: FieldSpec, language: str) -> str:
    return spec.label_zh if language == "zh" else spec.label_en


def template_title(spec: TemplateSpec, language: str) -> str:
    return spec.title_zh if language == "zh" else spec.title_en


def template_description(spec: TemplateSpec, language: str) -> str:
    return spec.description_zh if language == "zh" else spec.description_en


def display_value(spec: FieldSpec, value: Any, language: str) -> str:
    if spec.kind == "enum":
        text = _enum_label(str(value), language)
    elif spec.kind == "enum_list":
        separator = " → " if language == "zh" else " → "
        text = separator.join(_enum_label(str(item), language) for item in value)
    elif spec.kind == "float":
        text = f"{float(value):g}"
    else:
        text = str(value)
    unit = spec.unit_zh if language == "zh" else spec.unit_en
    return f"{text} {unit}".strip()


def field_keys(spec: TemplateSpec) -> tuple[str, ...]:
    return tuple(field.key for field in spec.fields)


# --- Validators ------------------------------------------------------------------------------


def validate_transformer(config: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if config["d_model"] % config["heads"] != 0:
        errors.append(
            _issue(
                "heads",
                "heads_not_divisor",
                "d_model must be divisible by the number of attention heads",
            )
        )
    if config["ffn_ratio"] * config["d_model"] < 1:
        errors.append(
            _issue("ffn_ratio", "ffn_too_small", "the feed-forward width must be positive")
        )
    return errors


def validate_cnn(config: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if config["kernel_size"] % 2 == 0:
        errors.append(
            _issue("kernel_size", "kernel_even", "the convolution kernel must be odd")
        )
    if config["pool_every"] > config["conv_blocks"]:
        errors.append(
            _issue(
                "pool_every",
                "pool_after_last",
                "pool_every cannot exceed the number of convolution blocks",
            )
        )
    channels = config["base_channels"] * (2 ** (config["conv_blocks"] - 1))
    if channels > 262_144:
        errors.append(
            _issue(
                "base_channels",
                "channels_too_large",
                "the largest convolution block would exceed 262,144 channels",
            )
        )
    return errors


def validate_training(config: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    steps: list[str] = config["steps"]
    if len(set(steps)) != len(steps):
        errors.append(_issue("steps", "duplicate_step", "each training step may appear once"))
    for required in ("forward", "backward", "optimizer_step"):
        if required not in steps:
            errors.append(
                _issue("steps", "missing_step", f"the training loop needs {required}")
            )
    order = [steps.index(step) for step in ("forward", "backward", "optimizer_step")
             if step in steps]
    if order and order != sorted(order):
        errors.append(
            _issue("steps", "step_order", "forward, backward and optimizer_step must be in order")
        )
    if "evaluate" in steps and steps[-1] != "evaluate":
        errors.append(_issue("steps", "evaluate_not_last", "evaluation must be the last step"))
    return errors


def validate_sorting(config: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    pivot = config.get("pivot")
    if pivot and config["algorithm"] != "quick_sort":
        errors.append(
            _issue("pivot", "pivot_without_quick_sort", "pivot only applies to quick_sort")
        )
    if config["algorithm"] == "quick_sort" and not pivot:
        errors.append(
            _issue("pivot", "missing_pivot", "quick_sort needs a stated pivot strategy")
        )
    return errors


# --- Geometry helpers ------------------------------------------------------------------------


def _node(
    node_id: str, kind: str, label_text: str, detail: str, x: int, y: int = 120
) -> dict[str, Any]:
    return {
        "id": node_id,
        "kind": kind,
        "label": label_text,
        "detail": detail,
        "x": x,
        "y": y,
        "width": 190,
        "height": 70,
    }


def _edge(edge_id: str, source: str, target: str, label_text: str | None = None) -> dict[str, Any]:
    return {"id": edge_id, "source": source, "target": target, "label": label_text}


def _flow(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "flow", "nodes": nodes, "edges": edges, "bars": None}


def validate_diagram(diagram: dict[str, Any]) -> list[str]:
    """Structural checks every flow template must pass before it reaches the browser."""
    if diagram["kind"] != "flow":
        return []
    problems: list[str] = []
    node_ids = [node["id"] for node in diagram["nodes"]]
    if any(not node_id for node_id in node_ids):
        problems.append("empty_node_id")
    if len(set(node_ids)) != len(node_ids):
        problems.append("duplicate_node_id")
    known = set(node_ids)
    edge_ids = [edge["id"] for edge in diagram["edges"]]
    if any(not edge_id for edge_id in edge_ids):
        problems.append("empty_edge_id")
    if len(set(edge_ids)) != len(edge_ids):
        problems.append("duplicate_edge_id")
    for edge in diagram["edges"]:
        if edge["source"] not in known or edge["target"] not in known:
            problems.append("edge_endpoint_missing")
            break
        if edge["source"] == edge["target"]:
            problems.append("self_loop")
            break
    return problems


def _transformer_diagram(config: dict[str, Any], language: str) -> dict[str, Any]:
    blocks = config["blocks"]
    shown = min(blocks, 8)
    overflow = blocks - shown
    zh = language == "zh"
    nodes = [
        _node("input", "input", "输入" if zh else "Input", "token 序列" if zh else "token ids", 0),
        _node(
            "embed",
            "process",
            "嵌入" if zh else "Embedding",
            f"d_model={config['d_model']}",
            230,
        ),
    ]
    edges = [_edge("input-embed", "input", "embed")]
    previous = "embed"
    for position in range(1, shown + 1):
        if overflow and position == shown:
            node_id = "block_more"
            label_text = "其余块" if zh else "More blocks"
            detail = f"省略 {overflow} 个块" if zh else f"{overflow} more blocks"
            kind = "stack"
        else:
            node_id = f"block_{position}"
            label_text = f"块 {position}" if zh else f"Block {position}"
            detail = (
                f"多头注意力 + 前馈，heads={config['heads']}"
                if zh
                else f"attention + FFN, heads={config['heads']}"
            )
            kind = "block"
        nodes.append(_node(node_id, kind, label_text, detail, 230 * (len(nodes) - 1)))
        edges.append(_edge(f"{previous}-{node_id}", previous, node_id))
        previous = node_id
    nodes.append(
        _node(
            "output",
            "output",
            "输出" if zh else "Output",
            "下一层 / 预测头" if zh else "next stage / head",
            230 * (len(nodes) - 1),
        )
    )
    edges.append(_edge(f"{previous}-output", previous, "output"))
    return _flow(nodes, edges)


def _transformer_steps(config: dict[str, Any], language: str) -> list[dict[str, Any]]:
    zh = language == "zh"
    steps: list[dict[str, Any]] = [
        {
            "index": 0,
            "title": "输入嵌入" if zh else "Input embedding",
            "detail": (
                f"把 token 映射为 {config['d_model']} 维向量。"
                if zh
                else f"Map tokens to {config['d_model']}-dimensional vectors."
            ),
            "active_nodes": ["input", "embed"],
            "active_edges": ["input-embed"],
            "highlight": [],
        }
    ]
    shown = min(config["blocks"], 8)
    overflow = config["blocks"] - shown
    previous = "embed"
    for position in range(1, shown + 1):
        node_id = "block_more" if overflow and position == shown else f"block_{position}"
        if overflow and position == shown:
            title = "其余块" if zh else "Remaining blocks"
            detail = (
                f"同一结构重复 {overflow} 次。"
                if zh
                else f"The same block repeats {overflow} times."
            )
        else:
            title = f"第 {position} 个 Transformer 块" if zh else f"Transformer block {position}"
            detail = (
                f"多头自注意力（{config['heads']} 头）+ 前馈网络（×{config['ffn_ratio']:g}）"
                if zh
                else (
                    f"multi-head attention ({config['heads']} heads) + FFN "
                    f"(×{config['ffn_ratio']:g})"
                )
            )
        steps.append(
            {
                "index": len(steps),
                "title": title,
                "detail": detail,
                "active_nodes": [previous, node_id],
                "active_edges": [f"{previous}-{node_id}"],
                "highlight": [],
            }
        )
        previous = node_id
    steps.append(
        {
            "index": len(steps),
            "title": "输出表示" if zh else "Output representation",
            "detail": (
                "最后一层的表示送入下一阶段或预测头。"
                if zh
                else "The final representation goes to the next stage or prediction head."
            ),
            "active_nodes": [previous, "output"],
            "active_edges": [f"{previous}-output"],
            "highlight": [],
        }
    )
    return steps


def _cnn_diagram(config: dict[str, Any], language: str) -> dict[str, Any]:
    zh = language == "zh"
    nodes = [
        _node(
            "input",
            "input",
            "输入" if zh else "Input",
            f"{config['input_channels']} 通道" if zh else f"{config['input_channels']} channels",
            0,
        )
    ]
    edges: list[dict[str, Any]] = []
    previous = "input"
    blocks = config["conv_blocks"]
    shown = min(blocks, 8)
    overflow = blocks - shown
    for position in range(1, shown + 1):
        channels = config["base_channels"] * (2 ** (position - 1))
        pool = position % config["pool_every"] == 0
        if overflow and position == shown:
            node_id = "conv_more"
            label_text = "其余卷积块" if zh else "More conv blocks"
            detail = f"省略 {overflow} 个块" if zh else f"{overflow} more blocks"
            kind = "stack"
        else:
            node_id = f"conv_{position}"
            label_text = f"卷积块 {position}" if zh else f"Conv block {position}"
            pool_text = " + 池化" if pool else ""
            pool_text_en = " + pool" if pool else ""
            detail = (
                f"{channels} 通道，{config['kernel_size']}×{config['kernel_size']} 卷积"
                f"{pool_text}"
                if zh
                else (
                    f"{channels} channels, {config['kernel_size']}x{config['kernel_size']} conv"
                    f"{pool_text_en}"
                )
            )
            kind = "conv"
        nodes.append(_node(node_id, kind, label_text, detail, 230 * (len(nodes) - 1)))
        edges.append(_edge(f"{previous}-{node_id}", previous, node_id))
        previous = node_id
    for node_id, label_text, detail, kind in (
        (
            "flatten",
            "展平" if zh else "Flatten",
            "空间维合并" if zh else "spatial dimensions merged",
            "process",
        ),
        (
            "dense",
            "全连接" if zh else "Dense",
            f"{config['dense_units']} 单元" if zh else f"{config['dense_units']} units",
            "dense",
        ),
        ("output", "输出" if zh else "Output", "类别 / 回归" if zh else "class / value", "output"),
    ):
        nodes.append(_node(node_id, kind, label_text, detail, 230 * (len(nodes) - 1)))
        edges.append(_edge(f"{previous}-{node_id}", previous, node_id))
        previous = node_id
    return _flow(nodes, edges)


def _cnn_steps(config: dict[str, Any], language: str) -> list[dict[str, Any]]:
    zh = language == "zh"
    steps: list[dict[str, Any]] = [
        {
            "index": 0,
            "title": "输入张量" if zh else "Input tensor",
            "detail": (
                f"{config['input_channels']} 通道进入卷积链。"
                if zh
                else f"{config['input_channels']} channels enter the convolution chain."
            ),
            "active_nodes": ["input"],
            "active_edges": [],
            "highlight": [],
        }
    ]
    previous = "input"
    blocks = config["conv_blocks"]
    shown = min(blocks, 8)
    overflow = blocks - shown
    for position in range(1, shown + 1):
        node_id = "conv_more" if overflow and position == shown else f"conv_{position}"
        channels = config["base_channels"] * (2 ** (position - 1))
        pool = position % config["pool_every"] == 0
        title = (
            "其余卷积块" if overflow and position == shown else f"卷积块 {position}"
        ) if zh else (
            "Remaining conv blocks" if overflow and position == shown else f"Conv block {position}"
        )
        detail = (
            f"{channels} 通道，卷积核 {config['kernel_size']}，步幅 1"
            + ("，随后池化" if pool else "")
            if zh
            else (
                f"{channels} channels, kernel {config['kernel_size']}, stride 1"
                + (", then pool" if pool else "")
            )
        )
        if overflow and position == shown:
            detail = f"同一结构重复 {overflow} 次。" if zh else f"Repeats {overflow} times."
        steps.append(
            {
                "index": len(steps),
                "title": title,
                "detail": detail,
                "active_nodes": [previous, node_id],
                "active_edges": [f"{previous}-{node_id}"],
                "highlight": [],
            }
        )
        previous = node_id
    for node_id, title, detail in (
        (
            "flatten",
            "展平" if zh else "Flatten",
            "把空间特征图展平为一维向量。" if zh else "Flatten feature maps into a vector.",
        ),
        (
            "dense",
            "全连接层" if zh else "Dense layer",
            (
                f"{config['dense_units']} 个单元汇总特征。"
                if zh
                else f"{config['dense_units']} units combine the features."
            ),
        ),
        (
            "output",
            "输出" if zh else "Output",
            "输出类别或回归值。" if zh else "Produce a class or regression value.",
        ),
    ):
        steps.append(
            {
                "index": len(steps),
                "title": title,
                "detail": detail,
                "active_nodes": [previous, node_id],
                "active_edges": [f"{previous}-{node_id}"],
                "highlight": [],
            }
        )
        previous = node_id
    return steps


def _training_diagram(config: dict[str, Any], language: str) -> dict[str, Any]:
    zh = language == "zh"
    nodes = [_node("data", "input", "数据批次" if zh else "Data batch", "dataloader", 0)]
    edges: list[dict[str, Any]] = []
    previous = "data"
    for step in config["steps"]:
        node_id = f"step_{step}"
        title = _enum_label(step, language)
        detail = (
            f"batch={config['batch_size']}" if step in ("forward", "loss") else ""
        )
        if step == "backward":
            detail = "梯度" if zh else "gradients"
        if step == "optimizer_step":
            detail = f"{_enum_label(config['optimizer'], language)}, lr={config['learning_rate']:g}"
        if step == "evaluate":
            detail = "验证集" if zh else "validation split"
        nodes.append(_node(node_id, "loop" if step == "optimizer_step" else "process",
                           title, detail, 230 * (len(nodes) - 1)))
        edges.append(_edge(f"{previous}-{node_id}", previous, node_id))
        previous = node_id
    nodes.append(
        _node(
            "repeat",
            "loop",
            "重复训练" if zh else "Repeat",
            f"{config['epochs']} epochs",
            230 * (len(nodes) - 1),
        )
    )
    edges.append(_edge(f"{previous}-repeat", previous, "repeat"))
    nodes.append(
        _node(
            "output",
            "output",
            "完成" if zh else "Done",
            "保存 / 评估" if zh else "save / evaluate",
            230 * (len(nodes) - 1),
        )
    )
    edges.append(_edge("repeat-output", "repeat", "output"))
    first_step = f"step_{config['steps'][0]}"
    edges.append(_edge("repeat-first", "repeat", first_step, "下一批" if zh else "next batch"))
    return _flow(nodes, edges)


def _training_steps(config: dict[str, Any], language: str) -> list[dict[str, Any]]:
    zh = language == "zh"
    steps: list[dict[str, Any]] = []
    previous = "data"
    for step in config["steps"]:
        node_id = f"step_{step}"
        title = _enum_label(step, language)
        if step == "forward":
            detail = (
                f"用 batch={config['batch_size']} 计算前向输出。"
                if zh
                else f"Run a forward pass for batch={config['batch_size']}."
            )
        elif step == "loss":
            loss = config.get("loss")
            loss_name = _enum_label(loss, language) if loss else ("未说明" if zh else "not stated")
            detail = f"损失函数：{loss_name}。" if zh else f"Loss: {loss_name}."
        elif step == "backward":
            detail = "反向传播计算梯度。" if zh else "Backpropagate gradients."
        elif step == "optimizer_step":
            detail = (
                f"{_enum_label(config['optimizer'], language)} 以 lr="
                f"{config['learning_rate']:g} 更新参数。"
                if zh
                else (
                    f"{_enum_label(config['optimizer'], language)} updates weights at "
                    f"lr={config['learning_rate']:g}."
                )
            )
        else:
            detail = "在验证集上评估。" if zh else "Evaluate on the validation split."
        steps.append(
            {
                "index": len(steps),
                "title": title,
                "detail": detail,
                "active_nodes": [previous, node_id],
                "active_edges": [f"{previous}-{node_id}"],
                "highlight": [],
            }
        )
        previous = node_id
    steps.append(
        {
            "index": len(steps),
            "title": "重复训练" if zh else "Repeat training",
            "detail": (
                f"重复 {config['epochs']} 个 epoch；每个 epoch 遍历数据批次。"
                if zh
                else f"Repeat for {config['epochs']} epochs, one pass over batches per epoch."
            ),
            "active_nodes": [previous, "repeat"],
            "active_edges": [f"{previous}-repeat", "repeat-first"],
            "highlight": [],
        }
    )
    steps.append(
        {
            "index": len(steps),
            "title": "结束训练" if zh else "Finish",
            "detail": (
                "训练结束后保存或评估模型。"
                if zh
                else "Save or evaluate the model after training."
            ),
            "active_nodes": ["repeat", "output"],
            "active_edges": ["repeat-output"],
            "highlight": [],
        }
    )
    return steps


_SORT_STAGES: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "bubble_sort": (
        (
            "从第一个元素开始",
            "Start at the first element",
            "从左到右扫描数组。",
            "Scan left to right.",
        ),
        (
            "比较相邻元素",
            "Compare adjacent items",
            "比较当前元素与下一个元素。",
            "Compare the current pair.",
        ),
        (
            "逆序则交换",
            "Swap if out of order",
            "顺序不符时交换两者。",
            "Swap them when they are misplaced.",
        ),
        (
            "移动到下一对",
            "Move to the next pair",
            "窗口右移一个位置。",
            "Shift the window one place.",
        ),
        (
            "最大值归位",
            "Largest item settles",
            "一轮结束后最大值到达末端。",
            "The largest item reaches the end.",
        ),
        (
            "重复直到有序",
            "Repeat until sorted",
            "没有交换时算法结束。",
            "Stop when a pass makes no swap.",
        ),
    ),
    "insertion_sort": (
        (
            "取下一个元素",
            "Take the next item",
            "从第二个元素开始。",
            "Start from the second item.",
        ),
        (
            "向前比较",
            "Compare backwards",
            "与已排序部分从右向左比较。",
            "Compare with the sorted prefix.",
        ),
        (
            "插入到位置",
            "Insert in place",
            "把元素放进正确的位置。",
            "Place the item into its slot.",
        ),
        (
            "扩大已排序区",
            "Grow the sorted prefix",
            "已排序部分增加一个元素。",
            "The sorted prefix grows by one.",
        ),
        (
            "重复直到有序",
            "Repeat until sorted",
            "处理完全部元素后结束。",
            "Stop after the last item.",
        ),
    ),
    "selection_sort": (
        (
            "确定当前位置",
            "Pick a position",
            "从左端开始确定待填位置。",
            "Start at the left position.",
        ),
        (
            "寻找最小值",
            "Find the minimum",
            "在未排序部分扫描最小值。",
            "Scan the unsorted suffix.",
        ),
        (
            "交换到当前位置",
            "Swap into place",
            "把最小值换到当前位置。",
            "Swap the minimum into place.",
        ),
        (
            "右移位置",
            "Advance",
            "已排序区向右扩大一格。",
            "The sorted prefix grows by one.",
        ),
        (
            "重复直到有序",
            "Repeat until sorted",
            "处理完最后一个位置后结束。",
            "Stop after the last position.",
        ),
    ),
    "merge_sort": (
        (
            "拆分数组",
            "Split the array",
            "递归把数组分成两半。",
            "Recursively split the array.",
        ),
        (
            "排序子数组",
            "Sort the halves",
            "分别排序左右两半。",
            "Sort each half.",
        ),
        (
            "比较队首",
            "Compare fronts",
            "合并时比较两个子数组的队首。",
            "Compare the two fronts.",
        ),
        (
            "写出较小者",
            "Take the smaller",
            "把较小元素写入结果。",
            "Write the smaller item to the output.",
        ),
        (
            "合并完成",
            "Merge done",
            "两半合并后整体有序。",
            "The merged array is sorted.",
        ),
    ),
    "quick_sort": (
        (
            "选择主元",
            "Choose a pivot",
            "按论文给出的策略选主元。",
            "Use the stated pivot strategy.",
        ),
        (
            "划分左右",
            "Partition",
            "小于主元的放左边，大于的放右边。",
            "Partition around the pivot.",
        ),
        (
            "确定主元位置",
            "Pivot settles",
            "主元到达最终位置。",
            "The pivot reaches its final place.",
        ),
        (
            "递归子区间",
            "Recurse",
            "对左右子区间重复划分。",
            "Recurse into both partitions.",
        ),
        (
            "完成排序",
            "Sorted",
            "子区间长度为 0 或 1 时结束。",
            "Stop when a partition has 0 or 1 item.",
        ),
    ),
}


def _sort_highlight(algorithm: str, size: int, position: int) -> list[int]:
    if size <= 1:
        return [0]
    mod = size - 1
    if algorithm == "bubble_sort":
        return [position % mod, min(position % mod + 1, size - 1)]
    if algorithm == "insertion_sort":
        return [max(0, position - 1), min(position, size - 1)]
    if algorithm == "selection_sort":
        return [min(position, size - 1), max(0, size - 1 - position)]
    if algorithm == "merge_sort":
        middle = size // 2
        return [min(position, middle), min(middle + position, size - 1)]
    return [0, size - 1] if position == 0 else [size // 2]


def _sorting_diagram(config: dict[str, Any], language: str) -> dict[str, Any]:
    del language
    return {
        "kind": "svg_bars",
        "nodes": [],
        "edges": [],
        "bars": {"count": config["size"], "order": config["order"]},
    }


def _sorting_steps(config: dict[str, Any], language: str) -> list[dict[str, Any]]:
    zh = language == "zh"
    algorithm = config["algorithm"]
    steps: list[dict[str, Any]] = [
        {
            "index": 0,
            "title": "算法参数" if zh else "Algorithm parameters",
            "detail": (
                f"{_enum_label(algorithm, language)}，{config['size']} 个元素，"
                f"{_enum_label(config['order'], language)}。"
                if zh
                else (
                    f"{_enum_label(algorithm, language)}, {config['size']} items, "
                    f"{_enum_label(config['order'], language)}."
                )
            ),
            "active_nodes": [],
            "active_edges": [],
            "highlight": [],
        }
    ]
    for position, stage in enumerate(_SORT_STAGES[algorithm]):
        steps.append(
            {
                "index": len(steps),
                "title": stage[0] if zh else stage[1],
                "detail": stage[2] if zh else stage[3],
                "active_nodes": [],
                "active_edges": [],
                "highlight": _sort_highlight(algorithm, config["size"], position),
            }
        )
    return steps


# --- Catalog ---------------------------------------------------------------------------------


TEMPLATES: dict[str, TemplateSpec] = {
    "transformer_stack": TemplateSpec(
        id="transformer_stack",
        title_zh="Transformer 块堆叠",
        title_en="Transformer block stack",
        description_zh="按块数堆叠自注意力与前馈网络，展示维度与头数。",
        description_en="A stack of self-attention and feed-forward blocks with dimensions.",
        fields=(
            FieldSpec(
                "blocks", "int", "Transformer 块数", "Transformer blocks", minimum=1, maximum=96
            ),
            FieldSpec(
                "d_model",
                "int",
                "模型维度 d_model",
                "Model width d_model",
                minimum=8,
                maximum=16384,
            ),
            FieldSpec("heads", "int", "注意力头数", "Attention heads", minimum=1, maximum=128),
            FieldSpec(
                "ffn_ratio",
                "float",
                "前馈扩展倍数",
                "FFN expansion ratio",
                minimum=0.5,
                maximum=16,
            ),
            FieldSpec(
                "dropout",
                "float",
                "Dropout 比例",
                "Dropout",
                required=False,
                minimum=0,
                maximum=0.9,
            ),
        ),
        validate=validate_transformer,
        build_diagram=_transformer_diagram,
        build_steps=_transformer_steps,
    ),
    "cnn_chain": TemplateSpec(
        id="cnn_chain",
        title_zh="CNN 层链",
        title_en="CNN layer chain",
        description_zh="卷积块、池化、展平与全连接组成的标准层链。",
        description_en="A standard convolution, pooling, flatten and dense chain.",
        fields=(
            FieldSpec(
                "input_channels", "int", "输入通道", "Input channels", minimum=1, maximum=64
            ),
            FieldSpec(
                "conv_blocks", "int", "卷积块数", "Convolution blocks", minimum=1, maximum=16
            ),
            FieldSpec(
                "base_channels", "int", "基础通道数", "Base channels", minimum=1, maximum=2048
            ),
            FieldSpec(
                "kernel_size", "int", "卷积核大小", "Kernel size", minimum=1, maximum=15
            ),
            FieldSpec(
                "pool_every", "int", "每几块池化", "Pool every N blocks", minimum=1, maximum=8
            ),
            FieldSpec(
                "dense_units", "int", "全连接单元数", "Dense units", minimum=1, maximum=1_000_000
            ),
        ),
        validate=validate_cnn,
        build_diagram=_cnn_diagram,
        build_steps=_cnn_steps,
    ),
    "training_loop": TemplateSpec(
        id="training_loop",
        title_zh="训练循环",
        title_en="Training loop",
        description_zh="前向、损失、反向与优化器更新的标准训练循环。",
        description_en="A standard forward, loss, backward and optimizer loop.",
        fields=(
            FieldSpec(
                "optimizer",
                "enum",
                "优化器",
                "Optimizer",
                values=("sgd", "momentum", "adam", "adamw", "rmsprop"),
            ),
            FieldSpec(
                "learning_rate", "float", "学习率", "Learning rate", minimum=1e-8, maximum=10
            ),
            FieldSpec("epochs", "int", "训练轮数", "Epochs", minimum=1, maximum=1_000_000),
            FieldSpec("batch_size", "int", "批大小", "Batch size", minimum=1, maximum=65_536),
            FieldSpec(
                "steps",
                "enum_list",
                "循环步骤",
                "Loop steps",
                values=("forward", "loss", "backward", "optimizer_step", "evaluate"),
            ),
            FieldSpec(
                "loss",
                "enum",
                "损失函数",
                "Loss",
                required=False,
                values=("cross_entropy", "mse", "mae", "custom"),
            ),
            FieldSpec(
                "weight_decay",
                "float",
                "权重衰减",
                "Weight decay",
                required=False,
                minimum=0,
                maximum=1,
            ),
        ),
        validate=validate_training,
        build_diagram=_training_diagram,
        build_steps=_training_steps,
    ),
    "sorting_algorithm": TemplateSpec(
        id="sorting_algorithm",
        title_zh="排序算法",
        title_en="Sorting algorithm",
        description_zh="冒泡、插入、选择、归并与快排的标准阶段演示。",
        description_en="A stage-by-stage view of common comparison sorts.",
        fields=(
            FieldSpec(
                "algorithm",
                "enum",
                "算法",
                "Algorithm",
                values=(
                    "bubble_sort",
                    "insertion_sort",
                    "selection_sort",
                    "merge_sort",
                    "quick_sort",
                ),
            ),
            FieldSpec("size", "int", "元素个数", "Input size", minimum=2, maximum=64),
            FieldSpec(
                "order",
                "enum",
                "排序方向",
                "Order",
                values=("ascending", "descending"),
            ),
            FieldSpec(
                "pivot",
                "enum",
                "主元策略",
                "Pivot strategy",
                required=False,
                values=("first", "last", "middle", "median_of_three"),
            ),
        ),
        validate=validate_sorting,
        build_diagram=_sorting_diagram,
        build_steps=_sorting_steps,
    ),
}

TEMPLATE_IDS: tuple[str, ...] = tuple(TEMPLATES)


def template_by_id(template_id: str) -> TemplateSpec | None:
    return TEMPLATES.get(template_id)


def catalog_text() -> str:
    """The compact catalog the model sees. Geometry is deliberately absent."""
    lines: list[str] = []
    for spec in TEMPLATES.values():
        required = [field.key for field in spec.fields if field.required]
        optional = [field.key for field in spec.fields if not field.required]
        line = f"- {spec.id}: {spec.description_en} Required: {', '.join(required)}."
        if optional:
            line += f" Optional: {', '.join(optional)}."
        lines.append(line)
    return "\n".join(lines)
