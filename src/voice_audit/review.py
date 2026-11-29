"""Human review decisions, stored next to the machine verdict and never overwriting it.

A reviewer (lender compliance) records CONFIRM / DISMISS / ESCALATE against a specific finding.
Every decision is kept as history; the latest decision per finding determines the final status.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import Verdict


class ReviewDecision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    call_id: str
    rule_id: str
    decision: Literal["CONFIRM", "DISMISS", "ESCALATE"]
    reviewer_id: str = Field(min_length=1)
    decided_at: datetime
    reason: str = ""


class ReviewedVerdict(BaseModel):
    call_id: str
    machine: Verdict
    reviews: list[ReviewDecision]
    final_status: Literal["PASS", "FLAG", "REVIEW", "CONFIRMED", "DISMISSED", "ESCALATED"]


class RejectedReview(BaseModel):
    review: ReviewDecision
    reason: str


def _final_status(machine: Verdict, latest: dict[str, ReviewDecision]) -> str:
    if not latest:
        return machine.status
    decisions = {d.decision for d in latest.values()}
    if "ESCALATE" in decisions:
        return "ESCALATED"
    if "CONFIRM" in decisions:
        return "CONFIRMED"
    actionable = {f.rule_id for f in machine.findings if f.needs_review or f.severity.rank >= 1}
    if actionable <= set(latest):
        return "DISMISSED"
    return machine.status


def apply_reviews(verdicts: list[Verdict], decisions: list[ReviewDecision]):
    """Returns (reviewed verdicts, rejected decisions). A decision must refer to an existing finding."""
    by_call = {v.call_id: v for v in verdicts}
    history: dict[str, list[ReviewDecision]] = {}
    rejected: list[RejectedReview] = []
    for d in sorted(decisions, key=lambda d: (d.decided_at, d.call_id, d.rule_id, d.reviewer_id)):
        v = by_call.get(d.call_id)
        if v is None:
            rejected.append(RejectedReview(review=d, reason="unknown call_id"))
        elif d.rule_id not in {f.rule_id for f in v.findings}:
            rejected.append(RejectedReview(review=d, reason="no such finding on this call"))
        else:
            history.setdefault(d.call_id, []).append(d)

    reviewed = []
    for v in verdicts:
        hist = history.get(v.call_id, [])
        latest = {d.rule_id: d for d in hist}
        reviewed.append(ReviewedVerdict(call_id=v.call_id, machine=v, reviews=hist,
                                        final_status=_final_status(v, latest)))
    return reviewed, rejected


def load_jsonl(path: str | Path, model):
    with open(path, encoding="utf-8") as fh:
        return [model.model_validate_json(line) for line in fh if line.strip()]


def write_jsonl(path: str | Path, items) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n")
