"""Normalize profiler data and adapt Pyan's inferred uses (not proven calls)."""
from __future__ import annotations

from collections import defaultdict
import importlib.metadata
from pathlib import Path

from .model import SCHEMA, canonicalize, fingerprint, git_metadata, identity, source_symbols, within


def module_name(file: str, roots: list[str]) -> str:
    path = Path(file)
    for root in sorted(roots, key=len, reverse=True):
        base = Path(root)
        if base.is_file():
            base = base.parent
        if not path.is_relative_to(base):
            continue
        relative = path.relative_to(base).with_suffix("")
        parts = list(relative.parts)
        if parts and parts[0] == "src":
            parts.pop(0)
        if (base / "__init__.py").exists():
            parts.insert(0, base.name)
        if parts and parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts) or base.name
    if "site-packages" in path.parts:
        parts = path.parts[path.parts.index("site-packages") + 1:]
        return ".".join(Path(*parts).with_suffix("").parts).removesuffix(".__init__")
    return path.stem if not file.startswith("<") else file


def node_record(file, qualname, line, roots, *, module=None):
    internal = within(file, roots)
    module = module or module_name(file, roots)
    return {"id": identity(file, qualname, line), "file": file, "line": line,
            "qualname": qualname, "module": module,
            "name": module if qualname == "<module>" else f"{module}.{qualname}",
            "internal": internal, "evidence": []}


def runtime_graph(raw: dict, repo: str, sources: list[str], label: str) -> dict:
    roots = [repo, *sources]
    symbols, remap, nodes = {}, {}, {}
    for raw_node in raw["nodes"]:
        file, qualname, line = raw_node["file"], raw_node["qualname"].replace(".<locals>.", "."), raw_node["line"]
        if within(file, roots):
            if file not in symbols:
                symbols[file] = source_symbols(file)
            matches = [s for s in symbols[file] if s["qualname"] == qualname and s["start"] <= line <= s["line"]]
            if len(matches) == 1:
                line = matches[0]["line"]
        node = node_record(file, qualname, line, roots)
        node["evidence"] = ["observed"]
        remap[raw_node["id"]] = node["id"]
        nodes[node["id"]] = node
    edges = []
    for raw_edge in raw["edges"]:
        if raw_edge["source"] in remap and raw_edge["target"] in remap:
            edges.append({**raw_edge, "source": remap[raw_edge["source"]],
                          "target": remap[raw_edge["target"]], "stage": label})
    stage = {"label": label, **raw["metadata"], "runtime_root": remap.get(raw["root"]),
             "static_root": None, "exit_code": raw["exit_code"], "state": raw["state"],
             "error": raw["error"], "elapsed_seconds": raw["elapsed_seconds"],
             "collection_scope": "main thread; explicitly wrapped process only"}
    graph = {"schema_version": SCHEMA, "repo": repo, "source_roots": roots,
             "repository": git_metadata(repo), "stages": [stage],
             "nodes": list(nodes.values()), "edges": edges, "warnings": raw["warnings"],
             "source_hashes": {file: fingerprint(file) for file in symbols}}
    return canonicalize(graph)


def source_files(repo, sources, metadata):
    # Restrict the default index to installed package sources, not all tests/builds.
    origin = Path(metadata["source"])
    if metadata["kind"] == "script":
        default = origin
    else:
        default = origin.parent
        for _ in metadata["module"].split(".")[:-1]:
            default = default.parent
        if default.name == "src" or default == Path(repo):
            default /= metadata["module"].split(".")[0]
        if not default.exists():
            default = origin
    excluded = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache"}
    paths = set()
    for source in [default, *(Path(p) for p in sources)]:
        candidates = [source] if source.is_file() else source.rglob("*.py")
        for path in candidates:
            if path.suffix == ".py" and not excluded.intersection(path.parts):
                paths.add(str(path.resolve()))
    return sorted(paths)


