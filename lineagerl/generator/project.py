"""Render a ProjectSpec + seed CSVs into dbt project files (a dict of relative path -> text)."""
from __future__ import annotations

import hashlib
import json

from lineagerl.generator.builders import ProjectSpec

PROFILE = """{name}:
  target: dev
  outputs:
    dev:
      type: duckdb
      path: {name}.duckdb
      threads: 4
"""


def _yaml_list(vals: list[str]) -> str:
    return "[" + ", ".join(json.dumps(v) for v in vals) + "]"


def dbt_project_yml(spec: ProjectSpec) -> str:
    lines = [f"name: {spec.name}", "version: '1.0'", "config-version: 2", f"profile: {spec.name}",
             'model-paths: ["models"]', 'seed-paths: ["seeds"]', 'test-paths: ["tests"]', "",
             "models:", f"  {spec.name}:", "    +materialized: table", "", "seeds:", f"  {spec.name}:"]
    for s in spec.seeds.values():
        types = ", ".join(f'{c}: "{t}"' for c, t in s.cols)
        lines += [f"    {s.name}:", f"      +column_types: {{{types}}}"]
    return "\n".join(lines) + "\n"


def schema_yml(spec: ProjectSpec) -> str:
    by_model: dict[str, dict[str, list[str]]] = {}
    for t in spec.schema_tests:
        cols = by_model.setdefault(t.model, {})
        if t.test in ("not_null", "unique"):
            entry = t.test
        elif t.test == "accepted_values":
            entry = f"{{accepted_values: {{arguments: {{values: {_yaml_list(t.values)}}}}}}}"
        elif t.test == "relationships":
            entry = f"{{relationships: {{arguments: {{to: \"ref('{t.to[0]}')\", field: {t.to[1]}}}}}}}"
        else:
            raise ValueError(t.test)
        cols.setdefault(t.column, []).append(entry)
    lines = ["version: 2", "models:"]
    for name, m in spec.models.items():
        lines.append(f"  - name: {name}")
        if m.description:
            lines.append(f"    description: {json.dumps(m.description)}")
        if name in by_model:
            lines.append("    columns:")
            for col, tests in by_model[name].items():
                lines.append(f"      - name: {col}")
                lines.append(f"        data_tests: [{', '.join(tests)}]")
    return "\n".join(lines) + "\n"


def render_files(spec: ProjectSpec, seed_csv: dict[str, str], models: dict[str, str] | None = None) -> dict[str, str]:
    files = {"dbt_project.yml": dbt_project_yml(spec), "profiles.yml": PROFILE.format(name=spec.name),
             "models/schema.yml": schema_yml(spec)}
    for name, m in spec.models.items():
        files[m.path] = (models or {}).get(name, m.sql)
    for s in spec.seeds.values():
        files[s.path] = seed_csv[s.name]
    for t in spec.singular_tests:
        files[f"tests/{t.name}.sql"] = t.sql
    return files


def files_digest(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode() + b"\0" + files[k].encode() + b"\0")
    return h.hexdigest()[:24]
