"""Experiment-flow DAG schema, validation, compilation and run bookkeeping (LAB-18/19/20/22).

The graph is deliberately small and closed: six node types, typed ports, scalar parameters and
bounded sizes. Validation is deterministic and the compiled job description contains no shell
command. A run is always read from records written when it was submitted or when a runner
reported an event; nothing is inferred to be successful.
"""

import hashlib
import json
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any

MAX_NODES = 30
MAX_EDGES = 60
MAX_PARAM_KEYS = 32
MAX_PARAM_BYTES = 8192
MAX_LABEL = 200
MAX_KEY = 64
MAX_ERRORS = 50
NODE_KEY_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
PARAM_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

NODE_TYPES = ("dataset", "preprocess", "train", "evaluate", "statistics", "chart")
DATA_TYPES = ("dataset", "model", "metrics", "report", "chart")

# Ports are canonical per node type. A client cannot invent a port or widen its data type.
TEMPLATES: dict[str, dict[str, Any]] = {
    "dataset": {
        "label": "数据集",
        "inputs": [],
        "outputs": [("dataset", "dataset")],
        "required": ("source",),
        "resources": {"cpu": 0.5, "gpu": 0, "max_seconds": 600},
    },
    "preprocess": {
        "label": "预处理",
        "inputs": [("data", "dataset")],
        "outputs": [("data", "dataset")],
        "required": ("method",),
        "resources": {"cpu": 1, "gpu": 0, "max_seconds": 1800},
    },
    "train": {
        "label": "训练",
        "inputs": [("data", "dataset")],
        "outputs": [("model", "model")],
        "required": ("model",),
        "resources": {"cpu": 2, "gpu": 1, "max_seconds": 21600},
    },
    "evaluate": {
        "label": "评价",
        "inputs": [("model", "model"), ("data", "dataset")],
        "outputs": [("metrics", "metrics")],
        "required": ("metric",),
        "resources": {"cpu": 1, "gpu": 0, "max_seconds": 3600},
    },
    "statistics": {
        "label": "统计",
        "inputs": [("metrics", "metrics")],
        "outputs": [("report", "report")],
        "required": ("test",),
        "resources": {"cpu": 1, "gpu": 0, "max_seconds": 1800},
    },
    "chart": {
        "label": "图表",
        "inputs": [("report", "report")],
        "outputs": [("chart", "chart")],
        "required": ("chart_type",),
        "resources": {"cpu": 0.5, "gpu": 0, "max_seconds": 600},
    },
}

def ports_for(node_type: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    template = TEMPLATES[node_type]
    inputs = [{"name": name, "data_type": kind} for name, kind in template["inputs"]]
    outputs = [{"name": name, "data_type": kind} for name, kind in template["outputs"]]
    return inputs, outputs


def _issue(
    code: str, message: str, node_key: str | None = None, *, field: str | None = None
) -> dict:
    issue: dict[str, Any] = {"code": code, "message": message}
    if node_key is not None:
        issue["node_key"] = node_key
    if field is not None:
        issue["field"] = field
    return issue


def _json_bytes(value: Any) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )


def _valid_text(value: object, limit: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and "\x00" not in value
        and bool(value.strip())
    )


def _validate_param(
    key: str, value: Any, node_key: str | None
) -> list[dict]:
    issues: list[dict] = []
    if not isinstance(key, str) or not PARAM_KEY_RE.fullmatch(key):
        issues.append(
            _issue(
                "flow_params_bounds",
                "parameter names must match [a-z][a-z0-9_]{0,63}",
                node_key,
                field=key if isinstance(key, str) else None,
            )
        )
        return issues
    if isinstance(value, str):
        if len(value) > 500 or "\x00" in value:
            issues.append(
                _issue(
                    "flow_params_bounds",
                    "string parameters are limited to 500 characters",
                    node_key,
                    field=key,
                )
            )
    elif isinstance(value, bool):
        pass
    elif isinstance(value, int):
        if abs(value) > 10**12:
            issues.append(
                _issue(
                    "flow_params_bounds",
                    "integer parameters are limited to 10^12",
                    node_key,
                    field=key,
                )
            )
    elif isinstance(value, float):
        if not math.isfinite(value) or abs(value) > 10**12:
            issues.append(
                _issue(
                    "flow_params_bounds",
                    "numeric parameters must be finite and at most 10^12",
                    node_key,
                    field=key,
                )
            )
    else:
        issues.append(
            _issue(
                "flow_params_bounds",
                "parameters must be strings, numbers or booleans",
                node_key,
                field=key,
            )
        )
    return issues


