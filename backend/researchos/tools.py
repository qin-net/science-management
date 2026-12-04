"""Tool contract registry (ResearchOS development doc sections 6 and 14.1).

Every internal tool declares the same shape: name, input/output schema, capabilities,
timeout and side-effect level. Registration is explicit so an agent that is allowed to
call a tool can look it up, while the server still validates every argument against the
schema and the caller's project role. This module deliberately contains no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    capabilities: tuple[str, ...]
    timeout_seconds: float
    side_effect_level: str
    budget: dict


_REGISTRY: dict[str, ToolSpec] = {}


def register_tool(spec: ToolSpec) -> ToolSpec:
    """Register once; a duplicate name is a programming error, not a request error."""
    if spec.name in _REGISTRY:
        raise ValueError(f"tool already registered: {spec.name}")
    _REGISTRY[spec.name] = spec
    return spec


def get_tool(name: str) -> ToolSpec:
    return _REGISTRY[name]


def tool_specs() -> tuple[ToolSpec, ...]:
    return tuple(_REGISTRY[name] for name in sorted(_REGISTRY))
