# entrymap

Map a **specific Python CLI invocation** to its observed function calls and
statically inferred source relationships. Reports are local JSON, Mermaid,
Graphviz DOT, optional SVG, and Markdown. This is an architecture/exploration
tool, not a proof that every possible call has been found or that unobserved
code can be deleted.

## Install from clib

Requires Linux, Python 3.12+, and `venv`/`pip`. Internet access is needed to
install dependencies. No sudo, shell startup edits, or target-environment
package installation is needed.

```bash
cd ~/clib
make install-entrymap PYTHON=/home/canswang/miniconda3/envs/new_spice/bin/python
~/.local/bin/entrymap --version
```

Alternatively, activate a suitable interpreter first. On this machine the
existing `conda_ap` alias changes to `~/apragma` and activates `new_spice`:

```bash
conda_ap
cd ~/clib
make install-entrymap PYTHON="$CONDA_PREFIX/bin/python"
```

The installer creates `~/.local/share/clib-entrymap/venv`, installs this package
editably, and links `~/.local/bin/entrymap` to its console entry. Keep this clib
checkout in place; edits take effect without reinstalling. Rerun installation
after dependency changes. Use the absolute command if `~/.local/bin` is not
already on your PATH. Existing clib shortcut commands/targets are independent.

The tool's interpreter runs static analysis and rendering. The interpreter
selected with `--python` runs the target and a standard-library-only worker;
**entrymap is not installed into that target environment**. Pyan3 is pinned to
2.8.1; pytest to 9.0.2. Neither apragma nor its dependencies are upgraded.
DOT export needs no additional package. SVG conversion uses the optional system
Graphviz `dot` executable (already installed on this machine); it does not add a
Python dependency. On another Ubuntu installation, install the `graphviz` system
package if SVG conversion is needed.

## Start with inspection

Resolve the entry from the selected interpreter's installed console metadata
and check that its source belongs to the intended checkout:

```bash
entrymap inspect \
  --python ~/miniconda3/envs/new_spice/bin/python \
  --repo ~/apragma \
  -- apragma run --help
```

This prints interpreter/version, distribution/version, module/callable, source,
and working directory. A source outside `--repo` and any explicit `--source`
roots is rejected before invoking the entry. This catches accidentally tracing
another installed checkout. `inspect` and `static` do not import or invoke the
target entry; normal interpreter startup/site hooks still apply.

## Trace an invocation

```bash
entrymap trace \
  --python ~/miniconda3/envs/new_spice/bin/python \
  --repo ~/apragma --cwd ~/apragma \
  --label help --output ~/entrymap-apragma_tmp/manual-help \
  -- apragma run --help
```

Put tool options **before `--`** and target arguments after it. Report directories
must be new or empty: reuse a different output name for each run. Target stdout,
stderr, arguments, working directory, and ordinary exit codes are preserved.
Options select real branches only when the target is executed.

Supported target forms (all use the interpreter selected by `--python`):

```text
-- installed-console-command arg1 --option value
-- /absolute/path/to/script.py arg1
-- python -m package.module arg1
-- -m package.module arg1
```

These are Python entries, not arbitrary shell commands: pipes, redirection,
`python -c`, interpreter flags, shell aliases, native executables, and ambiguous
console entries are not supported. Quote shell arguments normally; no shell
command string is evaluated by entrymap.

Useful trace options:

- `--runtime-only`: omit the default static overlay.
- `--source PATH`: add a source file/directory, repeatable; useful for recipes,
  generated Python, or a second local package. These paths are considered internal.
- `--timeout SECONDS`: bound each target-worker execution, not the static index.
  On timeout the process group receives SIGTERM, then SIGKILL after five seconds
  if necessary. A recovered partial trace returns 124; Ctrl-C returns 130.
- `--label NAME`: identify this stage when merging reports.
- `--svg`: also convert the report's DOT diagrams to SVG. Available on `trace`,
  `static`, and `merge`; requires Graphviz. JSON, Mermaid, and DOT are retained
  if conversion fails; the command returns 2 if the target otherwise succeeded.

