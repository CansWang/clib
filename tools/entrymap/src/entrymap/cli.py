"""CLI controller. Dependencies live here, never in the target worker."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

from .analysis import add_static, focus_graph, merge_graphs, runtime_graph
from .model import SCHEMA, git_metadata, read_graph, write_graph
from .render import dot, graphviz_svg, mermaid, project, write_report


def parser():
    p = argparse.ArgumentParser(prog="entrymap", description="Trace Python CLI entries and export observed/static Mermaid, DOT, and SVG graphs.")
    p.add_argument("--version", action="version", version="entrymap 0.1.0")
    commands = p.add_subparsers(dest="action", required=True)
    for action, help_text in (("inspect", "resolve the installed entry without invoking it"),
                              ("trace", "execute a Python entry; target side effects are real"),
                              ("static", "infer source relationships without executing target code")):
        sub = commands.add_parser(action, help=help_text)
        sub.add_argument("--python", required=True, help="target interpreter, not the tool interpreter")
        sub.add_argument("--repo", required=True, type=Path)
        sub.add_argument("--source", action="append", type=Path, default=[], help="additional source file/directory; repeatable")
        sub.add_argument("--cwd", type=Path, default=Path.cwd())
        sub.add_argument("--label", default=action)
        sub.add_argument("--timeout", type=float, help="target timeout in seconds (default: no limit)")
        if action != "inspect":
            sub.add_argument("--output", type=Path, required=True, help="new or empty report directory")
            sub.add_argument("--svg", action="store_true", help="also convert report DOT diagrams to SVG (requires Graphviz dot)")
        if action == "trace":
            sub.add_argument("--runtime-only", action="store_true", help="skip the default static overlay")
        sub.add_argument("command", nargs=argparse.REMAINDER, help="-- command arguments; script.py and python -m module also supported")
    sub = commands.add_parser("render", help="project an existing graph without rerunning anything")
    sub.add_argument("graph", type=Path)
    sub.add_argument("--view", choices=("runtime", "static", "combined"), default="combined")
    sub.add_argument("--level", choices=("module", "function"), default="function")
    sub.add_argument("--root", help="fully qualified name or node ID")
    sub.add_argument("--stage")
    sub.add_argument("--depth", type=int, default=3)
    sub.add_argument("--max-nodes", type=int, default=200)
    sub.add_argument("--format", choices=("mermaid", "dot", "svg"), help="infer from .mmd/.dot/.gv/.svg output suffix; otherwise Mermaid")
    sub.add_argument("--rankdir", choices=("LR", "TB", "RL", "BT"), default="LR", help="DOT/SVG direction (default left-to-right)")
    sub.add_argument("--edge-labels", action="store_true", help="DOT/SVG: draw counts/use labels as well as hover text")
    sub.add_argument("--layout-timeout", type=float, default=30, help="Graphviz time limit in seconds (default 30)")
    sub.add_argument("--output", type=Path, help="diagram file; default stdout; SVG files also retain a .dot sidecar")
    sub = commands.add_parser("merge", help="combine explicit stages, retaining their identities")
    sub.add_argument("graphs", nargs="+", type=Path)
    sub.add_argument("--output", required=True, type=Path)
    sub.add_argument("--svg", action="store_true", help="also convert report DOT diagrams to SVG (requires Graphviz dot)")
    return p


def run_worker(args, operation):
    interpreter = shutil.which(args.python) or str(Path(args.python).expanduser().absolute())
    if args.timeout is not None and args.timeout <= 0:
        raise ValueError("timeout must be positive")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise ValueError("a command is required after --")
    if not args.repo.is_dir() or not args.cwd.is_dir():
        raise ValueError("--repo and --cwd must be existing directories")
    if any(not path.exists() for path in args.source):
        raise ValueError("all --source paths must exist")
    with tempfile.TemporaryDirectory(prefix="entrymap-worker-") as directory:
        folder = Path(directory)
        config = {"repo": str(args.repo.resolve()), "cwd": str(args.cwd.resolve()),
                  "sources": [str(p.resolve()) for p in args.source], "operation": operation,
                  "command": command, "result": str(folder / "result.json")}
        config_path = folder / "config.json"
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o600)
        process = subprocess.Popen([interpreter, "-B", str(Path(__file__).with_name("_worker.py")), str(config_path)], start_new_session=True)
        timed_out, interrupted = False, False
        try:
            process.wait(timeout=args.timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            timed_out = isinstance(exc, subprocess.TimeoutExpired)
            interrupted = not timed_out
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        if not Path(config["result"]).exists():
            # Abrupt exit, native crash, or os._exit: never manufacture call data.
            raise RuntimeError(f"target produced no report (exit {process.returncode}, timeout={timed_out}); collection incomplete")
        result = json.loads(Path(config["result"]).read_text())
        if result.get("resolution_error"):
            raise ValueError(result["resolution_error"])
        if timed_out or interrupted:
            result["state"] = "timeout" if timed_out else "interrupted"
            result["exit_code"] = 124 if timed_out else 130
            result.setdefault("warnings", []).append("Execution was interrupted; the observed graph is partial.")
        return result


def output_directory(path):
    path = path.expanduser().absolute()
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError(f"refusing to overwrite a nonempty report path: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def redact(command):
    hidden, result = False, []
    for arg in command:
        if hidden:
            result.append("[REDACTED]")
            hidden = False
        elif arg.lstrip("-").split("=", 1)[0].lower().replace("_", "-") in {"password", "token", "api-key", "secret", "access-token"}:
            if "=" in arg:
                result.append(arg.split("=", 1)[0] + "=[REDACTED]")
            else:
                result.append(arg)
                hidden = True
        else:
            result.append(arg)
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "render":
            graph = read_graph(args.graph)
            projection = project(graph, view=args.view, level=args.level, root=args.root,
                                 depth=args.depth, max_nodes=args.max_nodes, stage=args.stage)
            suffix = args.output.suffix.lower() if args.output else ""
            format_name = args.format or {".dot": "dot", ".gv": "dot", ".svg": "svg"}.get(suffix, "mermaid")
            if format_name == "svg" and args.output and suffix != ".svg":
                raise ValueError("SVG output filename must end in .svg (a .dot sidecar is also written)")
            if args.output:
                source_file = args.graph / "graph.json" if args.graph.is_dir() else args.graph
                destinations = [args.output]
                if format_name == "svg":
                    destinations.append(args.output.with_suffix(".dot"))
                if any(path.resolve() == source_file.resolve() for path in destinations):
                    raise ValueError("refusing to overwrite the input graph with a diagram")
            text = (mermaid(projection, level=args.level) if format_name == "mermaid" else
                    dot(projection, level=args.level, rankdir=args.rankdir, edge_labels=args.edge_labels))
            if format_name == "svg":
                if not math.isfinite(args.layout_timeout) or args.layout_timeout <= 0:
                    raise ValueError("layout timeout must be positive")
                if args.output:
                    args.output.with_suffix(".dot").write_text(text, encoding="utf-8")
                text = graphviz_svg(text, timeout=args.layout_timeout)
            if args.output:
                args.output.write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
            print(f"entrymap: {projection['omitted_nodes']} projected nodes omitted", file=sys.stderr)
            return 0
        if args.action == "merge":
            graph = merge_graphs([read_graph(path) for path in args.graphs])
            output = output_directory(args.output)
            svg_errors = write_report(graph, output, svg=args.svg)
            for error in svg_errors:
                print(f"entrymap: {error}", file=sys.stderr)
            print(f"entrymap: merged {len(graph['stages'])} stages into {output}", file=sys.stderr)
            return 2 if svg_errors else 0
        inspected = run_worker(args, "inspect")
        if args.action == "inspect":
            print(json.dumps(inspected["metadata"], indent=2))
            return 0
        output = output_directory(args.output)
        if args.action == "trace":
            print("entrymap: executing target; files, subprocesses and other target side effects are not sandboxed", file=sys.stderr)
            try:
                raw = run_worker(args, "trace")
            except RuntimeError as exc:
                (output / "failure.json").write_text(json.dumps({"state": "incomplete", "error": str(exc)}, indent=2) + "\n")
                raise
            graph = runtime_graph(raw, str(args.repo.resolve()), [str(p.resolve()) for p in args.source], args.label)
        else:
            graph = {"schema_version": SCHEMA, "repo": str(args.repo.resolve()),
                     "source_roots": [str(args.repo.resolve()), *(str(p.resolve()) for p in args.source)],
                     "repository": git_metadata(str(args.repo.resolve())),
                     "nodes": [], "edges": [], "warnings": [], "source_hashes": {},
                     "stages": [{**inspected["metadata"], "label": args.label, "state": "static-only",
                                 "runtime_root": None, "static_root": None, "exit_code": None}]}
        graph["stages"][0]["command"] = redact(args.command)
        static_failed = False
        static_interrupted = False
        # Preserve runtime evidence even if a later static analysis is interrupted.
        write_graph(graph, output / "graph.json")
        if args.action == "static" or not args.runtime_only:
            try:
                add_static(graph, inspected["metadata"], label=args.label)
            except KeyboardInterrupt:
                static_failed = static_interrupted = True
                graph["warnings"].append("Static collection interrupted; available runtime evidence is retained.")
                graph["stages"][0]["static_state"] = "interrupted"
            except Exception as exc:
                static_failed = True
                graph["warnings"].append(f"Static collection incomplete: {type(exc).__name__}: {exc}")
                graph["stages"][0]["static_state"] = "failed"
        focus_graph(graph)
        svg_errors = write_report(graph, output, svg=args.svg)
        for error in svg_errors:
            print(f"entrymap: {error}", file=sys.stderr)
        print(f"entrymap: report saved to {output}", file=sys.stderr)
        target_exit = graph["stages"][0].get("exit_code") or 0
        return target_exit or (130 if static_interrupted else 2 if static_failed or svg_errors else 0)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(f"entrymap: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
