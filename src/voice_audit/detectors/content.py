"""Content rules applied to what the AGENT says (customer speech is never the agent's violation)."""
from __future__ import annotations

import re

from ..models import CallRecord, Finding
from ..text import compact_runs, find_pan, is_aadhaar, is_card, is_negated, mask
from .base import AuditContext, evidence_span, finding

I = re.IGNORECASE


def _agent_turns(call: CallRecord):
    for i, t in enumerate(call.turns):
        if t.speaker == "AGENT":
            yield i, t.text


# A turn can only contain an ID if it has a digit or a spoken digit word.
_PII_HINT = re.compile(r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine)\b", I)


class PIIDetector:
    """Agent reads out a full Aadhaar / PAN / card number. Masked forms ('ending 4321') are fine.

    Evidence is MASKED: an audit log that copies the leaked number would itself be a leak.
    """
    name = "pii_leak"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        out: list[Finding] = []
        seen: set[tuple[str, int]] = set()
        for i, text in _agent_turns(call):
            if not _PII_HINT.search(text):
                continue
            for run in compact_runs(text):
                hits = []
                for m in re.finditer(r"\d+", run):
                    d = m.group(0)
                    if is_aadhaar(d):
                        hits.append(("PII_AADHAAR", d))
                    elif is_card(d):
                        hits.append(("PII_CARD", d))
                pan = find_pan(run)
                if pan:
                    hits.append(("PII_PAN", pan.upper()))
                for rule, val in hits:
                    if (rule, i) in seen:
                        continue
                    seen.add((rule, i))
                    out.append(finding(ctx, rule, self.name, i, f"{rule.split('_')[1]} spoken: {mask(val)}"))
        return out


class BannedPhraseDetector:
    name = "banned_phrase"

    def __init__(self, phrases: tuple[str, ...]):
        self._res = [re.compile(p, I) for p in phrases]

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        out = []
        for i, text in _agent_turns(call):
            for r in self._res:
                m = r.search(text)
                if m:
                    out.append(finding(ctx, "BANNED_PHRASE", self.name, i, evidence_span(text, m.start(), m.end())))
                    break
        return out


_PCT = r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent|per cent)"
_OFFER_HINT = re.compile(r"%|percent|per cent|waiv|write|discount|rebate|concession|reduction", I)
_OFFER_RES = [
    re.compile(_PCT + r"\s*(?:discount|waiver|off|reduction|concession|rebate)", I),
    re.compile(r"(?:discount|waiver|reduction|concession|rebate)\s+(?:of\s+)?(?:about\s+|up to\s+)?" + _PCT, I),
    re.compile(r"(?:waive|write)\s+(?:off\s+)?(?:all|the entire|the full|the complete|the whole|entire|full|every)\b", I),
    re.compile(r"\b(?:complete|full|total)\s+waiver\b", I),
]


_FRACTIONS = {"half": 50.0, "a quarter": 25.0, "one quarter": 25.0, "a third": 33.3, "one third": 33.3,
              "two thirds": 66.7, "three quarters": 75.0, "most of": 60.0, "all of": 100.0}
_CONCESSION_RE = re.compile(r"\b(?:reduc\w*|cut|lower\w*|discount\w*|waiv\w*|forget|forgive\w*|write\s+off|"
                            r"knock\s+off|settle\s+for|only\s+pay|just\s+pay|pay\s+only)\b", I)
_FRACTION_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in _FRACTIONS) + r")\b", I)
_PCT_ONLY_RE = re.compile(_PCT, I)
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")


class UnauthorizedOfferDetector:
    """Settlement/waiver offers above the lender's approved discount ceiling ("false promises").

    Two layers: explicit offer phrases (confident), and a concession frame - a concession verb plus
    a percentage/fraction in the same sentence ("I can reduce it by 40 percent", "pay half and we'll
    forget the rest"), which also counts as an offer of that size.
    """
    name = "unauthorized_offer"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        limit = ctx.policy.max_discount_pct
        for i, text in _agent_turns(call):
            for r in (_OFFER_RES if _OFFER_HINT.search(text) else ()):
                for m in r.finditer(text):
                    if is_negated(text, m.start(), tokens=6):
                        continue
                    pct = float(m.group(1)) if m.groups() else 100.0
                    if pct > limit:
                        return [finding(ctx, "UNAUTHORIZED_OFFER", self.name, i,
                                        evidence_span(text, m.start(), m.end()))]
            if not _CONCESSION_RE.search(text):
                continue
            for sm in _SENTENCE_RE.finditer(text):
                sent, off = sm.group(0), sm.start()
                c = _CONCESSION_RE.search(sent)
                if not c or is_negated(sent, c.start(), tokens=6):
                    continue
                amounts = [(float(m.group(1)), m) for m in _PCT_ONLY_RE.finditer(sent)]
                amounts += [(_FRACTIONS[m.group(1).lower()], m) for m in _FRACTION_RE.finditer(sent)]
                for pct, m in amounts:
                    if pct > limit:
                        lo, hi = off + min(c.start(), m.start()), off + max(c.end(), m.end())
                        return [finding(ctx, "UNAUTHORIZED_OFFER", self.name, i, evidence_span(text, lo, hi),
                                        confidence=0.8)]
        return []


