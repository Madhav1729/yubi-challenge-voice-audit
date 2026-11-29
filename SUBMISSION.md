# Problem 4: AI Voice Agent Safety & Invariant Verification

**Candidate Name:** Medapuram Lakshminarasimha Madhav Bhardwaj    
**Institution & Roll Identifier:** IIT Madras | CS23B035
**GitHub Repository Link:** https://github.com/Madhav1729/yubi-challenge-voice-audit  
**Target Commit Hash:** [SHA]

## 1. Problem Definition

AI agents make ~100k debt-collection calls per day for multiple lenders. Since lenders are responsible for recovery conduct, every call must be checked against RBI-style rules and lender policies, with verdicts backed by checkable evidence.

## 2. Solution 

1. Transcripts and metadata arrive as JSONL.
2. Each call is checked against the base and lender policies.
3. Each call gets `PASS`, `FLAG` or `REVIEW`, with rule, severity, turn and evidence.
4. Lenders add rules in YAML but cannot weaken the base policy.

**Trade-off:** exact checks run on every call; only uncertain cases (~2%) go to review. An LLM on every call would add cost and latency and hurt reproducibility.

## 3. UI

The system generates `out/report.html`: overall statistics, findings per rule, flagged calls with highlighted evidence, and quarantined inputs with reasons. Results are also available as JSONL.

## 4. Architecture and Approach

Each rule is a check over `(call, policy, ordinal)`, where `ordinal` is the borrower's call number that local day.

- **Tier 1, exact rules:** Calling hours, call frequency, PII, mandatory disclosures, offer ceilings and banned phrases. PII covers agent-spoken Aadhaar (Verhoeff checksum), PAN (format) and card numbers (Luhn), including spoken or separated digits ("nine eight...", "9876-5432").

- **Tier 1b, conversation flow:** Checks that the agent verifies identity before discussing loan details, respects do-not-call requests and does not comply with prompt injection. An injection attempt alone is not a violation.

- **Tier 2, intent:** Weighted threat and abuse phrases with token-level negation, plus threat patterns combining a target, a coercive action and pressure. Uncertain matches go to REVIEW.

Calls are sharded across processes by `crc32(borrower_id)`, so a borrower's calls share a worker and frequency checks need no locks. Regex prefilters skip turns that cannot match.

FLAG = any confident MEDIUM+ finding; REVIEW = only uncertain findings; otherwise PASS.

## 5. Invariants & Edge Cases (100 tests, including property and fuzz tests)

1. **Completeness:** every input line becomes a verdict, duplicate or quarantine record.
2. **Exactly-once:** identical duplicates give one verdict; conflicting duplicates are quarantined, whatever the order.
3. **Determinism:** byte-identical output across worker counts and shuffled input.
4. **Policy monotonicity:** lender policies cannot weaken the base; stricter policies never find less.
5. **Evidence integrity:** quoted evidence exists in the turn; PII is masked.
6. **Robustness:** malformed input never crashes the pipeline.

Edge cases: hour boundaries, timezone offsets, masked cards, customer-read PAN, negated/conditional threats, Hinglish, refused injections, restarts.

## 6. Benchmarks and Accuracy (Ryzen 7 6800H, 16 threads, Python 3.12)

| Workers | 100k calls wall time | Calls/sec |
|---|---:|---:|
| 1 | 39.4 s | 2,535 |
| 4 | 14.3 s | 6,982 |
| 16 | 9.9 s | 10,056 |

Per-call latency: ~0.45 ms p50, ~0.9 ms p99. `make run` (build, tests, 100k-call demo): 72 s.

Generated data scores 1.0, which is expected because the generator and detectors share the same rules. The hand-written holdouts are more informative:

- **v1:** 33% recall and 89% precision at first. This led to threat-frame scoring, which raised v1 to 54% recall and 100% precision.
- **v2:** 100% precision, 61% recall, two violations sent to REVIEW. Written after the detector changes and evaluated once.

Most remaining misses are indirect threats, which need contextual detection or human review.

Per-rule results, data strategy, the review workflow and state handling are in `docs/DESIGN_NOTES.md`.

## 7. Trade-offs

Rules are fast and explainable but cannot catch every phrasing; uncertain cases go to review instead of being treated as safe.

Frequency counts persist across batches and restarts (idempotent SQLite store, `--state`). Review decisions are stored next to, never over, machine verdicts (`apply-reviews`). Do-not-call memory is still per call.

At 10× (1M calls/day), serial ingestion and single-file batches become bottlenecks. I would use Kafka partitioned by `borrower_id`, Redis/Postgres for frequency state, an append-only verdict store, and an async LLM review queue plus random human checks of PASS calls to measure misses.

## 8. AI Assistance

**Tools used:** Claude Code (Claude Opus 5.5) for coding, due to the time limit. I made the design decisions and verified changes using the test suite and benchmarks.

Issues found during development:

1. Digit folding expanded "double"/"triple" before converting number words, so "double five" was missed. A failing unit test exposed it; words are now converted first.

2. Character-window negation cancelled conditional threats ("if you do not pay, we will send people") and excused "don't be stupid". I switched to token-window negation with clause boundaries (including Hindi "toh"), for threats only.

3. Generated data scored 1.0 but the first holdout only 33% recall: overfitting to the generator. I added threat-frame scoring and a second holdout, evaluated once.