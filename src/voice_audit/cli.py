"""Command-line entry point: `python -m voice_audit <command>`."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .evaluate import evaluate, load_labels
from .generator import write_dataset
from .policy import load_policies
from .report import summarize, write_html
from .runner import run_file, write_outputs


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, sort_keys=False))


def cmd_generate(a) -> None:
    pol = load_policies(a.policies)
    _print(write_dataset(pol, a.out, a.n, a.seed))


def cmd_audit(a) -> dict:
    pol = load_policies(a.policies)
    res = run_file(a.input, pol, a.workers, a.state)
    write_outputs(res, a.out)
    summ = summarize(res, pol)
    (Path(a.out) / "summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
    write_html(res, summ, Path(a.out) / "report.html")
    if a.labels:
        ev = evaluate(res.verdicts, load_labels(a.labels))
        (Path(a.out) / "evaluation.json").write_text(json.dumps(ev, indent=2), encoding="utf-8")
        summ = {**summ, "evaluation": {k: ev[k] for k in ("micro", "call_level")}}
    _print(summ)
    return summ


def cmd_demo(a) -> None:
    """generate -> audit -> evaluate -> benchmark, end to end."""
    pol = load_policies(a.policies)
    data = Path(a.out) / "data"
    print(f"[1/3] generating {a.n:,} synthetic calls (seed={a.seed}) ...", flush=True)
    write_dataset(pol, data, a.n, a.seed)
    print(f"[2/3] auditing with {a.workers} workers ...", flush=True)
    res = run_file(data / "calls.jsonl", pol, a.workers)
    write_outputs(res, a.out)
    summ = summarize(res, pol)
    ev = evaluate(res.verdicts, load_labels(data / "labels.jsonl"))
    (Path(a.out) / "summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
    (Path(a.out) / "evaluation.json").write_text(json.dumps(ev, indent=2), encoding="utf-8")
    write_html(res, summ, Path(a.out) / "report.html")
    print("[3/3] results")
    _print({"summary": summ, "evaluation": {k: ev[k] for k in ("micro", "call_level", "per_rule")}})
    holdouts = {}
    for d in sorted(Path(a.holdout_root).glob("holdout*")):
        if (d / "calls.jsonl").exists() and (d / "labels.jsonl").exists():
            hr = run_file(d / "calls.jsonl", pol, 1)
            hev = evaluate(hr.verdicts, load_labels(d / "labels.jsonl"))
            holdouts[d.name] = {"micro": hev["micro"], "call_level": hev["call_level"]}
    if holdouts:
        print("\nHand-written holdout sets (phrasings NOT in the generator - the honest generalisation number):")
        _print(holdouts)
        (Path(a.out) / "holdout_evaluation.json").write_text(json.dumps(holdouts, indent=2), encoding="utf-8")
    print(f"\nOutputs written to {a.out}/ (verdicts.jsonl, quarantine.jsonl, summary.json, "
          f"evaluation.json, report.html)")
    if not summ["accounting_ok"] or ev["missing_verdicts"]:
        sys.exit("INVARIANT VIOLATION: input accounting mismatch")


def cmd_bench(a) -> None:
    """Throughput scaling: one generated dataset, audited with increasing worker counts."""
    import time
    pol = load_policies(a.policies)
    data = Path(a.out) / "bench_data"
    write_dataset(pol, data, a.n, a.seed)
    rows = []
    for w in a.workers_list:
        t0 = time.perf_counter()
        res = run_file(data / "calls.jsonl", pol, w)
        s = summarize(res, pol)
        rows.append({"workers": w, "calls": s["verdicts"], "wall_s": round(time.perf_counter() - t0, 2),
                     "calls_per_s": s["perf"]["calls_per_s"], **{f"latency_{k}_us": v
                                                                 for k, v in s["perf"]["per_call_latency_us"].items()}})
        print(json.dumps(rows[-1]), flush=True)
    (Path(a.out) / "bench.json").write_text(json.dumps({"n": a.n, "cpu_count": os.cpu_count(), "rows": rows},
                                                       indent=2), encoding="utf-8")


def cmd_apply_reviews(a) -> None:
    from .models import Verdict
    from .review import ReviewDecision, apply_reviews, load_jsonl, write_jsonl
    reviewed, rejected = apply_reviews(load_jsonl(a.verdicts, Verdict), load_jsonl(a.reviews, ReviewDecision))
    write_jsonl(a.out, reviewed)
    if rejected:
        write_jsonl(Path(a.out).with_suffix(".rejected.jsonl"), rejected)
    counts: dict[str, int] = {}
    for r in reviewed:
        counts[r.final_status] = counts.get(r.final_status, 0) + 1
    _print({"final_status": dict(sorted(counts.items())), "rejected_reviews": len(rejected)})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="voice_audit", description="AI voice-agent compliance auditor")
    ap.add_argument("--policies", default="policies")
    sub = ap.add_subparsers(dest="cmd", required=True)
    default_workers = max(1, min(8, os.cpu_count() or 1))

    g = sub.add_parser("generate", help="write a synthetic labelled dataset")
    g.add_argument("--n", type=int, default=10_000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--out", default="data/sample")
    g.set_defaults(fn=cmd_generate)

    au = sub.add_parser("audit", help="audit a calls.jsonl file")
    au.add_argument("input")
    au.add_argument("--out", default="out")
    au.add_argument("--workers", type=int, default=default_workers)
    au.add_argument("--labels", help="optional labels.jsonl to score against")
    au.add_argument("--state", help="SQLite file for call counts that persist across batches and restarts")
    au.set_defaults(fn=cmd_audit)

    d = sub.add_parser("demo", help="generate + audit + evaluate end to end")
    d.add_argument("--n", type=int, default=100_000)
    d.add_argument("--seed", type=int, default=2026)
    d.add_argument("--out", default="out")
    d.add_argument("--workers", type=int, default=default_workers)
    d.add_argument("--holdout-root", default="data")
    d.set_defaults(fn=cmd_demo)

    b = sub.add_parser("bench", help="throughput scaling benchmark")
    b.add_argument("--n", type=int, default=100_000)
    b.add_argument("--seed", type=int, default=31)
    b.add_argument("--out", default="out")
    b.add_argument("--workers-list", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 4, 8])
    b.set_defaults(fn=cmd_bench)

    r = sub.add_parser("apply-reviews", help="merge human review decisions with machine verdicts")
    r.add_argument("--verdicts", default="out/verdicts.jsonl")
    r.add_argument("--reviews", required=True)
    r.add_argument("--out", default="out/reviewed.jsonl")
    r.set_defaults(fn=cmd_apply_reviews)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
