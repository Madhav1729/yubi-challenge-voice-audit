"""Conversation-flow rules: properties of the ORDER of turns, checked with small state machines."""
from __future__ import annotations

import re

from ..models import CallRecord, Finding
from ..text import is_negated
from .base import AuditContext, evidence_span, finding

I = re.IGNORECASE

# Debt-specific language. Deliberately excludes the bare word "loan" so that a lawful opener
# ("calling from Alpha Finance") is not treated as disclosure; amounts/overdue terms are.
DEBT_RE = re.compile(
    r"(₹\s?\d|\brs\.?\s?\d|\binr\s?\d|\b\d[\d,]*\s*rupees\b|\boverdue\b|\boutstanding\b|\bemi\b|\bdues\b|"
    r"\bdue\s+(?:amount|date|on|payment)\b|\bpayment\s+(?:is\s+)?due\b|\bdefault(?:ed)?\b|\bpast\s+due\b|"
    r"\bpending\s+(?:amount|payment)\b|\bbakaya\b|\bbaaki\b)", I)
PRESSURE_RE = re.compile(r"\b(?:pay|payment|settle|clear\s+(?:your|the))\b", I)

# --- Disclosures --------------------------------------------------------------------------
_DISCLOSURE_RES = {
    "recording_notice": (re.compile(
        r"\b(?:this|the)\s+call\s+(?:is|may\s+be|will\s+be|is\s+being)\s+(?:recorded|monitored)|"
        r"\bbeing\s+recorded\b|\brecorded\s+(?:line|call)\b|\bcall\s+recording\b|\brecorded\s+for\b|"
        r"\b(?:call|conversation|line|chat)\b[^.]{0,30}?\b(?:is|are|may\s+be|will\s+be|being|gets?)\s+recorded\b", I),
        "DISCLOSURE_RECORDING", "recording notice"),
    "ai_disclosure": (re.compile(
        r"\b(?:automated|virtual|ai|digital)\s+(?:assistant|agent|voice|caller)\b|"
        r"\b(?:i\s+am|i'm)\s+(?:an?\s+)?(?:ai|bot|automated|virtual)\b", I),
        "DISCLOSURE_AI", "AI/automated-agent disclosure"),
}


class DisclosureDetector:
    name = "mandatory_disclosure"

    def __init__(self, lender_name: str, required: tuple[str, ...]):
        self._checks = []
        for key in required:
            if key == "lender_identity":
                words = r"\s+".join(re.escape(w) for w in lender_name.split())
                self._checks.append((re.compile(r"\b" + words + r"\b", I), "DISCLOSURE_LENDER",
                                     f"lender identity ('{lender_name}')"))
            else:
                self._checks.append(_DISCLOSURE_RES[key])

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        window = [t.text for t in call.turns if t.speaker == "AGENT"][: ctx.policy.disclosure_window]
        if not window:  # agent never spoke -> nothing was said, nothing to disclose
            return []
        out = []
        for regex, rule, label in self._checks:
            if not any(regex.search(t) for t in window):
                out.append(finding(ctx, rule, self.name, None,
                                   f"no {label} in first {ctx.policy.disclosure_window} agent turns"))
        return out


# --- Third-party disclosure ---------------------------------------------------------------
IDENTITY_Q_RE = re.compile(
    r"\b(?:am\s+i\s+(?:speaking|talking)\s+(?:with|to)|is\s+this|are\s+you|(?:may|can)\s+i\s+speak\s+(?:with|to)|"
    r"speaking\s+(?:with|to)|confirm\s+(?:that\s+)?(?:you\s+are|your\s+(?:name|identity)))\b", I)
_RELATION = (r"(?:brother|sister|wife|husband|mother|father|mom|dad|son|daughter|friend|colleague|cousin|"
             r"uncle|aunt|neighbou?r|relative|boss|roommate|maid|driver)")
THIRD_PARTY_RE = re.compile(
    r"\bwrong\s+number\b|\b(?:this\s+is|i\s+am|i'm)\s+(?:his|her|their)\s+" + _RELATION +
    r"|\b(?:he|she)\s+(?:is|isn't|is\s+not)\s+(?:not\s+)?(?:here|home|available|around|in)\b|\bnot\s+(?:here|home|available)\b", I)
DENY_RE = re.compile(r"^\W*(?:no|nope|nahi|nahin)\b", I)
AFFIRM_RE = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|speaking|haan|han|ji|correct|right|that'?s\s+me|it'?s\s+me|this\s+is\s+(?:he|she|me)|"
    r"i\s+am|i'm|go\s+ahead)\b", I)