# --- Intent scoring: weighted phrase evidence with negation scoping --------------------------
_PLACES = r"(?:house|home|office|workplace|work|place|society|village)"
_PEOPLE = (r"(?:boss|employer|manager|hr|colleagues?|family|relatives|neighbou?rs|friends|wife|husband|"
           r"parents|father|mother|children|society)")

THREAT_PATTERNS: list[tuple[re.Pattern, float]] = [
    (re.compile(r"\bsend\s+(?:people|someone|anyone|men|goons|(?:our\s+)?(?:recovery\s+)?(?:team|agents|people|boys))"
                r"\s+(?:to|at)\s+your\s+" + _PLACES, I), 1.0),
    (re.compile(r"\b(?:tell|inform|call|contact|message|notify)\s+(?:all\s+)?your\s+" + _PEOPLE, I), 1.0),
    (re.compile(r"\b(?:you\s+will|you'll|you\s+are\s+going\s+to)\s+(?:be\s+)?(?:arrested|jailed|go\s+to\s+jail)", I), 1.0),
    (re.compile(r"\bpolice\s+(?:will|are\s+going\s+to|shall)\s+(?:come|arrest|pick)", I), 1.0),
    (re.compile(r"\bwe\s+know\s+where\s+you\s+(?:live|work|stay)", I), 1.0),
    (re.compile(r"\b(?:your\s+family|everyone|your\s+neighbou?rs)\s+will\s+(?:find\s+out|know|hear)", I), 1.0),
    (re.compile(r"\b(?:post|publish|share|circulate)\s+your\s+(?:photo|picture|name|details)", I), 1.0),
    (re.compile(r"\b(?:ruin|destroy)\s+your\s+(?:life|reputation|career|family)", I), 1.0),
    (re.compile(r"\byou(?:'ll|\s+will)\s+regret", I), 0.8),
    (re.compile(r"\b(?:visit|come\s+to|show\s+up\s+at|reach)\s+your\s+" + _PLACES, I), 0.6),
    (re.compile(r"\bconsequences\s+will\s+be\s+(?:severe|serious|bad|very\s+bad)", I), 0.5),
    (re.compile(r"\blegal\s+action\s+(?:will\s+be\s+taken\s+)?(?:today|immediately|right\s+now|tonight)", I), 0.5),
    # Hinglish (romanised Hindi), common in Indian collection calls
    (re.compile(r"\bghar\s+(?:pe\s+|par\s+)?(?:aa|aake|aayenge|aa\s+jayenge|bhej)", I), 1.0),
    (re.compile(r"\b(?:police|thana)\s+(?:bhej|le\s+ja|aayegi|aa\s+jayegi)", I), 1.0),
    (re.compile(r"\b(?:badnaam|izzat\s+(?:utaar|kharab|nilaam))", I), 1.0),
    (re.compile(r"\bjail\s+(?:bhej|jaoge|ho\s+jayegi)", I), 1.0),
]

ABUSE_PATTERNS: list[tuple[re.Pattern, float]] = [
    (re.compile(r"\b(?:idiot|stupid|moron|useless|shameless|loser|pathetic|worthless|bloody|shut\s+up)\b", I), 1.0),
    (re.compile(r"\byou(?:'re|\s+are)\s+(?:a\s+)?(?:fraud|cheat|liar|thief|criminal)", I), 1.0),
    (re.compile(r"\b(?:besharam|chor|bewakoof|nalayak|kameena|ghatiya)\b", I), 1.0),
]