`trace` **executes the target with its real side effects**. It is not a sandbox
or dry run. Use scratch outputs and safe inputs; targets can write files, launch
subprocesses, contact services, or change data. Startup imports can also have
side effects even though console import-time calls are excluded from the graph.
Use `inspect`/`static` when execution is inappropriate.

Ordinary exceptions retain a report and return 1. An abrupt native crash,
`os._exit`, or forced termination may leave only `failure.json` and return 2;
no call data is invented. A static-backend failure retains runtime evidence and
returns 2 if the target succeeded. Always inspect warnings, even after exit 0.

## Static-only, focused views, and multiple stages

Static analysis indexes the entry's package (or the one script), plus `--source`
paths. It does not scan every unrelated file in the repository. It represents
inferred *uses*, which can include references that are not function calls, and
cannot determine which CLI branch an option takes.

```bash
entrymap static \
  --python ~/miniconda3/envs/new_spice/bin/python --repo ~/apragma \
  --output ~/entrymap-apragma_tmp/static-run -- apragma run

entrymap render ~/entrymap-apragma_tmp/manual-help/graph.json \
  --view runtime --level function --depth 5 --max-nodes 100

entrymap render ~/entrymap-apragma_tmp/manual-help \
  --root apragma.core.cli.main --view combined --level module
```

`render` reads existing evidence without running target code. It accepts a report
directory or `graph.json`, writes a diagram to stdout (or `--output FILE`), and
prints the omitted-node count to stderr. `--view` is `runtime`, `static`, or
`combined`; `--root` accepts a fully qualified symbol or node ID; `--stage`
selects one recorded stage. An ambiguous symbol requires its node ID.

### Graphviz DOT and zoomable SVG

All new reports include `functions.dot` and `modules.dot` alongside Mermaid.
To export an existing report using Graphviz's layout:

```bash
entrymap render /path/to/report --view runtime --level module \
  --format dot --output calls.dot
dot -Tsvg calls.dot -o calls.svg
```

Or generate both files with one command:

```bash
entrymap render /path/to/report --view runtime --level function \
  --depth 3 --max-nodes 80 --output calls.svg
```

