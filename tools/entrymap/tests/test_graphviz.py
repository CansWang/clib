import shutil
import subprocess
from xml.etree import ElementTree as ET

import pytest

from entrymap import cli
from entrymap import render as rendering
from entrymap.model import read_graph


HAS_DOT = shutil.which("dot") is not None


def sample_projection():
    return {
        "nodes": [
            {"id": "a", "label": "caller", "qualname": "caller", "name": "pkg.caller",
             "file": "/repo/a.py", "line": 1, "module": "pkg", "internal": True},
            {"id": "b", "label": "callee", "qualname": "callee", "name": "pkg.callee",
             "file": "/repo/a.py", "line": 5, "module": "pkg", "internal": True},
            {"id": "c", "label": "external: json (collapsed)", "name": "external: json",
             "module": "External boundaries", "internal": False},
        ],
        "edges": [
            {"source": "a", "target": "b", "kind": "observed", "count": 4},
            {"source": "a", "target": "b", "kind": "inferred-use", "count": 0},
            {"source": "b", "target": "b", "kind": "observed", "count": 3},
            {"source": "a", "target": "c", "kind": "inferred-use", "count": 0},
        ],
        "roots": ["a"], "omitted_nodes": 9, "reachable_raw_nodes": 25,
    }


def test_dot_evidence_styles_counts_clustering_and_limits():
    projection = sample_projection()
    source = rendering.dot(projection)
    assert source == rendering.dot(projection)
    assert "rankdir=LR" in source and "subgraph cluster_" in source
    assert "9 projected nodes omitted" in source
    assert source.count('"a" -> "b"') == 1
    assert '"b" -> "b"' in source
    assert 'tooltip="4 observed calls"' in source
    assert 'label="4 observed calls"' not in source
    assert "constraint=false" in source and "style=dashed" in source
    assert 'fillcolor="#eff6ff"' in source
    assert 'label="4 observed calls"' in rendering.dot(projection, edge_labels=True)
    assert "subgraph cluster_" not in rendering.dot(projection, level="module", rankdir="TB")
    projection["edges"] = [edge for edge in projection["edges"] if edge["kind"] == "inferred-use"]
    assert "constraint=false" not in rendering.dot(projection)
    with pytest.raises(ValueError, match="rankdir"):
        rendering.dot(projection, rankdir='LR; injected')


@pytest.mark.skipif(not HAS_DOT, reason="optional Graphviz is not installed")
def test_dot_svg_literal_labels_cannot_inject_nodes_or_markup():
    projection = sample_projection()
    literal = 'bad\\N"] ; injected [label="<script>&</script>" //'
    projection["nodes"][0]["qualname"] = literal
    projection["nodes"][0]["module"] = 'module"<tag>&'
    source = rendering.dot(projection)
    svg = rendering.graphviz_svg(source)
    xml = ET.fromstring(svg)
    assert xml.tag == "{http://www.w3.org/2000/svg}svg"
    assert "viewBox" in xml.attrib
    nodes = [element for element in xml.iter() if element.attrib.get("class") == "node"]
    assert len(nodes) == 3
    texts = [element.text for element in xml.iter("{http://www.w3.org/2000/svg}text")]
    assert literal in texts
    assert not any(element.tag.endswith("script") for element in xml.iter())
    assert any("4 observed calls" in value for element in xml.iter() for value in element.attrib.values())


@pytest.mark.skipif(not HAS_DOT, reason="optional Graphviz is not installed")
def test_empty_graph_has_renderable_explanation():
    projection = {"nodes": [], "edges": [], "roots": [], "omitted_nodes": 0, "reachable_raw_nodes": 0}
    svg = rendering.graphviz_svg(rendering.dot(projection))
    assert "No resolved entry root" in svg


