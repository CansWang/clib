"""Small versioned graph representation shared by analysis and presentation."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

SCHEMA = "1.0"


def identity(file: str, qualname: str, line: int) -> str:
    return "n" + hashlib.sha256(f"{file}\0{qualname}\0{line}".encode()).hexdigest()[:20]


def within(path: str | Path, roots: list[str]) -> bool:
    if str(path).startswith("<"):
        return False
    return any(Path(path).resolve().is_relative_to(Path(root).resolve()) for root in roots)


def source_symbols(file: str) -> list[dict]:
    """Use declaration lines to join decorated runtime functions to AST nodes."""
    try:
        tree = ast.parse(Path(file).read_bytes(), filename=file)
    except (OSError, SyntaxError, ValueError):
        return []
    records = []

    def visit(node, parents):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parents = [*parents, node.name]
            records.append({"qualname": ".".join(parents), "line": node.lineno,
                            "start": min([node.lineno, *(d.lineno for d in node.decorator_list)]),
                            "end": node.end_lineno})
        for child in ast.iter_child_nodes(node):
            visit(child, parents)
    visit(tree, [])
    return records


def fingerprint(file: str) -> str | None:
    try:
        return hashlib.sha256(Path(file).read_bytes()).hexdigest()
    except OSError:
        return None


def git_metadata(repo: str) -> dict:
    def run(*args):
        result = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None
    try:
        return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}
    except OSError:
        return {"commit": None, "dirty": None}


def read_graph(path: str | Path) -> dict:
    path = Path(path)
    if path.is_dir():
        path /= "graph.json"
    graph = json.loads(path.read_text())
    if graph.get("schema_version") != SCHEMA:
        raise ValueError(f"unsupported graph schema in {path}")
    if not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"), list):
        raise ValueError(f"invalid graph in {path}")
    identifiers = {node["id"] for node in graph["nodes"]}
    if any(not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", ident) for ident in identifiers):
        raise ValueError(f"invalid node identifier in {path}")
    if len(identifiers) != len(graph["nodes"]):
        raise ValueError(f"duplicate node identifiers in {path}")
    if any(edge["source"] not in identifiers or edge["target"] not in identifiers for edge in graph["edges"]):
        raise ValueError(f"dangling edge in {path}")
    if any(edge.get("kind") not in {"observed", "inferred-use"} or not isinstance(edge.get("count", 0), int)
           or edge.get("count", 0) < 0 for edge in graph["edges"]):
        raise ValueError(f"invalid edge kind or count in {path}")
    return graph


def canonicalize(graph: dict) -> dict:
    graph["nodes"] = sorted(graph["nodes"], key=lambda n: n["id"])
    graph["edges"] = sorted(graph["edges"], key=lambda e: (e["source"], e["target"], e["kind"], e.get("stage", "")))
    graph["warnings"] = sorted(set(graph.get("warnings", [])))
    return graph


def write_graph(graph: dict, path: Path) -> None:
    path.write_text(json.dumps(canonicalize(graph), indent=2, sort_keys=True, allow_nan=False) + "\n")
