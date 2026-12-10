"""Bounded Mermaid/Graphviz projections; the underlying JSON stays untruncated."""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import html
import math
from pathlib import Path
import subprocess

from .model import write_graph


def safe_id(text):
    return "g" + hashlib.sha256(text.encode()).hexdigest()[:18]


def project(graph, *, view="combined", level="function", root=None, depth=3, max_nodes=200, stage=None):
    if depth < 0 or max_nodes < 1:
        raise ValueError("depth must be nonnegative and max-nodes positive")
    nodes = {n["id"]: n for n in graph["nodes"]}
    stages = [s for s in graph["stages"] if stage is None or s["label"] == stage]
    if not stages:
        raise ValueError(f"stage not found: {stage}")
    labels = {s["label"] for s in stages}
    kinds = {"observed", "inferred-use"} if view == "combined" else {"observed" if view == "runtime" else "inferred-use"}
    raw_edges = [e for e in graph["edges"] if e["kind"] in kinds and e["stage"] in labels]
    if root:
        roots = [n["id"] for n in nodes.values() if root in (n["id"], n["name"])]
        if len(roots) != 1:
            raise ValueError(f"root must identify exactly one symbol: {root} (found {len(roots)})")
    else:
        fields = ["runtime_root", "static_root"] if view == "combined" else ["runtime_root" if view == "runtime" else "static_root"]
        roots = [s.get(field) for s in stages for field in fields if s.get(field) in nodes]
    # Cut the raw graph at the selected entries before collapsing libraries.
    # Otherwise merging many functions into a package node can invent reachability.
    adjacency = defaultdict(set)
    for edge in raw_edges:
        adjacency[edge["source"]].add(edge["target"])
    reachable, queue = set(roots), deque(roots)
    while queue:
        for target in adjacency[queue.popleft()]:
            if target not in reachable:
                reachable.add(target)
                queue.append(target)
    display, mapping = {}, {}
    for ident in sorted(reachable):
        node = nodes[ident]
        if not node["internal"]:
            bucket = node["module"].split(".")[0]
            if node["file"].startswith("<"):
                bucket = "Python runtime / native calls"
            mapped = safe_id("external:" + bucket)
            record = {"id": mapped, "name": "external: " + bucket, "module": "External boundaries",
                      "internal": False, "label": "external: " + bucket + " (collapsed)"}
        elif level == "module":
            mapped = safe_id("module:" + node["module"] + ":" + node["file"])
            record = {"id": mapped, "name": node["module"], "module": node["module"],
                      "internal": True, "label": node["module"]}
        else:
            mapped = ident
            record = {**node, "label": f"{node['qualname']} · {Path(node['file']).name}:{node['line']}"}
        mapping[ident] = mapped
        display[mapped] = record
    aggregated = {}
    for edge in raw_edges:
        if edge["source"] not in mapping or edge["target"] not in mapping:
            continue
        source, target = mapping[edge["source"]], mapping[edge["target"]]
        if source == target and edge["source"] != edge["target"]:
            continue
        # Internal edges of an external package are not useful boundary evidence.
        if not display[source]["internal"] and not display[target]["internal"]:
            continue
        key = (source, target, edge["kind"])
        if key not in aggregated:
            aggregated[key] = {"source": source, "target": target, "kind": edge["kind"], "count": 0}
        aggregated[key]["count"] += edge.get("count", 0)
    projected_roots = list(dict.fromkeys(mapping[r] for r in roots))
    projected_adj = defaultdict(set)
    for edge in aggregated.values():
        projected_adj[edge["source"]].add(edge["target"])
    selected, queue = set(), deque((r, 0) for r in projected_roots)
    while queue and len(selected) < max_nodes:
        ident, distance = queue.popleft()
        if ident in selected:
            continue
        selected.add(ident)
        if distance < depth:
            for target in sorted(projected_adj[ident], key=lambda i: (not display[i]["internal"], display[i]["name"], i)):
                queue.append((target, distance + 1))
    result_edges = [e for e in aggregated.values() if e["source"] in selected and e["target"] in selected]
    return {"nodes": [display[i] for i in sorted(selected)],
            "edges": sorted(result_edges, key=lambda e: (e["source"], e["target"], e["kind"])),
            "omitted_nodes": len(display) - len(selected), "reachable_raw_nodes": len(reachable),
            "roots": [r for r in projected_roots if r in selected], "stages": sorted(labels)}


