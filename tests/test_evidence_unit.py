"""Unit tests for the evidence-path diagnostics (lineagerl/grader/evidence.py)."""
from lineagerl.grader import evidence as EV

LINEAGE = {  # a -> b -> d (symptom), a -> c -> d, e -> d; c also reads seed
    "a": {"x": ["seed.raw.x"]},
    "b": {"x": ["a.x"]},
    "c": {"x": ["a.x"], "y": ["seed.raw.y"]},
    "e": {"z": ["seed.raw.z"]},
    "d": {"x": ["b.x", "c.x"], "z": ["e.z"]},
}


def test_witness_is_every_path_from_root_cause_to_symptom():
    assert EV.witness_models(LINEAGE, "a", "d") == ["a", "b", "c", "d"]
    assert EV.witness_models(LINEAGE, "e", "d") == ["d", "e"]
    assert EV.witness_models(LINEAGE, "d", "d") == ["d"]


def test_no_witness_for_false_alarms_or_unknown_models():
    assert EV.witness_models(LINEAGE, None, "d") == []
    assert EV.witness_models(LINEAGE, "zz", "d") == []


def _call(cmd):
    return {"role": "assistant", "tool_calls": [{"name": "bash", "arguments": {"command": cmd}}]}


def test_inspected_counts_commands_and_read_headers_not_listings():
    msgs = [
        _call("ls models; lrl sql \"select * from b\""),
        {"role": "tool", "content": "models/a.sql\nmodels/c.sql\nmodels/d.sql"},  # a listing: does not count
        _call("lrl read models/*.sql"),
        {"role": "tool", "content": "==> models/c.sql (3 lines) <==\nselect 1"},
    ]
    assert EV.inspected_models(msgs, ["a", "b", "c", "d"]) == {"b", "c"}


def test_names_match_as_whole_words_only():
    msgs = [_call("lrl read models/stg_orders_typed.sql")]
    assert EV.inspected_models(msgs, ["stg_orders", "stg_orders_typed"]) == {"stg_orders_typed"}


def test_recall_and_grounding():
    msgs = [_call("lrl read models/a.sql models/b.sql")]
    ev = EV.evidence(msgs, ["a", "b", "c", "d"], root_cause_correct=True)
    assert ev["evidence_recall"] == 0.5 and ev["grounded_root_cause"] is True
    ev = EV.evidence(msgs[:0], ["a", "b", "c", "d"], root_cause_correct=True)
    assert ev["evidence_recall"] == 0.0 and ev["grounded_root_cause"] is False  # a lucky guess
    ev = EV.evidence(msgs, [], root_cause_correct=False)
    assert ev["evidence_recall"] == 0.0 and ev["grounded_root_cause"] is False


def test_failing_test_symptoms_map_to_their_models():
    files = {"tests/assert_d_matches_b.sql": "select 1 from {{ ref('d') }} join {{ ref('b') }} using (x)"}
    assert EV.symptom_models("assert_d_matches_b", LINEAGE, files) == ["b", "d"]
    assert EV.symptom_models("unique_d_x", LINEAGE, files) == ["d"]
    assert EV.witness_for(LINEAGE, "a", "unique_d_x", files) == ["a", "b", "c", "d"]
    assert EV.witness_for(LINEAGE, "a", "assert_d_matches_b", files) == ["a", "b", "c", "d"]
    assert EV.symptom_models("orphan_test_x", LINEAGE, files) == []
