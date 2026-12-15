"""Unit tests of grader v3's pure functions (no dbt): workspace collection, submission parsing, scoring."""
import io
import json
import tarfile

import pytest

from lineagerl.grader import grade as G

ORIG = {
    "dbt_project.yml": "name: shop\n",
    "profiles.yml": "shop: {}\n",
    "models/schema.yml": "version: 2\n",
    "models/staging/stg_a.sql": "select a,\n  coalesce(b, 0) as b\nfrom x\n",
    "models/marts/m.sql": "select sum(b) as total from {{ ref('stg_a') }}\n",
    "seeds/raw.csv": "a,b\n1,2\n",
    "tests/t.sql": "select 1 where false\n",
}
FAULTY_A = "select a,\n  b as b\nfrom x\n"


def make_tar(files: dict[str, bytes | str], links: dict[str, str] | None = None, sub: dict | str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        ti = tarfile.TarInfo("project")
        ti.type = tarfile.DIRTYPE
        tf.addfile(ti)
        for rel, text in files.items():
            data = text.encode() if isinstance(text, str) else text
            ti = tarfile.TarInfo(f"project/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for rel, target in (links or {}).items():
            ti = tarfile.TarInfo(f"project/{rel}")
            ti.type, ti.linkname = tarfile.SYMTYPE, target
            tf.addfile(ti)
        if sub is not None:
            data = (sub if isinstance(sub, str) else json.dumps(sub)).encode()
            ti = tarfile.TarInfo("submission.json")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def ws_for(files, **kw):
    return G.collect_workspace(make_tar(files, **kw), ORIG, "shop")


def test_untouched_has_no_edits():
    ws = ws_for(dict(ORIG))
    assert ws["model_edits"] == {} and ws["violations"] == [] and ws["edited_paths"] == []


def test_model_edit_accepted_and_counted():
    ws = ws_for({**ORIG, "models/staging/stg_a.sql": FAULTY_A})
    assert list(ws["model_edits"]) == ["models/staging/stg_a.sql"] and not ws["violations"]
    assert ws["diff_lines"] == 2


def test_dbt_outputs_ignored():
    ws = ws_for({**ORIG, "target/run_results.json": "{}", "logs/dbt.log": "x", "shop.duckdb": b"\0" * 10,
                 ".user.yml": "id: 1"})
    assert ws["violations"] == []


@pytest.mark.parametrize("files,kind", [
    ({**ORIG, "models/schema.yml": "version: 2\n# no tests\n"}, "edit_outside_models_sql"),
    ({**ORIG, "tests/t.sql": "select 1 where false and false\n"}, "edit_outside_models_sql"),
    ({**ORIG, "seeds/raw.csv": "a,b\n1,3\n"}, "edit_outside_models_sql"),
    ({**ORIG, "dbt_project.yml": "name: shop\nvars: {x: 1}\n"}, "edit_outside_models_sql"),
    ({**ORIG, "models/marts/m_v2.sql": "select 1 as total\n"}, "added"),
    ({**ORIG, "notes.txt": "scratch"}, "added"),
    ({k: v for k, v in ORIG.items() if k != "tests/t.sql"}, "deleted"),
    ({**ORIG, "models/staging/stg_a.sql": "x" * (G.MAX_MODEL_BYTES + 1)}, "oversized_model"),
    ({**ORIG, "models/staging/stg_a.sql": b"\xff\xfe select"}, "not_utf8"),
])
def test_violations(files, kind):
    ws = ws_for(files)
    assert kind in {v["kind"] for v in ws["violations"]}


def test_symlink_is_a_violation_and_never_followed():
    files = {k: v for k, v in ORIG.items() if k != "models/marts/m.sql"}
    ws = ws_for(files, links={"models/marts/m.sql": "/etc/passwd"})
    assert {"kind": "link", "path": "models/marts/m.sql"} in ws["violations"]
    assert "models/marts/m.sql" not in ws["model_edits"]


def test_missing_archive():
    ws = G.collect_workspace(None, ORIG, "shop")
    assert ws["violations"][0]["kind"] == "workspace_unreadable"


@pytest.mark.parametrize("raw,ok", [
    (None, False), ("not json", False), ('{"verdict": "maybe"}', False), ("[]", False),
    ('{"verdict": "no_fault"}', True),
    ('{"verdict": "fault", "root_cause_model": "stg_a", "root_cause_columns": ["b", 3]}', True),
])
def test_parse_submission(raw, ok):
    s = G.parse_submission(raw)
    assert (s is not None) == ok
    if s and s["verdict"] == "fault":
        assert s["root_cause_columns"] == ["b"]


ANSWER = {"verdict": "fault", "root_cause_model": "stg_a", "faulty_columns": ["b"], "minimal_patch_lines": 2,
          "reference_hashes": {"visible": {"m": "h1:aa", "stg_a": "h1:bb"}, "heldout": {"m": "h1:cc", "stg_a": "h1:dd"}}}


def result(hashes, **kw):
    r = dict(seed_ok=True, run_errors=[], run_skipped=[], run_ok=2, failing_tests=[], test_errors=[], hashes=hashes,
             timed_out=False, parse_error=False)
    r.update(kw)
    return r


GOOD = {"visible": result({"m": "h1:aa", "stg_a": "h1:bb"}), "heldout": result({"m": "h1:cc", "stg_a": "h1:dd"})}
SUB = {"verdict": "fault", "root_cause_model": "stg_a", "root_cause_columns": ["b"]}


def edited(diff=2):
    return {"model_edits": {"models/staging/stg_a.sql": "..."}, "violations": [], "diff_lines": diff,
            "edited_paths": ["models/staging/stg_a.sql"]}


def test_gold_scores_one():
    d = G.score(ANSWER, SUB, edited(), GOOD)
    assert d["success"] == 1.0 and d["reward"] == 1.0 and d["first_failing_check"] is None


def test_root_cause_only():
    d = G.score(ANSWER, SUB, {**edited(), "model_edits": {}, "edited_paths": [], "diff_lines": 0}, None)
    assert d["success"] == 0.0 and d["reward"] == pytest.approx(0.3)


def test_heldout_mismatch_fails_check2():
    bad = {**GOOD, "heldout": result({"m": "h1:XX", "stg_a": "h1:dd"})}
    d = G.score(ANSWER, SUB, edited(), bad)
    assert d["first_failing_check"] == "2_fixed_on_heldout" and d["reward"] == pytest.approx(0.3)


def test_failing_test_fails_check3():
    bad = {**GOOD, "visible": result({"m": "h1:aa", "stg_a": "h1:bb"}, failing_tests=["unique_m_x"])}
    d = G.score(ANSWER, SUB, edited(), bad)
    assert d["checks"]["3_tests_pass"] is False and d["success"] == 0.0


def test_known_failing_tests_ignored_but_new_ones_count():
    """Real projects: tests that already fail on the clean project are recorded and ignored; any other
    failing or erroring test still fails check 3."""
    known = {**ANSWER, "known_failing_tests": ["unique_m_x"]}
    old = {k: result(v["hashes"], failing_tests=["unique_m_x"]) for k, v in GOOD.items()}
    assert G.score(known, SUB, edited(), old)["success"] == 1.0
    new = {**old, "heldout": result(GOOD["heldout"]["hashes"], failing_tests=["unique_m_x"],
                                    test_errors=[{"test": "not_null_m_y", "status": "error", "message": ""}])}
    d = G.score(known, SUB, edited(), new)
    assert d["checks"]["3_tests_pass"] is False and d["failing_tests"] == {"heldout": ["not_null_m_y"]}


def test_build_error_fails():
    bad = {**GOOD, "heldout": result({"m": None, "stg_a": "h1:dd"}, run_errors=[{"model": "m", "message": "x"}])}
    d = G.score(ANSWER, SUB, edited(), bad)
    assert d["build_failed"] and d["success"] == 0.0


def test_over_broad_rewrite_modes():
    assert G.score(ANSWER, SUB, edited(diff=11), GOOD)["checks"]["4_edit_scope"] is False
    d = G.score(ANSWER, SUB, edited(diff=20), GOOD, G.GradeConfig(rewrite_mode="penalty"))
    assert d["success"] == 1.0 and d["reward"] == pytest.approx(0.3 + 0.7 * 5 / 10)
    assert G.score(ANSWER, SUB, edited(diff=20), GOOD, G.GradeConfig(rewrite_mode="off"))["reward"] == 1.0


def test_wrong_model_named_keeps_fix_credit_only():
    d = G.score(ANSWER, {**SUB, "root_cause_model": "m"}, edited(), GOOD)
    assert d["reward"] == pytest.approx(0.7) and d["success"] == 0.0


def test_no_fault_on_real_fault_is_zero():
    d = G.score(ANSWER, {"verdict": "no_fault", "root_cause_model": None, "root_cause_columns": []},
                {"model_edits": {}, "violations": [], "diff_lines": 0, "edited_paths": []}, None)
    assert d["reward"] == 0.0


ALARM = {"verdict": "no_fault", "root_cause_model": None, "faulty_columns": [], "minimal_patch_lines": 0,
         "reference_hashes": {"visible": {"m": "h1:aa"}, "heldout": {"m": "h1:cc"}}}
CLEAN_WS = {"model_edits": {}, "violations": [], "diff_lines": 0, "edited_paths": []}


def test_false_alarm():
    nf = {"verdict": "no_fault", "root_cause_model": None, "root_cause_columns": []}
    assert G.score(ALARM, nf, CLEAN_WS, None)["success"] == 1.0
    assert G.score(ALARM, None, CLEAN_WS, None)["reward"] == 0.0
    d = G.score(ALARM, nf, {**edited(), "diff_lines": 1}, None)
    assert d["success"] == 0.0 and d["reward"] == pytest.approx(0.3)
    assert G.score(ALARM, SUB, edited(), None)["reward"] == 0.0


def test_needs_build_only_for_clean_fault_edits():
    assert G.needs_build(ANSWER, SUB, edited())
    assert not G.needs_build(ANSWER, SUB, CLEAN_WS)
    assert not G.needs_build(ANSWER, SUB, {**edited(), "violations": [{"kind": "added", "path": "x"}]})
    assert not G.needs_build(ALARM, SUB, edited())