def normalize_nodes(raw_nodes: list[dict], *, offset: int = 0) -> list[dict]:
    """Return canonical nodes with template ports and bounded positions."""
    nodes: list[dict] = []
    for index, raw in enumerate(raw_nodes):
        node_type = raw.get("node_type")
        if node_type not in TEMPLATES:
            # Keep the raw type so validation can report it without raising.
            nodes.append(
                {
                    "node_key": raw.get("node_key", ""),
                    "node_type": node_type or "",
                    "label": raw.get("label") or "",
                    "params": raw.get("params") if isinstance(raw.get("params"), dict) else {},
                    "input_ports": [],
                    "output_ports": [],
                    "position": raw.get("position") or {
                        "x": (index + offset) * 240,
                        "y": 0,
                    },
                }
            )
            continue
        inputs, outputs = ports_for(node_type)
        label = raw.get("label") or TEMPLATES[node_type]["label"]
        position = raw.get("position")
        if not isinstance(position, dict):
            position = {"x": (index + offset) * 240, "y": 0}
        nodes.append(
            {
                "node_key": raw.get("node_key", ""),
                "node_type": node_type,
                "label": label,
                "params": raw.get("params") if isinstance(raw.get("params"), dict) else {},
                "input_ports": inputs,
                "output_ports": outputs,
                "position": position,
            }
        )
    return nodes


