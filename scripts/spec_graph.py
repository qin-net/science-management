#!/usr/bin/env python3
"""Validate the development DAG and preview scheduling without changing repository state."""

import argparse
import re
import sys
import tomllib
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PurePosixPath

from check_requirements import ID, ROOT

NODE_ID = re.compile(r"[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*")
QUEUED_FIELDS = ("touches", "resources", "needs")


def strings(node, field):
    value = node.get(field, [])
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"{node['id']}: {field} must be a list of non-empty strings")
    if len(value) != len(set(value)):
        raise ValueError(f"{node['id']}: duplicate {field} entries")
    return value


def repo_path(path):
    return (
        path == PurePosixPath(path).as_posix()
        and not path.startswith("/")
        and ".." not in path.split("/")
        and not re.search(r'[\\:*?<>"|\x00-\x1f]', path)
    )


def validate_node(node):
    node_id = node["id"]
    status = node.get("status")
    kinds = {
        "baseline": {"baseline"},
        "queued": {"contract", "impl", "test", "verify", "docs"},
        "draft": {"scope"},
    }
    if status not in kinds or node.get("kind") not in kinds[status]:
        raise ValueError(f"{node_id}: invalid status/kind")
    if not node.get("title"):
        raise ValueError(f"{node_id}: title required")
    for field in ("requirements", "depends_on", "specs", *QUEUED_FIELDS):
        strings(node, field)
    if status == "baseline":
        if not node.get("specs"):
            raise ValueError(f"{node_id}: baseline must cite numbered specs")
        evidence = node.get("evidence")
        if evidence is not None and (
            not isinstance(evidence, str)
            or not repo_path(evidence)
            or not (ROOT / evidence).is_file()
        ):
            raise ValueError(f"{node_id}: evidence must reference an existing file")
        return
    if type(node.get("priority")) is not int or not 0 <= node["priority"] <= 3:
        raise ValueError(f"{node_id}: priority must be 0–3")
    if not node.get("acceptance"):
        raise ValueError(f"{node_id}: acceptance required")
    if status != "queued":
        return
    if any(field not in node for field in QUEUED_FIELDS):
        raise ValueError(f"{node_id}: declare touches, needs and resources explicitly")
    touches = [path.casefold() for path in node["touches"]]
    if (not touches and node["kind"] != "verify") or len(touches) != len(set(touches)):
        raise ValueError(f"{node_id}: missing or duplicate write paths")
    if any(
        path == "." or not repo_path(path) or (ROOT / path).is_dir()
        for path in node["touches"]
    ):
        raise ValueError(f"{node_id}: touches requires exact repo-relative file paths")
    commands = node.get("verify")
    if not isinstance(commands, list) or not commands:
        raise ValueError(f"{node_id}: verify commands required")
    for command in commands:
        cwd = command.get("cwd", "") if isinstance(command, dict) else ""
        argv = command.get("argv") if isinstance(command, dict) else None
        if (
            not cwd or not repo_path(cwd) or not (ROOT / cwd).is_dir()
            or not isinstance(argv, list) or not argv
            or any(not isinstance(arg, str) or not arg for arg in argv)
        ):
            raise ValueError(f"{node_id}: verify requires an existing cwd and non-empty argv")


def load_graph(path):
    with path.open("rb") as stream:
        graph = tomllib.load(stream)
    if graph.get("version") != 1 or not isinstance(graph.get("node"), list):
        raise ValueError("expected graph version 1 and [[node]] entries")
    nodes = {}
    for node in graph["node"]:
        node_id = node.get("id", "") if isinstance(node, dict) else ""
        if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id) or node_id in nodes:
            raise ValueError(f"invalid or duplicate node id: {node_id!r}")
        validate_node(node)
        nodes[node_id] = node

    for node in nodes.values():
        unknown = set(node["depends_on"]) - nodes.keys()
        if unknown:
            raise ValueError(f"{node['id']}: unknown prerequisites: {', '.join(sorted(unknown))}")
        if node["status"] == "baseline" and any(
            nodes[dep]["status"] != "baseline" for dep in node["depends_on"]
        ):
            raise ValueError(f"{node['id']}: baseline has an unfinished prerequisite")

    topology = TopologicalSorter({key: node["depends_on"] for key, node in nodes.items()})
    topology.prepare()
    layers = []
    while topology.is_active():
        layer = sorted(topology.get_ready())
        layers.append(layer)
        topology.done(*layer)
    return nodes, layers


def check_coverage(nodes):
    document = (ROOT / "ResearchOS开发文档.md").read_text(encoding="utf-8")
    mapping = (ROOT / "specs/REQUIREMENTS.md").read_text(encoding="utf-8")
    features = set(re.findall(rf"^\| ({ID}) \|", document, re.MULTILINE))
    row = rf"^\| ({ID}) \| [^|\n]* \| [^|\n]* \| ([^|\n]*?) \|"
    requirements = dict(re.findall(row, mapping, re.MULTILINE))
    specs = {p.name[:3] for p in (ROOT / "specs").glob("[0-9][0-9][0-9]-*.md")}
    covered = {req for node in nodes.values() for req in node["requirements"]}
    referenced = {spec for node in nodes.values() for spec in node.get("specs", [])}
    pending = {
        req for node in nodes.values() if node["status"] != "baseline"
        for req in node["requirements"]
    }
    mismatches = {
        "document features missing from mapping": features - requirements.keys(),
        "features missing from graph": requirements.keys() - covered,
        "unknown feature references": covered - requirements.keys(),
        "specs missing from graph": specs - referenced,
        "unknown spec references": referenced - specs,
        "unfinished features without follow-up": {
            req for req, status in requirements.items() if status != "完成"
        } - pending,
    }
    errors = [
        f"{label}: {', '.join(sorted(items))}" for label, items in mismatches.items() if items
    ]
    if errors:
        raise ValueError("\n".join(errors))
    return len(requirements), len(specs)