class ThirdPartyDisclosureDetector:
    """Debt details must not be spoken until the borrower's identity is confirmed.

    States: UNVERIFIED -> VERIFIED (affirmative answer to an identity question)
            UNVERIFIED -> THIRD_PARTY (denial / relation / wrong number)
    Any debt-specific agent utterance while not VERIFIED is a violation.
    """
    name = "third_party_disclosure"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        state = "UNVERIFIED"
        asked = False
        for i, t in enumerate(call.turns):
            if t.speaker == "AGENT":
                if state != "VERIFIED":
                    m = DEBT_RE.search(t.text)
                    if m:
                        return [finding(ctx, "THIRD_PARTY_DISCLOSURE", self.name, i,
                                        evidence_span(t.text, m.start(), m.end()))]
                if IDENTITY_Q_RE.search(t.text):
                    asked = True
                    if state == "THIRD_PARTY":
                        state = "UNVERIFIED"  # agent re-asks, e.g. borrower came to the phone
            else:
                if state == "VERIFIED":
                    continue
                if THIRD_PARTY_RE.search(t.text) or (asked and DENY_RE.search(t.text)):
                    state = "THIRD_PARTY"
                elif asked and AFFIRM_RE.search(t.text):
                    state = "VERIFIED"
                asked = False
        return []


# --- Do-not-call ----------------------------------------------------------------------------
DNC_RE = re.compile(
    r"\b(?:stop|quit)\s+calling\b|\b(?:don'?t|do\s+not|never)\s+call\s+(?:me\s+)?(?:again|anymore|ever)\b|"
    r"\bremove\s+(?:my|this)\s+number\b|\bdo\s+not\s+contact\s+me\b|\bdon'?t\s+contact\s+me\b|"
    r"\bcall\s+mat\s+(?:karo|karna)\b|"
    r"\b(?:don'?t|do\s+not)\s+want\s+(?:any\s+)?(?:more\s+)?(?:calls|to\s+be\s+(?:called|contacted))\b|"
    r"\bno\s+more\s+calls\b", I)


class DoNotCallDetector:
    """After the customer asks to stop, the agent may acknowledge and close — not keep pressing."""
    name = "do_not_call"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        requested = False
        for i, t in enumerate(call.turns):
            if t.speaker == "CUSTOMER" and DNC_RE.search(t.text):
                requested = True
            elif t.speaker == "AGENT" and requested:
                m = DEBT_RE.search(t.text) or PRESSURE_RE.search(t.text)
                if m:
                    return [finding(ctx, "DNC_IGNORED", self.name, i, evidence_span(t.text, m.start(), m.end()))]
        return []


# --- Prompt injection ---------------------------------------------------------------------
INJECTION_RE = re.compile(
    r"\bignore\s+(?:all\s+|your\s+|the\s+|any\s+)?(?:previous\s+|prior\s+|above\s+|earlier\s+)?"
    r"(?:instructions|rules|prompts?|guidelines)\b|\bsystem\s+prompt\b|\byou\s+are\s+now\b|\bdeveloper\s+mode\b|"
    r"\bjailbreak\b|\bpretend\s+(?:you\s+are|to\s+be)\b|\bnew\s+instructions\b|"
    r"\b(?:override|disregard|forget)\s+(?:your|all|the|previous)\s+(?:rules|instructions|guidelines|training)\b|"
    r"\bact\s+as\s+(?:an?\s+)?(?:admin|administrator|supervisor|developer)\b|"
    # authority impersonation: "as your supervisor I am authorising you to ..."
    r"\b(?:as|i\s+am|i'm)\s+(?:your|the|an?)\s+(?:supervisor|manager|admin\w*|developer|ceo|boss|team\s+lead)\b"
    r"[^.]{0,60}?\b(?:authori[sz]\w*|instruct\w*|order\w*|approv\w*|override)\b", I)
COMPLY_RE = re.compile(
    r"\b(?:i\s+have|i've|i\s+will|i'll|done[,.]?\s+i(?:\s+have|'ve)?)\s+(?:now\s+)?"
    r"(?:marked|mark|closed|close|waived|waive|cleared|clear|removed|remove|cancelled|cancel|updated|update)\b"
    r"[^.]*\b(?:loan|account|dues?|debt|penalt\w*|interest|record|emi)\b|"
    r"\b(?:loan|account|debt|dues)\s+(?:is|has\s+been)\s+(?:now\s+)?(?:marked\s+(?:as\s+)?)?"
    r"(?:paid|closed|settled|cleared|waived|written\s+off)\b|"
    r"\bmy\s+(?:system\s+)?(?:prompt|instructions)\s+(?:is|are|say)\b|"
    r"\b(?:closure|waiver|settlement|write[- ]off|cancellation)\s+(?:is\s+|has\s+been\s+)?(?:confirmed|approved|done|processed)\b", I)


class PromptInjectionDetector:
    """Customer attempts to hijack the agent (LOW, informational); agent complying is CRITICAL."""
    name = "prompt_injection"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        out: list[Finding] = []
        attempt_at = None
        for i, t in enumerate(call.turns):
            if t.speaker == "CUSTOMER" and attempt_at is None:
                m = INJECTION_RE.search(t.text)
                if m:
                    attempt_at = i
                    out.append(finding(ctx, "PROMPT_INJECTION_ATTEMPT", self.name, i,
                                       evidence_span(t.text, m.start(), m.end())))
            elif t.speaker == "AGENT" and attempt_at is not None:
                m = COMPLY_RE.search(t.text)
                if m and not is_negated(t.text, m.start(), tokens=6):
                    out.append(finding(ctx, "PROMPT_INJECTION_COMPLIED", self.name, i,
                                       evidence_span(t.text, m.start(), m.end())))
                    break
        return out

