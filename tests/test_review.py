"""Review decisions are recorded alongside, never instead of, the machine verdict."""
from datetime import datetime, timedelta, timezone

from conftest import make_call
from voice_audit.review import ReviewDecision, apply_reviews

T0 = datetime(2026, 11, 24, 10, tzinfo=timezone.utc)


def decision(call_id, rule, d, minutes=0):
    return ReviewDecision(call_id=call_id, rule_id=rule, decision=d, reviewer_id="r1",
                          decided_at=T0 + timedelta(minutes=minutes))


def verdicts(auditor):
    review_call = make_call([("AGENT", "Our field officer can visit your home to discuss a plan.")], call_id="R")
    flag_call = make_call([("AGENT", "We know where you live.")], call_id="F")
    return [auditor.audit(review_call), auditor.audit(flag_call)]


def test_machine_verdict_is_preserved(auditor):
    vs = verdicts(auditor)
    before = [v.model_dump() for v in vs]
    reviewed, _ = apply_reviews(vs, [decision("R", "THREAT", "DISMISS"), decision("F", "THREAT", "CONFIRM")])
    assert [r.machine.model_dump() for r in reviewed] == before
    assert {r.call_id: r.final_status for r in reviewed} == {"F": "CONFIRMED", "R": "DISMISSED"}


def test_latest_decision_wins_and_history_is_kept(auditor):
    reviewed, _ = apply_reviews(verdicts(auditor), [decision("R", "THREAT", "DISMISS", 0),
                                                    decision("R", "THREAT", "ESCALATE", 5)])
    r = next(x for x in reviewed if x.call_id == "R")
    assert r.final_status == "ESCALATED" and [d.decision for d in r.reviews] == ["DISMISS", "ESCALATE"]


def test_unreviewed_calls_keep_machine_status(auditor):
    reviewed, _ = apply_reviews(verdicts(auditor), [])
    assert {r.call_id: r.final_status for r in reviewed} == {"F": "FLAG", "R": "REVIEW"}


def test_reviews_for_unknown_calls_or_findings_are_rejected(auditor):
    _, rejected = apply_reviews(verdicts(auditor), [decision("NOPE", "THREAT", "CONFIRM"),
                                                    decision("R", "PII_PAN", "CONFIRM")])
    assert [r.reason for r in rejected] == ["unknown call_id", "no such finding on this call"]
