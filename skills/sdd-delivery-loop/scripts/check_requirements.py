#!/usr/bin/env python3
"""Fail if a feature ID in the requirement doc is missing from the mapping
table, if a row carries an unknown status, or if it claims 完成 without
evidence.

Adapt the CONFIG block to the repository before use.
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIREMENT_DOC = ROOT / "需求文档.md"
MAPPING_TABLE = ROOT / "specs" / "REQUIREMENTS.md"

# Feature ID prefixes used by the requirement doc, e.g. LIT-01, PROJ-03.
DEFAULT_PREFIXES = "HOME,LIT,READ,TASK,PROJ,MEET,DATA,TEAM"
STATUSES = {"未做", "进行中", "完成", "实验", "阻塞"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doc", type=Path, default=REQUIREMENT_DOC)
    parser.add_argument("--table", type=Path, default=MAPPING_TABLE)
    parser.add_argument("--prefixes", default=DEFAULT_PREFIXES)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    id_pattern = "(?:" + "|".join(p.strip() for p in args.prefixes.split(",")) + r")-\d+"
    doc = args.doc.read_text(encoding="utf-8")
    table = args.table.read_text(encoding="utf-8")

    wanted = set(re.findall(rf"^\| ({id_pattern}) \|", doc, re.M))
    rows = re.findall(rf"^\| ({id_pattern}) \| .* \| ([^|]*?) \| ([^|]*?) \|$", table, re.M)
    seen = {fid for fid, _, _ in rows}

    problems = [f"missing from mapping table: {fid}" for fid in sorted(wanted - seen)]
    for fid, status, note in rows:
        status = status.strip()
        if status not in STATUSES:
            problems.append(f"{fid}: unknown status {status!r}")
        if status == "完成" and not note.strip():
            problems.append(f"{fid}: marked 完成 without evidence")

    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"requirements: {len(wanted)} ids, {len(rows)} rows, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
