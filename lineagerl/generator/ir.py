"""Typed IR for generated dbt projects.

A model is built by a *builder* (stage, derive, join, union, aggregate, dedup). Builders emit the
SQL text, the column-level lineage and the fault *sites* together, so the answer key never has to
be written by hand. A fault site is an exact text substitution (old -> new) inside one model's SQL;
applying it plants the fault and reversing it is the minimal patch.

Column kinds: int, dec, date, ts, str, bool. Roles are free-form semantic tags used by the
procedural filler and the fault library (pk, fk:<entity>, money, qty, cat, date, flag, ...).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REF_RE = re.compile(r"\{\{\s*ref\(\s*['\"]([A-Za-z0-9_]+)['\"]\s*\)\s*\}\}")


@dataclass
class Col:
    name: str
    kind: str
    role: str = ""
    lineage: list[tuple[str, str]] = field(default_factory=list)
    """Direct parents: (model or 'seed.<name>', column)."""


@dataclass
class FaultSite:
    fault_type: str
    old: str
    new: str
    note: str = ""
    """Short description, for the decision log and analysis only (never shown to the agent)."""


@dataclass
class Model:
    name: str
    layer: str  # staging | intermediate | marts
    sql: str
    cols: list[Col]
    parents: list[str]
    sites: list[FaultSite] = field(default_factory=list)
    description: str = ""
    grain: list[str] = field(default_factory=list)
    """Row key of an aggregate (its group-by columns); empty when unknown."""

    def col(self, name: str) -> Col:
        for c in self.cols:
            if c.name == name:
                return c
        raise KeyError(f"{self.name}.{name}")

    @property
    def colnames(self) -> list[str]:
        return [c.name for c in self.cols]

    @property
    def path(self) -> str:
        return f"models/{self.layer}/{self.name}.sql"


@dataclass
class Seed:
    name: str
    cols: list[tuple[str, str]]  # (name, dbt/duckdb type)

    @property
    def path(self) -> str:
        return f"seeds/{self.name}.csv"


@dataclass
class Expr:
    """One output column of a select list.

    sql:   expression text over the input aliases/columns.
    deps:  input columns it reads, as names (single input) or (alias, name) (joins).
    sites: fault sites whose `old` text lies inside this expression.
    """
    out: str
    sql: str
    kind: str
    role: str = ""
    deps: list = field(default_factory=list)
    sites: list[FaultSite] = field(default_factory=list)

    def select_item(self) -> str:
        bare = self.sql.split(".")[-1]
        return self.sql if bare == self.out and re.fullmatch(r"[\w.]+", self.sql) else f"{self.sql} as {self.out}"


def ref(name: str) -> str:
    return "{{ ref('" + name + "') }}"


def render(sql: str, resolve=None) -> str:
    """Replace dbt refs with table names (the in-process executor's view of a model).
    `resolve` maps a model name to the (quoted) relation to read; default: the bare name."""
    return REF_RE.sub(lambda m: resolve(m.group(1)) if resolve else m.group(1), sql)


def refs_in(sql: str) -> list[str]:
    return sorted(set(REF_RE.findall(sql)))
