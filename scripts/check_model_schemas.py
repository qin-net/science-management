"""Check that every model's JSON Schema encodes the parser's own constraints.

Native structured output is constrained by the JSON Schema, then the answer is validated
by Pydantic. If the schema omits ``minItems``/``maxItems``/``minLength`` that the Pydantic
model enforces, a schema-valid answer can be rejected after the model has been paid for.
This walked every ``model.call`` site and reports such gaps.

Usage::

    PYTHONPATH=backend python scripts/check_model_schemas.py
"""

from __future__ import annotations

import sys
import types
import typing
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from annotated_types import Ge, Gt, Le, Lt, MaxLen, MinLen
from model_sites import load_pairs
from pydantic import BaseModel

NONE_TYPE = type(None)


def unwrap(annotation):
    """Drop Optional/Union-with-None so the real shape is comparable."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not NONE_TYPE]
        if len(args) == 1:
            return unwrap(args[0])
    return annotation


def list_item(annotation):
    annotation = unwrap(annotation)
    if typing.get_origin(annotation) in (list, typing.Sequence):
        args = typing.get_args(annotation)
        return args[0] if args else None
    return None


def bounds(field) -> tuple[int | None, int | None]:
    low = high = None
    for item in field.metadata:
        if isinstance(item, MinLen):
            low = item.min_length
        elif isinstance(item, MaxLen):
            high = item.max_length
    return low, high


def numeric_bounds(field):
    minimum = maximum = exclusive_minimum = exclusive_maximum = None
    for item in field.metadata:
        if isinstance(item, Ge):
            minimum = item.ge
        elif isinstance(item, Gt):
            exclusive_minimum = item.gt
        elif isinstance(item, Le):
            maximum = item.le
        elif isinstance(item, Lt):
            exclusive_maximum = item.lt
    return minimum, maximum, exclusive_minimum, exclusive_maximum


def compare(model: type[BaseModel], schema: dict, path: str, issues: list[str]) -> None:
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        return
    if not isinstance(schema, dict):
        return
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        if schema.get("type") == "object":
            properties = {}
        else:
            return

    model_required = {name for name, field in model.model_fields.items() if field.is_required()}
    schema_required = set(schema.get("required") or [])
    if model_required != schema_required:
        issues.append(
            f"{path or '<root>'} required: model={sorted(model_required)} "
            f"schema={sorted(schema_required)}"
        )
    for name, value in properties.items():
        field = model.model_fields.get(name)
        if field is None:
            issues.append(f"{path or '<root>'}.{name} is in schema but not in the parser")
            continue
        compare_field(field, value, f"{path}.{name}" if path else name, issues)
    for name in model.model_fields:
        if name not in properties:
            issues.append(f"{path or '<root>'}.{name} is in the parser but not in schema")


def compare_field(field, subschema: dict, path: str, issues: list[str]) -> None:
    if not isinstance(subschema, dict):
        return
    low, high = bounds(field)
    schema_type = subschema.get("type")

    item = list_item(field.annotation)
    if item is not None or schema_type == "array":
        if item is not None and schema_type != "array":
            issues.append(f"{path} parser=list schema={schema_type!r}")
            return
        if item is None:
            return
        schema_low = subschema.get("minItems")
        schema_high = subschema.get("maxItems")
        if low is not None and schema_low != low:
            issues.append(f"{path} minItems: model={low} schema={schema_low}")
        if high is not None and schema_high != high:
            issues.append(f"{path} maxItems: model={high} schema={schema_high}")
        if isinstance(item, type) and issubclass(item, BaseModel):
            item_schema = subschema.get("items") or {}
            compare(item, item_schema, path + "[]", issues)
        return

    annotation = unwrap(field.annotation)
    if typing.get_origin(annotation) is typing.Literal:
        expected = {repr(v) for v in typing.get_args(annotation)}
        actual = subschema.get("enum")
        # A schema narrower than the parser is deliberate (a mode-specific subset); the
        # unsafe direction is a schema value the parser would reject.
        rejected = {repr(v) for v in (actual or [])} - expected
        if actual is None or rejected:
            issues.append(f"{path} enum: model={sorted(expected)} schema={actual}")
        return

    minimum, maximum, exclusive_minimum, exclusive_maximum = numeric_bounds(field)
    for value, key in (
        (minimum, "minimum"),
        (maximum, "maximum"),
        (exclusive_minimum, "exclusiveMinimum"),
        (exclusive_maximum, "exclusiveMaximum"),
    ):
        if value is not None and subschema.get(key) != value:
            issues.append(f"{path} {key}: model={value} schema={subschema.get(key)}")

    if annotation is str or schema_type == "string":
        schema_low = subschema.get("minLength")
        schema_high = subschema.get("maxLength")
        if low is not None and schema_low != low:
            issues.append(f"{path} minLength: model={low} schema={schema_low}")
        if high is not None and schema_high != high:
            issues.append(f"{path} maxLength: model={high} schema={schema_high}")
        return

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        compare(annotation, subschema, path, issues)


def main() -> int:
    pairs = load_pairs()
    print(f"checked {len(pairs)} schema/parser pairs")
    total = 0
    for site, schema, parse in pairs:
        issues: list[str] = []
        compare(parse, schema, "", issues)
        if issues:
            total += len(issues)
            print(f"\n{site.module}:{site.line} ({len(issues)})")
            for issue in issues:
                print(f"  - {issue}")
    print(f"\n{total} mismatches")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
