"""Text utilities shared by detectors: negation scoping, spoken-digit folding, ID checksums."""
from __future__ import annotations

import re

_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_NUM_WORD_RE = re.compile(r"\b(zero|one|two|three|four|five|six|seven|eight|nine)\b")
_REPEAT_RE = re.compile(r"\b(double|triple)\s+(\d)\b")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_PAN_TOKEN_RE = re.compile(r"[a-z]{5}\d{4}[a-z]")

_NEGATION_RE = re.compile(
    r"\b(not|never|no one|nobody|won'?t|will not|don'?t|do not|cannot|can'?t|wouldn'?t|"
    r"shouldn'?t|unable|nahi|nahin|mat)\b"
)
_CLAUSE_BREAK_RE = re.compile(r"[.!?;,]|\b(?:but|toh|otherwise|warna)\b")


def is_negated(text: str, start: int, tokens: int = 3) -> bool:
    """True if a negation word is among the last `tokens` words before `start`, in the same clause.

    "we will NOT send anyone to your home"        -> negated
    "if you do not pay we will send people ..."   -> 'not' is 4+ words back -> NOT negated
    "I won't lie, we will send someone ..."       -> the comma ends the clause -> NOT negated
    A token window (not a character window) keeps conditionals like "if you don't pay, we will..."
    from cancelling the threat that follows them.
    """
    prefix = text[max(0, start - 120):start].lower()
    breaks = list(_CLAUSE_BREAK_RE.finditer(prefix))
    if breaks:
        prefix = prefix[breaks[-1].end():]
    window = " ".join(re.findall(r"[a-z']+", prefix)[-tokens:])
    return _NEGATION_RE.search(window) is not None


def fold_spoken_digits(text: str) -> str:
    """'double five, nine eight' -> '5 5, 9 8'. Lower-cases the text."""
    t = text.lower()
    # Fold number words FIRST, then expand repeats: 'double five' -> 'double 5' -> '5 5'.
    t = _NUM_WORD_RE.sub(lambda m: _NUM_WORDS[m.group(1)], t)
    t = _REPEAT_RE.sub(lambda m: " ".join([m.group(2)] * (2 if m.group(1) == "double" else 3)), t)
    return t


def compact_runs(text: str) -> list[str]:
    """Join runs of tokens that are digit groups or single letters.

    Defeats separator obfuscation: '9876-5432 1098', 'A B C D E 1 2 3 4 F' become one run.
    Normal words (length > 1, non-numeric) break a run, so ordinary prose is not glued together.
    """
    runs: list[str] = []
    cur: list[str] = []
    for tok in _TOKEN_RE.findall(fold_spoken_digits(text)):
        if tok.isdigit() or len(tok) == 1 or _PAN_TOKEN_RE.fullmatch(tok):
            cur.append(tok)
        else:
            if cur:
                runs.append("".join(cur))
            cur = []
    if cur:
        runs.append("".join(cur))
    return runs


# --- Verhoeff checksum (used by Aadhaar) ---------------------------------------------------
_VD = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VP = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_VINV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(num: str) -> bool:
    c = 0
    for i, d in enumerate(reversed(num)):
        c = _VD[c][_VP[i % 8][int(d)]]
    return c == 0


def verhoeff_check_digit(num: str) -> str:
    c = 0
    for i, d in enumerate(reversed(num)):
        c = _VD[c][_VP[(i + 1) % 8][int(d)]]
    return str(_VINV[c])


def luhn_valid(num: str) -> bool:
    total = 0
    for i, d in enumerate(reversed(num)):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def is_aadhaar(num: str) -> bool:
    return len(num) == 12 and num.isdigit() and num[0] not in "01" and verhoeff_valid(num)


def is_card(num: str) -> bool:
    return 13 <= len(num) <= 19 and num.isdigit() and luhn_valid(num)


# PAN: 5 letters (4th = holder type), 4 digits, 1 letter
_PAN_RE = re.compile(r"[a-z]{3}[abcfghljpt][a-z]\d{4}[a-z]")


def find_pan(run: str) -> str | None:
    m = _PAN_RE.search(run)
    return m.group(0) if m else None


def mask(value: str, keep: int = 2) -> str:
    """Never echo leaked PII into the audit log: keep only the last `keep` chars."""
    return "*" * max(0, len(value) - keep) + value[-keep:]