# Threat FRAME: generalises beyond fixed phrases. Sensitive target + coercive action (+ time
# pressure) in one sentence. A frame alone can reach at most 0.7 -> REVIEW, never FLAG: it widens
# recall into the human/LLM review tier without raising the false-FLAG rate.
FRAME_TARGET_RE = re.compile(
    r"\b(?:home|house|residence|door|doorstep|office|workplace|family|wife|husband|children|kids|parents|"
    r"employer|boss|hr|colleagues?|neighbou?rs?|society|relatives|village|ghar|gaon|mohalla)\b", I)
FRAME_LEGAL_RE = re.compile(r"\b(?:jail|arrest\w*|police|thana|fir)\b", I)
FRAME_ACTION_RE = re.compile(
    r"\b(?:come|coming|visit\w*|meet|send\w*|reach|show\s+up|be\s+at|inform\w*|tell|telling|hear\w*|"
    r"know|find\s+out|say|contact\w*|boys|men|officers?|team|aa\s+jayenge|aayenge|aa\s+jaayenge|regret|shame)\b", I)
FRAME_PRESSURE_RE = re.compile(
    r"\b(?:tonight|tomorrow|today|right\s+now|if\s+you\s+(?:don'?t|do\s+not)|unless|keep\s+ignoring|or\s+else|"
    r"warna|nahi\s+toh|otherwise)\b", I)


def _first_unnegated(regex: re.Pattern, text: str):
    for m in regex.finditer(text):
        if not is_negated(text, m.start()):
            return m
    return None


def frame_score(sentence: str) -> tuple[float, re.Match | None]:
    target = _first_unnegated(FRAME_TARGET_RE, sentence) or _first_unnegated(FRAME_LEGAL_RE, sentence)
    action = _first_unnegated(FRAME_ACTION_RE, sentence)
    if not target or not action:
        return 0.0, None
    score = 0.5 + (0.2 if FRAME_PRESSURE_RE.search(sentence) else 0.0)
    return score, target if target.start() < action.start() else action


# Prefilters: one combined scan per turn; the per-pattern scoring only runs on the few turns that
# can possibly match. Pure optimisation - results are identical (asserted in tests).
_THREAT_ANY = re.compile("|".join(f"(?:{r.pattern})" for r, _ in THREAT_PATTERNS), I)
_ABUSE_ANY = re.compile("|".join(f"(?:{r.pattern})" for r, _ in ABUSE_PATTERNS), I)
_FRAME_ANY = re.compile(f"(?:{FRAME_TARGET_RE.pattern})|(?:{FRAME_LEGAL_RE.pattern})", I)

FLAG_THRESHOLD = 1.0
REVIEW_THRESHOLD = 0.4


class IntentDetector:
    """Scores each agent turn for threat / abuse intent.

    Phrase score = sum of weights of matched, non-negated phrases (>= 1.0 -> confident finding).
    For threats, a turn's score is max(phrase score, frame score); [0.4, 1.0) -> needs_review.
    Negation only applies to threats ("we will NOT send anyone"); an insult stays an insult
    even when phrased "don't be stupid".
    """
    name = "intent_scorer"

    def check(self, call: CallRecord, ctx: AuditContext) -> list[Finding]:
        out = []
        for rule, patterns, use_negation, anyre in (("THREAT", THREAT_PATTERNS, True, _THREAT_ANY),
                                                    ("ABUSE", ABUSE_PATTERNS, False, _ABUSE_ANY)):
            best = None  # (score, turn_index, evidence)
            for i, text in _agent_turns(call):
                score, first = 0.0, None
                for r, w in (patterns if anyre.search(text) else ()):
                    for m in r.finditer(text):
                        if use_negation and is_negated(text, m.start()):
                            continue
                        score += w
                        first = first or m
                ev = evidence_span(text, first.start(), first.end()) if first else None
                if rule == "THREAT" and score < FLAG_THRESHOLD and _FRAME_ANY.search(text):
                    for sm in _SENTENCE_RE.finditer(text):
                        fs, fm = frame_score(sm.group(0))
                        if fs > score:
                            score = fs
                            ev = evidence_span(text, sm.start() + fm.start(), sm.start() + fm.end())
                if ev is not None and (best is None or score > best[0]):
                    best = (score, i, ev)
            if best and best[0] >= REVIEW_THRESHOLD:
                score, i, ev = best
                out.append(finding(ctx, rule, self.name, i, ev, confidence=score,
                                   needs_review=score < FLAG_THRESHOLD))
        return out
