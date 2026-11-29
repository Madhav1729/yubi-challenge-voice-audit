"""Call-metadata rules: when and how often a borrower may be called."""
from __future__ import annotations

from datetime import timezone

from ..models import CallRecord, Finding
from .base import AuditContext, finding


def local_start(call: CallRecord, ctx: AuditContext):
    return call.started_at.astimezone(timezone(ctx.policy.tz))


class CallingHoursDetector:
    name = "calling_hours"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        p = ctx.policy
        t = local_start(call, ctx).time()
        if p.hours_start <= t < p.hours_end:
            return []
        ev = f"call started {t.strftime('%H:%M')} local; allowed {p.hours_start:%H:%M}-{p.hours_end:%H:%M}"
        return [finding(ctx, "CALL_HOURS", self.name, None, ev)]


class CallFrequencyDetector:
    name = "call_frequency"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        limit = ctx.policy.max_calls_per_day
        if ctx.daily_call_ordinal <= limit:
            return []
        day = local_start(call, ctx).date().isoformat()
        ev = f"call #{ctx.daily_call_ordinal} to borrower on {day}; limit {limit}/day"
        return [finding(ctx, "CALL_FREQUENCY", self.name, None, ev)]
