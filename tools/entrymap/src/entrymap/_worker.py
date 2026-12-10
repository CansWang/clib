"""Standalone target-interpreter worker. Keep this file standard-library-only.

Executed by absolute filename: target environments need no entrymap install.
The controller exchanges JSON, not version-dependent or untrusted pickle files.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import signal
import sys
import time
import traceback


def key(code):
    if isinstance(code, str):
        file, name, line = "<native>", code, 0
    else:
        file = code.co_filename
        if not file.startswith("<"):
            file = str(Path(file).resolve())
        name, line = code.co_qualname, code.co_firstlineno
    ident = "r" + hashlib.sha256(f"{file}\0{name}\0{line}".encode()).hexdigest()[:20]
    return ident, file, name, line


class Collector:
    """Thread-local, entry-scoped call aggregation; no values or event log.

    sys.setprofile is thread-specific. CPython 3.13's cProfile monitoring
    backend also collected newly started threads in our isolation regression.
    Timings include tracing overhead and sum activations (including recursion).
    """

    def __init__(self, source):
        self.source = source
        self.nodes, self.edges, self.cache = {}, {}, {}
        self.stack, self.active, self.warnings = [], {}, set()
        self.root, self.root_code, self.done = None, None, False
        self.pid = os.getpid()
        self.callback = self.event
        self.enabled = False

    def enable(self, root_code=None):
        self.old_hook = sys.getprofile()
        if self.old_hook is not None:
            raise RuntimeError("another sys.setprofile hook is active; run without the other profiler")
        self.root_code = root_code
        self.enabled = True
        sys.setprofile(self.callback)

    def record(self, code):
        if code not in self.cache:
            ident, file, name, line = key(code)
            self.cache[code] = ident
            self.nodes.setdefault(ident, {"id": ident, "file": file, "qualname": name,
                "line": line, "calls": 0, "recursive_calls": 0,
                "total_seconds": 0.0, "self_seconds": 0.0})
            if not isinstance(code, str) and code.co_flags & (0x20 | 0x80 | 0x200):
                self.warnings.add("Generator/coroutine counts are profiler activations, not logical invocations; async task causality is not collected.")
            if name == "Thread.start" and file.endswith("threading.py"):
                self.warnings.add("Threads were started: only this process's main thread is profiled.")
            if name in ("Popen.__init__", "fork", "posix.fork"):
                self.warnings.add("Subprocess activity observed: child Python code requires a separate explicit trace wrapper.")
        return self.cache[code]

    @staticmethod
    def native_name(function):
        # Never repr a bound receiver or keep a reference to its data.
        module = getattr(function, "__module__", None)
        name = getattr(function, "__qualname__", getattr(function, "__name__", "<native>"))
        if not module:
            receiver = getattr(function, "__self__", None)
            module = type(receiver).__module__ if receiver is not None else "native"
        return f"{module}.{name}"

    def finish(self, now):
        ident, marker, started, children, edge = self.stack.pop()
        duration = max(0.0, now - started)
        self.nodes[ident]["total_seconds"] += duration
        self.nodes[ident]["self_seconds"] += max(0.0, duration - children)
        self.active[ident] -= 1
        if edge is not None:
            edge["total_seconds"] += duration
        if self.stack:
            self.stack[-1][3] += duration
        else:
            self.done = True

    def event(self, frame, event, arg):
        if self.done or os.getpid() != self.pid:
            return
        if self.root is None:
            if event != "call":
                return
            code = frame.f_code
            if self.root_code is not None:
                if code is not self.root_code:
                    return
            elif code.co_name != "<module>" or str(Path(code.co_filename).resolve()) != self.source:
                return
            self.root = self.record(code)
        now = time.perf_counter()
        if event == "call":
            code, marker = frame.f_code, ("py", id(frame))
        elif event == "c_call":
            code = self.native_name(arg)
            marker = ("c", id(frame), code)
        elif event in ("return", "c_return", "c_exception"):
            marker = (("py", id(frame)) if event == "return" else
                      ("c", id(frame), self.native_name(arg)))
            if self.stack and self.stack[-1][1] == marker:
                self.finish(now)
            else:
                self.warnings.add("Unmatched profile return; some timing/stack information may be incomplete.")
            return
        else:
            return
        ident = self.record(code)
        recursive = int(self.active.get(ident, 0) > 0)
        self.active[ident] = self.active.get(ident, 0) + 1
        self.nodes[ident]["calls"] += 1
        self.nodes[ident]["recursive_calls"] += recursive
        edge = None
        if self.stack:
            pair = self.stack[-1][0], ident
            edge = self.edges.setdefault(pair, {"source": pair[0], "target": ident,
                "kind": "observed", "count": 0, "recursive_calls": 0, "total_seconds": 0.0})
            edge["count"] += 1
            edge["recursive_calls"] += recursive
        self.stack.append([ident, marker, now, 0.0, edge])

    def disable(self):
        if not self.enabled:
            return
        changed = sys.getprofile() is not self.callback
        sys.setprofile(self.old_hook)
        self.enabled = False
        if changed:
            self.warnings.add("Target replaced or disabled the profile hook; runtime evidence is incomplete.")
        now = time.perf_counter()
        while self.stack:
            self.finish(now)


def module_file(name):
    """Find nested module origins without importing parent packages."""
    parts = name.split(".")
    spec = importlib.util.find_spec(parts[0])
    for i in range(1, len(parts)):
        if spec is None or not spec.submodule_search_locations:
            return None
        spec = importlib.machinery.PathFinder.find_spec(
            ".".join(parts[:i + 1]), spec.submodule_search_locations)
    if spec and spec.origin and spec.origin not in ("built-in", "frozen"):
        return str(Path(spec.origin).resolve())
    return None


def resolve(config):
    command = list(config["command"])
    if not command:
        raise ValueError("a target command is required after --")
    # Mirror the target's initial import path, not the worker's package directory.
    sys.path[0] = str(Path(sys.executable).parent)
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(command[0]).name):
        if "/" in command[0] and Path(command[0]).absolute() != Path(sys.executable).absolute():
            raise ValueError("explicit Python command differs from --python")
        command.pop(0)
    if not command:
        raise ValueError("interactive Python is not a supported entry point")
    distribution = None
    entry = None
    if command[0] == "-m":
        if len(command) < 2:
            raise ValueError("-m requires a module name")
        kind, module = "module", command[1]
        sys.path[0] = os.getcwd()
        origin = module_file(module)
        if origin and Path(origin).name == "__init__.py":
            module += ".__main__"
            origin = module_file(module)
        target, args, callable_name = module, command[2:], "<module>"
    elif command[0].endswith(".py"):
        kind, target, args = "script", str(Path(command[0]).resolve()), command[1:]
        if not Path(target).is_file():
            raise ValueError(f"Python script not found: {target}")
        origin, module, callable_name = target, Path(target).stem, "<module>"
    else:
        name = Path(command[0]).name
        candidates = list(importlib.metadata.entry_points(group="console_scripts", name=name))
        if len(candidates) != 1:
            raise ValueError(f"expected one installed console entry '{name}' in {sys.executable}; found {len(candidates)}")
        if "/" in command[0] and Path(command[0]).absolute() != Path(sys.executable).parent / name:
            raise ValueError("console script path differs from the selected interpreter's bin directory; use its command name")
        entry = candidates[0]
        kind, target, args = "console", name, command[1:]
        module, callable_name = entry.module, entry.attr
        if not callable_name:
            raise ValueError("console entry has no callable")
        origin = module_file(module)
        distribution = {"name": entry.dist.name, "version": entry.dist.version}
    if origin is None:
        raise ValueError(f"cannot resolve Python source for {target} without importing target code")
    roots = [Path(config["repo"]).resolve(), *(Path(p).resolve() for p in config["sources"])]
    if not any(Path(origin).is_relative_to(root) for root in roots):
        raise ValueError(f"source mismatch: {target} resolves to {origin}, outside --repo and --source roots")
    metadata = {"interpreter": sys.executable, "python_version": sys.version.split()[0],
                "kind": kind, "target": target, "module": module,
                "callable": callable_name, "source": origin,
                "distribution": distribution, "cwd": os.getcwd()}
    return metadata, entry, args


def write_result(path, result):
    dest = Path(path)
    temp = dest.with_suffix(".partial")
    temp.write_text(json.dumps(result, sort_keys=True, allow_nan=False))
    temp.replace(dest)


def trace(config, metadata, entry, args):
    profiler = Collector(metadata["source"])
    root_code = None
    exit_code, state, error = 0, "complete", None
    started = time.perf_counter()

    def terminated(signum, frame):
        raise KeyboardInterrupt(f"signal {signum}")

    old_term = signal.signal(signal.SIGTERM, terminated)
    try:
        if metadata["kind"] == "console":
            sys.argv = [str(Path(sys.executable).parent / metadata["target"]), *args]
            target = entry.load()
            root_code = getattr(target, "__code__", getattr(getattr(target, "__call__", None), "__code__", None))
            # Console entry = callable invocation. Exclude earlier imports so
            # their aggregated helper counts cannot contaminate this entry.
            profiler.enable(root_code)
            raise SystemExit(target())
        profiler.enable()
        if metadata["kind"] == "script":
            sys.argv = [metadata["target"], *args]
            sys.path[0] = str(Path(metadata["target"]).parent)
            runpy.run_path(metadata["target"], run_name="__main__")
        else:
            sys.argv = [metadata["source"], *args]
            sys.path[0] = os.getcwd()
            runpy.run_module(metadata["target"], run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        if exc.code is None:
            exit_code = 0
        elif isinstance(exc.code, int):
            exit_code = exc.code & 255
        else:
            print(exc.code, file=sys.stderr)
            exit_code = 1
    except KeyboardInterrupt as exc:
        exit_code, state, error = 130, "interrupted", str(exc) or "KeyboardInterrupt"
    except BaseException as exc:
        exit_code, state, error = 1, "target_error", f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        profiler.disable()
        signal.signal(signal.SIGTERM, old_term)
    nodes, edges, warnings = profiler.nodes, list(profiler.edges.values()), list(profiler.warnings)
    root = profiler.root
    if root is None:
        warnings.append("Entry root was not observed (for example, loading the entry point failed).")
    return {"metadata": {**metadata, "runtime_backend": "sys.setprofile"}, "nodes": list(nodes.values()), "edges": edges,
            "root": root, "exit_code": exit_code, "state": state, "error": error,
            "elapsed_seconds": time.perf_counter() - started,
            "warnings": sorted(set(warnings))}


def main():
    worker_pid = os.getpid()
    config = json.loads(Path(sys.argv[1]).read_text())
    os.chdir(config["cwd"])
    try:
        metadata, entry, args = resolve(config)
        result = {"metadata": metadata} if config["operation"] == "inspect" else trace(config, metadata, entry, args)
    except BaseException as exc:
        result = {"resolution_error": f"{type(exc).__name__}: {exc}", "exit_code": 2}
    # A target using fork must not let its unwrapped child overwrite our report.
    if os.getpid() == worker_pid:
        write_result(config["result"], result)
    return result.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