def mermaid(projection, *, level="function"):
    lines = ["flowchart TD", "  %% Solid = observed calls; dashed = inferred uses, not necessarily calls.",
             "  %% External nodes aggregate boundary calls; internal library paths are omitted.",
             f"  %% Omitted projected nodes: {projection['omitted_nodes']}; reachable raw nodes: {projection['reachable_raw_nodes']}."]
    grouped = defaultdict(list)
    for node in projection["nodes"]:
        grouped[node["module"] if level == "function" and node["internal"] else ""].append(node)
    for module, members in sorted(grouped.items()):
        if module:
            lines.append(f'  subgraph {safe_id("group:" + module)}["{html.escape(module, quote=True)}"]')
        for node in members:
            lines.append(f'    {node["id"]}["{html.escape(node["label"], quote=True)}"]')
        if module:
            lines.append("  end")
    observed = {(e["source"], e["target"]) for e in projection["edges"] if e["kind"] == "observed"}
    for edge in projection["edges"]:
        source, target = edge["source"], edge["target"]
        if edge["kind"] == "observed":
            lines.append(f'  {source} -->|"{edge["count"]} calls"| {target}')
        elif (source, target) not in observed:
            lines.append(f'  {source} -.->|"inferred use"| {target}')
    external = [n["id"] for n in projection["nodes"] if not n["internal"]]
    if external:
        lines += ["  classDef external fill:#f3f3f3,stroke:#888,stroke-dasharray:4 4", f"  class {','.join(external)} external"]
    if not projection["nodes"]:
        lines.append('  empty["No resolved entry root for this view; see summary warnings"]')
    return "\n".join(lines) + "\n"


def dot_quote(value):
    """Quote literal DOT strings, including Graphviz's backslash substitutions."""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = "".join(c if ord(c) >= 32 or c == "\n" else "\ufffd" for c in text)
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def dot(projection, *, level="function", rankdir="LR", edge_labels=False):
    """Export the same evidence as Mermaid, with quieter edges and SVG tooltips."""
    if rankdir not in {"LR", "TB", "RL", "BT"}:
        raise ValueError("rankdir must be LR, TB, RL, or BT")
    legend = ("entrymap: solid = observed calls; dashed = inferred uses\n"
              f"{len(projection['nodes'])} visible nodes; {projection['omitted_nodes']} projected nodes omitted; "
              f"{projection['reachable_raw_nodes']} reachable raw nodes\n"
              "External nodes are collapsed boundaries. Hover over edges for counts.")
    lines = ["digraph entrymap {",
             f"  graph [rankdir={rankdir}, newrank=true, nodesep=0.4, ranksep=0.9, pad=0.3,",
             f"         splines=polyline, outputorder=edgesfirst, bgcolor=white, fontname=Helvetica,",
             f"         fontsize=12, labelloc=t, label={dot_quote(legend)}];",
             '  node [shape=box, style="rounded,filled", fillcolor="#ffffff", color="#64748b",',
             '        fontname=Helvetica, fontsize=11, margin="0.12,0.08"];',
             '  edge [color="#426b96", arrowsize=0.65, fontname=Helvetica, fontsize=9];']
    grouped = defaultdict(list)
    for node in projection["nodes"]:
        grouped[node["module"] if level == "function" and node["internal"] else ""].append(node)
    roots = set(projection["roots"])
    for module, members in sorted(grouped.items()):
        if module:
            lines.extend([f"  subgraph cluster_{safe_id(module)} {{",
                          f'    label={dot_quote(module)}; color="#cbd5e1"; style=rounded;'])
        for node in members:
            label = node["label"]
            if level == "function" and node["internal"]:
                label = f"{node['qualname']}\n{Path(node['file']).name}:{node['line']}"
            tooltip = node["name"]
            if node.get("file"):
                tooltip += f"\n{node['file']}:{node['line']}"
            attrs = [f"label={dot_quote(label)}", f"tooltip={dot_quote(tooltip)}"]
            if not node["internal"]:
                attrs.extend(['style="rounded,filled,dashed"', 'fillcolor="#f1f5f9"'])
            if node["id"] in roots:
                attrs.extend(['penwidth=2', 'color="#1d4ed8"', 'fillcolor="#eff6ff"'])
            lines.append(f"    {dot_quote(node['id'])} [{', '.join(attrs)}];")
        if module:
            lines.append("  }")
    observed = {(e["source"], e["target"]) for e in projection["edges"] if e["kind"] == "observed"}
    for edge in projection["edges"]:
        if edge["kind"] == "observed":
            description = f"{edge['count']} observed calls"
            attrs = ['style=solid', 'penwidth=1.2']
        else:
            if (edge["source"], edge["target"]) in observed:
                continue
            description = "inferred use (not necessarily a call)"
            attrs = ['style=dashed', 'color="#94a3b8"']
            if observed:
                # Keep static alternatives without letting them dictate the
                # runtime backbone. Pure static graphs still get ranked edges.
                attrs.append("constraint=false")
        attrs.append(f"tooltip={dot_quote(description)}")
        if edge_labels:
            attrs.append(f"label={dot_quote(description)}")
        lines.append(f"  {dot_quote(edge['source'])} -> {dot_quote(edge['target'])} [{', '.join(attrs)}];")
    if not projection["nodes"]:
        lines.append('  empty [label="No resolved entry root for this view; see summary warnings"];')
    lines.append("}")
    return "\n".join(lines) + "\n"


