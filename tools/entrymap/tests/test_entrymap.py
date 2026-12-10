import json
from pathlib import Path
import subprocess
import sys

import pytest

from entrymap.analysis import merge_graphs
from entrymap.cli import redact
from entrymap.model import read_graph
from entrymap.render import mermaid, project

from conftest import load


def observed_names(graph):
    return {n["qualname"] for n in graph["nodes"] if n["internal"] and "observed" in n["evidence"]}


def test_inspection_does_not_import(toy, invoke):
    result = invoke("inspect", command=["toy-entry", "--fail"])
    assert result.returncode == 0, result.stderr
    metadata = json.loads(result.stdout)
    assert metadata["module"] == "toyapp.cli"
    assert metadata["distribution"]["name"] == "toyapp"
    assert not (toy / "toyapp/IMPORTED").exists()


def test_runtime_options_and_static_alternatives(toy, invoke):
    graphs = []
    for mode in ("fast", "slow"):
        output = toy / mode
        result = invoke("trace", output=output, label=mode, command=["toy-entry", "--mode", mode, "--text", "argument with spaces"])
        assert result.returncode == 0, result.stderr
        assert "argument with spaces" in result.stdout
        graph = read_graph(output)
        names = observed_names(graph)
        assert mode in names
        assert ({"fast", "slow"} - {mode}).isdisjoint(names)
        assert "Left.same" in names if mode == "fast" else "Right.same" in names
        assert {"main", "callback", "recurse"} <= names
        static_names = {n["qualname"] for n in graph["nodes"] if "inferred-use" in n["evidence"]}
        assert {"fast", "slow", "main"} <= static_names
        assert graph["stages"][0]["static_root"]
        assert any(e["source"] == e["target"] and e["kind"] == "observed" for e in graph["edges"])
        assert (output / "functions.mmd").read_text().startswith("flowchart TD")
        graphs.append(graph)
    combined = merge_graphs(graphs)
    assert len(combined["stages"]) == 2
    assert {e["stage"] for e in combined["edges"]} == {"fast", "slow"}
    with pytest.raises(ValueError, match="duplicate stage"):
        merge_graphs([graphs[0], graphs[0]])


@pytest.mark.parametrize("command", [["python", "-m", "toyapp"], ["-m", "toyapp.cli"]])
def test_module_launcher(toy, invoke, command):
    result = invoke("trace", "--runtime-only", output=toy / "module-report", command=command)
    assert result.returncode == 0, result.stderr
    assert load(toy / "module-report")["stages"][0]["runtime_root"]


def test_script_path_argv_and_cwd(toy, invoke):
    script = toy / "a script.py"
    script.write_text("import os, sys\nprint(os.getcwd())\nprint(repr(sys.argv))\ndef f(): return 7\nf()\n")
    result = invoke("trace", output=toy / "script-report", command=[str(script), "a b", "--not-a-tool-option"])
    assert result.returncode == 0, result.stderr
    assert str(toy) in result.stdout and "a b" in result.stdout and "--not-a-tool-option" in result.stdout
    assert "f" in observed_names(load(toy / "script-report"))


@pytest.mark.parametrize("arguments,expected,state", [(["--exit", "7"], 7, "complete"), (["--fail"], 1, "target_error"), (["--unknown"], 2, "complete")])
def test_exit_and_exception_reports(toy, invoke, arguments, expected, state):
    output = toy / "failed"
    result = invoke("trace", "--runtime-only", output=output, command=["toy-entry", *arguments])
    assert result.returncode == expected, result.stderr
    stage = load(output)["stages"][0]
    assert stage["exit_code"] == expected and stage["state"] == state


def test_static_does_not_invoke_or_import(toy, invoke):
    output = toy / "static-report"
    result = invoke("static", output=output, command=["toy-entry", "--fail"])
    assert result.returncode == 0, result.stderr
    graph = load(output)
    assert not (toy / "toyapp/IMPORTED").exists()
    assert all(e["kind"] == "inferred-use" for e in graph["edges"])
    assert graph["stages"][0]["runtime_root"] is None


