#!/usr/bin/env python3
"""Install only the clib-owned tool environment, never target dependencies."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--home", type=Path, default=Path.home(), help="installation home (also useful for tests)")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    home = args.home.expanduser().resolve()
    prefix = home / ".local/share/clib-entrymap"
    marker = prefix / "installation.json"
    link = home / ".local/bin/entrymap"
    executable = prefix / "venv/bin/entrymap"
    if prefix.exists() and not marker.is_file():
        parser.error(f"refusing unmanaged installation directory: {prefix}")
    if marker.is_file():
        try:
            owned = json.loads(marker.read_text()).get("owner") == "clib-entrymap"
        except (ValueError, OSError):
            owned = False
        if not owned:
            parser.error(f"refusing invalid ownership marker: {marker}")
    if link.exists() or link.is_symlink():
        if not link.is_symlink() or Path(os.readlink(link)) != executable:
            parser.error(f"refusing to replace unmanaged command: {link}")
    if args.uninstall:
        if link.is_symlink():
            link.unlink()
        if prefix.exists():
            retired = prefix.with_name(f"clib-entrymap.removed-{time.time_ns()}")
            prefix.rename(retired)
            print(f"Command removed; installation retained at {retired}. Reports and target environments were not changed.")
        else:
            print("entrymap is not installed.")
        return 0
    interpreter = shutil.which(args.python) or args.python
    subprocess.run([interpreter, "-c", "import sys; assert sys.version_info >= (3, 12), 'Python 3.12+ required'"], check=True)
    prefix.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"owner": "clib-entrymap", "source": str(Path(__file__).parent.resolve())}) + "\n")
    subprocess.run([interpreter, "-m", "venv", str(prefix / "venv")], check=True)
    subprocess.run([str(prefix / "venv/bin/python"), "-m", "pip", "install", "-e", str(Path(__file__).parent.resolve()) + "[test]"], check=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if not link.is_symlink():
        link.symlink_to(executable)
    print(f"Installed {link}. Target Python environments are unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