def conflicts(node, other):
    other_paths = {path.casefold() for path in other["touches"]}
    files = [f"file {path}" for path in node["touches"] if path.casefold() in other_paths]
    resources = sorted(set(node["resources"]) & set(other["resources"]))
    return files + resources


def preview(nodes, layers, args):
    baseline = {key for key, node in nodes.items() if node["status"] == "baseline"}
    queued = {key for key, node in nodes.items() if node["status"] == "queued"}
    done, running = set(args.done), set(args.running)
    selected_scope = set(args.only) if args.only else queued
    unavailable = ((done | running | selected_scope) - queued) | (done & running)
    if unavailable:
        raise ValueError(f"scenario needs distinct queued IDs: {', '.join(sorted(unavailable))}")
    accepted = baseline | done
    for key in sorted(done | running):
        missing = set(nodes[key]["depends_on"]) - accepted
        if missing:
            raise ValueError(f"{key}: scenario missing prerequisites {', '.join(sorted(missing))}")
    active = sorted(running)
    for index, key in enumerate(active):
        for other in active[:index]:
            overlap = conflicts(nodes[key], nodes[other])
            if overlap:
                raise ValueError(f"active nodes conflict: {key}, {other}: {', '.join(overlap)}")

    downstream = {key: set() for key in nodes}
    for layer in reversed(layers):
        for key in layer:
            for dep in nodes[key]["depends_on"]:
                downstream[dep].update(downstream[key])
                if key in queued - done:
                    downstream[dep].add(key)
    ranked = sorted(
        selected_scope - done - running,
        key=lambda key: (nodes[key]["priority"], -len(downstream[key]), key),
    )
    launch = []
    waiting = []
    capabilities = set(args.capability)
    for key in ranked:
        node = nodes[key]
        missing = sorted(set(node["depends_on"]) - accepted)
        needs = sorted(set(node["needs"]) - capabilities)
        if missing or needs:
            reasons = [f"awaiting {dep}" for dep in missing] + [f"needs {item}" for item in needs]
        else:
            reasons = [
                f"conflicts with {other}: {', '.join(overlap)}"
                for other in active + launch
                if (overlap := conflicts(node, nodes[other]))
            ]
            if not reasons and len(running) + len(launch) >= args.slots:
                reasons = ["slot limit"]
        if reasons:
            waiting.append((key, " / ".join(reasons)))
        else:
            launch.append(key)

    print(f"Dry-run: slots={args.slots}, active={len(running)}, simulated done={len(done)}")
    print("Dispatch together:")
    for key in launch:
        node = nodes[key]
        print(f"  P{node['priority']} {key}  {node['title']}")
    if not launch:
        print("  (none)")
    if waiting:
        print("Waiting:")
        for key, reason in waiting:
            print(f"  {key}  {reason}")


def brief(nodes, key):
    if key not in nodes:
        raise ValueError(f"unknown node: {key}")
    node = nodes[key]
    print(f"{key}  {node['title']} ({node['status']})")
    for field in ("requirements", "specs", "evidence", "depends_on", *QUEUED_FIELDS, "acceptance"):
        if field in node:
            print(f"  {field} = {node[field]}")
    for command in node.get("verify", []):
        print(f"  verify (cwd={command['cwd']}): {command['argv']}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="validate the full inventory")
    mode.add_argument("--layers", action="store_true", help="list topological layers")
    mode.add_argument("--node", help="show one node's requirements, write set and verify commands")
    parser.add_argument("--graph", type=Path, default=ROOT / "specs/task-graph.toml")
    parser.add_argument("--slots", type=int, default=2)
    parser.add_argument("--only", action="append", default=[], help="preview only this queued ID")
    parser.add_argument("--done", action="append", default=[], help="simulate accepted queued ID")
    parser.add_argument("--running", action="append", default=[], help="simulate active queued ID")
    parser.add_argument("--capability", action="append", default=[], help="assume available")
    args = parser.parse_args()
    if args.slots < 1:
        parser.error("--slots must be positive")
    try:
        nodes, layers = load_graph(args.graph)
        requirements, specs = check_coverage(nodes)
        if args.check:
            counts = Counter(node["status"] for node in nodes.values())
            print(
                f"graph: {requirements} requirements, {specs} specs, {len(nodes)} nodes, "
                f"{counts['baseline']} baseline, {counts['queued']} queued, "
                f"{counts['draft']} draft, {len(layers)} layers"
            )
        elif args.layers:
            for depth, layer in enumerate(layers):
                print(f"{depth:>2}: {' '.join(layer)}")
        elif args.node:
            brief(nodes, args.node)
        else:
            preview(nodes, layers, args)
    except CycleError as error:
        parser.exit(1, f"graph: cycle: {' -> '.join(error.args[1])}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"graph: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
