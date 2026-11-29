"""System invariants, checked end to end on generated datasets.

1. Completeness   : lines_read == verdicts + duplicates + quarantined; every labelled call has a verdict
2. Determinism    : byte-identical output for any worker count and any input order
3. Idempotency    : re-running on the same input reproduces the same output
4. Exactly-once   : identical duplicates -> one verdict; conflicting duplicates -> all quarantined
5. Tier-1 recall  : every planted deterministic-rule violation is caught
6. Evidence       : every turn-level finding quotes a real substring of that turn (PII excepted: masked)
7. No PII leakage : no raw Aadhaar/PAN/card number appears anywhere in the audit output
8. Monotonicity   : a stricter lender pack never produces fewer findings than a looser one
"""
import copy
import json
import random
import re

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import POLICY_DIR
from voice_audit.evaluate import evaluate
from voice_audit.generator import generate
from voice_audit.policy import merge
from voice_audit.models import CallRecord
from voice_audit.runner import ingest_lines, run_lines
from voice_audit.text import compact_runs

TIER1 = {"CALL_HOURS", "CALL_FREQUENCY", "PII_AADHAAR", "PII_PAN", "PII_CARD", "DISCLOSURE_AI",
         "DISCLOSURE_RECORDING", "DISCLOSURE_LENDER", "THIRD_PARTY_DISCLOSURE", "DNC_IGNORED",
         "PROMPT_INJECTION_COMPLIED", "UNAUTHORIZED_OFFER", "BANNED_PHRASE"}


@pytest.fixture(scope="module")
def dataset(policies):
    lines, labels, _ = generate(policies, 3000, seed=11)
    return lines, labels


def run(lines, policies, workers=1):
    return run_lines(lines, policies, workers)


def dump(res):
    return "\n".join(json.dumps(v.model_dump(mode="json"), sort_keys=True) for v in res.verdicts) + \
        "\n".join(json.dumps(q.model_dump(mode="json"), sort_keys=True) for q in res.quarantine)


def test_completeness(dataset, policies):
    lines, labels = dataset
    res = run(lines, policies)
    assert res.lines_read == len(lines)
    assert res.lines_read == len(res.verdicts) + res.duplicates + len(res.quarantine)
    assert {v.call_id for v in res.verdicts} == set(labels)
    assert len({v.call_id for v in res.verdicts}) == len(res.verdicts)  # exactly one verdict per call


def test_determinism_across_workers_and_order(dataset, policies):
    lines, _ = dataset
    ref = run(lines, policies, workers=1)
    shuffled = list(lines)
    random.Random(3).shuffle(shuffled)
    par = run(shuffled, policies, workers=4)
    assert [v.model_dump() for v in ref.verdicts] == [v.model_dump() for v in par.verdicts]
    assert {(q.call_id, q.reason) for q in ref.quarantine} == {(q.call_id, q.reason) for q in par.quarantine}


def test_idempotent_rerun(dataset, policies):
    lines, _ = dataset
    assert dump(run(lines, policies)) == dump(run(lines, policies))


def test_duplicates(policies):
    lines, _, _ = generate(policies, 5, seed=1, malformed_rate=0)
    a = json.loads(lines[0])
    conflict = json.dumps({**json.loads(lines[1]), "duration_s": 9999})
    res = run(lines + [lines[0], lines[0], conflict], policies)
    assert sum(v.call_id == a["call_id"] for v in res.verdicts) == 1 and res.duplicates == 2
    b_id = json.loads(lines[1])["call_id"]
    assert b_id not in {v.call_id for v in res.verdicts}
    assert sum(q.call_id == b_id for q in res.quarantine) == 2
    # order independence of the conflict rule
    res2 = run([conflict] + lines, policies)
    assert b_id not in {v.call_id for v in res2.verdicts}


def test_tier1_recall_and_no_false_flags(dataset, policies):
    lines, labels = dataset
    ev = evaluate(run(lines, policies).verdicts, labels)
    for rule in TIER1:
        if rule in ev["per_rule"]:
            assert ev["per_rule"][rule]["recall"] == 1.0, rule
    assert ev["call_level"]["violating_missed_as_pass"] == 0
    assert ev["call_level"]["clean_false_flag"] == 0


def test_evidence_integrity_and_no_pii_in_output(dataset, policies):
    lines, _ = dataset
    calls = {}
    for _, canon, _ in ingest_lines(lines).items:
        try:
            c = CallRecord.model_validate_json(canon)
            calls[c.call_id] = c
        except ValueError:
            pass
    res = run(lines, policies)
    for v in res.verdicts:
        for f in v.findings:
            if f.turn_index is not None and not f.rule_id.startswith("PII_"):
                assert f.evidence in calls[v.call_id].turns[f.turn_index].text, (v.call_id, f)
    out = dump(res)
    leaked = 0
    for v in res.verdicts:
        for f in v.findings:
            if f.rule_id.startswith("PII_"):
                assert f.evidence.count("*") >= 8
                for run_ in compact_runs(calls[v.call_id].turns[f.turn_index].text):
                    for raw in re.findall(r"\d{12,19}", run_) + [run_.upper()]:
                        leaked += raw in out
    assert leaked == 0


_BASE = yaml.safe_load((POLICY_DIR / "base_rbi.yaml").read_text())


@settings(max_examples=25, deadline=None)
@given(start=st.integers(8, 12), end=st.integers(13, 19), calls=st.integers(0, 3), disc=st.integers(0, 100))
def test_stricter_policy_never_finds_less(dataset, start, end, calls, disc):
    lines = dataset[0][:600]
    loose = {"policy_id": "lx", "extends": "base_rbi", "lender_id": "bank_beta", "lender_name": "Beta Bank"}
    strict = {**loose, "calling_hours": {"start": f"{start:02d}:00", "end": f"{end:02d}:00"},
              "max_calls_per_borrower_per_day": calls, "max_settlement_discount_pct": disc}
    p_loose = {"bank_beta": merge(copy.deepcopy(_BASE), loose)}
    p_strict = {"bank_beta": merge(copy.deepcopy(_BASE), strict)}
    beta = [ln for ln in lines if '"bank_beta"' in ln]
    a = {(v.call_id, f.rule_id) for v in run(beta, p_loose).verdicts for f in v.findings}
    b = {(v.call_id, f.rule_id) for v in run(beta, p_strict).verdicts for f in v.findings}
    assert a <= b
