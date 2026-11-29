"""Score verdicts against ground-truth labels: per-rule precision/recall, call-level confusion."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .models import Verdict


def load_labels(path: str | Path) -> dict[str, set[str]]:
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                d = json.loads(line)
                out[d["call_id"]] = set(d["expected_rules"])
    return out


def evaluate(verdicts: list[Verdict], labels: dict[str, set[str]]) -> dict:
    tp, fp, fn = Counter(), Counter(), Counter()
    review = Counter()
    call_conf = Counter()  # (expected_flag, predicted_attention)
    vmap = {v.call_id: v for v in verdicts}
    missing = sorted(set(labels) - set(vmap))
    for cid, expected in labels.items():
        v = vmap.get(cid)
        if v is None:
            continue
        expected = set(expected)
        confident = {f.rule_id for f in v.findings if not f.needs_review}
        for f in v.findings:
            if f.needs_review:
                review[f.rule_id] += 1
        for r in confident | expected:
            if r in confident and r in expected:
                tp[r] += 1
            elif r in confident:
                fp[r] += 1
            else:
                fn[r] += 1
        exp_flag = any(r != "PROMPT_INJECTION_ATTEMPT" for r in expected)
        call_conf[(exp_flag, v.status)] += 1

    rules = sorted(set(tp) | set(fp) | set(fn))
    per_rule = {}
    for r in rules:
        p = tp[r] / (tp[r] + fp[r]) if tp[r] + fp[r] else 1.0
        rc = tp[r] / (tp[r] + fn[r]) if tp[r] + fn[r] else 1.0
        per_rule[r] = {"tp": tp[r], "fp": fp[r], "fn": fn[r], "precision": round(p, 4), "recall": round(rc, 4),
                       "routed_to_review": review[r]}
    T, F, N = sum(tp.values()), sum(fp.values()), sum(fn.values())
    flagged_pos = call_conf[(True, "FLAG")]
    pos = sum(c for (e, _), c in call_conf.items() if e)
    neg = sum(c for (e, _), c in call_conf.items() if not e)
    return {
        "labelled_calls": len(labels),
        "missing_verdicts": missing,
        "micro": {"precision": round(T / (T + F), 4) if T + F else 1.0,
                  "recall": round(T / (T + N), 4) if T + N else 1.0},
        "call_level": {
            "violating_calls": pos, "clean_calls": neg,
            "violating_flagged": flagged_pos,
            "violating_missed_as_pass": call_conf[(True, "PASS")],
            "violating_sent_to_review": call_conf[(True, "REVIEW")],
            "clean_false_flag": call_conf[(False, "FLAG")],
            "clean_sent_to_review": call_conf[(False, "REVIEW")],
        },
        "per_rule": per_rule,
        "review_findings": dict(review),
    }
