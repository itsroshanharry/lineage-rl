"""Download a hosted eval's traces into the layout analysis/passk.py reads.

    python analysis/fetch_hosted.py <run_id> [--out outputs/hosted]

Writes <out>/<run_id>/traces.jsonl, one line per trace as {"traces": [<raw verifiers trace>]}, plus
list.json (the trace summaries, which carry the platform's error and truncation flags). Uses the
`prime` CLI, so it needs a logged-in CLI; no key is read here. Re-running skips traces already saved.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PRIME_DISABLE_VERSION_CHECK": "1"}


def prime(*args: str) -> str:
    r = subprocess.run(["prime", *args], capture_output=True, text=True, encoding="utf-8", env=ENV)
    if r.returncode != 0:
        sys.exit(f"prime {' '.join(args)} failed:\n{r.stderr or r.stdout}")
    return r.stdout


def list_traces(run_id: str) -> list[dict]:
    items, cursor = [], None
    while True:
        args = ["traces", "list", "--run-id", run_id, "--limit", "100", "--output", "json"]
        if cursor:
            args += ["--cursor", cursor]
        page = json.loads(prime(*args))
        items += page.get("items", [])
        cursor = page.get("next_cursor")
        if not cursor:
            return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--out", type=Path, default=Path("outputs/hosted"))
    a = ap.parse_args()
    out = a.out / a.run_id
    out.mkdir(parents=True, exist_ok=True)
    items = list_traces(a.run_id)
    (out / "list.json").write_text(json.dumps(items, indent=1), encoding="utf-8")
    jl = out / "traces.jsonl"
    # Two fetches of one run at the same time would both append the same traces: refuse the second.
    lock = out / ".fetch.lock"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        sys.exit(f"another fetch of {a.run_id} is running (or crashed: delete {lock})")
    try:
        fetch(items, jl)
    finally:
        lock.unlink()


def fetch(items: list, jl: Path) -> None:
    have = set()
    if jl.exists():
        for line in jl.open(encoding="utf-8"):
            have.add(json.loads(line)["traces"][0]["id"])
    with jl.open("a", encoding="utf-8") as f, tempfile.TemporaryDirectory() as td:
        for it in items:
            tid = it["trace_id"]
            if tid in have:
                continue
            dest = Path(td) / f"{tid}.json"
            prime("traces", "get", tid, "--raw", "--dest", str(dest))
            raw = json.loads(dest.read_text(encoding="utf-8"))
            f.write(json.dumps({"traces": [raw]}) + "\n")
    print(f"{len(items)} traces listed, {len(items) - len(have)} fetched -> {jl}")


if __name__ == "__main__":
    main()
