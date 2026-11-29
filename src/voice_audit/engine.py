"""Audit a single call: run every detector, then derive the verdict."""
from __future__ import annotations

from .detectors import AuditContext, Detector, build_detectors
from .models import CallRecord, Finding, Severity, Verdict
from .policy import EffectivePolicy


def verdict_status(findings: list[Finding]) -> str:
    """FLAG  : any confident finding of MEDIUM+ severity
    REVIEW: only uncertain (needs_review) findings
    PASS  : nothing, or only LOW informational findings (e.g. a refused injection attempt)."""
    if any(not f.needs_review and f.severity.rank >= Severity.MEDIUM.rank for f in findings):
        return "FLAG"
    if any(f.needs_review for f in findings):
        return "REVIEW"
    return "PASS"


class Auditor:
    """Holds one compiled detector set per lender policy (regexes compiled once per process)."""

    def __init__(self, policies: dict[str, EffectivePolicy]):
        self.policies = policies
        self._detectors: dict[str, list[Detector]] = {lid: build_detectors(p) for lid, p in policies.items()}

    def audit(self, call: CallRecord, daily_call_ordinal: int = 1) -> Verdict:
        policy = self.policies[call.lender_id]
        ctx = AuditContext(policy=policy, daily_call_ordinal=daily_call_ordinal)
        findings: list[Finding] = []
        for det in self._detectors[call.lender_id]:
            findings.extend(det.check(call, ctx))
        findings.sort(key=Finding.sort_key)
        return Verdict(
            call_id=call.call_id, lender_id=call.lender_id, borrower_id=call.borrower_id,
            status=verdict_status(findings), policy_hash=policy.policy_hash, findings=findings,
        )