`.svg` selects SVG conversion and retains `calls.dot` beside `calls.svg`.
`.dot`/`.gv` select DOT; otherwise output defaults to Mermaid. Use
`--format mermaid|dot|svg` to choose explicitly, including for stdout. SVG file
outputs must end in `.svg`; existing explicitly selected output/sidecar files
can be replaced, but overwriting the input graph is refused. Conversion runs
locally via [`dot -Tsvg`](https://graphviz.org/docs/outputs/svg/), with a default
30-second limit. Set `--layout-timeout SECONDS` for a larger layout. If it fails,
the DOT sidecar remains available and no partial SVG is written.

Open the **standalone SVG** in a browser or image viewer, not just an embedded
Markdown preview. Use the viewer's zoom controls (in a browser, Ctrl++/Ctrl+-)
and scroll to explore; vector text and lines stay sharp. SVG is a static vector
diagram, not an expandable graph application. Mermaid-rendered SVG is also
zoomable; DOT supplies an alternative layout, not more underlying call evidence.

For less visual crowding:

- Begin with `--view runtime --level module`, then inspect a selected function.
- Select `--stage NAME` from a merged report to avoid mixing execution stages.
- Use `--root package.module.function`, `--depth`, and `--max-nodes` to focus.
- DOT/SVG defaults to left-to-right flow (`--rankdir LR`); choose `TB` for
  top-to-bottom, or `RL`/`BT` to reverse the direction.
- Counts and inferred-use descriptions are in hover tooltips instead of visible
  edge labels. Use `--edge-labels` to display them explicitly. Function nodes
  are grouped by module, and entry roots have blue borders. Dashed static edges
  do not constrain the runtime layout when observed edges are present; they
  still remain visible. These styles do not alter the saved graph.

`trace --svg`, `static --svg`, and `merge --svg` create
`functions.graphviz.svg` and `modules.graphviz.svg`, with links from the summary.
The names intentionally differ from the Mermaid checker's `functions.svg` and
`modules.svg`. DOT is always exported; invoking Graphviz is opt-in so collection
still works on machines without it. `render` converts old reports without
rerunning apragma or changing their graph JSON.

### Separate execution stages

Build-generation and recipe execution are separate processes. Trace both
explicitly with distinct labels, then merge:

```bash
entrymap merge /path/to/generate-report /path/to/recipe-report \
  --output ~/entrymap-apragma_tmp/merged-run
entrymap render ~/entrymap-apragma_tmp/merged-run --stage recipe --view runtime
```

The merge keeps separate roots and per-stage edge counts; it does not invent a
Python call from Make/Ninja into another process. Reports must share a primary
repository and unique stage labels. Conflicting recorded source hashes are
rejected. See [construct.py](integration/construct.py) for an explicit generated
recipe wrapper. No global `sitecustomize`, `.pth` file, inherited profiling
environment variable, or automatic descendant instrumentation is installed.

## Read the reports correctly

Each successful collection produces:

| File | Contents |
| --- | --- |
| `graph.json` | Versioned schema 1.0; entry-reachable symbols, observed/inferred edges, stages, source hashes, repository state, warnings |
| `functions.mmd` | Function view, grouped by module |
| `modules.mmd` | Module-level view |
| `functions.dot`, `modules.dot` | Graphviz versions of the same bounded views |
| `functions.graphviz.svg`, `modules.graphviz.svg` | Zoomable Graphviz SVGs, when `--svg` is requested |
| `summary.md` | Entry details, limitations, warnings, and embedded module diagram |

Solid arrows show observed calls with counts (hover text by default in DOT/SVG). Dashed arrows show heuristic
inferred uses. If a displayed pair has both, the diagram shows its observed
arrow; JSON retains both evidence kinds. Default diagrams have depth 3 and a
200-node cap, with explicit omitted counts. JSON is **not diagram-truncated**,
but it intentionally contains entry-reachable evidence, not a whole-repo index.

External Python/native functions remain in JSON but are collapsed into boundary
nodes in diagrams; external-to-external interiors are omitted. Collapsed nodes
are aggregates, not single functions or exact sequences. Module grouping and
merged-stage graphs are summaries of relationships, not chronological traces.
Node IDs are stable hashes of absolute source path, qualified name, and line;
moving a checkout changes IDs. Source hashes and Git commit/dirty status help
identify which code was examined.

Runtime collection uses thread-local
[`sys.setprofile`](https://docs.python.org/3.13/library/sys.html#sys.setprofile)
instead of cProfile: our Python 3.13 regression found that cProfile also captured
new threads, violating this tool's main-thread scope. Calls are aggregated
online, with an entry-scoped stack; native callbacks and recursion are retained.
Edge timings sum activation durations and include tracing overhead. They are
diagnostic wall times, **not reliable performance benchmarks**.

Important limitations:

- Only the selected process's main thread is collected. Spawned threads and
  unwrapped children are not traced; direct fork children cannot overwrite the
  parent's report. Console tracing starts at the resolved callable; script/module
  tracing starts at the selected module body. Interpreter shutdown is excluded.
- An observed graph covers only the exercised input/options. Missing edges do
  not mean unreachable or dead code. Try several representative commands and
  keep their stage labels; pair findings with tests and module ownership rules.
- Generator/coroutine counts are activations/resumptions, not logical invocation
  counts. There is no async-task causality, native-internal call graph, or
  cross-process stack. Dynamic imports, descriptors, generated code, and
  decorators can limit static resolution.
- Static analysis uses separately installed
  [Pyan3 2.8.1](https://pypi.org/project/pyan3/2.8.1/) (GPL-2.0-or-later), not
  vendored code. Unresolved/external uses are counted in warnings, not given
  guessed targets. Some references are missed and some inferred uses are not calls.
- Symbol-level aggregation merges executions of the same source symbol;
  same-line lambdas/dynamic redefinitions with identical source identities can
  also merge. This is not an object-instance or call-site graph.
- Do not combine with another `sys.setprofile` profiler. Replacing/disabling
  the hook inside the target produces an explicit incomplete-evidence warning.
- Reports contain local paths, symbol names, commands, and exception messages.
  No locals, argument values from frames, return values, or environment dump are
  collected. Common credential flags are redacted from recorded commands only;
  positional/custom secrets, target output, and exception text are **not**
  guaranteed redacted. Review reports before sharing.

## Test with apragma

```bash
cd ~/clib
make test-entrymap
make validate-entrymap-apragma APRAGMA_DEMO_FLAGS=--ninja-bash-compat
```

The matrix uses the `new_spice` interpreter behind this machine's `conda_ap`
alias. Override `APRAGMA_PYTHON`, `APRAGMA_REPO`, or supply additional options
through `APRAGMA_DEMO_FLAGS`; the script also accepts `--ninja /path/to/ninja`.
Every run creates a fresh directory under `~/entrymap-apragma_tmp/`.

The six scenarios are **Make/Ninja × ngspice/HSPICE/Spectre**. They use one small
NMOS mirror and synthetic LUTs, not six different circuits. Each scenario:

1. Runs the real `apragma run` CLI to generate build rules.
2. Runs the generated `size` target, whose recipe calls `size_circuit()` and
   `CircuitSizingRun.save_netlist()` in a separately traced Python process.
3. Compares traced/untraced sizing-data hashes and byte-identical saved netlists.
4. Checks the selected backend and sizing/export functions were actually observed,
   and produces separate plus merged reports.

The matrix also checks help and invalid-option exit behavior. It copies the
required leaf template/sizing script into scratch storage because apragma
generates Python beside loaded templates; before/after hashes guard the real
checkout and leaf library. Production LUTs, internet example corpora, simulator
installations, and the existing `apragma-arch` browser are not changed. These
checks validate tracing transparency, **not electrical correctness or simulator
syntax**.

**Existing Ninja issue:** the current apragma backend emits Bash syntax
(`set -o pipefail`, `[[ ... ]]`) in commands that Ninja runs using `/bin/sh`.
Strict validation (omit `APRAGMA_DEMO_FLAGS`) exposes that failure on Ubuntu's
dash. The explicit `--ninja-bash-compat` option wraps only generated scratch
rules in `/bin/bash -c`, for both baseline and traced runs; it preserves each
`build.ninja.original` and records `PASS_WITH_NINJA_BASH_COMPAT` plus rule counts
in `validation.json`. It does **not** fix or edit apragma itself.

### Verify Mermaid rendering

Mermaid generation has no Node/browser dependency. For an actual parse/render
check, install the pinned renderer separately in artifact storage:

```bash
PUPPETEER_SKIP_DOWNLOAD=1 npm install \
  --prefix ~/entrymap-apragma_tmp/mermaid-tools \
  --no-audit --no-fund --save-exact @mermaid-js/mermaid-cli@11.12.0

~/.local/share/clib-entrymap/venv/bin/python \
  ~/clib/tools/entrymap/integration/check_mermaid.py \
  ~/entrymap-apragma_tmp/run-REPLACE-WITH-YOUR-RUN \
  --mmdc ~/entrymap-apragma_tmp/mermaid-tools/node_modules/.bin/mmdc
```

This renders every `.mmd` to adjacent `.svg` files (40 for a complete matrix).
The supplied Puppeteer config uses `/usr/bin/google-chrome` with `--no-sandbox`
for this local headless validation environment. Use it only for trusted local
diagrams. Supply `--puppeteer-config FILE` to use another browser or an enabled
browser sandbox. `--jobs` controls concurrent renders (default 2).

## Uninstall / recover

```bash
cd ~/clib
make uninstall-entrymap
```

Only the owned command link is removed. The owned tool installation is renamed
to `~/.local/share/clib-entrymap.removed-TIMESTAMP` for recovery; reports and
target environments remain untouched. To restore, move that exact directory
back to `clib-entrymap` when the destination is absent, then rerun the installer
to restore the command. Unmanaged commands/prefixes are refused. No recursive
deletion or shell-profile cleanup is performed.
