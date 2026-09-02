#!/usr/bin/env python3
"""Install clib's my-action shortcuts for Ubuntu GNOME."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BEGIN = "# BEGIN_MY_ACTION_SHORTCUTS"
END = "# END_MY_ACTION_SHORTCUTS"
CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
WM_SCHEMA = "org.gnome.desktop.wm.keybindings"
MUTTER_SCHEMA = "org.gnome.mutter"
WM_PREF_SCHEMA = "org.gnome.desktop.wm.preferences"
CUSTOM_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
MANAGED_PREFIX = "clib:"


@dataclass(frozen=True)
class Shortcut:
    kind: str
    key: str
    action: str
    label: str
    command: str = ""
    workspace: int | None = None


class Runner:
    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run

    def info(self, message: str) -> None:
        print(message)

    def run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.info("+ " + " ".join(args))
        if self.dry_run:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def parse_range(text: str) -> list[int]:
    if ".." in text:
        start, end = text.split("..", 1)
        return list(range(int(start), int(end) + 1))
    return [int(text)]


def substitute(text: str, *, my_action: Path, my_shortcuts: Path, n: int | None) -> str:
    result = text.replace("{my_action}", str(my_action))
    result = result.replace("{my_shortcuts}", str(my_shortcuts))
    if n is not None:
        result = result.replace("{n}", str(n))
    return result


def read_metadata(action_file: Path) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    in_block = False
    for raw_line in action_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line == BEGIN:
            in_block = True
            continue
        if line == END:
            return records
        if not in_block:
            continue
        if not line.startswith("#"):
            continue
        payload = line[1:].strip()
        if not payload:
            continue
        try:
            records.append(json.loads(payload))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{action_file}: invalid shortcut metadata: {exc}") from exc
    raise SystemExit(f"{action_file}: missing {BEGIN}/{END} metadata block")


def expand_shortcuts(action_file: Path, runtime_action_file: Path | None = None) -> list[Shortcut]:
    records = read_metadata(action_file)
    my_action = runtime_action_file or action_file
    my_shortcuts = action_file.with_name("my-shortcuts")
    if runtime_action_file is not None:
        my_shortcuts = runtime_action_file.with_name("my-shortcuts")
    shortcuts: list[Shortcut] = []

    for record in records:
        kind = str(record.get("type", ""))
        workspace_text = str(record.get("workspace", ""))
        workspace_values: list[int | None] = parse_range(workspace_text) if workspace_text else [None]

        for n in workspace_values:
            key = substitute(str(record.get("key", "")), my_action=my_action, my_shortcuts=my_shortcuts, n=n)
            action = substitute(str(record.get("action", "")), my_action=my_action, my_shortcuts=my_shortcuts, n=n)
            label = substitute(str(record.get("label", action)), my_action=my_action, my_shortcuts=my_shortcuts, n=n)
            command = substitute(str(record.get("command", "")), my_action=my_action, my_shortcuts=my_shortcuts, n=n)
            shortcut = Shortcut(kind=kind, key=key, action=action, label=label, command=command, workspace=n)
            validate_shortcut(shortcut)
            shortcuts.append(shortcut)

    return shortcuts


def validate_shortcut(shortcut: Shortcut) -> None:
    if shortcut.kind not in {"custom", "gnome-switch", "gnome-move"}:
        raise SystemExit(f"unsupported shortcut type for {shortcut.action}: {shortcut.kind}")
    if not shortcut.key:
        raise SystemExit(f"shortcut {shortcut.action} has no key")
    if shortcut.kind == "custom" and not shortcut.command:
        raise SystemExit(f"custom shortcut {shortcut.action} has no command")
    if shortcut.kind != "custom" and shortcut.workspace is None:
        raise SystemExit(f"workspace shortcut {shortcut.action} has no workspace")


def gsettings_get(schema: str, key: str) -> str:
    completed = subprocess.run(
        ["gsettings", "get", schema, key],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return completed.stdout.strip()


def gsettings_get_reloc(schema: str, path: str, key: str) -> str:
    completed = subprocess.run(
        ["gsettings", "get", f"{schema}:{path}", key],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return completed.stdout.strip()


def parse_gvariant_list(text: str) -> list[str]:
    if text == "@as []":
        return []
    try:
        value = ast.literal_eval(text)
    except (SyntaxError, ValueError) as exc:
        raise SystemExit(f"could not parse gsettings list: {text}") from exc
    if not isinstance(value, list):
        raise SystemExit(f"expected gsettings list, got: {text}")
    return [str(item) for item in value]


def quote_list(values: list[str]) -> str:
    return "[" + ", ".join(repr(value) for value in values) + "]"


def path_for_schema(path: str) -> str:
    return f"{CUSTOM_SCHEMA}:{path}"


def is_managed_custom_path(path: str, installed_bin: Path) -> bool:
    try:
        name = ast.literal_eval(gsettings_get_reloc(CUSTOM_SCHEMA, path, "name"))
    except Exception:
        name = ""
    try:
        command = ast.literal_eval(gsettings_get_reloc(CUSTOM_SCHEMA, path, "command"))
    except Exception:
        command = ""

    my_action = str(installed_bin / "my-action")
    my_shortcuts = str(installed_bin / "my-shortcuts")
    return (
        str(name).startswith(MANAGED_PREFIX)
        or str(command).startswith(my_action + " ")
        or str(command) == my_action
        or str(command).startswith(my_shortcuts + " ")
        or str(command) == my_shortcuts
    )


def custom_index(path: str) -> int | None:
    match = re.fullmatch(re.escape(CUSTOM_BASE) + r"/custom(\d+)/", path)
    if not match:
        return None
    return int(match.group(1))


def allocate_custom_paths(kept_paths: list[str], count: int) -> list[str]:
    used = {idx for path in kept_paths if (idx := custom_index(path)) is not None}
    paths: list[str] = []
    idx = 0
    while len(paths) < count:
        if idx not in used:
            paths.append(f"{CUSTOM_BASE}/custom{idx}/")
            used.add(idx)
        idx += 1
    return paths


def install_files(repo_dir: Path, bin_dir: Path, runner: Runner) -> None:
    sources = [repo_dir / "my-action", repo_dir / "my-shortcuts"]
    if runner.dry_run:
        runner.info(f"+ mkdir -p {bin_dir}")
    else:
        bin_dir.mkdir(parents=True, exist_ok=True)

    for source in sources:
        dest = bin_dir / source.name
        if runner.dry_run:
            runner.info(f"+ install -m 0755 {source} {dest}")
        else:
            shutil.copy2(source, dest)
            mode = dest.stat().st_mode
            dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def set_gsettings(runner: Runner, schema: str, key: str, value: str, path: str | None = None) -> None:
    schema_arg = f"{schema}:{path}" if path else schema
    runner.run(["gsettings", "set", schema_arg, key, value])


def apply_shortcuts(shortcuts: list[Shortcut], bin_dir: Path, runner: Runner) -> None:
    if shutil.which("gsettings") is None:
        raise SystemExit("gsettings is required to install GNOME shortcuts")

    custom_shortcuts = [s for s in shortcuts if s.kind == "custom"]
    switch_shortcuts = [s for s in shortcuts if s.kind == "gnome-switch"]
    move_shortcuts = [s for s in shortcuts if s.kind == "gnome-move"]

    set_gsettings(runner, MUTTER_SCHEMA, "dynamic-workspaces", "false")
    set_gsettings(runner, WM_PREF_SCHEMA, "num-workspaces", "9")
    set_gsettings(runner, MEDIA_SCHEMA, "magnifier", "@as []")

    for shortcut in switch_shortcuts:
        set_gsettings(runner, WM_SCHEMA, f"switch-to-workspace-{shortcut.workspace}", quote_list([shortcut.key]))
    for shortcut in move_shortcuts:
        set_gsettings(runner, WM_SCHEMA, f"move-to-workspace-{shortcut.workspace}", quote_list([shortcut.key]))

    existing = parse_gvariant_list(gsettings_get(MEDIA_SCHEMA, "custom-keybindings"))
    kept = [path for path in existing if not is_managed_custom_path(path, bin_dir)]
    new_paths = allocate_custom_paths(kept, len(custom_shortcuts))
    set_gsettings(runner, MEDIA_SCHEMA, "custom-keybindings", quote_list(kept + new_paths))

    for path, shortcut in zip(new_paths, custom_shortcuts, strict=True):
        set_gsettings(runner, CUSTOM_SCHEMA, "name", f"{MANAGED_PREFIX} {shortcut.label}", path)
        set_gsettings(runner, CUSTOM_SCHEMA, "command", shortcut.command, path)
        set_gsettings(runner, CUSTOM_SCHEMA, "binding", shortcut.key, path)


def uninstall_shortcuts(bin_dir: Path, runner: Runner) -> None:
    existing = parse_gvariant_list(gsettings_get(MEDIA_SCHEMA, "custom-keybindings"))
    kept = [path for path in existing if not is_managed_custom_path(path, bin_dir)]
    set_gsettings(runner, MEDIA_SCHEMA, "custom-keybindings", quote_list(kept))

    for name in ("my-action", "my-shortcuts"):
        path = bin_dir / name
        if runner.dry_run:
            runner.info(f"+ rm -f {path}")
        elif path.exists() or path.is_symlink():
            path.unlink()


def print_summary(shortcuts: list[Shortcut]) -> None:
    print("Shortcut metadata read from installed my-action:")
    for shortcut in shortcuts:
        command = shortcut.command or shortcut.kind
        print(f"  {shortcut.key:24} {shortcut.label:28} {command}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=Path.home() / ".local/bin")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--configure-only", action="store_true", help="Do not copy files; parse the existing installed my-action")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()

    repo_dir = Path(__file__).resolve().parent
    bin_dir = args.bin_dir.expanduser().resolve()
    installed_action = bin_dir / "my-action"
    runner = Runner(dry_run=args.dry_run)

    if args.uninstall:
        uninstall_shortcuts(bin_dir, runner)
        return 0

    if not args.configure_only:
        install_files(repo_dir, bin_dir, runner)

    action_file = installed_action
    runtime_action_file: Path | None = None
    if args.dry_run and not args.configure_only:
        action_file = repo_dir / "my-action"
        runtime_action_file = installed_action

    shortcuts = expand_shortcuts(action_file, runtime_action_file=runtime_action_file)
    print_summary(shortcuts)
    apply_shortcuts(shortcuts, bin_dir, runner)
    return 0


if __name__ == "__main__":
    sys.exit(main())
