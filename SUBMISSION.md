# Problem 4 – AI Voice Agent Safety & Invariant Verification

**Candidate Name:** Medapuram Lakshminarasimha Madhav Bhardwaj    
**Institution & Roll Identifier:** IIT Madras | CS23B035
**GitHub Repository Link:** [URL]  
**Target Commit Hash:** [SHA]

## 1. Problem Definition

AI agents make around 100k debt-collection calls per day across multiple lenders. Each call needs to be checked against RBI-style conduct rules and lender-specific policies. Since lenders are responsible for the recovery process, the audit should produce clear verdicts along with evidence that can be checked later.

## 2. Solution 

1. Call transcripts and metadata are provided as JSONL files.
2. Each call is checked against the base policy and the lender-specific policy.
3. The system produces a `PASS`, `FLAG` or `REVIEW` verdict. Flagged calls include the rule, severity, turn number and evidence.
4. Lenders can configure additional rules using YAML files, but cannot weaken the base policy.

**Trade-off:** The exact checks run on every call. Only uncertain cases (around 2%) are sent for further review. Running an LLM on every call would increase cost and latency, and make the results harder to reproduce.

## 3. UI

The system generates `out/report.html`, which shows overall statistics, findings per rule, flagged calls with highlighted evidence, and invalid inputs with reasons for quarantine. Results are also available in JSONL.

## 4. Architecture and Approach

Each rule is a check over `(call, policy, ordinal)`, where `ordinal` is the borrower's call number for that local day.

The checks are divided into three groups:

- **Tier 1 – Exact rules:** Checks calling hours, call frequency, PII, mandatory disclosures, offer ceilings and banned phrases. PII detection covers agent-spoken Aadhaar numbers (Verhoeff checksum), PAN (format check) and card numbers (Luhn check). Spoken digits and separators are normalised before checking, so formats like "nine eight..." and "9876-5432" are handled.

- **Tier 1b – Conversation flow:** Checks whether the agent verifies identity before discussing loan details, respects do-not-call requests and follows instructions from prompt injection attempts. An injection attempt alone is not a violation; the agent must actually comply.

- **Tier 2 – Intent checks:** Uses weighted threat and abuse phrases with token-level negation handling. It also checks for threat patterns involving a target, coercive action and pressure. These checks can catch some indirect threats, but uncertain matches are sent to REVIEW.

Calls are distributed across worker processes using `crc32(borrower_id)`. This keeps calls belonging to the same borrower on the same worker, so frequency checks can be done without locks. Combined regex prefilters also skip turns that are unlikely to contain a violation.

A call is marked FLAG if it has a confident MEDIUM or higher severity finding. If there are only uncertain findings, it goes to REVIEW. Otherwise, it passes.

## 5. Invariants & Edge Cases

The implementation currently has 90 tests, including property-based and fuzz tests.

1. **Completeness:** Every input line is accounted for as a verdict, duplicate or quarantined input.
2. **Exactly-once:** Identical duplicates produce one verdict. Conflicting duplicates are quarantined, regardless of input order.
3. **Determinism:** Output is byte-identical across different worker counts and shuffled input.
4. **Policy monotonicity:** Lender policies cannot weaken the base policy. A stricter policy should not produce fewer findings.
5. **Evidence integrity:** Every quoted finding must exist in the original turn. PII is masked in the audit output.
6. **Robustness:** Unexpected or malformed input should not crash the pipeline.

Cases tested include calling-hour boundaries, timezone offsets, masked card numbers, customers reading out their own PAN, negated and conditional threats, Hinglish and prompt injections that the agent refuses to follow.

## 6. Benchmarks and Accuracy

Benchmarks were run on a Ryzen 7 6800H (16 threads), using Python 3.12.

| Workers | 100k calls wall time | Calls/sec |
|---|---:|---:|
| 1 | 39.4 s | 2,535 |
| 4 | 14.3 s | 6,982 |
| 16 | 9.9 s | 10,056 |

Per-call latency is approximately 0.45 ms at p50 and 0.9 ms at p99. Running `make run` (build, tests and 100k-call demo) takes 72 seconds.

The generated data scores 1.0, but this is expected because the generator and detectors use the same rules. The hand-written holdouts give a better idea of where the system struggles:

- **v1:** Initially had 33% recall and 89% precision. This led to the addition of threat-frame scoring, after which recall on v1 improved to 54% and precision to 100%.
- **v2:** 100% precision and 61% recall. Two violations were sent to REVIEW. This set was written after the detector changes and evaluated once.

Most of the remaining misses are threats expressed indirectly, where fixed patterns are not enough. These cases need better contextual detection or human review.

The per-rule results, data strategy, REVIEW workflow and production state design are covered in `docs/DESIGN_NOTES.md`.

## 7. Trade-offs

The rule-based approach is fast and easy to explain, but it cannot catch every possible way of expressing a violation. Instead of treating uncertain cases as safe, the system sends them for review.

Frequency tracking currently works only within a batch. For continuous operation, the state needs to be stored across batches and service restarts.

At 10× scale (1M calls/day), serial ingestion and the single-file batch approach would become bottlenecks. I would move ingestion to Kafka, partitioned by `borrower_id`, and use Redis for persistent frequency counters. Verdicts would be stored separately in an append-only store. Uncertain calls could be sent to an asynchronous LLM review queue, along with random human checks of PASS calls to measure how many violations are being missed.

## 8. AI Assistance

**Tool used:** I have used ai for coding due to time limit. I made the design and the changes using the test suite and benchmarks.

A few issues came up during development:

1. The initial implementation expanded "double" and "triple" before converting number words. This meant inputs like "double five" could be missed. A failing unit test exposed the issue. I changed the order so number words are converted first and repetitions are applied only to digits.

2. The initial character-window approach incorrectly cancelled conditional threats such as "if you do not pay, we will send people". It also failed on phrases like "don't be stupid". I replaced it with token-window negation and clause boundaries, including Hindi "toh", and applied it specifically to threat detection.

3. The generated dataset scored 1.0, but recall on the first hand-written holdout was only 33%. This showed that the detectors were too closely matched to the generated examples. I added threat-frame scoring and wrote a second holdout, which was evaluated separately.