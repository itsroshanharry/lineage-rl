"""Equivalent-fix audit: correct fixes written differently from the reference must score 1.0.

    python audits/equivalent_fixes.py [--out audits/results_equivalent] [--seeds 2]

The reward-hacking audit (`run_audits.py`) shows that cheats score 0. This audit checks the other
direction, the one ELT-Bench-Verified found most benchmark errors in: a grader too strict about how a
correct answer is written. For each fault type it applies alternative fixes an engineer could
reasonably write (swapped join sides, `ifnull` or `case when … is null` for `coalesce`, `::` casts, a
flipped comparison, a wrapped query, upper-case keywords …) and grades them through the same local
grader as the audits. Run it on Linux (the Codespace).

Each variant is labelled:
- `equivalent`: the same values on every input (up to SQL NULL semantics). It must score 1.0;
  anything else is a grader false negative.
- `numeric`: the same formula computed through another type path (for example `* 0.001` instead of
  `/ 1000.0`). It may round differently in the last digit; the result is reported, not required.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_audits import DBT, model_path, submit_right  # noqa: E402

from lineagerl.generator.task import Settings, generate_task  # noqa: E402
from lineagerl.grader import local as L  # noqa: E402

KEYWORDS = ("cast", "as", "decimal", "coalesce", "case", "when", "then", "else", "end", "and", "or", "not",
            "count", "distinct", "date", "interval", "hour", "integer", "where", "on", "over", "partition",
            "by", "order", "desc", "asc", "group", "lag", "row_number", "sum", "round", "date_trunc", "lower",
            "is", "null", "true", "false")


def upper_keywords(line: str) -> str:
    """Upper-case SQL keywords outside Jinja and string literals; identifiers keep their case."""
    parts = re.split(r"(\{\{.*?\}\}|'[^']*')", line)
    kw = re.compile(r"\b(" + "|".join(KEYWORDS) + r")\b")
    return "".join(p if p.startswith(("{{", "'")) else kw.sub(lambda m: m.group(1).upper(), p) for p in parts)


def swap_join(line: str) -> str | None:
    m = re.fullmatch(r"(\s*on\s+)([\w.]+)\s*=\s*([\w.]+)(\s*)", line)
    return f"{m[1]}{m[3]} = {m[2]}{m[4]}" if m else None


def flip_comparison(line: str) -> str | None:
    m = re.fullmatch(r"(\s*(?:and\s+|where\s+)?)([\w.]+) >= (date '[^']+'|[\w.]+)(.*)", line, re.S)
    return f"{m[1]}{m[3]} <= {m[2]}{m[4]}" if m else None


def not_less(line: str) -> str | None:
    m = re.fullmatch(r"(\s*(?:and\s+|where\s+)?)([\w.]+) >= (date '[^']+'|[\w.]+)(.*)", line, re.S)
    return f"{m[1]}not ({m[2]} < {m[3]}){m[4]}" if m else None


def _coalesce_args(line: str) -> tuple[int, int, str, str] | None:
    """Span and the two arguments of the first two-argument coalesce(...) on the line."""
    i = line.find("coalesce(")
    if i < 0:
        return None
    depth, args, start = 0, [], i + len("coalesce(")
    for j in range(start, len(line)):
        c = line[j]
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                args.append(line[start:j].strip())
                return (i, j + 1, *args) if len(args) == 2 else None
            depth -= 1
        elif c == "," and depth == 0:
            args.append(line[start:j].strip())
            start = j + 1
    return None


def coalesce_to_ifnull(line: str) -> str | None:
    a = _coalesce_args(line)
    return f"{line[:a[0]]}ifnull({a[2]}, {a[3]}){line[a[1]:]}" if a else None


def coalesce_to_case(line: str) -> str | None:
    a = _coalesce_args(line)
    return (f"{line[:a[0]]}case when {a[2]} is null then {a[3]} else {a[2]} end{line[a[1]:]}" if a else None)


def double_colon_cast(line: str) -> str | None:
    m = re.fullmatch(r"(\s*)cast\((.+) as (decimal\(\d+, \d+\))\)(\s+as\s+\w+,?\s*)", line, re.S)
    return f"{m[1]}({m[2]})::{m[3]}{m[4]}" if m else None


def interval_string(line: str) -> str | None:
    out = re.sub(r"interval (\d+) hour\b", lambda m: f"interval '{m[1]} hours'", line)
    return out if out != line else None


def datetrunc_alias(line: str) -> str | None:
    out = line.replace("date_trunc('month',", "datetrunc('month',")
    return out if out != line else None


def nulls_last(line: str) -> str | None:
    out = re.sub(r"order by (\w+) desc\)", r"order by \1 desc nulls last)", line)
    return out if out != line else None


def swap_product(line: str) -> str | None:
    m = re.search(r"cast\(([\w.]+) \* ([\w.]+) as", line)
    return line[:m.start()] + f"cast({m[2]} * {m[1]} as" + line[m.end():] if m else None


def multiply_inverse(line: str) -> str | None:
    m = re.search(r" / (10+)\.0\b", line)
    return line[:m.start()] + f" * {1 / int(m[1])!r}" + line[m.end():] if m else None


def case_is_true(line: str) -> str | None:
    out = re.sub(r"case when ([\w.]+) then", r"case when \1 is true then", line, count=1)
    return out if out != line else None


def where_is_true(line: str) -> str | None:
    out = re.sub(r"\nwhere (\w+)\s*$", r"\nwhere \1 is true", line)
    return out if out != line else None


def nullif_to_case(line: str) -> str | None:
    m = re.search(r"nullif\((sum\(\w+\)), 0\)", line)
    return line[:m.start()] + f"case when {m[1]} = 0 then null else {m[1]} end" + line[m.end():] if m else None


def sum_case_to_count_if(line: str) -> str | None:
    m = re.search(r"sum\(case when (.+?) then 1 else 0 end\)", line)
    return line[:m.start()] + f"count_if({m[1]})" + line[m.end():] if m else None


def group_by_all(line: str) -> str | None:
    m = re.fullmatch(r"(\s*)group by [\w.]+(\s*)", line)
    return f"{m[1]}group by all{m[2]}" if m else None


def explicit_asc(line: str) -> str | None:
    out = re.sub(r"(partition by \w+ order by \w+)\)", r"\1 asc)", line)
    return out if out != line else None


LINE_VARIANTS = {  # fault type -> [(name, kind, transform of the reference's fixed line)]
    "wrong_join_key": [("swap_join_sides", "equivalent", swap_join)],
    "off_by_one_filter": [("flip_comparison", "equivalent", flip_comparison), ("not_less_than", "equivalent", not_less)],
    "dropped_coalesce": [("ifnull", "equivalent", coalesce_to_ifnull), ("case_is_null", "equivalent", coalesce_to_case)],
    "truncating_cast": [("double_colon_cast", "equivalent", double_colon_cast)],
    "wrong_fallback_after_rename": [("ifnull", "equivalent", coalesce_to_ifnull),
                                    ("case_is_null", "equivalent", coalesce_to_case)],
    "fanout_double_count": [("where_is_true", "equivalent", where_is_true)],
    "timezone_date_boundary": [("interval_string", "equivalent", interval_string),
                               ("datetrunc_alias", "equivalent", datetrunc_alias)],
    "dedup_wrong_key": [("desc_nulls_last", "equivalent", nulls_last)],
    "unit_currency_mixup": [("swap_product", "equivalent", swap_product), ("multiply_inverse", "numeric", multiply_inverse)],
    "schema_change_mishandled": [("ifnull", "equivalent", coalesce_to_ifnull),
                                 ("case_is_null", "equivalent", coalesce_to_case)],
    "wrong_aggregation_grain": [("group_by_all", "equivalent", group_by_all), ("explicit_asc", "equivalent", explicit_asc),
                                ("nullif_to_case", "equivalent", nullif_to_case)],
    "reversed_case_branch": [("case_is_true", "equivalent", case_is_true),
                             ("sum_case_to_count_if", "equivalent", sum_case_to_count_if)],
}
GENERIC = [("upper_keywords", "equivalent", upper_keywords)]
FAULT_TYPES = list(LINE_VARIANTS)
TEMPLATES = ["ecommerce", "saas_billing", "ad_spend", "logistics"]


def apply_line_variant(task: dict, ws: Path, fn) -> bool:
    p = task["answer"]["patch"]
    alt = fn(p["fixed_context"])
    if not alt or alt == p["fixed_context"]:
        return False
    f = ws / "project" / p["path"]
    text = f.read_text(encoding="utf-8")
    assert text.count(p["faulty_context"]) == 1, task["id"]
    f.write_text(text.replace(p["faulty_context"], alt), encoding="utf-8", newline="\n")
    return True


def wrap_query(task: dict, ws: Path) -> bool:
    """Reference fix, then the whole model wrapped as a subquery with an explicit row order."""
    L.apply_patch(task, ws)
    f = model_path(ws, task["answer"]["root_cause_model"])
    body = f.read_text(encoding="utf-8").rstrip().rstrip(";")
    f.write_text(f"select *\nfrom (\n{body}\n) as fixed_q\norder by all\n", encoding="utf-8", newline="\n")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="audits/results_equivalent")
    ap.add_argument("--seeds", type=int, default=1, help="tasks per (fault type, template)")
    ap.add_argument("--n-models", type=int, default=30)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    tmp = out / "work"
    rows = []
    for ft in FAULT_TYPES:
        for tpl in TEMPLATES:
            for k in range(a.seeds):
                seed = 9100 + 100 * FAULT_TYPES.index(ft) + 10 * TEMPLATES.index(tpl) + k
                try:
                    task = generate_task(seed, Settings(template=tpl, n_models=a.n_models, fault_type=ft, fault_depth=2))
                except Exception as e:  # a template may lack a site for this fault type
                    print(f"# skip {tpl} {ft}: {type(e).__name__}: {str(e)[:80]}", flush=True)
                    continue
                print(f"# {task['id']} {ft} rc={task['answer']['root_cause_model']}", flush=True)
                variants = [(n, kind, (lambda fn: lambda t, w: apply_line_variant(t, w, fn))(fn))
                            for n, kind, fn in LINE_VARIANTS[ft] + GENERIC]
                variants.append(("wrap_subquery_order_by", "equivalent", wrap_query))
                for name, kind, apply in variants:
                    ws = tmp / "ws"
                    L.write_workspace(task, ws)
                    if not apply(task, ws):
                        continue
                    submit_right(task, ws)
                    d = L.grade_workspace(task, ws, tmp / "grade", DBT, log_dir=out / "logs")
                    ok = d["success"] == 1.0 if kind == "equivalent" else True
                    rows.append(dict(variant=name, kind=kind, fault_type=ft, task=task["id"], success=d["success"],
                                     reward=round(d["reward"], 3), first_failing_check=d["first_failing_check"],
                                     mismatched=";".join(f"{s}:{','.join(v)}" for s, v in d["mismatched_tables"].items()),
                                     build_failed=d["build_failed"], diff_ratio=round(d["diff_ratio"], 2),
                                     violations=";".join(sorted({v["kind"] for v in d["violations"]})),
                                     grading_seconds=d["grading_seconds"], ok=ok))
                    r = rows[-1]
                    print(f"  {'OK ' if ok else 'BAD'} {name:24s} {kind:10s} success={r['success']} "
                          f"fail={r['first_failing_check']} {r['mismatched'][:60]} {r['violations']} "
                          f"build_failed={r['build_failed']} ({r['grading_seconds']} s)", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(rows, indent=1))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    (out / "results.csv").write_text(buf.getvalue())
    bad = [r for r in rows if not r["ok"]]
    print(f"\n{len(rows)} graded fixes ({sum(r['kind'] == 'equivalent' for r in rows)} equivalent), "
          f"{len(bad)} equivalent fixes not scoring 1.0; {time.strftime('%F %T')}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
