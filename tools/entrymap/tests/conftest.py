from pathlib import Path
import json
import os
import subprocess
import sys

import pytest


@pytest.fixture
def toy(tmp_path):
    package = tmp_path / "toyapp"
    package.mkdir()
    # Inspection must not execute this import-time side effect.
    (package / "__init__.py").write_text("from pathlib import Path\nPath(__file__).with_name('IMPORTED').touch()\n")
    (package / "cli.py").write_text('''import argparse
from functools import wraps

def decorate(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        return fn(*args, **kwargs)
    return wrapped

class Left:
    def same(self):
        return 1

class Right:
    def same(self):
        return 2

@decorate
def fast():
    return Left().same()

def slow():
    return Right().same()

def recurse(n):
    return recurse(n - 1) if n else 0

def callback(fn):
    return fn()

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['fast', 'slow'], default='fast')
    p.add_argument('--text', default='')
    p.add_argument('--exit', type=int, default=0)
    p.add_argument('--fail', action='store_true')
    args = p.parse_args()
    if args.fail:
        raise RuntimeError('intentional test failure')
    recurse(3)
    result = callback(fast if args.mode == 'fast' else slow)
    print(args.text, result)
    return args.exit
''')
    (package / "__main__.py").write_text("from .cli import main\nraise SystemExit(main())\n")
    info = tmp_path / "toyapp-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: toyapp\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[console_scripts]\ntoy-entry = toyapp.cli:main\n")
    return tmp_path


@pytest.fixture
def invoke(toy):
    def run(action, *arguments, command=None, output=None, label=None, repo=None):
        cmd = [sys.executable, "-B", "-m", "entrymap", action]
        if action in {"inspect", "trace", "static"}:
            cmd += ["--python", sys.executable, "--repo", str(repo or toy), "--cwd", str(toy)]
            if label:
                cmd += ["--label", label]
        if output:
            cmd += ["--output", str(output)]
        cmd += list(map(str, arguments))
        if command:
            cmd += ["--", *command]
        env = {**os.environ, "PYTHONPATH": str(toy), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=90)
    return run


def load(path):
    return json.loads((Path(path) / "graph.json").read_text())
