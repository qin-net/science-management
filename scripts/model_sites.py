"""Discover the model call sites in ``backend/researchos``.

Shared by ``model_sweep.py`` (real-gateway acceptance) and ``check_model_schemas.py``
(JSON-Schema/Pydantic parity). Keeping the discovery in one place means both tools see
exactly the same set of prompts.
"""

from __future__ import annotations

import ast
import importlib
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"


@dataclass
class Site:
    module: str
    line: int
    system_expr: str
    schema_expr: str
    parse_expr: str
    # Filled by model_sweep.py; ignored by discovery-only callers.
    status: str = "pending"
    detail: str = ""
    elapsed: float = 0.0
    model: str = ""


def find_sites() -> list[Site]:
    sites: list[Site] = []
    for path in sorted((BACKEND / "researchos").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        dotted = path.relative_to(BACKEND).with_suffix("").as_posix().replace("/", ".")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "call"):
                continue
            if not (isinstance(func.value, ast.Name) and func.value.id == "model"):
                continue
            kwargs = {
                kw.arg: (ast.unparse(kw.value) if kw.value is not None else "**")
                for kw in node.keywords
            }
            sites.append(
                Site(
                    module=dotted,
                    line=node.lineno,
                    system_expr=kwargs.get("system", "?"),
                    schema_expr=kwargs.get("schema", "?"),
                    parse_expr=kwargs.get("parse", "?"),
                )
            )
    return sites


# Prompts assembled inside a request handler cannot be evaluated from module scope.
# These sites are pinned to a representative branch so callers still cover them.
DYNAMIC = {
    "researchos.api.method_animation": (
        lambda m: m.system_prompt(None),
        lambda m: m.METHOD_SCHEMA,
        lambda m: m.RawMethodConfig,
    ),
    "researchos.api.mock_review": (
        lambda m: m._system_prompt(m.DEFAULT_PERSONAS),
        lambda m: m.COMMITTEE_SCHEMA,
        lambda m: m.RawCommittee,
    ),
    "researchos.api.search_plans": (
        lambda m: m.SYSTEM_PROMPT,
        lambda m: m.PLAN_SCHEMA,
        lambda m: m.RawPlan,
    ),
    "researchos.literature_analysis": (
        lambda m: m.SYSTEM,
        lambda m: m.DECISION_SCHEMA,
        lambda m: m.Decision,
    ),
    "researchos.meeting_intelligence": (
        lambda m: m.EXTRACTION_SYSTEM_PROMPT,
        lambda m: m.EXTRACTION_SCHEMA,
        lambda m: m.RawExtraction,
    ),
}


def resolve(module, expr: str):
    return eval(expr, vars(module))


def resolve_site(module, site: Site):
    dynamic = DYNAMIC.get(site.module)
    try:
        return (
            resolve(module, site.system_expr),
            resolve(module, site.schema_expr),
            resolve(module, site.parse_expr),
        )
    except NameError:
        if dynamic is None:
            raise
        system_fn, schema_fn, parse_fn = dynamic
        return system_fn(module), schema_fn(module), parse_fn(module)


def load_pairs() -> list[tuple[Site, dict, type]]:
    pairs: list[tuple[Site, dict, type]] = []
    for site in find_sites():
        module = importlib.import_module(site.module)
        try:
            _system, schema, parse = resolve_site(module, site)
        except Exception:  # noqa: BLE001, S112 - a site that cannot be resolved is skipped
            continue
        if isinstance(schema, dict) and isinstance(parse, type):
            pairs.append((site, schema, parse))
    return pairs