@pytest.mark.parametrize("suffix,format_args", [("dot", []), ("gv", []), ("txt", ["--format", "dot"])])
def test_cli_dot_formats_and_input_preservation(toy, invoke, suffix, format_args):
    report = toy / "report"
    result = invoke("trace", output=report, command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    before = (report / "graph.json").read_bytes()
    output = toy / f"diagram.{suffix}"
    result = invoke("render", str(report), "--view", "runtime", "--depth", "1", "--max-nodes", "4",
                    *format_args, output=output)
    assert result.returncode == 0, result.stderr
    assert output.read_text().startswith("digraph entrymap")
    assert (report / "graph.json").read_bytes() == before
    assert (report / "functions.dot").is_file() and (report / "modules.dot").is_file()
    assert "Function DOT" in (report / "summary.md").read_text()
    assert not (report / "functions.graphviz.svg").exists()


@pytest.mark.skipif(not HAS_DOT, reason="optional Graphviz is not installed")
def test_cli_svg_auto_format_sidecar_and_stdout(toy, invoke):
    report = toy / "report"
    result = invoke("trace", "--svg", output=report, command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    for stem in ("functions", "modules"):
        assert ET.parse(report / f"{stem}.graphviz.svg").getroot().tag.endswith("svg")
    assert "Function SVG" in (report / "summary.md").read_text()
    output = toy / "diagram.svg"
    result = invoke("render", str(report), "--view", "runtime", "--rankdir", "TB", output=output)
    assert result.returncode == 0, result.stderr
    assert ET.parse(output).getroot().tag.endswith("svg")
    assert "rankdir=TB" in output.with_suffix(".dot").read_text()
    result = invoke("render", str(report), "--format", "svg", "--depth", "0")
    assert result.returncode == 0, result.stderr
    assert ET.fromstring(result.stdout).tag.endswith("svg")


@pytest.mark.parametrize("failure,match", [
    (FileNotFoundError(), "not on PATH"),
    (subprocess.TimeoutExpired("dot", 1), "exceeded"),
    (subprocess.CompletedProcess(["dot"], 1, "", "syntax error"), "syntax error"),
    (subprocess.CompletedProcess(["dot"], 0, "", ""), "no SVG"),
])
def test_graphviz_errors_are_actionable(monkeypatch, failure, match):
    def run(*args, **kwargs):
        assert args[0] == ["dot", "-Tsvg"]
        assert not kwargs.get("shell")
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setattr(rendering.subprocess, "run", run)
    with pytest.raises(RuntimeError, match=match):
        rendering.graphviz_svg("digraph {}")


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_graphviz_rejects_invalid_timeouts(timeout):
    with pytest.raises(ValueError, match="timeout must be positive"):
        rendering.graphviz_svg("digraph {}", timeout=timeout)


def test_svg_failure_keeps_dot_and_report(toy, invoke, monkeypatch):
    report = toy / "report"
    result = invoke("trace", output=report, command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    before = (report / "graph.json").read_bytes()
    def fail(*args, **kwargs):
        raise RuntimeError("Graphviz unavailable for test")
    monkeypatch.setattr(rendering, "graphviz_svg", fail)
    destination = toy / "no-graphviz"
    code = cli.main(["merge", str(report), "--output", str(destination), "--svg"])
    assert code == 2
    assert (destination / "functions.dot").exists()
    assert "Graphviz unavailable" in (destination / "summary.md").read_text()
    assert len(read_graph(destination)["nodes"]) == len(read_graph(report)["nodes"])
    monkeypatch.setattr(cli, "graphviz_svg", fail)
    destination = toy / "failed.svg"
    code = cli.main(["render", str(report), "--output", str(destination)])
    assert code == 2 and not destination.exists()
    assert destination.with_suffix(".dot").exists()
    assert (report / "graph.json").read_bytes() == before


def test_render_refuses_input_overwrite_and_bad_svg_suffix(toy, invoke):
    report = toy / "report"
    result = invoke("trace", output=report, command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    before = (report / "graph.json").read_bytes()
    result = invoke("render", str(report), "--format", "dot", output=report / "graph.json")
    assert result.returncode == 2 and "overwrite the input" in result.stderr
    assert (report / "graph.json").read_bytes() == before
    result = invoke("render", str(report), "--format", "svg", output=toy / "not-svg.dot")
    assert result.returncode == 2 and "must end in .svg" in result.stderr
    result = invoke("render", str(report), "--layout-timeout", "0", output=toy / "invalid.svg")
    assert result.returncode == 2 and "timeout must be positive" in result.stderr