def validate_flow(nodes: list[dict], edges: list[dict]) -> list[dict]:
    """Validate a canonical graph. Returns a bounded list of structured issues."""
    issues: list[dict] = []
    if not nodes:
        return [_issue("flow_empty", "the flow needs at least one node")]
    if len(nodes) > MAX_NODES:
        issues.append(
            _issue("flow_too_many_nodes", f"a flow may contain at most {MAX_NODES} nodes")
        )
    if len(edges) > MAX_EDGES:
        issues.append(
            _issue("flow_too_many_edges", f"a flow may contain at most {MAX_EDGES} edges")
        )

    by_key: dict[str, dict] = {}
    for node in nodes:
        key = node.get("node_key")
        node_type = node.get("node_type")
        if not isinstance(key, str) or not KEY_OK(key):
            issues.append(
                _issue(
                    "flow_node_key_invalid",
                    "node keys must match [a-z][a-z0-9_-]{0,63}",
                    key if isinstance(key, str) else None,
                )
            )
        elif key in by_key:
            issues.append(_issue("flow_node_duplicate", "node keys must be unique", key))
        else:
            by_key[key] = node
        if node_type not in TEMPLATES:
            issues.append(_issue("flow_node_type", "unknown node type", key, field="node_type"))
            continue
        label = node.get("label")
        if not _valid_text(label, MAX_LABEL):
            issues.append(
                _issue(
                    "flow_node_label",
                    "node labels are 1 to 200 characters",
                    key,
                    field="label",
                )
            )
        params = node.get("params")
        if not isinstance(params, dict):
            issues.append(_issue("flow_params_bounds", "params must be an object", key))
            params = {}
        if len(params) > MAX_PARAM_KEYS:
            issues.append(
                _issue(
                    "flow_params_bounds",
                    f"a node may have at most {MAX_PARAM_KEYS} parameters",
                    key,
                )
            )
        if _json_bytes(params) > MAX_PARAM_BYTES:
            issues.append(
                _issue("flow_params_bounds", "params exceed the 8 KiB limit", key)
            )
        for param_key, value in list(params.items())[:MAX_PARAM_KEYS]:
            issues.extend(
                _validate_param(param_key, value, key if isinstance(key, str) else None)
            )
        for required in TEMPLATES[node_type]["required"]:
            value = params.get(required)
            if value is None or (isinstance(value, str) and not value.strip()):
                issues.append(
                    _issue(
                        "flow_required_param",
                        f"parameter {required!r} is required",
                        key,
                        field=required,
                    )
                )
        position = node.get("position")
        if not isinstance(position, dict):
            issues.append(
                _issue("flow_position", "position must be an object", key, field="position")
            )
        else:
            if set(position) - {"x", "y"} or _json_bytes(position) > 256:
                issues.append(
                    _issue(
                        "flow_position",
                        "position may contain only bounded x and y coordinates",
                        key,
                        field="position",
                    )
                )
            for axis in ("x", "y"):
                value = position.get(axis)
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(value)
                    or abs(value) > 100000
                ):
                    issues.append(
                        _issue(
                            "flow_position",
                            "positions must be finite numbers between -100000 and 100000",
                            key,
                            field="position",
                        )
                    )
                    break

    seen_edges: set[tuple[str, str, str, str]] = set()
    incoming: dict[tuple[str, str], int] = {}
    graph: dict[str, set[str]] = {key: set() for key in by_key}
    for edge in edges:
        source = edge.get("source_node_key")
        target = edge.get("target_node_key")
        source_port = edge.get("source_port")
        target_port = edge.get("target_port")
        if source not in by_key or target not in by_key:
            issues.append(
                _issue(
                    "flow_edge_node_unknown",
                    "both ends of an edge must be nodes in this flow",
                    source if source not in by_key else target,
                )
            )
            continue
        if source == target:
            issues.append(
                _issue("flow_edge_self", "a node cannot connect to itself", source)
            )
            continue
        source_node = by_key[source]
        target_node = by_key[target]
        source_type = _port_type(source_node.get("output_ports"), source_port)
        target_type = _port_type(target_node.get("input_ports"), target_port)
        if source_type is None:
            issues.append(
                _issue(
                    "flow_edge_port_unknown",
                    "the source port does not exist on this node",
                    source,
                    field="source_port",
                )
            )
        if target_type is None:
            issues.append(
                _issue(
                    "flow_edge_port_unknown",
                    "the target port does not exist on this node",
                    target,
                    field="target_port",
                )
            )
        if source_type is not None and target_type is not None and source_type != target_type:
            issues.append(
                _issue(
                    "flow_edge_type_mismatch",
                    f"port types differ: {source_type} cannot feed {target_type}",
                    target,
                    field="target_port",
                )
            )
        identity = (source, str(source_port), target, str(target_port))
        if identity in seen_edges:
            issues.append(
                _issue("flow_edge_duplicate", "the same edge appears more than once", target)
            )
        seen_edges.add(identity)
        slot = (target, str(target_port))
        incoming[slot] = incoming.get(slot, 0) + 1
        if incoming[slot] > 1:
            issues.append(
                _issue(
                    "flow_input_multiple",
                    "an input port may have only one incoming edge",
                    target,
                    field=str(target_port),
                )
            )
        graph[source].add(target)

    for key, node in by_key.items():
        node_type = node.get("node_type")
        if node_type not in TEMPLATES:
            continue
        for port_name, _ in TEMPLATES[node_type]["inputs"]:
            if incoming.get((key, port_name), 0) == 0:
                issues.append(
                    _issue(
                        "flow_input_unconnected",
                        f"required input {port_name!r} is not connected",
                        key,
                        field=port_name,
                    )
                )

    cycle = _find_cycle(graph)
    if cycle:
        issues.append(
            _issue(
                "flow_cycle",
                "the flow contains a cycle: " + " → ".join(cycle),
                cycle[0],
            )
        )
    return issues[:MAX_ERRORS]


def KEY_OK(key: str) -> bool:
    return bool(NODE_KEY_RE.fullmatch(key))


def _port_type(ports: Any, name: Any) -> str | None:
    if not isinstance(ports, list) or not isinstance(name, str):
        return None
    for port in ports:
        if isinstance(port, dict) and port.get("name") == name:
            value = port.get("data_type")
            return value if isinstance(value, str) else None
    return None


