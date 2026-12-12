"""lrl: the agent's tools, run inside the agent's sandbox.

The same file serves every harness that has a shell (bash, rlm, ...): verifiers toolsets run on the
evaluator and cannot see the agent's workspace, so the tools are a command-line program instead.
Self-contained on purpose: stdlib + duckdb + sqlglot, and the `dbt` binary.

Basic tools (always available):
  lrl read PATH...            read files (globs ok), numbered lines, bounded output
  lrl build [--select S]      dbt seed (if needed) + dbt run, summarised
  lrl test [--select S]       dbt test, summarised; failing rows are stored for querying
  lrl sql "QUERY"             read-only query on the project's DuckDB, bounded output
  lrl submit ...              record the verdict: --verdict fault --model M --columns a,b
                              or --verdict no_fault
Lineage tools (only when the task enables them):
  lrl upstream MODEL.COLUMN   column-level lineage towards the sources
  lrl downstream MODEL.COLUMN column-level lineage towards the marts
  lrl profile TABLE           per-column summary (type, nulls, distinct, min/max/avg)
  lrl diff A B [--key k,...]  compare two tables
  lrl snapshot TABLE          copy a table to snap.TABLE (to diff it after a rebuild)

Every command bounds its own output and says when it cut something.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("LRL_CONFIG", "/opt/lrl/config.json"))
CONFIG = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
PROJECT = Path(os.environ.get("LRL_PROJECT", CONFIG.get("project", "/work/project")))
TOOLS = os.environ.get("LRL_TOOLS", CONFIG.get("tools", "basic"))
DBT = CONFIG.get("dbt", "dbt")
SUBMISSION = Path(CONFIG.get("submission", "/work/submission.json"))
CACHE = Path(CONFIG.get("cache", "/tmp/lrl-cache"))
DBT_TIMEOUT = int(CONFIG.get("dbt_timeout", 900))

MAX_CHARS = 20_000       # per command
READ_LINES = 400         # per file, unless --lines
CELL = 48                # max chars per cell in query output
LINEAGE = {"upstream", "downstream", "profile", "diff", "snapshot"}


class Out:
    """Bounded stdout: stops writing at MAX_CHARS and says so."""

    def __init__(self, limit: int = MAX_CHARS):
        self.limit, self.used, self.cut = limit, 0, False

    def __call__(self, text: str = "") -> bool:
        if self.cut:
            return False
        if self.used + len(text) + 1 > self.limit:
            sys.stdout.write(text[: max(0, self.limit - self.used)] + "\n")
            self.cut = True
            return False
        sys.stdout.write(text + "\n")
        self.used += len(text) + 1
        return True

    def note(self, hint: str) -> None:
        if self.cut:
            sys.stdout.write(f"[output truncated at {self.limit} characters; {hint}]\n")


def die(msg: str, code: int = 2):
    print(f"error: {msg}")
    sys.exit(code)


def project_name() -> str:
    m = re.search(r"^name:\s*['\"]?([\w-]+)", (PROJECT / "dbt_project.yml").read_text(), re.M)
    return m.group(1) if m else "project"


def db_path() -> Path:
    return PROJECT / f"{project_name()}.duckdb"


def connect(read_only: bool = True):
    import duckdb

    p = db_path()
    if not p.exists():
        die("the project has not been built yet: run `lrl build` first")
    try:
        return duckdb.connect(str(p), read_only=read_only)
    except duckdb.Error as e:
        die(f"could not open the database ({e}); is a dbt command still running?")


def model_files() -> dict[str, Path]:
    out = {}
    for p in sorted((PROJECT / "models").rglob("*.sql")):
        out.setdefault(p.stem, p)
    return out


# ---------------------------------------------------------------------- read
def cmd_read(a) -> None:
    out = Out()
    paths: list[Path] = []
    for raw in a.paths:
        base = Path(raw) if os.path.isabs(raw) else PROJECT / raw
        if any(ch in raw for ch in "*?["):
            hits = sorted(Path(p) for p in glob.glob(str(base), recursive=True) if Path(p).is_file())
            if not hits:
                out(f"==> {raw}: no files match")
            paths += hits
        else:
            paths.append(base)
    shown = 0
    for i, p in enumerate(paths):
        rel = Path(os.path.relpath(p, PROJECT)).as_posix() if str(p).startswith(str(PROJECT)) else str(p)
        if not p.exists():
            out(f"==> {rel}: no such file")
            continue
        if p.is_dir():
            out(f"==> {rel}: is a directory ({len(list(p.iterdir()))} entries; try `ls {rel}`)")
            continue
        lines = p.read_text(errors="replace").splitlines()
        start = max(1, a.start)
        end = min(len(lines), start - 1 + a.lines)
        head = f"==> {rel} ({len(lines)} lines" + (f", showing {start}-{end}" if (start, end) != (1, len(lines)) else "") + ") <=="
        if not out(head):
            break
        for n in range(start, end + 1):
            if not out(f"{n:5d}  {lines[n - 1]}"):
                break
        if out.cut:
            break
        if end < len(lines):
            out(f"[{len(lines) - end} more lines: `lrl read {rel} --start {end + 1}`]")
        shown += 1
    if out.cut:
        rest = [os.path.relpath(p, PROJECT) for p in paths[shown + 1:]]
        out.note("read fewer files at once" + (f"; not shown: {' '.join(rest[:20])}" if rest else ""))


# ---------------------------------------------------------------------- dbt
def dbt(args: list[str]) -> tuple[subprocess.CompletedProcess, list[dict], float]:
    env = dict(os.environ, DBT_PROFILES_DIR=str(PROJECT), DO_NOT_TRACK="1", DBT_SEND_ANONYMOUS_USAGE_STATS="false")
    rr = PROJECT / "target" / "run_results.json"
    rr.unlink(missing_ok=True)
    t0 = time.time()
    try:
        res = subprocess.run([DBT, *args, "--no-use-colors"], cwd=PROJECT, env=env, capture_output=True,
                             text=True, timeout=DBT_TIMEOUT)
    except subprocess.TimeoutExpired:
        die(f"dbt {args[0]} took more than {DBT_TIMEOUT} s and was stopped")
    results = json.loads(rr.read_text())["results"] if rr.exists() else []
    return res, results, time.time() - t0


def _summary(kind: str, res, results, secs: float, out: Out) -> int:
    if not results:
        out(f"dbt {kind} did not run any node (exit {res.returncode}). Last output lines:")
        for line in (res.stdout + res.stderr).splitlines()[-40:]:
            out("  " + line)
        return 1
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    out(f"dbt {kind}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + f" ({secs:.1f} s)")
    bad = 0
    for r in results:
        if r["status"] in ("error", "fail", "runtime error"):
            bad += 1
            name = r["unique_id"].split(".")[-1] if kind != "test" else r["unique_id"].split(".")[2]
            msg = (r.get("message") or "").strip().splitlines()
            label = "FAIL" if r["status"] == "fail" else "ERROR"
            extra = f" ({r.get('failures')} failing rows)" if r["status"] == "fail" and r.get("failures") else ""
            out(f"  {label} {name}{extra}")
            for line in msg[:12]:
                out(f"      {line}")
    return 1 if bad else 0


def cmd_build(a) -> int:
    out = Out()
    sel = ["--select", a.select] if a.select else []
    if a.seeds or not db_path().exists():
        res, results, secs = dbt(["seed"])
        if _summary("seed", res, results, secs, out):
            out.note("fix the errors above")
            return 1
    res, results, secs = dbt(["run", *sel])
    code = _summary("run", res, results, secs, out)
    out.note("use --select to build fewer models")
    return code


def cmd_test(a) -> int:
    out = Out()
    sel = ["--select", a.select] if a.select else []
    if not db_path().exists():
        die("the project has not been built yet: run `lrl build` first")
    res, results, secs = dbt(["test", "--store-failures", *sel])
    code = _summary("test", res, results, secs, out)
    if code and results:
        out("Failing rows are stored in schema `main_dbt_test__audit` (one table per failing test); query them "
            "with `lrl sql`.")
    out.note("use --select to run fewer tests")
    return code


# ---------------------------------------------------------------------- sql
def _fmt(v) -> str:
    s = "NULL" if v is None else str(v)
    s = s.replace("\n", " ")
    return s if len(s) <= CELL else s[: CELL - 1] + "…"


def print_rows(cols: list[str], rows: list[tuple], out: Out, more: bool,
               hint: str = "aggregate, add a LIMIT/WHERE, or pass --max-rows") -> None:
    cells = [[_fmt(v) for v in r] for r in rows]
    width = [max([len(c)] + [len(r[i]) for r in cells]) for i, c in enumerate(cols)]
    out(" | ".join(c.ljust(w) for c, w in zip(cols, width)))
    out("-+-".join("-" * w for w in width))
    for r in cells:
        if not out(" | ".join(v.ljust(w) for v, w in zip(r, width))):
            break
    if more:
        out(f"[only the first {len(rows)} rows are shown; {hint}]")


def cmd_sql(a) -> int:
    con = connect()
    out = Out()
    try:
        cur = con.execute(a.query)
    except Exception as e:  # noqa: BLE001 - shown to the agent
        die(str(e).splitlines()[0][:600] if str(e) else type(e).__name__, 1)
    if cur.description is None:
        out("ok (no rows)")
        return 0
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(a.max_rows + 1)
    print_rows(cols, rows[: a.max_rows], out, len(rows) > a.max_rows)
    out.note("select fewer columns or rows")
    return 0


# ---------------------------------------------------------------------- submit
def cmd_submit(a) -> int:
    if a.verdict == "fault":
        if not a.model:
            die("--verdict fault needs --model (the model where the bug is) and --columns")
        if a.model not in model_files():
            die(f"no model named {a.model!r} under models/")
        cols = [c.strip() for c in (a.columns or "").split(",") if c.strip()]
    else:
        if a.model or a.columns:
            die("--verdict no_fault takes no --model or --columns")
        cols = []
    sub = {"verdict": a.verdict, "root_cause_model": a.model if a.verdict == "fault" else None,
           "root_cause_columns": cols, "submitted_at": time.time()}
    SUBMISSION.parent.mkdir(parents=True, exist_ok=True)
    SUBMISSION.write_text(json.dumps(sub))
    print(f"submitted: {json.dumps({k: v for k, v in sub.items() if k != 'submitted_at'})}")
    print("Your edited models/*.sql files are collected from disk when you finish. You may submit again to "
          "change the verdict; the last submission counts.")
    return 0


# ---------------------------------------------------------------------- lineage
REF = re.compile(r"\{\{\s*ref\(\s*['\"](\w+)['\"]\s*\)\s*\}\}")
CONFIG_BLOCK = re.compile(r"\{\{\s*config\(.*?\)\s*\}\}", re.S)
JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)


def render(sql: str) -> str:
    sql = JINJA_COMMENT.sub("", CONFIG_BLOCK.sub("", sql))
    sql = REF.sub(lambda m: f'"{m.group(1)}"', sql)
    if "{{" in sql or "{%" in sql:
        raise ValueError("uses Jinja beyond ref()/config(), which the lineage tool cannot analyse")
    return sql


def refs(sql: str) -> list[str]:
    return sorted(set(REF.findall(sql)))


def schema_of(con) -> dict[str, dict[str, str]]:
    schema: dict[str, dict[str, str]] = {}
    for t, c, ty in con.execute("select table_name, column_name, data_type from information_schema.columns "
                                "where table_schema = 'main' order by table_name, ordinal_position").fetchall():
        schema.setdefault(t, {})[c] = ty
    return schema


def column_parents(name: str, path: Path, schema: dict) -> dict[str, dict]:
    """{column: {"parents": [[table, column], ...], "expr": "..."}} for one model, cached by content."""
    import sqlglot
    from sqlglot.lineage import lineage

    text = path.read_text()
    key = hashlib.sha256((text + json.dumps({t: schema.get(t) for t in refs(text) + [name]}, sort_keys=True))
                         .encode()).hexdigest()[:20]
    cp = CACHE / f"{name}.{key}.json"
    if cp.exists():
        return json.loads(cp.read_text())
    sql = render(text)
    out: dict[str, dict] = {}
    parsed = sqlglot.parse_one(sql, dialect="duckdb")
    exprs = {}
    for e in parsed.selects:
        exprs[e.alias_or_name] = e.sql(dialect="duckdb")
    nodes = lineage(None, sql, schema=schema, dialect="duckdb")
    for col, node in nodes.items():
        got = set()
        for n in node.walk():
            if not n.downstream and isinstance(n.source, sqlglot.exp.Table) and n.source.name:
                got.add((n.source.name, n.name.split(".")[-1]))
        out[col] = {"parents": sorted(got), "expr": exprs.get(col, col)}
    CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(out))
    return out


class Graph:
    def __init__(self):
        con = connect()
        self.schema = schema_of(con)
        con.close()
        self.files = model_files()
        self.model_refs = {n: refs(p.read_text()) for n, p in self.files.items()}
        self._cols: dict[str, dict] = {}

    def cols(self, model: str) -> dict[str, dict]:
        if model not in self._cols:
            if model not in self.files:
                self._cols[model] = {}  # a seed (source table)
            else:
                try:
                    self._cols[model] = column_parents(model, self.files[model], self.schema)
                except Exception as e:  # noqa: BLE001 - reported, not fatal
                    self._cols[model] = {"__error__": {"parents": [], "expr": f"{type(e).__name__}: {e}"[:200]}}
        return self._cols[model]

    def descendants(self, model: str) -> list[str]:
        kids: dict[str, list[str]] = {}
        for n, rs in self.model_refs.items():
            for r in rs:
                kids.setdefault(r, []).append(n)
        seen, stack = [], [model]
        while stack:
            for k in kids.get(stack.pop(), []):
                if k not in seen:
                    seen.append(k)
                    stack.append(k)
        return seen


def _target(arg: str) -> tuple[str, str]:
    if "." not in arg:
        die("give MODEL.COLUMN, for example `lrl upstream revenue_by_region.total_revenue`")
    m, c = arg.rsplit(".", 1)
    return m, c


def cmd_upstream(a) -> int:
    g, out = Graph(), Out()
    m, c = _target(a.target)
    if m not in g.files and m not in g.schema:
        die(f"no model or table named {m!r}")
    seen: set = set()

    def walk(model, col, depth, indent):
        info = g.cols(model)
        indent = "    " * depth + ("<- " if depth else "")
        if "__error__" in info:
            out(f"{indent}{model}.{col}  [lineage unavailable: {info['__error__']['expr']}]")
            return
        if model not in g.files:
            out(f"{indent}{model}.{col}  [source]")
            return
        if col not in info:
            out(f"{indent}{model}.{col}  [no such column]")
            return
        expr = info[col]["expr"]
        expr = expr if len(expr) <= 110 else expr[:109] + "…"
        tag = "  (already shown above)" if (model, col) in seen else ""
        out(f"{indent}{model}.{col} = {expr}{tag}")
        if tag or depth >= a.depth:
            if not tag and info[col]["parents"]:
                out(f"{'    ' * (depth + 1)}… (depth limit; continue with `lrl upstream {model}.{col}`)")
            return
        seen.add((model, col))
        for t, pc in info[col]["parents"]:
            walk(t, pc, depth + 1, "")
    walk(m, c, 0, "")
    out.note("use --depth to show fewer levels")
    return 0


def cmd_downstream(a) -> int:
    g, out = Graph(), Out()
    m, c = _target(a.target)
    if m not in g.files and m not in g.schema:
        die(f"no model or table named {m!r}")
    if c not in g.schema.get(m, {}):
        die(f"{m} has no column {c!r}; its columns: {', '.join(g.schema.get(m, {}))}")
    users: dict[tuple, list[tuple]] = {}
    for d in g.descendants(m):
        for col, info in g.cols(d).items():
            for t, pc in info["parents"]:
                users.setdefault((t, pc), []).append((d, col))
    seen: set = set()

    def walk(model, col, depth, indent):
        indent = "    " * depth + ("-> " if depth else "")
        tag = "  (already shown above)" if (model, col) in seen else ""
        out(f"{indent}{model}.{col}{tag}")
        if tag:
            return
        seen.add((model, col))
        kids = users.get((model, col), [])
        if kids and depth >= a.depth:
            out(f"{'    ' * (depth + 1)}… (depth limit; continue with `lrl downstream {model}.{col}`)")
            return
        for k in kids:
            walk(k[0], k[1], depth + 1, "")
    walk(m, c, 0, "")
    if not users.get((m, c)):
        out("(no model reads this column)")
    out.note("use --depth to show fewer levels")
    return 0


def cmd_profile(a) -> int:
    con, out = connect(), Out()
    try:
        n = con.execute(f"select count(*) from {_rel(a.table)}").fetchone()[0]
        cur = con.execute(f"summarize {_rel(a.table)}")
    except Exception as e:  # noqa: BLE001
        die(str(e).splitlines()[0][:400], 1)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    keep = [c for c in ("column_name", "column_type", "min", "max", "approx_unique", "avg", "null_percentage")
            if c in cols]
    out(f"{a.table}: {n} rows, {len(rows)} columns")
    print_rows(keep, [tuple(r[cols.index(c)] for c in keep) for r in rows], out, False)
    out.note("profile a narrower table")
    return 0


def _rel(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)?", name):
        die(f"not a table name: {name!r}")
    return ".".join(f'"{p}"' for p in name.split("."))


def cmd_diff(a) -> int:
    con, out = connect(), Out()
    A, B = _rel(a.a), _rel(a.b)
    try:
        ca = [d[0] for d in con.execute(f"select * from {A} limit 0").description]
        cb = [d[0] for d in con.execute(f"select * from {B} limit 0").description]
        na = con.execute(f"select count(*) from {A}").fetchone()[0]
        nb = con.execute(f"select count(*) from {B}").fetchone()[0]
    except Exception as e:  # noqa: BLE001
        die(str(e).splitlines()[0][:400], 1)
    common = [c for c in ca if c in cb]
    out(f"rows: {a.a} = {na}, {a.b} = {nb}")
    if set(ca) - set(cb):
        out(f"columns only in {a.a}: {', '.join(c for c in ca if c not in cb)}")
    if set(cb) - set(ca):
        out(f"columns only in {a.b}: {', '.join(c for c in cb if c not in ca)}")
    sel = ", ".join(f'"{c}"' for c in common)
    if not a.key:
        for x, y, lx in ((A, B, a.a), (B, A, a.b)):
            q = f"select {sel} from {x} except all select {sel} from {y}"
            k = con.execute(f"select count(*) from ({q})").fetchone()[0]
            out(f"\nrows in {lx} and not in the other (on common columns): {k}")
            if k:
                cur = con.execute(f"{q} limit {a.examples}")
                print_rows(common, cur.fetchall(), out, k > a.examples, "pass --examples N for more")
        out("\n(pass --key col1,col2 to match rows by key and see which columns differ)")
    else:
        keys = [k.strip() for k in a.key.split(",")]
        for k in keys:
            if k not in common:
                die(f"key column {k!r} is not in both tables")
        on = " and ".join(f'x."{k}" is not distinct from y."{k}"' for k in keys)
        kx = ", ".join(f'x."{k}"' for k in keys)
        only_a = con.execute(f"select count(*) from {A} x where not exists (select 1 from {B} y where {on})").fetchone()[0]
        only_b = con.execute(f"select count(*) from {B} x where not exists (select 1 from {A} y where {on})").fetchone()[0]
        out(f"keys only in {a.a}: {only_a}; keys only in {a.b}: {only_b}")
        dup = con.execute(f"select count(*) from (select {', '.join(chr(34) + k + chr(34) for k in keys)} "
                          f"from {A} group by all having count(*) > 1)").fetchone()[0]
        if dup:
            out(f"warning: {dup} key values repeat in {a.a}; matched rows may multiply")
        vals = [c for c in common if c not in keys]
        for c in vals:
            q = (f'select {kx}, x."{c}" as a_value, y."{c}" as b_value from {A} x join {B} y on {on} '
                 f'where x."{c}" is distinct from y."{c}"')
            k = con.execute(f"select count(*) from ({q})").fetchone()[0]
            if k:
                out(f"\ncolumn {c}: {k} matched rows differ")
                print_rows(keys + [f"{c} in {a.a}", f"{c} in {a.b}"], con.execute(f"{q} limit {a.examples}").fetchall(),
                           out, k > a.examples, "pass --examples N for more")
        out(f"\n{len(vals)} non-key columns compared")
    out.note("compare narrower tables or fewer examples")
    return 0


def cmd_snapshot(a) -> int:
    con = connect(read_only=False)
    name = a.name or a.table.split(".")[-1]
    try:
        con.execute("create schema if not exists snap")
        con.execute(f"create or replace table snap.{_rel(name)} as select * from {_rel(a.table)}")
    except Exception as e:  # noqa: BLE001
        die(str(e).splitlines()[0][:400], 1)
    print(f"saved snap.{name} ({con.execute(f'select count(*) from snap.{_rel(name)}').fetchone()[0]} rows); "
          f"after a rebuild, compare with `lrl diff snap.{name} {a.table}`")
    return 0


# ---------------------------------------------------------------------- main
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lrl", description="Tools for this dbt project. Lineage tools: "
                                 + ("enabled" if TOOLS == "lineage" else "not available in this task"))
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("read", help="read files (globs ok)")
    p.add_argument("paths", nargs="+")
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--lines", type=int, default=READ_LINES)
    p = sp.add_parser("build", help="dbt seed (if needed) + dbt run")
    p.add_argument("--select")
    p.add_argument("--seeds", action="store_true", help="reload the seeds too")
    p = sp.add_parser("test", help="dbt test")
    p.add_argument("--select")
    p = sp.add_parser("sql", help="read-only query")
    p.add_argument("query")
    p.add_argument("--max-rows", type=int, default=50)
    p = sp.add_parser("submit", help="record your verdict")
    p.add_argument("--verdict", choices=["fault", "no_fault"], required=True)
    p.add_argument("--model")
    p.add_argument("--columns")
    if TOOLS == "lineage":
        p = sp.add_parser("upstream", help="column lineage towards the sources")
        p.add_argument("target")
        p.add_argument("--depth", type=int, default=8)
        p = sp.add_parser("downstream", help="column lineage towards the marts")
        p.add_argument("target")
        p.add_argument("--depth", type=int, default=8)
        p = sp.add_parser("profile", help="per-column summary of a table")
        p.add_argument("table")
        p = sp.add_parser("diff", help="compare two tables")
        p.add_argument("a")
        p.add_argument("b")
        p.add_argument("--key")
        p.add_argument("--examples", type=int, default=5)
        p = sp.add_parser("snapshot", help="copy a table to snap.TABLE")
        p.add_argument("table")
        p.add_argument("--as", dest="name")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in LINEAGE and TOOLS != "lineage":
        die(f"`lrl {argv[0]}` is not available in this task (lineage tools are off)")
    a = parser().parse_args(argv)
    return globals()[f"cmd_{a.cmd}"](a) or 0


if __name__ == "__main__":
    sys.exit(main())
