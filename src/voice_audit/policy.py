"""Policy loading and the monotonic merge of lender packs over the regulatory base.

Invariant enforced here: a lender pack can only make the effective policy STRICTER
than the base. Any attempt to loosen a rule is rejected at load time, so a bad
config can never reach the audit path.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import time, timedelta
from pathlib import Path

import yaml

from .models import Severity

KNOWN_DISCLOSURES = {"recording_notice", "ai_disclosure", "lender_identity"}

_BASE_KEYS = {
    "policy_id", "version", "timezone_offset", "calling_hours", "max_calls_per_borrower_per_day",
    "disclosure_window_agent_turns", "mandatory_disclosures", "max_settlement_discount_pct",
    "severities", "banned_phrases",
}
_LENDER_KEYS = {
    "policy_id", "extends", "version", "lender_id", "lender_name", "calling_hours",
    "max_calls_per_borrower_per_day", "disclosure_window_agent_turns", "mandatory_disclosures",
    "max_settlement_discount_pct", "severities", "banned_phrases",
}


class PolicyError(ValueError):
    """Raised when a policy file is malformed or attempts to loosen the base."""


@dataclass(frozen=True)
class EffectivePolicy:
    lender_id: str
    lender_name: str
    chain: tuple[str, ...]  # e.g. ("base_rbi@2026.11.1", "lender_nbfc_alpha@2026.11.1")
    tz: timedelta
    hours_start: time
    hours_end: time
    max_calls_per_day: int
    disclosure_window: int
    mandatory_disclosures: tuple[str, ...]
    max_discount_pct: float
    severities: dict[str, Severity]
    banned_phrases: tuple[str, ...]
    policy_hash: str = field(default="")

    def severity(self, rule_id: str) -> Severity:
        return self.severities[rule_id]


def _parse_hhmm(s: str, where: str) -> time:
    if not isinstance(s, str) or not re.fullmatch(r"\d{2}:\d{2}", s):
        raise PolicyError(f"{where}: expected HH:MM, got {s!r}")
    h, m = map(int, s.split(":"))
    if h > 23 or m > 59:
        raise PolicyError(f"{where}: invalid time {s!r}")
    return time(h, m)


def _parse_offset(s: str) -> timedelta:
    m = re.fullmatch(r"([+-])(\d{2}):(\d{2})", str(s))
    if not m:
        raise PolicyError(f"timezone_offset: expected ±HH:MM, got {s!r}")
    sign = 1 if m.group(1) == "+" else -1
    return sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))


def _check_regexes(phrases: list, where: str) -> list[str]:
    if not isinstance(phrases, list):
        raise PolicyError(f"{where}: banned_phrases must be a list")
    for p in phrases:
        try:
            re.compile(p)
        except (re.error, TypeError) as e:
            raise PolicyError(f"{where}: invalid regex {p!r}: {e}") from e
    return list(phrases)


def _int(v, where: str, lo: int = 0) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < lo:
        raise PolicyError(f"{where}: expected integer >= {lo}, got {v!r}")
    return v


def merge(base: dict, lender: dict) -> EffectivePolicy:
    """Merge a lender pack over the base, rejecting anything that loosens a rule."""
    bad = set(base) - _BASE_KEYS
    if bad:
        raise PolicyError(f"base: unknown keys {sorted(bad)}")
    lid = lender.get("policy_id", "?")
    bad = set(lender) - _LENDER_KEYS
    if bad:
        raise PolicyError(f"{lid}: unknown or non-overridable keys {sorted(bad)}")
    for req in ("lender_id", "lender_name"):
        if not lender.get(req):
            raise PolicyError(f"{lid}: missing {req}")

    # --- calling hours: window may only shrink
    b_start = _parse_hhmm(base["calling_hours"]["start"], "base.calling_hours.start")
    b_end = _parse_hhmm(base["calling_hours"]["end"], "base.calling_hours.end")
    lh = lender.get("calling_hours", {})
    start = _parse_hhmm(lh.get("start", base["calling_hours"]["start"]), f"{lid}.calling_hours.start")
    end = _parse_hhmm(lh.get("end", base["calling_hours"]["end"]), f"{lid}.calling_hours.end")
    if start < b_start or end > b_end:
        raise PolicyError(f"{lid}: calling window {start}-{end} is wider than regulatory {b_start}-{b_end}")
    if start >= end:
        raise PolicyError(f"{lid}: calling window start must be before end")

    # --- numeric ceilings: may only go down
    def ceiling(key: str, lo: int) -> int:
        b = _int(base[key], f"base.{key}", lo)
        v = _int(lender.get(key, b), f"{lid}.{key}", lo)
        if v > b:
            raise PolicyError(f"{lid}: {key}={v} loosens regulatory limit {b}")
        return v

    max_calls = ceiling("max_calls_per_borrower_per_day", 0)
    window = ceiling("disclosure_window_agent_turns", 1)
    b_disc = base["max_settlement_discount_pct"]
    disc = lender.get("max_settlement_discount_pct", b_disc)
    if not isinstance(disc, (int, float)) or isinstance(disc, bool) or not 0 <= disc <= b_disc:
        raise PolicyError(f"{lid}: max_settlement_discount_pct={disc!r} must be within [0, {b_disc}]")

    # --- disclosures and banned phrases: union only (removal is impossible by construction)
    disclosures = list(base["mandatory_disclosures"])
    for d in lender.get("mandatory_disclosures", []):
        if d not in disclosures:
            disclosures.append(d)
    unknown = set(disclosures) - KNOWN_DISCLOSURES
    if unknown:
        raise PolicyError(f"{lid}: unknown disclosures {sorted(unknown)}")
    banned = _check_regexes(base.get("banned_phrases", []), "base")
    for p in _check_regexes(lender.get("banned_phrases", []), lid):
        if p not in banned:
            banned.append(p)

    # --- severities: may only be raised
    sev: dict[str, Severity] = {}
    for rule, s in base["severities"].items():
        try:
            sev[rule] = Severity(s)
        except ValueError as e:
            raise PolicyError(f"base: bad severity {s!r} for {rule}") from e
    for rule, s in (lender.get("severities") or {}).items():
        if rule not in sev:
            raise PolicyError(f"{lid}: unknown rule {rule!r} in severities")
        try:
            new = Severity(s)
        except ValueError as e:
            raise PolicyError(f"{lid}: bad severity {s!r} for {rule}") from e
        if new.rank < sev[rule].rank:
            raise PolicyError(f"{lid}: lowering {rule} severity {sev[rule].value}->{new.value} is not allowed")
        sev[rule] = new

    pol = EffectivePolicy(
        lender_id=str(lender["lender_id"]),
        lender_name=str(lender["lender_name"]),
        chain=(f"{base['policy_id']}@{base['version']}", f"{lid}@{lender.get('version', '?')}"),
        tz=_parse_offset(base["timezone_offset"]),
        hours_start=start,
        hours_end=end,
        max_calls_per_day=max_calls,
        disclosure_window=window,
        mandatory_disclosures=tuple(disclosures),
        max_discount_pct=float(disc),
        severities=sev,
        banned_phrases=tuple(banned),
    )
    return _with_hash(pol)


def _with_hash(p: EffectivePolicy) -> EffectivePolicy:
    canon = {
        "lender_id": p.lender_id, "lender_name": p.lender_name, "chain": p.chain,
        "tz": p.tz.total_seconds(), "hours": [p.hours_start.isoformat(), p.hours_end.isoformat()],
        "max_calls": p.max_calls_per_day, "window": p.disclosure_window,
        "disclosures": p.mandatory_disclosures, "max_discount": p.max_discount_pct,
        "severities": {k: v.value for k, v in sorted(p.severities.items())},
        "banned": p.banned_phrases,
    }
    h = hashlib.sha256(json.dumps(canon, sort_keys=True).encode()).hexdigest()[:12]
    return EffectivePolicy(**{**p.__dict__, "policy_hash": h})


def load_policies(directory: str | Path) -> dict[str, EffectivePolicy]:
    """Load base + all lender packs from a directory. Returns lender_id -> EffectivePolicy."""
    directory = Path(directory)
    docs = {}
    for f in sorted(directory.glob("*.yaml")):
        with f.open() as fh:
            doc = yaml.safe_load(fh)
        if not isinstance(doc, dict) or "policy_id" not in doc:
            raise PolicyError(f"{f.name}: not a policy document")
        docs[doc["policy_id"]] = doc
    bases = [d for d in docs.values() if "extends" not in d]
    if len(bases) != 1:
        raise PolicyError(f"expected exactly one base policy, found {len(bases)}")
    out: dict[str, EffectivePolicy] = {}
    for d in docs.values():
        if "extends" not in d:
            continue
        parent = docs.get(d["extends"])
        if parent is None or "extends" in parent:
            raise PolicyError(f"{d['policy_id']}: must extend the base policy directly")
        pol = merge(parent, d)
        if pol.lender_id in out:
            raise PolicyError(f"duplicate lender_id {pol.lender_id}")
        out[pol.lender_id] = pol
    return out