def add_static(graph: dict, metadata: dict, *, label: str) -> dict:
    from pyan.analyzer import CallGraphVisitor

    roots = graph["source_roots"]
    paths = source_files(graph["repo"], roots[1:], metadata)
    records, texts = [], []
    for file in paths:
        try:
            text = Path(file).read_text()
            module = module_name(file, roots)
            if Path(file).name == "__init__.py":
                module += ".__init__"
            # Validate each input separately: retain useful partial results.
            compile(text, file, "exec", flags=0, dont_inherit=True)
            records.append((file, module))
            texts.append((text, module))
        except (OSError, SyntaxError, UnicodeError) as exc:
            graph["warnings"].append(f"Static input skipped: {file}: {exc}")
    if not texts:
        raise ValueError("no parseable Python sources for static analysis")
    visitor = CallGraphVisitor.from_sources(texts)
    module_files = {name.removesuffix(".__init__"): file for file, name in records}
    existing = {node["id"]: node for node in graph["nodes"]}
    mapping = {}
    for bucket in visitor.nodes.values():
        for item in bucket:
            if not item.defined or item.flavor.name not in {
                "MODULE", "CLASS", "FUNCTION", "METHOD", "STATICMETHOD", "CLASSMETHOD", "PROPERTY"
            }:
                continue
            full = item.get_name()
            matched = next((m for m in sorted(module_files, key=len, reverse=True)
                            if full == m or full.startswith(m + ".")), None)
            if matched is None:
                continue
            file = module_files[matched]
            qualname = full[len(matched):].lstrip(".") or "<module>"
            line = getattr(item.ast_node, "lineno", 1)
            if qualname == "<module>":
                line = 1
            node = node_record(file, qualname, line, roots, module=matched)
            node["evidence"] = sorted(set(existing.get(node["id"], {}).get("evidence", []) + ["inferred-use"]))
            existing[node["id"]] = node
            mapping[item] = node["id"]
    for caller, targets in visitor.uses_edges.items():
        if caller not in mapping:
            continue
        for target in targets:
            if target not in mapping:
                # No invented resolution for wildcard or external references.
                continue
            graph["edges"].append({"source": mapping[caller], "target": mapping[target],
                                   "kind": "inferred-use", "stage": label})
    graph["nodes"] = list(existing.values())
    for file, _ in records:
        graph["source_hashes"][file] = fingerprint(file)
    root_qualname = metadata["callable"]
    possible = [n for n in graph["nodes"] if n["file"] == metadata["source"] and n["qualname"] == root_qualname]
    stage = next(s for s in graph["stages"] if s["label"] == label)
    stage["static_root"] = possible[0]["id"] if len(possible) == 1 else None
    graph["static_backend"] = {"name": "pyan3", "version": importlib.metadata.version("pyan3")}
    unresolved = sum(1 for source, targets in visitor.uses_edges.items() if source in mapping
                     for target in targets if target not in mapping)
    graph["warnings"].append(f"Static analysis is heuristic use analysis, not a complete call graph; {unresolved} unresolved/external uses have no invented target.")
    if not stage["static_root"]:
        graph["warnings"].append(f"Static entry root could not be resolved for stage {label}.")
    return canonicalize(graph)


def merge_graphs(graphs: list[dict]) -> dict:
    if not graphs:
        raise ValueError("at least one graph is required")
    result = {**graphs[0], "nodes": [], "edges": [], "stages": [], "warnings": [], "source_hashes": {}}
    nodes, labels = {}, set()
    for graph in graphs:
        if graph["repo"] != result["repo"]:
            raise ValueError("cannot merge different primary repositories; use additional --source roots for a multi-package workflow")
        for stage in graph["stages"]:
            if stage["label"] in labels:
                raise ValueError(f"duplicate stage label: {stage['label']}; trace stages with distinct --label values")
            labels.add(stage["label"])
            result["stages"].append(stage)
        for node in graph["nodes"]:
            node = dict(node)
            node["evidence"] = sorted(set(node["evidence"] + nodes.get(node["id"], {}).get("evidence", [])))
            nodes[node["id"]] = node
        for file, digest in graph.get("source_hashes", {}).items():
            if file in result["source_hashes"] and result["source_hashes"][file] != digest:
                raise ValueError(f"source changed between stages: {file}; retain the reports separately")
            result["source_hashes"][file] = digest
        result["edges"].extend(graph["edges"])
        result["warnings"].extend(graph["warnings"])
        result["source_roots"] = sorted(set(result["source_roots"] + graph["source_roots"]))
    result["nodes"] = list(nodes.values())
    return canonicalize(result)


def focus_graph(graph: dict) -> dict:
    """Store entry-reachable evidence, not unrelated profiler startup/index data."""
    kept_nodes, kept_edges = set(), []
    for stage in graph["stages"]:
        for kind, root_field in (("observed", "runtime_root"), ("inferred-use", "static_root")):
            edges = [e for e in graph["edges"] if e["stage"] == stage["label"] and e["kind"] == kind]
            root = stage.get(root_field)
            if root is None:
                # Keep diagnostic evidence if entry loading itself failed.
                kept_edges.extend(edges)
                kept_nodes.update(i for edge in edges for i in (edge["source"], edge["target"]))
                continue
            adjacency = defaultdict(list)
            for edge in edges:
                adjacency[edge["source"]].append(edge)
            pending, seen = [root], {root}
            while pending:
                for edge in adjacency[pending.pop()]:
                    kept_edges.append(edge)
                    if edge["target"] not in seen:
                        seen.add(edge["target"])
                        pending.append(edge["target"])
            kept_nodes.update(seen)
    graph["nodes"] = [n for n in graph["nodes"] if n["id"] in kept_nodes]
    graph["edges"] = kept_edges
    # Evidence on symbols describes the retained stages, not unrelated startup calls.
    observed = {i for e in kept_edges if e["kind"] == "observed" for i in (e["source"], e["target"])}
    observed.update(s["runtime_root"] for s in graph["stages"] if s.get("runtime_root"))
    inferred = {i for e in kept_edges if e["kind"] == "inferred-use" for i in (e["source"], e["target"])}
    inferred.update(s["static_root"] for s in graph["stages"] if s.get("static_root"))
    for node in graph["nodes"]:
        node["evidence"] = (["observed"] if node["id"] in observed else []) + (["inferred-use"] if node["id"] in inferred else [])
    graph["graph_scope"] = "entry-reachable evidence; imported startup activity outside the entry is excluded"
    return canonicalize(graph)
