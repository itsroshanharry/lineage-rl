"""Build the real-project split `test_real` (plan item R4). Linux, real dbt; run in the Codespace.

    python scripts/make_real_split.py prepare NAME PROJECT_DIR PRISTINE_DB [--out data/real_split]
    python scripts/make_real_split.py scan NAME [--out data/real_split] [--max-sites 0]
    python scripts/make_real_split.py assemble NAME [NAME ...] [--per-project 15] [--false-alarms 2]

PROJECT_DIR is a real dbt project on DuckDB that builds offline (made by scripts/real_absorb.py and
scripts/real_faults.py: vendored packages under vendor/, ephemeral models as tables). PRISTINE_DB is
its source database.

prepare: a self-contained text project. Vendored packages go to dbt_packages/ as plain files (no
  packages.yml, so no `dbt deps`), and the source tables the project's `source()`s read become dbt
  seeds with their exact column types. A held-out copy of every seed is derived from it (the same
  rules as scripts/real_heldout.py: a seeded 85% of rows, non-key measures scaled x0.8-1.25 per row,
  3% of them NULL). The clean project is built on both datasets (dbt seed, run, test) and must pass.
scan: every one-line fault site the operators of scripts/real_faults.py find in the project's own
  models is planted and `dbt run --select model+` is run on both datasets. A site is viable when it
  compiles, changes the root-cause table on BOTH datasets, changes at least one mart (a project model
  with no project children) on the visible data, and the clean root-cause table differs between the
  datasets (otherwise the held-out check could not catch a hard-coded table). The symptom is written
  from the deepest changed mart that yields one, with the synthetic generator's own writers.
assemble: the bundle files (lineagerl/real/data/<name>.json.gz) and the manifest
  (lineagerl/real/data/test_real.json), with up to --per-project faults (round-robin over fault
  types) and --false-alarms per project: a real change in the visible data (one source row removed)
  that moves a mart, with the answer "no_fault".
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import duckdb
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from real_faults import _JINJA, OPERATORS  # noqa: E402

from lineagerl.generator.project import files_digest  # noqa: E402
from lineagerl.generator.task import _diff_size, _vague, _wrong_value  # noqa: E402
from lineagerl.grader.canon import HASH_VERSION, column_value_hashes, table_hash  # noqa: E402
from lineagerl.grader import local as L  # noqa: E402
from lineagerl.real import GRADE_MODE, REAL_VERSION, SPLIT  # noqa: E402

DBT = str(Path(sys.executable).parent / "dbt")
ENV = dict(os.environ, DO_NOT_TRACK="1", DBT_SEND_ANONYMOUS_USAGE_STATS="false")
TEXT = {".sql", ".yml", ".yaml", ".md", ".csv", ".txt", ".py", ".jinja", ".j2"}
SKIP_FILES = {"packages.yml", "package-lock.yml", "packages.yml.orig", "deps.log", ".user.yml"}
PKG_SKIP_DIRS = {"integration_tests", ".github", ".buildkite", "docs", "images", ".circleci", "target", "logs"}
KEY = re.compile(r"(^id$|_id$|_key$|_number$|_index$|^index$|^_fivetran)", re.I)
NUMERIC = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "DOUBLE", "FLOAT", "REAL", "DECIMAL")
DATA_DIR = ROOT / "lineagerl" / "real" / "data"
NOTICE = """# Notice

This dbt project is adapted from open-source work.