def _find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    state: dict[str, int] = {key: 0 for key in graph}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if state.get(nxt, 0) == 0:
                found = visit(nxt)
                if found:
                    return found
            elif state.get(nxt) == 1:
                start = stack.index(nxt)
                return [*stack[start:], nxt]
        stack.pop()
        state[node] = 2
        return None

    for key in sorted(graph):
        if state[key] == 0:
            found = visit(key)
            if found:
                return found
    return None


def definition_checksum(nodes: list[dict], edges: list[dict]) -> str:
    canonical = {
        "nodes": [
            {
                "node_key": node["node_key"],
                "node_type": node["node_type"],
                "label": node["label"],
                "params": node["params"],
                "input_ports": node["input_ports"],
                "output_ports": node["output_ports"],
                "position": node["position"],
            }
            for node in sorted(nodes, key=lambda item: item["node_key"])
        ],
        "edges": sorted(
            (
                {
                    "source_node_key": edge["source_node_key"],
                    "source_port": edge["source_port"],
                    "target_node_key": edge["target_node_key"],
                    "target_port": edge["target_port"],
                }
                for edge in edges
            ),
            key=lambda item: (
                item["source_node_key"],
                item["source_port"],
                item["target_node_key"],
                item["target_port"],
            ),
        ),
    }
    raw = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compile_job(
    *,
    project_id: uuid.UUID,
    version,
    nodes: list[dict],
    edges: list[dict],
    actor_id: uuid.UUID,
    max_attempts: int,
    budget_seconds: int,
    submitted_at: datetime,
) -> dict:
    """Compile to the runner contract. It is a description, not an executable command."""
    by_key = {node["node_key"]: node for node in nodes}
    incoming: dict[str, list[dict]] = {key: [] for key in by_key}
    for edge in edges:
        incoming[edge["target_node_key"]].append(
            {
                "port": edge["target_port"],
                "data_type": _port_type(
                    by_key[edge["source_node_key"]]["output_ports"], edge["source_port"]
                ),
                "from": {
                    "node_key": edge["source_node_key"],
                    "port": edge["source_port"],
                },
            }
        )
    compiled_nodes = []
    for node in sorted(nodes, key=lambda item: item["node_key"]):
        template = TEMPLATES[node["node_type"]]
        compiled_nodes.append(
            {
                "key": node["node_key"],
                "type": node["node_type"],
                "label": node["label"],
                "params": node["params"],
                "inputs": sorted(incoming[node["node_key"]], key=lambda item: item["port"]),
                "outputs": node["output_ports"],
                "resources": dict(template["resources"]),
            }
        )
    return {
        "contract": "researchos.runner.job.v1",
        "kind": "experiment_flow",
        "flow": {
            "project_id": str(project_id),
            "flow_version_id": str(version.id),
            "version": version.version,
            "title": version.title,
            "checksum": version.checksum,
        },
        "nodes": compiled_nodes,
        "edges": [
            {
                "source": {
                    "node_key": edge["source_node_key"],
                    "port": edge["source_port"],
                },
                "target": {
                    "node_key": edge["target_node_key"],
                    "port": edge["target_port"],
                },
            }
            for edge in edges
        ],
        "budget": {"max_attempts": max_attempts, "max_seconds": budget_seconds},
        "authorization": {
            "submitted_by": str(actor_id),
            "submitted_at": submitted_at.astimezone(UTC).isoformat(),
        },
    }


def downstream_keys(edges: list[dict], node_key: str) -> set[str]:
    following: dict[str, set[str]] = {}
    for edge in edges:
        following.setdefault(edge["source_node_key"], set()).add(edge["target_node_key"])
    found: set[str] = set()
    queue = list(following.get(node_key, ()))
    while queue:
        current = queue.pop()
        if current in found:
            continue
        found.add(current)
        queue.extend(following.get(current, ()))
    return found


def utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def bounded_json(value: Any, limit: int) -> bool:
    try:
        return _json_bytes(value) <= limit
    except (TypeError, ValueError):
        return False
