"""Every structured prompt's JSON Schema must match its Pydantic parser.

A native structured-output provider only enforces the JSON Schema. If the schema omits a
bound the parser enforces (or requires a field the parser forbids), the provider can return
a "valid" answer that is rejected after the call has already been paid for. The checker
walks the same call sites as ``scripts/model_sweep.py``.
"""

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from check_model_schemas import compare  # noqa: E402
from model_sites import load_pairs  # noqa: E402


def test_every_schema_matches_its_parser():
    problems: list[str] = []
    for site, schema, parse in load_pairs():
        issues: list[str] = []
        compare(parse, schema, "", issues)
        problems.extend(f"{site.module}:{site.line}: {issue}" for issue in issues)
    assert problems == []