def test_mismatch_prevents_execution(toy, invoke):
    other = toy / "other-checkout"
    other.mkdir()
    result = invoke("trace", repo=other, output=toy / "mismatch", command=["toy-entry"])
    assert result.returncode == 2
    assert "source mismatch" in result.stderr
    assert not (toy / "toyapp/IMPORTED").exists()
    assert not (toy / "mismatch").exists()


def test_projection_limits_stability_and_stage(toy, invoke):
    output = toy / "report"
    result = invoke("trace", output=output, command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    graph = load(output)
    small = project(graph, depth=0, max_nodes=1)
    assert len(small["nodes"]) == 1 and small["omitted_nodes"] > 0
    assert mermaid(project(graph)) == mermaid(project(graph))
    for level in ("module", "function"):
        text = mermaid(project(graph, level=level), level=level)
        assert "inferred use" in text
    rendered = invoke("render", str(output), "--root", "toyapp.cli.main", "--view", "runtime")
    assert rendered.returncode == 0, rendered.stderr
    assert "flowchart TD" in rendered.stdout
    with pytest.raises(ValueError, match="stage not found"):
        project(graph, stage="absent")


def test_mermaid_escapes_labels():
    data = {"nodes": [{"id": "safe", "label": 'bad\"] --> injected["<tag>&', "module": 'a"b', "internal": True}],
            "edges": [], "omitted_nodes": 0, "reachable_raw_nodes": 1}
    text = mermaid(data)
    assert "&quot;" in text and "&lt;tag&gt;" in text
    assert 'bad"]' not in text


def test_generated_sources_and_partial_static(toy, invoke):
    generated = toy / "generated"
    generated.mkdir()
    (generated / "broken.py").write_text("def bad(:\n")
    script = generated / "good.py"
    script.write_text("def generated_function(): return 4\ngenerated_function()\n")
    result = invoke("trace", "--source", str(generated), output=toy / "generated-report", command=[str(script)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "generated-report")
    assert "generated_function" in observed_names(graph)
    assert any("Static input skipped" in w for w in graph["warnings"])


def test_timeout_and_abrupt_exit(toy, invoke):
    sleep = toy / "sleep.py"
    sleep.write_text("import time\ndef wait(): time.sleep(30)\nwait()\n")
    result = invoke("trace", "--runtime-only", "--timeout", "1", output=toy / "timeout", command=[str(sleep)])
    assert result.returncode == 124, result.stderr
    assert load(toy / "timeout")["stages"][0]["state"] == "timeout"
    abrupt = toy / "abrupt.py"
    abrupt.write_text("import os\nos._exit(9)\n")
    result = invoke("trace", "--runtime-only", output=toy / "abrupt", command=[str(abrupt)])
    assert result.returncode == 2
    assert json.loads((toy / "abrupt/failure.json").read_text())["state"] == "incomplete"


def test_no_overwrite(toy, invoke):
    output = toy / "existing"
    output.mkdir()
    (output / "valuable.txt").write_text("keep")
    result = invoke("trace", output=output, command=["toy-entry"])
    assert result.returncode == 2 and "refusing to overwrite" in result.stderr
    assert (output / "valuable.txt").read_text() == "keep"
    assert not (toy / "toyapp/IMPORTED").exists()


def test_redaction():
    assert redact(["--api-key=abc", "--token", "secret", "--mode", "x"]) == ["--api-key=[REDACTED]", "--token", "[REDACTED]", "--mode", "x"]


def test_installer_ownership_and_recoverable_uninstall(tmp_path):
    installer = Path(__file__).parents[1] / "install.py"
    prefix = tmp_path / ".local/share/clib-entrymap"
    prefix.mkdir(parents=True)
    command = [sys.executable, str(installer), "--home", str(tmp_path), "--uninstall"]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode != 0 and "unmanaged" in result.stderr
    (prefix / "installation.json").write_text('{"owner":"clib-entrymap"}')
    (prefix / "saved.txt").write_text("recoverable")
    link = tmp_path / ".local/bin/entrymap"
    link.parent.mkdir(parents=True)
    link.symlink_to(prefix / "venv/bin/entrymap")
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not link.is_symlink()
    retired = list(prefix.parent.glob("clib-entrymap.removed-*"))
    assert len(retired) == 1 and (retired[0] / "saved.txt").read_text() == "recoverable"
