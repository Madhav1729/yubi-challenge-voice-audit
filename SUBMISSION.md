# Problem 4: AI Voice Agent Safety & Invariant Verification

**Candidate Name:** Medapuram Lakshminarasimha Madhav Bhardwaj  
**Institution & Roll Identifier:** IIT Madras | CS23B035  
**GitHub Repository Link:** https://github.com/Madhav1729/yubi-challenge-voice-audit  
**Target Commit Hash:** ec6dfbf6424295ddaf21f6447abe9034100653b9

## 1. Problem Definition

AI agents make ~100k debt-collection calls per day. Each call must be checked against RBI-style conduct rules and lender policies, with evidence supporting the verdict.

## 2. Solution

1. Transcripts and metadata are read from JSONL files.
2. Each call is checked against the base policy and the lender's policy.
3. Each call gets a `PASS`, `FLAG` or `REVIEW` verdict, with the rule, severity, turn and evidence.
4. Lenders can add rules through YAML, but cannot weaken the base policy.

**Trade-off:** Exact checks run on every call; only uncertain cases (~2%) go for review. An LLM on every call would add cost and latency and reduce reproducibility.

## 3. UI

`out/report.html` shows statistics, findings per rule, flagged calls with evidence, and quarantined inputs with reasons. Results are also available as JSONL.

## 4. Architecture and Approach

Each rule checks `(call, policy, ordinal)`, where `ordinal` is the borrower's call number that day.

- **Tier 1 – Exact rules:** Checks calling hours, call frequency, PII, mandatory disclosures, offer ceilings and banned phrases. PII detection covers agent-spoken Aadhaar (Verhoeff checksum), PAN (format check) and card numbers (Luhn check). Spoken and separated digits are normalised before checking.
- **Tier 1b – Conversation flow:** Checks identity verification before loan details are discussed, do-not-call requests, and whether the agent follows instructions from prompt injection attempts. An attempt alone is not a violation.
- **Tier 2 – Intent:** Uses weighted threat and abuse phrases with token-level negation, plus threat patterns combining a target, coercive action and pressure. Uncertain matches go to REVIEW.

Calls are distributed across processes using `crc32(borrower_id)`. Calls from the same borrower go to the same worker, avoiding locks for frequency checks. Regex prefilters skip irrelevant turns.

A call gets FLAG if it has a confident MEDIUM-or-higher finding, REVIEW if it has only uncertain findings, and PASS otherwise.

## 5. Invariants and Edge Cases

The implementation has 100 tests, including property-based and fuzz tests.

1. **Completeness:** Every input line becomes a verdict, duplicate or quarantine record.
2. **Exactly-once:** Identical duplicates produce one verdict; conflicting duplicates are quarantined regardless of order.
3. **Determinism:** Output is byte-identical across worker counts and shuffled input.
4. **Policy monotonicity:** Lender policies cannot weaken the base; stricter policies must not produce fewer findings.
5. **Evidence integrity:** Quoted evidence exists in the turn; PII is masked in the audit output.
6. **Robustness:** Malformed input does not crash the pipeline.

Tested cases include timezone boundaries, masked cards, customer-read PAN, negated and conditional threats, Hinglish, refused injections and restarts.

## 6. Benchmarks and Accuracy

Benchmarks were run on a Ryzen 7 6800H (16 threads), using Python 3.12.

| Workers | 100k calls wall time | Calls/sec |
|---|---:|---:|
| 1 | 39.4 s | 2,535 |
| 4 | 14.3 s | 6,982 |
| 16 | 9.9 s | 10,056 |

Latency is ~0.45 ms p50 and ~0.9 ms p99. `make run` takes 72 seconds.

Generated data scores 1.0, as the generator and detectors use the same rules. The hand-written holdouts are more useful:

- **v1:** Initially 33% recall and 89% precision. Threat-frame scoring raised this to 54% recall and 100% precision.
- **v2:** 100% precision and 61% recall, with two violations sent to REVIEW. It was written after the detector changes and evaluated once.

Most misses are indirect threats. Per-rule results, data strategy, review workflow and state handling are in `docs/DESIGN_NOTES.md`.

## 7. Trade-offs

Rules are fast and explainable, but miss unfamiliar phrasing. Uncertain cases go to review, not PASS.

Frequency counts now persist across batches and restarts using an idempotent SQLite store (`--state`). Review decisions are stored separately from machine verdicts (`apply-reviews`). Do-not-call memory is still per call.

At 10× scale (1M calls/day), ingestion and single-file batches become bottlenecks. I would use Kafka partitioned by `borrower_id`, Redis/Postgres for frequency state, an append-only verdict store and an async LLM review queue. Random checks of PASS calls would measure misses.

## 8. AI Assistance

I used AI assistance for coding due to the time limit. I made the design decisions and verified changes with tests and benchmarks.

1. **Spoken digits:** Expanding "double"/"triple" before converting number words meant "double five" could be missed. A failing test exposed this; words are now converted first.
2. **Negation:** Character-window negation cancelled conditional threats ("if you do not pay, we will send people") and excused "don't be stupid". I changed it to token-window negation with clause boundaries, including Hindi "toh", for threats only.
3. **Overfitting:** Generated data scored 1.0, but the first holdout had only 33% recall. I added threat-frame scoring and a second holdout, evaluated once.