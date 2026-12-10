import importlib.util
from pathlib import Path

import pytest

from conftest import load


def test_console_import_counts_do_not_pollute_entry(toy, invoke):
    (toy / "toyapp/cli.py").write_text('''def startup_only(): return 1
def entry_only(): return 2
def shared(startup):
    return startup_only() if startup else entry_only()
shared(True)
def main():
    shared(False)
''')
    result = invoke("trace", output=toy / "startup-report", command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    names = {n["qualname"] for n in load(toy / "startup-report")["nodes"] if "observed" in n["evidence"]}
    assert "entry_only" in names and "startup_only" not in names


def test_unwrapped_subprocess_is_not_observed(toy, invoke):
    child = toy / "child.py"
    child.write_text("def child_only(): return 7\nchild_only()\n")
    parent = toy / "parent.py"
    parent.write_text("import subprocess, sys\nsubprocess.run([sys.executable, " + repr(str(child)) + "], check=True)\n")
    result = invoke("trace", "--source", str(child), output=toy / "parent-report", command=[str(parent)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "parent-report")
    assert not any(n["qualname"] == "child_only" and "observed" in n["evidence"] for n in graph["nodes"])
    assert any("Subprocess" in warning for warning in graph["warnings"])


def test_threads_are_declared_outside_collection(toy, invoke):
    script = toy / "threaded.py"
    script.write_text("import threading\ndef thread_only(): return 1\nt=threading.Thread(target=thread_only)\nt.start()\nt.join()\n")
    result = invoke("trace", output=toy / "thread-report", command=[str(script)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "thread-report")
    assert not any(n["qualname"] == "thread_only" and "observed" in n["evidence"] for n in graph["nodes"])
    assert any("Threads were started" in warning for warning in graph["warnings"])


def test_scratch_ninja_compat_preserves_original(tmp_path):
    file = Path(__file__).parents[1] / "integration/apragma_demo.py"
    spec = importlib.util.spec_from_file_location("apragma_demo", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = "rule job\n  command = set -o pipefail && $\n    echo test\n  description = task\n"
    ninja = tmp_path / "build.ninja"
    ninja.write_text(source)
    assert module.ninja_bash_compat(ninja) == 1
    assert ninja.with_name("build.ninja.original").read_text() == source
    assert "command = /bin/bash -c 'set -o pipefail && echo test'" in ninja.read_text()


def test_call_counts_native_callbacks_and_generator_activations(toy, invoke):
    script = toy / "counts.py"
    script.write_text('''def recursive(n):
    return recursive(n - 1) if n else 0
def callback(value): return -value
def gen():
    yield 1
    yield 2
recursive(3)
sorted([1, 2], key=callback)
list(gen())
''')
    result = invoke("trace", "--runtime-only", output=toy / "counts-report", command=[str(script)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "counts-report")
    names = {node["id"]: node["qualname"] for node in graph["nodes"]}
    counts = {(names[e["source"]], names[e["target"]]): e["count"] for e in graph["edges"]}
    assert counts[("recursive", "recursive")] == 3
    assert counts[("builtins.sorted", "callback")] == 2
    assert sum(e["count"] for e in graph["edges"] if names[e["target"]] == "gen") == 3
    assert any("profiler activations" in warning for warning in graph["warnings"])
    assert not any("Unmatched" in warning for warning in graph["warnings"])
    assert graph["stages"][0]["runtime_backend"] == "sys.setprofile"


def test_target_replacing_hook_is_reported(toy, invoke):
    script = toy / "replace-hook.py"
    script.write_text("import sys\nsys.setprofile(None)\ndef not_collected(): pass\nnot_collected()\n")
    result = invoke("trace", "--runtime-only", output=toy / "replaced-report", command=[str(script)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "replaced-report")
    assert any("profile hook" in warning and "incomplete" in warning for warning in graph["warnings"])
    assert not any(n["qualname"] == "not_collected" for n in graph["nodes"])


def test_fork_child_does_not_contaminate_or_overwrite_report(toy, invoke):
    script = toy / "forked.py"
    script.write_text('''import os
def child_only(): pass
def parent_only(): pass
pid = os.fork()
if pid == 0:
    child_only()
    raise SystemExit(0)
os.waitpid(pid, 0)
parent_only()
''')
    result = invoke("trace", "--runtime-only", output=toy / "fork-report", command=[str(script)])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "fork-report")
    names = {n["qualname"] for n in graph["nodes"]}
    assert "parent_only" in names and "child_only" not in names
    assert any("Subprocess" in warning for warning in graph["warnings"])


@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="no separate system interpreter")
def test_worker_can_use_separate_system_python(toy, invoke):
    result = invoke("trace", "--python", "/usr/bin/python3", "--runtime-only",
                    output=toy / "system-python-report", command=["toy-entry"])
    assert result.returncode == 0, result.stderr
    graph = load(toy / "system-python-report")
    assert graph["stages"][0]["interpreter"] == "/usr/bin/python3"
    assert any(n["qualname"] == "main" and "observed" in n["evidence"] for n in graph["nodes"])
