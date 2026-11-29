"""Frequency limits across batches and restarts (durable state)."""
import json

from voice_audit.runner import run_lines
from voice_audit.state import FrequencyStore

OPEN = ("Hello, this is Asha, an automated assistant calling on behalf of Alpha Finance. "
        "This call is being recorded.")


def line(call_id, started, borrower="B1"):
    return json.dumps({
        "call_id": call_id, "lender_id": "nbfc_alpha", "borrower_id": borrower, "started_at": started,
        "duration_s": 60, "turns": [{"speaker": "AGENT", "text": OPEN}],
    })


def flagged(res):
    return sorted(v.call_id for v in res.verdicts for f in v.findings if f.rule_id == "CALL_FREQUENCY")


DAY = "2026-11-23T{}:00:00+05:30"
BATCH1 = [line("A", DAY.format(10)), line("B", DAY.format(11))]  # Alpha allows 2 calls/day


def test_limit_holds_across_restart(policies, tmp_path):
    db = tmp_path / "state.db"
    assert flagged(run_lines(BATCH1, policies, state_path=db)) == []
    # new process / restart: only the file persists
    assert flagged(run_lines([line("C", DAY.format(12))], policies, state_path=db)) == ["C"]


def test_without_state_each_batch_starts_from_zero(policies):
    run_lines(BATCH1, policies)
    assert flagged(run_lines([line("C", DAY.format(12))], policies)) == []


def test_reprocessing_is_idempotent(policies, tmp_path):
    db = tmp_path / "state.db"
    first = run_lines(BATCH1, policies, state_path=db)
    again = run_lines(BATCH1, policies, state_path=db)
    assert [v.model_dump() for v in first.verdicts] == [v.model_dump() for v in again.verdicts]
    assert FrequencyStore(db).count() == 2


def test_late_arriving_call_still_counts(policies, tmp_path):
    db = tmp_path / "state.db"
    run_lines(BATCH1, policies, state_path=db)
    assert flagged(run_lines([line("EARLY", DAY.format("09"))], policies, state_path=db)) == ["EARLY"]


def test_counts_are_per_local_day_and_borrower(policies, tmp_path):
    db = tmp_path / "state.db"
    run_lines(BATCH1, policies, state_path=db)
    nxt = [line("D", "2026-11-24T10:00:00+05:30"), line("E", DAY.format(12), borrower="B2")]
    assert flagged(run_lines(nxt, policies, state_path=db)) == []


def test_parallel_workers_match_single_worker(policies, tmp_path):
    batch = [line(f"X{i}", DAY.format(10 + i % 8), borrower=f"B{i % 5}") for i in range(40)]
    one = run_lines(batch, policies, workers=1, state_path=tmp_path / "a.db")
    many = run_lines(batch, policies, workers=3, state_path=tmp_path / "b.db")
    assert [v.model_dump() for v in one.verdicts] == [v.model_dump() for v in many.verdicts]
    assert FrequencyStore(tmp_path / "a.db").count() == FrequencyStore(tmp_path / "b.db").count() == 40