def graphviz_svg(source, *, timeout=30):
    """Run the optional local Graphviz binary, never a shell or remote service."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("layout timeout must be positive")
    try:
        result = subprocess.run(["dot", "-Tsvg"], input=source, text=True, encoding="utf-8",
                                capture_output=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise RuntimeError("Graphviz 'dot' is not on PATH; install Graphviz or export --format dot for conversion elsewhere") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Graphviz layout exceeded {timeout:g}s; reduce --depth/--max-nodes or increase --layout-timeout") from exc
    if result.returncode:
        raise RuntimeError(f"Graphviz failed (exit {result.returncode}): {result.stderr.strip()}")
    if "<svg" not in result.stdout:
        raise RuntimeError("Graphviz returned no SVG")
    return result.stdout


def write_report(graph, output: Path, *, svg=False):
    write_graph(graph, output / "graph.json")
    views, svg_errors, svg_links = {}, [], []
    for level, filename in (("function", "functions.mmd"), ("module", "modules.mmd")):
        projection = project(graph, level=level)
        views[level] = projection
        (output / filename).write_text(mermaid(projection, level=level))
        source = dot(projection, level=level)
        (output / Path(filename).with_suffix(".dot")).write_text(source, encoding="utf-8")
        if svg:
            # Separate naming from SVGs rendered by the optional Mermaid checker.
            svg_name = Path(filename).stem + ".graphviz.svg"
            try:
                rendered = graphviz_svg(source)
                (output / svg_name).write_text(rendered, encoding="utf-8")
                svg_links.append(f"[{level.title()} SVG]({svg_name})")
            except (OSError, RuntimeError) as exc:
                svg_errors.append(f"{level} SVG: {exc}. DOT and other reports are retained.")
    lines = ["# entrymap report", "", "Observed calls and inferred uses are different kinds of evidence.", "",
             "[Graph JSON](graph.json) · [Function diagram](functions.mmd) · [Module diagram](modules.mmd)", "",
             "[Function DOT](functions.dot) · [Module DOT](modules.dot)", "",
             f"Stored: {len(graph['nodes'])} symbols, {len(graph['edges'])} edges. JSON is not truncated.", "",
             "## Stages", ""]
    for stage in graph["stages"]:
        lines.append(f"- **{stage['label']}**: {stage.get('state', 'static-only')}; target exit {stage.get('exit_code')}; "
                     f"Python {stage.get('python_version', '?')}. {stage.get('collection_scope', 'Source analysis only.')}")
        lines.append(f"  Entry: `{stage['module']}:{stage['callable']}`; source: `{stage['source']}`.")
    lines += ["", "Separate stage roots do not imply cross-process Python calls.", "", "## View limits", ""]
    for level, projection in views.items():
        lines.append(f"- {level}: {len(projection['nodes'])} visible nodes; {projection['omitted_nodes']} projected nodes omitted (depth 3, cap 200).")
    lines += ["", "External library interiors are collapsed. Neither absent runtime calls nor unresolved static relationships prove code is unused.", "",
              "## Warnings", ""]
    lines.extend(f"- {warning}" for warning in graph["warnings"])
    if not graph["warnings"]:
        lines.append("- No additional warnings; the collection scope still applies.")
    lines += ["", "## Graphviz / zoomable SVG", ""]
    lines.append(" · ".join(svg_links) if svg_links else
                 "Convert DOT with `dot -Tsvg functions.dot -o functions.graphviz.svg`, or collect with `--svg`.")
    lines += ["", "Open SVG as a standalone file in a browser/image viewer and use its zoom controls. "
              "DOT layouts run left-to-right; counts are in hover text to reduce clutter. "
              "Use `entrymap render --view runtime --stage NAME --format svg` for a focused view.", ""]
    lines.extend(f"- {error}" for error in svg_errors)
    lines += ["", "## Module view", "", "```mermaid", mermaid(views["module"], level="module").rstrip(), "```", ""]
    (output / "summary.md").write_text("\n".join(lines))
    return svg_errors
