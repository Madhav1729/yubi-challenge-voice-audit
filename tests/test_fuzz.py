"""Robustness: arbitrary input must never crash the pipeline or break input accounting."""
import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import make_call
from voice_audit.runner import run_lines

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=10), c, max_size=5), max_leaves=15)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.one_of(st.text(max_size=200), json_values.map(json.dumps)), max_size=20))
def test_garbage_lines_never_crash_and_are_accounted(policies, lines):
    res = run_lines(lines, policies, workers=1)
    assert res.lines_read == len(lines) == len(res.verdicts) + res.duplicates + len(res.quarantine)


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(st.sampled_from(["AGENT", "CUSTOMER"]), st.text(max_size=300)), min_size=1, max_size=12))
def test_arbitrary_transcripts_audit_cleanly(auditor, turns):
    v = auditor.audit(make_call(turns, opening=False))
    assert v.status in {"PASS", "FLAG", "REVIEW"}
    for f in v.findings:
        if f.turn_index is not None and not f.rule_id.startswith("PII_"):
            assert f.evidence in turns[f.turn_index][1]
