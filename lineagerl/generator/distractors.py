"""Distractors: harmless-but-suspicious code, and a fake `git log` with harmless entries.

Code distractors are text edits that must not change any table. `add_code_distractors` keeps an
edit only if `is_harmless(spec)` confirms it (the task builder rebuilds and compares hashes), and
never touches the text of a fault site.

The git log mixes harmless commits that touch other models with, sometimes, the commit that
really introduced the fault (with a bland message). Including the culprit only sometimes keeps
"ignore the log" and "blame the latest commit" from being reliable shortcuts.
"""
from __future__ import annotations

import datetime as dt
import random
import re

from lineagerl.generator.builders import ProjectSpec

TODO_TEMPLATES = [
    "-- TODO(data-eng): revisit {col} handling, numbers looked off after the {month} backfill",
    "-- FIXME: temporary workaround for duplicate {col} values (ticket DATA-{n})",
    "-- NOTE: finance asked whether {col} should include refunds; left as is for now",
    "-- TODO: confirm {col} semantics with the upstream team before Q{q} close",
    "-- HACK: {col} cast kept for compatibility with the old BI extract",
]
AUTHORS = ["priya", "marco", "lena", "tomasz", "aisha", "kenji", "olu", "sofia", "dev-bot"]
HARMLESS_MSGS = [
    "Rename CTEs in {model} for readability",
    "Fix rounding of {col} in {model}",
    "Change join in {model} to use explicit aliases",
    "Add description for {model}",
    "Tidy up casts in {model}",
    "Backfill: reformat {model} SQL (no logic change)",
    "Revert accidental whitespace change in {model}",
    "Make {col} filter in {model} explicit",
]
CULPRIT_MSGS = ["Tidy up {model}", "Small cleanup in {model}", "Refactor {model} after upstream changes",
                "Simplify {col} logic in {model}"]


def _site_texts(spec: ProjectSpec, name: str) -> list[str]:
    return [s.old for s in spec.models[name].sites]


def add_code_distractors(spec: ProjectSpec, n: int, rng: random.Random, is_harmless) -> list[dict]:
    """Apply up to `n` distractor edits; returns a record of each kept edit."""
    kept: list[dict] = []
    tries = 0
    names = [k for k, m in spec.models.items() if m.layer != "marts"]
    while len(kept) < n and tries < 6 * n + 10:
        tries += 1
        name = rng.choice(names)
        m = spec.models[name]
        kind = rng.choice(["todo", "odd_cast", "sentinel"])
        old_sql = m.sql
        new_sql = None
        if kind == "todo":
            col = rng.choice(m.cols).name
            line = rng.choice(TODO_TEMPLATES).format(col=col, month=rng.choice(["March", "June", "September"]),
                                                     n=rng.randint(100, 999), q=rng.randint(1, 4))
            new_sql = line + "\n" + old_sql
        else:
            want = ("pk:", "fk:") if kind == "odd_cast" else ("money",)
            cands = [c for c in m.cols if c.role.startswith(want) and (c.kind == "int" if kind == "odd_cast" else c.kind == "dec")]
            rng.shuffle(cands)
            for c in cands:
                # only bare pass-through select items: "    col," or "    col\n"
                pat = re.compile(rf"(?m)^    {re.escape(c.name)}(,?)$")
                hits = pat.findall(old_sql)
                if len(hits) != 1:
                    continue
                expr = (f"cast(cast({c.name} as varchar) as integer) as {c.name}" if kind == "odd_cast"
                        else f"nullif({c.name}, -999999) as {c.name}")
                cand = pat.sub(lambda mm: f"    {expr}{mm.group(1)}", old_sql)
                if all(cand.count(t) == 1 for t in _site_texts(spec, name)):
                    new_sql = cand
                    break
        if new_sql is None or not all(new_sql.count(t) == 1 for t in _site_texts(spec, name)):
            continue
        m.sql = new_sql
        if is_harmless(spec):
            kept.append(dict(model=name, kind=kind))
        else:
            m.sql = old_sql
    return kept


HERRING_MSGS = ["Change {col} logic in {model}", "Fix {col} handling in {model} after the upstream change",
                "Rework {col} calculation in {model}"]


def git_log(spec: ProjectSpec, rng: random.Random, n_harmless: int, culprit: dict | None,
            herring: dict | None = None) -> tuple[str, bool]:
    """Fake `git log` text. `culprit` = {"model", "col"} or None. Returns (text, culprit_included).
    `herring` = {"model", "col"} (v2 misleading evidence): the newest entry blames that innocent model."""
    models = list(spec.models)
    entries = []
    for _ in range(n_harmless):
        mname = rng.choice(models)
        col = rng.choice(spec.models[mname].cols).name
        entries.append(rng.choice(HARMLESS_MSGS).format(model=mname, col=col) + f"|{spec.models[mname].path}")
    included = bool(culprit) and rng.random() < 0.5
    if included:
        msg = rng.choice(CULPRIT_MSGS).format(model=culprit["model"], col=culprit["col"])
        entries.insert(rng.randint(0, len(entries)), msg + f"|{spec.models[culprit['model']].path}")
    if herring:
        msg = rng.choice(HERRING_MSGS).format(model=herring["model"], col=herring["col"])
        entries.insert(0, msg + f"|{spec.models[herring['model']].path}")
    when = dt.datetime(2025, 1, 20, 17, 0)
    lines = ["# Output of `git log --stat -n 30`, pasted by the on-call bot. The repository history itself",
             "# is not available in this workspace.", ""]
    for e in entries:
        msg, path = e.split("|")
        when -= dt.timedelta(hours=rng.randint(3, 40), minutes=rng.randint(0, 59))
        sha = "%040x" % rng.getrandbits(160)
        lines += [f"commit {sha}", f"Author: {rng.choice(AUTHORS)} <{'eng'}@example.com>",
                  f"Date:   {when:%a %b %d %H:%M:%S %Y} +0000", "", f"    {msg}", "",
                  f" {path} | {rng.randint(1, 9)} {'+-'[rng.randint(0, 1)] * rng.randint(1, 4)}", ""]
    return "\n".join(lines) + "\n", included
