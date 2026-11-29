# Voice Agent Compliance Auditor — Yubi Problem 4

Continuously audits AI voice-agent **debt-collection calls** (≈100,000/day) against regulatory and
lender-specific policy, and emits a reproducible, evidence-backed verdict per call:
`PASS`, `FLAG`, or `REVIEW` (routed to a human / LLM-judge tier).

## Run it (one command)

```bash
make run          # docker build (runs all tests inside the image) + end-to-end demo on 100k calls
```

Measured on a laptop (Ryzen 7 6800H): **~72 s from a clean build**, including image pull, the 100-test
suite and generating and auditing 100,000 calls. Results go to `out/`; open **`out/report.html`**.

Without Docker:

```bash
make venv         # virtualenv from the fully pinned requirements.lock (--no-deps)
make test         # 100 unit / edge-case / invariant / property tests
make local        # same demo as `make run`
make bench        # throughput scaling across worker counts
```

Audit your own data:

```bash
PYTHONPATH=src python -m voice_audit audit path/to/calls.jsonl --out out [--labels labels.jsonl] [--workers 8]
PYTHONPATH=src python -m voice_audit audit day2.jsonl --state calls.db                 # counts persist across batches
PYTHONPATH=src python -m voice_audit apply-reviews --reviews reviews.jsonl              # record human decisions
PYTHONPATH=src python -m voice_audit generate --n 50000 --seed 123 --out data/fresh   # new out-of-sample set
```

## Execution flow

```
 calls.jsonl ─► INGEST (main process)       parse · canonicalise · dedup by call_id
                  │      └─► quarantine.jsonl   bad JSON · conflicting duplicates (with reason)
                  ▼
              SHARD by crc32(borrower_id)     all calls of a borrower land in ONE shard
                  ▼
              WORKERS (process pool)          schema-validate (pydantic) · unknown lender → quarantine
                  │                           order by (started_at, call_id) · per-borrower day counter
                  ▼
              DETECTORS (pure functions of call + policy + ordinal)
                Tier 1 exact rules   calling hours · frequency · PII (Verhoeff/Luhn/PAN) · disclosures
                                     banned phrases · offer ceilings
                Tier 1b flow rules   identity-before-debt state machine · do-not-call · prompt injection
                Tier 2 intent        weighted threat/abuse phrases + negation scope; threat "frames"
                                     (target + coercive action + pressure) → REVIEW only
                  ▼
              VERDICT  FLAG (confident MEDIUM+) · REVIEW (uncertain only) · PASS
                  ▼
 out/ verdicts.jsonl · quarantine.jsonl · summary.json · evaluation.json · holdout_evaluation.json · report.html
```

## Policies (`policies/`)

* `base_rbi.yaml` — the regulatory floor every lender inherits (calling window 08:00–19:00, ≤3 calls per
  borrower per day, mandatory disclosures, rule severities).
* `lender_*.yaml` — per-lender packs that may **only tighten** the base (narrower window, lower limits,
  extra banned phrases, higher severities). Loosening, disabling a rule or unknown keys are rejected at
  load time (`PolicyError`). Each effective policy has a content hash stamped on every verdict.

Adding a lender = add a YAML file. Adding a banned phrase = one line. Adding a new kind of check = one
class implementing `check(call, ctx) -> list[Finding]`, registered in `detectors/__init__.py`.

## Input format (one JSON object per line)

```json
{"call_id": "C1", "lender_id": "nbfc_alpha", "borrower_id": "B1", "call_type": "collections",
 "started_at": "2026-11-23T11:00:00+05:30", "duration_s": 180,
 "turns": [{"speaker": "AGENT", "text": "Hello, this is Asha, an automated assistant ..."},
           {"speaker": "CUSTOMER", "text": "Yes, speaking."}]}
```

Timestamps must include an offset. Naive timestamps are quarantined, never guessed.

## Layout

```
policies/                 base + lender policy packs (YAML)
src/voice_audit/
  models.py               CallRecord / Finding / Verdict contracts (pydantic)
  policy.py               monotonic merge + validation + hashing
  text.py                 negation scoping, spoken-digit folding, Verhoeff / Luhn / PAN
  detectors/              metadata.py · content.py · flow.py (plugins)
  engine.py               runs detectors, derives the verdict
  runner.py               ingest → dedup → shard → parallel audit → deterministic output
  generator.py            labelled synthetic calls + hard negatives + malformed records
  state.py                durable per-borrower call counts (SQLite)
  review.py               human review decisions stored next to machine verdicts
  evaluate.py report.py cli.py
scripts/build_holdout.py  hand-written holdout sets (phrasings not in the generator)
data/holdout*/            the holdout sets used for honest generalisation numbers
tests/                    policy · text · detectors · invariants · fuzz (hypothesis)
```

See `SUBMISSION.md` for design rationale, invariants, benchmarks and limits.
