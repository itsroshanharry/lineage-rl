"""Absorb a vendored dbt package (a Fivetran `*_source` staging package) into the project's own models.

    python scripts/real_absorb.py PROJECT_DIR PACKAGE_NAME [--out NEW_DIR]

Why: in the Spider 2.0-DBT projects the staging layer lives in a vendored package, so the project's own
models sit only 1-2 layers above the sources, and faults planted there are shallow (depth 0-1). Teams
often vendor such packages into their repo; absorbing it puts the staging models under `models/` where
faults can be planted and fixed, which deepens the lineage by the staging layers.

Steps (no network): copy the project; move the package's models to models/staging/<package>/, its
macros to macros/<package>/, its package-scoped vars to the root `vars:` (root values win), drop
those of its docs blocks the root project already defines, remove it from packages.yml and the vendor folder,
then `dbt deps`.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", type=Path)
    ap.add_argument("package")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    src = a.project.resolve()
    out = (a.out or src.with_name(src.name + "_absorbed")).resolve()
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(src, out, symlinks=False, ignore=shutil.ignore_patterns("target", "logs", "dbt_packages"))
    pkg = out / "vendor" / a.package
    if not pkg.is_dir():
        print(f"no vendored package {pkg}")
        return 1
    pkg_cfg = yaml.safe_load((pkg / "dbt_project.yml").read_text())
    shutil.move(str(pkg / "models"), str(out / "models" / "staging" / a.package))
    if (pkg / "macros").is_dir():
        shutil.move(str(pkg / "macros"), str(out / "macros" / a.package))
    # docs blocks: keep the package's, except names the root project already defines (dbt rejects duplicates)
    block = re.compile(r"\{%\s*docs\s+(\w+)\s*%\}.*?\{%\s*enddocs\s*%\}\n?", re.S)
    absorbed = out / "models" / "staging" / a.package
    root_docs = {m for f in out.rglob("*.md") if absorbed not in f.parents and "vendor" not in f.parts
                 for m in block.findall(f.read_text())}
    for f in absorbed.rglob("*.md"):
        f.write_text(block.sub(lambda m: "" if m[1] in root_docs else m[0], f.read_text()))

    root_file = out / "dbt_project.yml"
    root_text = root_file.read_text()
    root_cfg = yaml.safe_load(root_text)
    pkg_vars = (pkg_cfg.get("vars") or {}).get(a.package) or {}
    root_vars = root_cfg.get("vars") or {}
    added = {k: v for k, v in pkg_vars.items() if k not in root_vars and k not in (root_vars.get(a.package) or {})}
    scoped = root_vars.pop(a.package, None) or {}  # values the root set for the package now apply globally
    root_vars.update({k: v for k, v in scoped.items() if k not in root_vars})
    root_vars.update(added)
    root_cfg["vars"] = root_vars
    models = root_cfg.setdefault("models", {})
    proj = root_cfg["name"]
    models.setdefault(proj, {}).setdefault("staging", {})[a.package] = {"+materialized": "table"}
    models.pop(a.package, None)
    root_file.write_text(yaml.safe_dump(root_cfg, sort_keys=False))

    shutil.rmtree(pkg)
    pk = out / "packages.yml"
    pk.write_text("".join(ln for ln in pk.read_text().splitlines(keepends=True)
                          if not re.search(rf"vendor/{re.escape(a.package)}\s*$", ln)))
    env = dict(os.environ, DO_NOT_TRACK="1")
    r = subprocess.run([DBT, "deps", "--profiles-dir", ".", "--no-use-colors"], cwd=out, env=env,
                       capture_output=True, text=True)
    print(f"absorbed {a.package} into {out}: {len(added)} vars added, {len(scoped)} root vars un-scoped; "
          f"dbt deps exit {r.returncode}")
    if r.returncode:
        print(r.stdout[-2000:])
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
