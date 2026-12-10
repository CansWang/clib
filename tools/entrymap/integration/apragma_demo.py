#!/usr/bin/env python3
"""Six real apragma build/size/export scenarios, with baseline transparency checks."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from entrymap.analysis import merge_graphs
from entrymap.model import read_graph
from entrymap.render import write_report


def ninja_bash_compat(path):
    """Only adjust generated scratch rules; preserve the original as evidence."""
    original = path.read_text()
    logical = re.sub(r"\$\n[ \t]*", "", original)
    lines, changed = [], 0
    for line in logical.splitlines():
        if line.lstrip().startswith("command = ") and ("set -o pipefail" in line or "[[ " in line):
            prefix, command = line.split("command = ", 1)
            line = prefix + "command = /bin/bash -c " + shlex.quote(command)
            changed += 1
        lines.append(line)
    if changed:
        path.with_name("build.ninja.original").write_text(original)
        path.write_text("\n".join(lines) + "\n")
    return changed


def snapshot(repo):
    listing = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             check=True, capture_output=True).stdout
    files = {repo / os.fsdecode(p) for p in listing.split(b"\0") if p}
    # Include generated leaf artifacts too: some are deliberately Git-ignored.
    files.update(p for p in (repo / "designs/lib/leaf_cell").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    result = {}
    for path in sorted(files):
        if path.is_file():
            with path.open("rb") as stream:
                result[str(path.relative_to(repo))] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--python", type=Path, default=Path.home() / "miniconda3/envs/new_spice/bin/python")
    p.add_argument("--repo", type=Path, default=Path.home() / "apragma")
    p.add_argument("--output-root", type=Path, default=Path.home() / "entrymap-apragma_tmp")
    p.add_argument("--ninja", type=Path)
    p.add_argument("--ninja-bash-compat", action="store_true", help="explicitly wrap Bash-only commands in generated scratch Ninja rules; preserve originals")
    args = p.parse_args()
    repo, target = args.repo.expanduser().resolve(), args.python.expanduser().absolute()
    ninja = args.ninja or shutil.which("ninja")
    if not ninja:
        candidate = target.parents[3] / "bin/ninja"
        ninja = candidate if candidate.is_file() else None
    make = shutil.which("make")
    if not make or not ninja:
        p.error("both make and ninja are required; use --ninja for an explicit executable")
    args.output_root.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("run-%Y%m%d-%H%M%S-"), dir=args.output_root))
    print(f"Validation artifacts: {output}", flush=True)
    fixture = output / "fixture"
    fixture.mkdir()
    for name in ("construct.py", "recipe.py"):
        shutil.copy2(Path(__file__).with_name(name), fixture / name)
    node_source = fixture / "node-source"
    node_source.mkdir()
    library = output / "library"
    cell = library / "nmos_biasgen_cs"
    cell.mkdir(parents=True)
    upstream = repo / "designs/lib/leaf_cell/current_mirror/nmos_biasgen_cs"
    for name in ("template.ap", "sizing_isa.py"):
        shutil.copy2(upstream / name, cell / name)
    env = {**os.environ, "PATH": str(target.parent) + os.pathsep + os.environ.get("PATH", ""),
           "PYTHONDONTWRITEBYTECODE": "1", "NUMBA_CACHE_DIR": str(output / "numba-cache"),
           "MPLCONFIGDIR": str(output / "matplotlib-cache")}
    # Do not silently override target imports with the controller's PYTHONPATH.
    env.pop("PYTHONPATH", None)
    before = snapshot(repo)
    results = []
    compatibility = []

    def run(command, cwd, logfile, *, expected=0):
        with logfile.open("w") as stream:
            completed = subprocess.run([str(x) for x in command], cwd=cwd, env=env,
                                       stdout=stream, stderr=subprocess.STDOUT, timeout=240)
        if completed.returncode != expected:
            tail = logfile.read_text(errors="replace")[-8000:]
            raise RuntimeError(f"exit {completed.returncode} (expected {expected}): {command}\n{tail}")

    try:
        run([sys.executable, "-m", "entrymap", "inspect", "--python", target, "--repo", repo, "--", "apragma"],
            output, output / "inspect.json")
        metadata = json.loads((output / "inspect.json").read_text())
        assert Path(metadata["source"]).is_relative_to(repo)
        for backend in ("make", "ninja"):
            for dialect in ("ngspice", "hspice", "spectre"):
                label = f"{backend}-{dialect}"
                print(f"Validating {label} ...", flush=True)
                scenario = output / label
                scenario.mkdir()
                for traced in (False, True):
                    variant = scenario / ("traced" if traced else "baseline")
                    variant.mkdir()
                    work = variant / "build"
                    work.mkdir()
                    config = {"recipe": str(fixture / "recipe.py"), "library": str(library),
                              "format": dialect, "results": str(variant / "results"), "python": str(target),
                              "tool_python": sys.executable, "repo": str(repo), "traced": traced,
                              "report": str(variant / "recipe-report"), "label": label,
                              "node_source": str(node_source)}
                    config_path = variant / "config.json"
                    config_path.write_text(json.dumps(config))
                    cli_args = ["apragma", "run", "-d", str(fixture / "construct.py"), "-b", backend,
                                "-g", repr({"config_path": str(config_path)})]
                    if traced:
                        command = [sys.executable, "-m", "entrymap", "trace", "--python", target,
                                   "--repo", repo, "--source", fixture, "--cwd", work,
                                   "--label", label + "-generate", "--output", variant / "generate-report", "--", *cli_args]
                    else:
                        command = [target, "-B", "-m", "apragma.core.cli", *cli_args[1:]]
                    run(command, work, variant / "generate.log")
                    if backend == "ninja" and args.ninja_bash_compat:
                        count = ninja_bash_compat(work / "build.ninja")
                        compatibility.append({"scenario": label, "variant": variant.name, "wrapped_rules": count})
                    run([make if backend == "make" else ninja, "size"], work, variant / "recipe.log")
                baseline = json.loads((scenario / "baseline/results/sizing-summary.json").read_text())
                traced_summary = json.loads((scenario / "traced/results/sizing-summary.json").read_text())
                assert baseline == traced_summary, f"tracing changed results: {label}"
                filename = baseline["netlist"]
                assert (scenario / "baseline/results" / filename).read_bytes() == (scenario / "traced/results" / filename).read_bytes()
                generated = read_graph(scenario / "traced/generate-report")
                sized = read_graph(scenario / "traced/recipe-report")
                observed = {n["qualname"] for n in generated["nodes"] if "observed" in n["evidence"]}
                required_backend = "MakeBackend" if backend == "make" else "NinjaBackend"
                assert f"{required_backend}.gen_header" in observed
                other_backend = "NinjaBackend" if backend == "make" else "MakeBackend"
                assert f"{other_backend}.gen_header" not in observed
                assert "BuildOrchestrator.build" in observed
                observed = {n["qualname"] for n in sized["nodes"] if "observed" in n["evidence"]}
                assert {"size_circuit", "Device.evaluate", "CircuitSizingRun.save_netlist"} <= observed
                assert all(g["stages"][0].get("static_root") for g in (generated, sized))
                combined = merge_graphs([generated, sized])
                report = scenario / "combined"
                report.mkdir()
                write_report(combined, report)
                results.append({"scenario": label, "status": "PASS_WITH_NINJA_BASH_COMPAT" if backend == "ninja" and args.ninja_bash_compat else "PASS", **baseline,
                                "report": str(report), "generate_nodes": len(generated["nodes"]), "recipe_nodes": len(sized["nodes"])})
        for name, arguments, expected in (("help", ["apragma", "run", "--help"], 0),
                                           ("invalid", ["apragma", "run", "--unknown-entrymap-test"], 2)):
            run([sys.executable, "-m", "entrymap", "trace", "--runtime-only", "--python", target,
                 "--repo", repo, "--output", output / name, "--label", name, "--", *arguments],
                output, output / (name + ".log"), expected=expected)
    finally:
        after = snapshot(repo)
        unchanged = before == after
        (output / "validation.json").write_text(json.dumps({"scenarios": results, "checkout_unchanged": unchanged,
                                                            "scratch_ninja_compatibility": compatibility,
                                                            "interpreter": str(target)}, indent=2) + "\n")
        if not unchanged:
            changes = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
            raise RuntimeError(f"apragma checkout changed during validation: {changes}")
    assert len(results) == 6
    print(f"PASS: six end-to-end scenarios; baseline/traced netlists and numeric results match; checkout unchanged. "
          f"Ninja scratch compatibility: {bool(compatibility)}.\n{output / 'validation.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
