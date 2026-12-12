"""Parity check: the in-process executor and real dbt must give identical table hashes and
identical failing tests. Usage: python tests/dbt_parity.py WORKDIR [structure_seed data_seed [template]]
Runs a clean build and one faulty build (first site of each listed fault type)."""
import json, os, random, shutil, subprocess, sys
from pathlib import Path
import duckdb
from lineagerl.generator.domains import TEMPLATES
from lineagerl.generator import executor as ex
from lineagerl.generator.project import render_files

work = Path(sys.argv[1]); sseed = int(sys.argv[2]) if len(sys.argv) > 2 else 1; dseed = int(sys.argv[3]) if len(sys.argv) > 3 else 11
d = TEMPLATES[sys.argv[4] if len(sys.argv) > 4 else "ecommerce"]
DBT = str(Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt"))
spec = d.build_core(random.Random(sseed))
data = d.make_data(random.Random(dseed))
csvs = {s.name: ex.rows_to_csv([c for c, _ in s.cols], data[s.name]) for s in d.SEEDS}

def dbt_build(models):
    proj = work / "proj"; shutil.rmtree(proj, ignore_errors=True)
    for rel, txt in render_files(spec, csvs, models).items():
        (proj / rel).parent.mkdir(parents=True, exist_ok=True); (proj / rel).write_text(txt, encoding="utf-8", newline="\n")
    env = dict(os.environ, DBT_PROFILES_DIR=str(proj), DO_NOT_TRACK="1", DBT_SEND_ANONYMOUS_USAGE_STATS="false")
    res = []
    for cmd in ("seed", "run", "test"):  # not `dbt build`: it skips models downstream of a failing test
        subprocess.run([DBT, cmd, "--no-use-colors"], cwd=proj, env=env, capture_output=True, text=True)
        res += json.loads((proj / "target/run_results.json").read_text())["results"]
    man = json.loads((proj / "target/manifest.json").read_text())["nodes"]
    errs = [x["unique_id"] for x in res if x["status"] == "error"]
    fails = []
    for x in res:
        if x["status"] == "fail":
            n = man[x["unique_id"]]
            tm = n.get("test_metadata")
            fails.append(f"{tm['name']}_{n['attached_node'].split('.')[-1]}_{n['column_name']}" if tm else n["name"])
    con = duckdb.connect(str(proj / f"{spec.name}.duckdb"), read_only=True)
    h = ex.hashes(con, list(spec.models)); con.close()  # database file is named after the project
    return h, sorted(fails), errs

ok = True
cases = [("clean", None)] + [(f"{s.fault_type}@{n}", (n, m.sql.replace(s.old, s.new))) for n, m in spec.models.items() for s in m.sites
                               if s.fault_type in ("fanout_double_count", "dropped_coalesce", "timezone_date_boundary",
                                                   "schema_change_mishandled", "dedup_wrong_key")][:5]
for label, override in cases:
    models = dict([override]) if override else None
    con = ex.build(spec, csvs, models)
    eh, ef = ex.hashes(con, list(spec.models)), ex.run_tests(spec, con)
    dh, df, errs = dbt_build(models)
    diff = [k for k in eh if eh[k] != dh[k]]
    same = not diff and ef == df and not errs
    ok &= same
    print(f"{label:40s} parity={'OK' if same else 'MISMATCH'} hash_diff={diff} executor_fail={ef} dbt_fail={df} errors={errs}", flush=True)
sys.exit(0 if ok else 1)
