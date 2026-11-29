"""Detector plugin contract.

Every check implements `check(call, ctx) -> list[Finding]`. Detectors are pure functions of
(call, policy, per-borrower call ordinal): no I/O, no clocks, no randomness. That purity is what
makes verdicts reproducible and lets us shard calls across processes freely.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..models import CallRecord, Finding
from ..policy import EffectivePolicy

MAX_EVIDENCE = 300


@dataclass(frozen=True)
class AuditContext:
    policy: EffectivePolicy
    daily_call_ordinal: int  # 1 = first call to this borrower (for this lender) on this local date


class Detector(Protocol):
    name: str

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]: ...


def evidence_span(text: str, start: int, end: int) -> str:
    """Exact substring of the turn around [start, end), capped in length (always a true substring)."""
    if len(text) <= MAX_EVIDENCE:
        return text
    lo = max(0, start - 60)
    return text[lo:min(len(text), max(end, lo + 1) + 60)][:MAX_EVIDENCE]


def finding(ctx: AuditContext, rule_id: str, detector: str, turn_index: int | None, evidence: str,
            confidence: float = 1.0, needs_review: bool = False) -> Finding:
    return Finding(
        rule_id=rule_id, severity=ctx.policy.severity(rule_id), turn_index=turn_index,
        evidence=evidence, detector=detector, confidence=round(min(1.0, confidence), 4),
        needs_review=needs_review,
    )
