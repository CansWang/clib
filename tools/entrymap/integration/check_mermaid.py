#!/usr/bin/env python3
"""Parse/render every report diagram with an explicitly supplied pinned mmdc."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import subprocess


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--mmdc", required=True, type=Path)
    p.add_argument("--puppeteer-config", type=Path, default=Path(__file__).with_name("mermaid-puppeteer.json"))
    p.add_argument("--jobs", type=int, default=2)
    args = p.parse_args()
    version = subprocess.check_output([str(args.mmdc), "--version"], text=True).strip()
    if version != "11.12.0":
        p.error(f"renderer must be pinned to 11.12.0, found {version}")
    files = sorted(args.root.rglob("*.mmd"))
    if not files:
        p.error("no Mermaid diagrams found")
    def render(file):
        result = subprocess.run([str(args.mmdc), "-i", str(file), "-o", str(file.with_suffix(".svg")),
                                 "-p", str(args.puppeteer_config)], capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RuntimeError(f"Mermaid render failed: {file}\n{result.stderr}")
        return file
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        for future in as_completed([executor.submit(render, file) for file in files]):
            print(f"PASS {future.result()}", flush=True)
    print(f"Validated {len(files)} diagrams with Mermaid CLI {version}")


if __name__ == "__main__":
    main()