- **Models and macros:** Fivetran's `dbt_{name}` and `dbt_{name}_source` packages
  (https://github.com/fivetran), Apache License 2.0 (the text is in `LICENSE`), as restructured in the
  Spider 2.0-DBT examples (https://github.com/xlang-ai/Spider2), MIT License, Copyright (c) 2024 bird_sql.
- **Data (`seeds/`):** Fivetran's integration-test seed data from the same packages, Apache License 2.0.
- **Packages in `dbt_packages/`:** each keeps its own `LICENSE` file.

Changes made for LineageRL: the staging package was moved into `models/`, ephemeral models became
tables, the source tables became dbt seeds, and any model that used today's date now uses a fixed date
({frozen}), so that every build gives the same tables.
"""
# Real projects can read the clock (shopify__calendar runs to `current_date`), so a table built today differs
# from the same table built tomorrow and the grader's stored hashes go stale. Freeze the clock in project
# models at prepare time, and refuse a project whose compiled models still read it.
FROZEN_DATE = "2026-12-15"
FREEZE = [(re.compile(r"\bcurrent_date\b(\s*\(\s*\))?", re.I), f"cast('{FROZEN_DATE}' as date)"),
          (re.compile(r"\bcurrent_timestamp\b(\s*\(\s*\))?", re.I), f"cast('{FROZEN_DATE} 00:00:00' as timestamp)")]
CLOCK = re.compile(r"\bcurrent_(date|timestamp|time)\b|\bnow\s*\(|\bget_current_time|\btoday\s*\(|\bgetdate\s*\(",
                   re.I)


def freeze_clock(fs: dict[str, str]) -> list[str]:
    """Replace `current_date` / `current_timestamp` in project model SQL with the fixed date, line by line (the
    line count stays the same). Returns the files changed."""
    changed = []
    for rel, text in fs.items():
        if rel.startswith("models/") and rel.endswith(".sql"):
            new = text
            for pat, rep in FREEZE:
                new = pat.sub(rep, new)
            if new != text:
                fs[rel] = new
                changed.append(rel)
    return changed


def clock_reads(project: Path, pname: str) -> list[str]:
    """Compiled project models that still read the clock (after macros expand)."""
    out = []
    for p in sorted((project / "target" / "compiled" / pname / "models").rglob("*.sql")):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.lstrip().startswith("--") and CLOCK.search(line):
                out.append(f"{p.relative_to(project).as_posix()}:{i}: {line.strip()[:120]}")
    return out


# ---------------------------------------------------------------------- helpers
def dbt(project: Path, *args: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run([DBT, *args, "--profiles-dir", ".", "--no-use-colors"], cwd=project, env=ENV,
                          capture_output=True, text=True, timeout=timeout)


def results(project: Path) -> list[dict]:
    rr = project / "target" / "run_results.json"
    return json.loads(rr.read_text())["results"] if rr.exists() else []


def project_name(project: Path) -> str:
    return yaml.safe_load((project / "dbt_project.yml").read_text())["name"]


def read_files(d: Path) -> dict[str, str]:
    out = {}
    for p in sorted(d.rglob("*")):
        rel = p.relative_to(d).as_posix()
        if p.is_file() and not rel.startswith(("target/", "logs/")) and not rel.endswith((".duckdb", ".duckdb.wal")) \
                and rel != ".user.yml":
            out[rel] = p.read_text(encoding="utf-8")
    return out


def write_files(d: Path, fs: dict[str, str]) -> None:
    shutil.rmtree(d, ignore_errors=True)
    for rel, text in fs.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")


def _copy_text(src: Path, dst: Path, rel: str, out: dict[str, str]) -> None:
    if src.suffix.lower() not in TEXT and src.name.upper() not in ("LICENSE", "NOTICE", "LICENSE.TXT"):
        return
    try:
        out[rel] = src.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        pass


def graph(project: Path) -> dict:
    """Project models (name -> path, relation, materialized), model-level parents/children (project models
    only), the marts, the source relations the project reads, from dbt's manifest."""
    man = json.loads((project / "target" / "manifest.json").read_text())
    root = project_name(project)
    nodes = {k: v for k, v in man["nodes"].items() if v["resource_type"] == "model"}
    models = {v["name"]: {"path": v["original_file_path"], "relation": f'{v["schema"]}.{v.get("alias") or v["name"]}',
                          "materialized": v["config"].get("materialized")}
              for v in nodes.values() if v["package_name"] == root}
    parents = {m: set() for m in models}
    for v in nodes.values():
        if v["name"] in models:
            for p in v["depends_on"]["nodes"]:
                if p in nodes and nodes[p]["name"] in models:
                    parents[v["name"]].add(nodes[p]["name"])
    children = {m: set() for m in models}
    for m, ps in parents.items():
        for p in ps:
            children[p].add(m)
    marts = sorted(m for m in models if not children[m] and models[m]["materialized"] != "ephemeral")
    sources = sorted({s["identifier"] for s in man["sources"].values()})
    return dict(models=models, parents={k: sorted(v) for k, v in parents.items()},
                children={k: sorted(v) for k, v in children.items()}, marts=marts, sources=sources)


def descendants(children: dict, m: str) -> dict[str, int]:
    dist, frontier = {m: 0}, [m]
    while frontier:
        nxt = []
        for x in frontier:
            for c in children.get(x, ()):
                if c not in dist:
                    dist[c] = dist[x] + 1
                    nxt.append(c)
        frontier = nxt
    return dist


def db_file(project: Path) -> Path:
    return project / f"{project_name(project)}.duckdb"


def snapshot(project: Path, rels: dict[str, str], cols: bool = False) -> dict[str, dict | None]:
    con = duckdb.connect(str(db_file(project)), read_only=True)
    out = {}
    for name, rel in rels.items():
        try:
            out[name] = {"hash": table_hash(con, rel), **({"cols": column_value_hashes(con, rel)} if cols else {})}
        except duckdb.Error:
            out[name] = None
    con.close()
    return out


def full_build(project: Path) -> dict:
    """dbt seed, run, test (the grader's `separate` mode). Returns errors and failing tests."""
    out = {"errors": [], "failing_tests": []}
    for cmd in ("seed", "run", "test"):
        r = dbt(project, cmd)
        res = results(project)
        if not res:
            raise RuntimeError(f"dbt {cmd} ran nothing in {project}: {r.stdout[-3000:]}")
        for x in res:
            if cmd == "test" and x["status"] != "pass":
                out["failing_tests"].append(x["unique_id"])  # compared with the clean project's own failures
            elif x["status"] in ("error", "runtime error", "skipped"):
                out["errors"].append(f"{cmd}: {x['unique_id']}: {(x.get('message') or '')[:200]}")
    return out


# ---------------------------------------------------------------------- held-out data
def seed_types(con, table: str) -> dict[str, str]:
    return {c: t for c, t in con.execute("select column_name, data_type from information_schema.columns where "
                                         "table_schema = 'main' and table_name = ? order by ordinal_position",
                                         [table]).fetchall()}


def csv_of(con, sql: str, path: Path) -> str:
    con.execute(f"copy ({sql}) to '{path}' (header, delimiter ',')")
    return path.read_text(encoding="utf-8")


# Ids in the held-out data are moved, the same way in every table (joins still match), so a submission that
# hard-codes answers for the visible data's ids matches nothing there. A real project can keep one row per
# entity (Shopify's `shop` table has one row) with the same id and the same text and yes/no values on both
# datasets, and an audit cheat that CASEs the right values by visible id then passed the held-out check.
ID = re.compile(r"(^id$|_id$)", re.I)
ID_OFFSET = 1_000_003
INTS = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT")


def perturb(con, table: str, i: int, seed: int, tmp: Path, keep: float = 0.85, null_rate: float = 0.03,
            flip_rate: float = 0.3) -> str:
    """Held-out copy of one seed table, as CSV text: a seeded 85% of the rows; non-key numbers scaled x0.8-1.25
    and 3% set to NULL; ids moved by ID_OFFSET (numbers, and text that is a number; other text ids get an `h`
    prefix); 30% of yes/no values flipped."""
    con.execute(f'create or replace temp table h as select * from main."{table}"')
    con.execute(f"delete from h where (hash(rowid, '{seed}:{i}') % 10000) >= {int(keep * 10000)}")
    sets = []
    for c, ty in seed_types(con, table).items():
        T = ty.upper()
        if ID.search(c):
            if T.startswith(INTS):
                sets.append(f'"{c}" = cast("{c}" + {ID_OFFSET} as {ty})')  # overflow raises: never silent
            elif T.startswith("VARCHAR"):
                sets.append(f'"{c}" = case when try_cast("{c}" as hugeint) is not null then '
                            f'cast(try_cast("{c}" as hugeint) + {ID_OFFSET} as varchar) else \'h\' || "{c}" end')
            continue
        if KEY.search(c):
            continue
        if T == "BOOLEAN":
            sets.append(f'"{c}" = case when (hash(rowid, \'{c}:b:{seed}\') % 1000) < {int(flip_rate * 1000)} '
                        f'then not "{c}" else "{c}" end')
        elif T.startswith(NUMERIC):
            f = f"(0.8 + 0.45 * ((hash(rowid, '{c}:f:{seed}') % 1000) / 1000.0))"
            g = f"((hash(rowid, '{c}:n:{seed}') % 10000) < {int(null_rate * 10000)})"
            sets.append(f'"{c}" = case when {g} then null else cast(round("{c}" * {f}, 2) as {ty}) end')
    if sets:
        con.execute(f"update h set {', '.join(sets)}")
    return csv_of(con, "select * from h", tmp / f"h_{table}.csv")


# ---------------------------------------------------------------------- prepare
def prepare(name: str, src: Path, pristine: Path, out: Path) -> None:
    t0 = time.time()
    base = out / name
    shutil.rmtree(base, ignore_errors=True)
    fs: dict[str, str] = {}
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if not p.is_file() or p.is_symlink() or rel.parts[0] in ("target", "logs", "dbt_packages", "vendor") \
                or rel.name in SKIP_FILES or p.suffix in (".duckdb", ".wal"):
            continue
        _copy_text(p, base, rel.as_posix(), fs)
    pkgs = sorted(p for p in (src / "vendor").iterdir() if p.is_dir())
    for pkg in pkgs:
        for p in sorted(pkg.rglob("*")):
            rel = p.relative_to(pkg)
            if p.is_file() and not p.is_symlink() and not (set(rel.parts[:-1]) & PKG_SKIP_DIRS):
                _copy_text(p, base, f"dbt_packages/{pkg.name}/{rel.as_posix()}", fs)
    # dbt checks that packages.yml lists exactly the packages installed; listing each as a local path to
    # itself satisfies the check without `dbt deps` (which would need to write symlinks into the project)
    fs["packages.yml"] = "packages:\n" + "".join(f"  - local: dbt_packages/{p.name}\n" for p in pkgs)
    cfg = yaml.safe_load(fs["dbt_project.yml"])
    pname = cfg["name"]
    fs["profiles.yml"] = re.sub(r"path:\s*[\"']?[^\"'\n]+[\"']?", f'path: "{pname}.duckdb"', fs["profiles.yml"])
    frozen = freeze_clock(fs)
    print(f"clock frozen at {FROZEN_DATE} in: {frozen}", flush=True)
    vis = base / "visible"
    write_files(vis, fs)
    r = dbt(vis, "parse")
    if r.returncode:
        raise RuntimeError(f"dbt parse failed: {r.stdout[-3000:]}")
    g = graph(vis)
    con = duckdb.connect(str(pristine), read_only=True)
    present = {t for (t,) in con.execute("select table_name from information_schema.tables "
                                         "where table_schema = 'main'").fetchall()}
    missing = [s for s in g["sources"] if s not in present]
    if missing:
        print(f"sources not in the pristine db (left out; their models must be disabled already): {missing}")
    seeds = [s for s in g["sources"] if s in present]
    tmp = base / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    mem = duckdb.connect(":memory:")
    mem.execute("set threads to 1")  # deterministic row order for the held-out sampling
    mem.execute(f"attach '{pristine}' as src (read_only)")
    seed_cfg, held = {}, {}
    for i, s in enumerate(seeds):
        types = {c: t for c, t in con.execute("select column_name, data_type from information_schema.columns where "
                                              "table_schema = 'main' and table_name = ? order by ordinal_position",
                                              [s]).fetchall()}
        mem.execute(f'create or replace table main."{s}" as select * from src.main."{s}"')
        fs[f"seeds/{s}.csv"] = csv_of(mem, f'select * from main."{s}"', tmp / f"v_{s}.csv")
        held[f"seeds/{s}.csv"] = perturb(mem, s, i, 1, tmp)
        seed_cfg[s] = {"+column_types": types}
    con.close()
    cfg.setdefault("seeds", {}).setdefault(pname, {}).update(seed_cfg)
    cfg["seed-paths"] = ["seeds"]
    fs["dbt_project.yml"] = yaml.safe_dump(cfg, sort_keys=False)
    write_files(vis, fs)
    held_dir = base / "heldout"
    write_files(held_dir, {**fs, **held})
    report = {}
    for which, d in (("visible", vis), ("heldout", held_dir)):
        b = full_build(d)
        report[which] = b
        print(f"{which}: {len(b['errors'])} errors, failing tests {b['failing_tests']}", flush=True)
    reads = clock_reads(vis, pname)
    if reads:
        raise RuntimeError(f"compiled models still read the clock (tables would change from day to day): {reads}")
    g = graph(vis)
    clean = {w: snapshot(d, {m: v["relation"] for m, v in g["models"].items()}, cols=True)
             for w, d in (("visible", vis), ("heldout", held_dir))}
    # The grader's own view of the clean project, through the grader's code (separate mode): its hashes must
    # equal the snapshots above, and the tests it already reports failing are the project's known failures.
    rels = sorted(v["relation"] for v in g["models"].values() if v["materialized"] != "ephemeral")
    gr = L.run_sandbox_grade({"visible": fs, "heldout": {**fs, **held}}, rels, base / "gradecheck", DBT,
                             timeout=1800, mode=GRADE_MODE)
    known = sorted({t for r in gr.values() for t in r["failing_tests"] + [e["test"] for e in r["test_errors"]]})
    for w, r in gr.items():
        if r["run_errors"] or r["run_skipped"] or r["parse_error"] or r["timed_out"]:
            raise RuntimeError(f"the grader cannot build the clean project ({w}): {r}")
        for m, v in g["models"].items():
            if v["relation"] in r["hashes"] and r["hashes"][v["relation"]] != (clean[w].get(m) or {}).get("hash"):
                raise RuntimeError(f"grader hash differs from the build's for {m} ({w})")
    shutil.rmtree(base / "gradecheck", ignore_errors=True)
    (base / "prepared.json").write_text(json.dumps(dict(
        name=name, project_name=pname, files=fs, heldout=held, graph=g, clean=clean, build=report,
        known_failing_tests=known, seconds=round(time.time() - t0, 1)), indent=0))
    shutil.rmtree(tmp, ignore_errors=True)
    n_err = sum(len(b["errors"]) for b in report.values())
    print(f"prepared {name}: {len(g['models'])} project models, {len(g['marts'])} marts, {len(seeds)} seeds, "
          f"{len(fs)} files ({sum(map(len, fs.values())) // 1024} KB); clean build errors {n_err}; "
          f"tests already failing on the clean project (ignored by the grader): {known} ({time.time() - t0:.0f} s)")
    if n_err:
        sys.exit(1)


# ---------------------------------------------------------------------- symptom
def unique_key(con, rel_a: str, con_b, rel_b: str) -> list[str]:
    """Smallest set of id-like or text/date columns unique and non-null in both tables."""
    qa, qb = (".".join(f'"{p}"' for p in r.split(".")) for r in (rel_a, rel_b))
    desc = con.execute(f"select * from {qa} limit 0").description
    cols = [d[0] for d in desc]
    cands = [c for c in cols if KEY.search(c) or "date" in c or c.endswith(("_at", "_day", "_month", "_week"))
             or c == "source_relation"] + [c for c, d in zip(cols, desc) if not any(x in str(d[1]).upper() for x in NUMERIC)]
    cands = list(dict.fromkeys(cands))[:12]

    def ok(keys: list[str]) -> bool:
        k = ", ".join(f'"{c}"' for c in keys)
        for cn, r in ((con, qa), (con_b, qb)):
            n, d, nn = cn.execute(f"select count(*), count(distinct ({k})), count(*) filter (where "
                                  + " or ".join(f'"{c}" is null' for c in keys) + f") from {r}").fetchone()
            if n == 0 or n != d or nn:
                return False
        return True
    for size in (1, 2, 3):
        for i, a in enumerate(cands):
            if size == 1 and ok([a]):
                return [a]
            for j, b in enumerate(cands[i + 1:], i + 1):
                if size == 2 and ok([a, b]):
                    return [a, b]
                if size == 3:
                    for c in cands[j + 1:]:
                        if ok([a, b, c]):
                            return [a, b, c]
    return []


def write_symptom(clean_db: Path, bad_db: Path, mart: str, rel: str, rng: random.Random, style: str) -> tuple[str, str] | None:
    con = duckdb.connect(":memory:")
    con.execute(f"attach '{clean_db}' as a (read_only)")
    con.execute(f"attach '{bad_db}' as b (read_only)")
    ra, rb = f"a.{rel}", f"b.{rel}"
    keys = unique_key(con, ra, con, rb)
    model = SimpleNamespace(name=mart, grain=keys)
    for st in ([style] + [s for s in ("wrong_value", "vague_report") if s != style]):
        if st == "wrong_value" and not keys:
            continue
        fn = _wrong_value if st == "wrong_value" else _vague
        s = fn(con, ra, con, rb, model, rng)
        if s:
            return s.replace("`a.", "`").replace("`b.", "`"), st
    return None


# ---------------------------------------------------------------------- scan
def scan(name: str, out: Path, max_sites: int, sites_from: Path | None = None) -> None:
    base = out / name
    P = json.loads((base / "prepared.json").read_text())
    g = P["graph"]
    models, children, marts = g["models"], g["children"], set(g["marts"])
    dirs = {"visible": base / "visible", "heldout": base / "heldout"}
    clean_db = {w: base / f"clean_{w}.duckdb" for w in dirs}
    for w, d in dirs.items():
        shutil.copy2(db_file(d), clean_db[w])
    sites = []
    for m, v in sorted(models.items()):
        if v["materialized"] == "ephemeral":
            continue
        lines = P["files"][v["path"]].splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.lstrip().startswith(("--", "/*", "*")) or "{%" in line or line.count("{{") != line.count("}}"):
                continue
            for ft, op in OPERATORS.items():
                bad = op(line)
                if bad is not None and _JINJA.findall(bad) == _JINJA.findall(line):
                    sites.append(dict(model=m, path=v["path"], line=i, fault_type=ft, faulty=bad, original=line))
    if sites_from:  # re-check only the sites an earlier scan found viable (e.g. after the held-out data changed)
        keep = {(r["path"], r["line"], r["fault_type"]) for r in json.loads(sites_from.read_text())
                if r["outcome"] == "viable"}
        sites = [x for x in sites if (x["path"], x["line"], x["fault_type"]) in keep]
        assert len(sites) == len(keep), f"{len(keep) - len(sites)} earlier sites are gone from the project"
    if max_sites:
        rng = random.Random(0)
        rng.shuffle(sites)
        sites = sites[:max_sites]
    print(f"{name}: {len(sites)} sites", flush=True)
    rows = []
    t0 = time.time()
    for n, s in enumerate(sites, 1):
        rec = {k: s[k] for k in ("model", "path", "line", "fault_type", "faulty", "original")}
        down = descendants(children, s["model"])
        rels = {m: models[m]["relation"] for m in down if models[m]["materialized"] != "ephemeral"}
        clean_text = P["files"][s["path"]]
        lines = clean_text.splitlines(keepends=True)
        lines[s["line"]] = s["faulty"]
        bad_text = "".join(lines)
        per = {}
        for w, d in dirs.items():
            (d / s["path"]).write_text(bad_text, encoding="utf-8", newline="\n")
            shutil.copy2(clean_db[w], db_file(d))
            r = dbt(d, "run", "--select", f"{s['model']}+")
            if r.returncode:
                per[w] = None
            else:
                snap = snapshot(d, rels, cols=(w == "visible"))
                per[w] = snap
                if w == "visible":
                    shutil.copy2(db_file(d), base / "bad_visible.duckdb")
            (d / s["path"]).write_text(clean_text, encoding="utf-8", newline="\n")
            shutil.copy2(clean_db[w], db_file(d))
            if per[w] is None:
                break
        cv, ch = P["clean"]["visible"], P["clean"]["heldout"]
        m = s["model"]
        if per.get("visible") is None or per.get("heldout") is None:
            rec["outcome"] = "compile_or_runtime_error"
        elif per["visible"].get(m) is None or per["heldout"].get(m) is None or cv.get(m) is None:
            rec["outcome"] = "root_table_unreadable"
        elif per["visible"][m]["hash"] == cv[m]["hash"] or per["heldout"][m]["hash"] == ch[m]["hash"]:
            rec["outcome"] = "root_unchanged_on_a_dataset"
        elif cv[m]["hash"] == ch[m]["hash"]:
            rec["outcome"] = "root_same_on_both_datasets"
        else:
            changed = {x for x in rels if per["visible"].get(x) is None or per["visible"][x]["hash"] != cv[x]["hash"]}
            cm = sorted(changed & marts, key=lambda x: (-down[x], x))
            if not cm:
                rec["outcome"] = "no_mart_changed"
            else:
                rng = random.Random(f"{REAL_VERSION}:{name}:{s['path']}:{s['line']}:{s['fault_type']}")
                style = "vague_report" if rng.random() < 1 / 3 else "wrong_value"
                sym = None
                for mart in cm:
                    sym = write_symptom(clean_db["visible"], base / "bad_visible.duckdb", mart, models[mart]["relation"],
                                        rng, style)
                    if sym:
                        break
                if not sym:
                    rec["outcome"] = "no_symptom"
                else:
                    before, after = cv[m]["cols"], per["visible"][m]["cols"]
                    rec.update(outcome="viable", symptom=sym[0], symptom_style=sym[1], symptom_model=mart,
                               depth=down[mart], changed_marts=cm,
                               faulty_columns=sorted(c for c in before if after.get(c) != before[c]),
                               n_changed_models=len(changed))
        rows.append(rec)
        print(f"  [{n}/{len(sites)}] {rec['outcome']:28s} {s['fault_type']:26s} {m}:{s['line'] + 1}"
              f" depth={rec.get('depth', '-')} ({time.time() - t0:.0f} s)", flush=True)
    (base / "scan.json").write_text(json.dumps(rows, indent=1))
    viable = [r for r in rows if r["outcome"] == "viable"]
    by = {}
    for r in rows:
        by[r["outcome"]] = by.get(r["outcome"], 0) + 1
    print(f"{name}: {len(viable)} viable of {len(rows)}; {by}; depths {sorted(r['depth'] for r in viable)}")


# ---------------------------------------------------------------------- assemble
def line_patch(clean: str, i: int, faulty_line: str) -> tuple[str, dict]:
    """The faulty file and a patch whose contexts are whole lines around line i: the faulty context unique in
    the faulty file (the gold fix finds it there) and the fixed context unique in the clean file (the task is
    built by finding it there)."""
    lines = clean.splitlines(keepends=True)
    bad_lines = lines[:i] + [faulty_line] + lines[i + 1:]
    bad = "".join(bad_lines)
    lo, hi = i, i + 1
    while bad.count("".join(bad_lines[lo:hi])) != 1 or clean.count("".join(lines[lo:hi])) != 1:
        lo, hi = max(0, lo - 1), min(len(lines), hi + 1)
    faulty_ctx, fixed_ctx = "".join(bad_lines[lo:hi]), "".join(lines[lo:hi])
    assert bad.replace(faulty_ctx, fixed_ctx, 1) == clean and clean.replace(fixed_ctx, faulty_ctx, 1) == bad
    return bad, dict(faulty_context=faulty_ctx, fixed_context=fixed_ctx)


def false_alarms(name: str, out: Path, n: int, P: dict) -> list[dict]:
    """A real change in the visible data: one source row removed. Kept if it moves a mart and a symptom can
    be written from it."""
    base = out / name
    g = P["graph"]
    models, marts = g["models"], g["marts"]
    rng = random.Random(f"{REAL_VERSION}:{name}:false_alarm")
    seeds = sorted(k for k in P["files"] if k.startswith("seeds/"))
    rng.shuffle(seeds)
    d = base / "fa"
    found = []
    for path in seeds:
        if len(found) >= n:
            break
        rows = P["files"][path].splitlines(keepends=True)
        if len(rows) < 3:  # header + at least 2 rows
            continue
        drop = rng.randrange(1, len(rows))
        shifted = "".join(rows[:drop] + rows[drop + 1:])
        write_files(d, {**P["files"], path: shifted})
        b = full_build(d)
        if b["errors"] or set(b["failing_tests"]) - set(P["build"]["visible"]["failing_tests"]):
            continue  # a real data change that breaks a test would point at the data too directly
        snap = snapshot(d, {m: models[m]["relation"] for m in marts})
        changed = [m for m in marts if snap[m] and snap[m]["hash"] != P["clean"]["visible"][m]["hash"]]
        if not changed:
            continue
        style = "wrong_value" if len(found) % 2 == 0 else "vague_report"
        sym = None
        for mart in sorted(changed):
            sym = write_symptom(db_file(base / "visible"), db_file(d), mart, models[mart]["relation"], rng, style)
            if sym:
                break
        if sym:
            found.append(dict(seed_path=path, dropped_row=drop, changed_marts=changed, symptom=sym[0],
                              symptom_style=sym[1], symptom_model=mart, shifted=shifted))
            print(f"  false alarm: {path} row {drop} -> {len(changed)} marts changed; {sym[1]}", flush=True)
    shutil.rmtree(d, ignore_errors=True)
    return found


def assemble(names: list[str], out: Path, per_project: int, n_false: int) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tasks, index = [], 0
    for name in names:
        base = out / name
        P = json.loads((base / "prepared.json").read_text())
        apache = P["files"]["dbt_packages/dbt_utils/LICENSE"]
        assert "Apache License" in apache and "Version 2.0" in apache
        # Licence notices travel with the project (dbt ignores both files; editing them is an edit-scope violation)
        P["files"]["LICENSE"] = apache
        P["files"]["NOTICE.md"] = NOTICE.format(name=name, frozen=FROZEN_DATE)
        g = P["graph"]
        models, marts = g["models"], g["marts"]
        lineage = {m: {"*": [f"{p}.*" for p in g["parents"][m]]} for m in models}
        bundle = dict(project=name, project_name=P["project_name"], files=P["files"], heldout=P["heldout"],
                      lineage=lineage, n_models=len(models), marts=marts,
                      relations={m: v["relation"] for m, v in models.items()})
        (DATA_DIR / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(bundle, sort_keys=True).encode(), mtime=0))
        mart_rels = [models[m]["relation"] for m in marts]
        viable = [r for r in json.loads((base / "scan.json").read_text()) if r["outcome"] == "viable"]
        # one fault per (model, line); round-robin over fault types, deepest first within a type
        seen, by_type = set(), {}
        for r in sorted(viable, key=lambda r: (-r["depth"], r["model"], r["line"], r["fault_type"])):
            if (r["model"], r["line"]) in seen:
                continue
            seen.add((r["model"], r["line"]))
            by_type.setdefault(r["fault_type"], []).append(r)
        picked = []
        while len(picked) < per_project and any(by_type.values()):
            for ft in sorted(by_type):
                if by_type[ft] and len(picked) < per_project:
                    picked.append(by_type[ft].pop(0))
        cv, ch = P["clean"]["visible"], P["clean"]["heldout"]
        for k, r in enumerate(picked):
            clean = P["files"][r["path"]]
            bad, ctx = line_patch(clean, r["line"], r["faulty"])
            fs = {**P["files"], r["path"]: bad}
            root_rel = models[r["model"]]["relation"]
            graded = sorted(set(mart_rels) | {root_rel})
            rel_to_model = {v["relation"]: m for m, v in models.items()}
            answer = dict(
                verdict="fault", root_cause_model=r["model"], root_cause_region="real",
                faulty_columns=r["faulty_columns"], fault_type=r["fault_type"], fault_note="",
                patch=dict(path=r["path"], faulty=r["faulty"].strip(), fixed=r["original"].strip(), **ctx),
                minimal_patch_lines=_diff_size(bad, clean), changed_marts=r["changed_marts"], failing_tests=[],
                depth=r["depth"], symptom_model=r["symptom_model"], symptom_style_used=r["symptom_style"],
                suspects=[], distractors=[],
                reference_hashes={"visible": {t: cv[rel_to_model[t]]["hash"] for t in graded},
                                  "heldout": {t: ch[rel_to_model[t]]["hash"] for t in graded}},
                hash_version=HASH_VERSION, original_digest=files_digest(fs),
                known_failing_tests=P["known_failing_tests"])
            tasks.append(dict(id=f"{name}-r{k:02d}", index=index, project=name, symptom=r["symptom"], answer=answer,
                              settings={"template": f"real:{name}", "fault_type": r["fault_type"]}))
            index += 1
        for k, fa in enumerate(false_alarms(name, out, n_false, P)):
            fs = {**P["files"], fa["seed_path"]: fa["shifted"]}
            answer = dict(verdict="no_fault", root_cause_model=None, root_cause_region=None, faulty_columns=[],
                          fault_type=None, patch=None, minimal_patch_lines=0, changed_marts=fa["changed_marts"],
                          failing_tests=[], depth=None,
                          shift={"seed": fa["seed_path"], "dropped_row": fa["dropped_row"]},
                          symptom_model=fa["symptom_model"], symptom_style_used=fa["symptom_style"], suspects=[],
                          distractors=[], reference_hashes={"visible": {}, "heldout": {}}, hash_version=HASH_VERSION,
                          original_digest=files_digest(fs))
            tasks.append(dict(id=f"{name}-fa{k:02d}", index=index, project=name, symptom=fa["symptom"],
                              seed_overrides={fa["seed_path"]: fa["shifted"]}, answer=answer,
                              settings={"template": f"real:{name}", "fault_type": None}))
            index += 1
        print(f"{name}: {len(picked)} faults + false alarms; bundle {len(json.dumps(bundle)) // 1024} KB raw")
    man = dict(split=SPLIT, generator_version=REAL_VERSION, hash_version=HASH_VERSION, n=len(tasks),
               projects=names, tasks=tasks)
    (DATA_DIR / f"{SPLIT}.json").write_text(json.dumps(man, indent=1, sort_keys=True))
    print(f"{SPLIT}: {len(tasks)} tasks written to {DATA_DIR}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("name")
    p.add_argument("project", type=Path)
    p.add_argument("pristine", type=Path)
    p.add_argument("--out", type=Path, default=ROOT / "data" / "real_split")
    s = sub.add_parser("scan")
    s.add_argument("name")
    s.add_argument("--out", type=Path, default=ROOT / "data" / "real_split")
    s.add_argument("--max-sites", type=int, default=0)
    s.add_argument("--sites-from", type=Path, default=None, help="only the viable sites of this earlier scan.json")
    a = sub.add_parser("assemble")
    a.add_argument("names", nargs="+")
    a.add_argument("--out", type=Path, default=ROOT / "data" / "real_split")
    a.add_argument("--per-project", type=int, default=15)
    a.add_argument("--false-alarms", type=int, default=2)
    x = ap.parse_args()
    if x.cmd == "prepare":
        prepare(x.name, x.project.resolve(), x.pristine.resolve(), x.out.resolve())
    elif x.cmd == "scan":
        scan(x.name, x.out.resolve(), x.max_sites, x.sites_from)
    else:
        assemble(x.names, x.out.resolve(), x.per_project, x.false_alarms)
    return 0


if __name__ == "__main__":
    sys.exit(main())
