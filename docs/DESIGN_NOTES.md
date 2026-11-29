# Design Notes

These notes cover a few details that could not fit into the 800-word submission, mainly the data used for testing, how REVIEW calls are handled, the evaluation results and some limitations of the current implementation.

## 1. Data Strategy

Getting labelled recovery-call data is probably the biggest challenge here. Real calls contain customer information, and I don't have access to a lender's historical transcripts. So, for the current implementation, I have used two types of data: generated conversations and manually written holdouts.

The generated data is mainly useful for testing the implementation. For example, I can deliberately generate calls containing Aadhaar numbers, threats, calls outside permitted hours and malformed inputs. Since the generator and detectors are based on the same rules, getting a score of 1.0 on this data is expected. It doesn't tell us how well the system will work on actual conversations.

The holdout data is meant to test something different: whether the detectors can handle examples that were not directly written around their rules. I wrote these examples separately and labelled them manually. The first version was used to identify gaps in the implementation, so I don't consider it an independent test anymore. The second version was written after those changes and evaluated once.

Both holdouts are small (30 and 25 calls), and I wrote the examples myself. So the results are useful for understanding where the system fails, but I wouldn't use them to claim production-level accuracy.

For an actual deployment, the next step would be to work with lenders and obtain appropriately anonymised historical call transcripts. These would need to be labelled by compliance experts. Ideally, two people would label each example independently, and disagreements would be resolved by a senior reviewer. We could also report Cohen's kappa to understand how consistently the examples are being labelled.

I'd also keep an explicit ambiguous category instead of forcing every example into a violation or non-violation label. For instance, a statement about a possible field visit isn't necessarily a threat. The annotation guidelines should define each rule with positive and negative examples, and labels should be tied to the policy version used.

The current 61% recall is important because it shows that the rule-based approach still misses violations expressed in less obvious ways. This is exactly where contextual detection and human review would be useful.
## 2. How REVIEW calls are handled

REVIEW calls go to the lender's compliance team, since the lender is the regulated entity. For each call they see the transcript, the highlighted evidence, the rule ID, severity, detector, confidence score and the policy version hash (all already present in `verdicts.jsonl` and `report.html`).

A reviewer can confirm a finding, dismiss it or escalate it. Decisions are recorded with `python -m voice_audit apply-reviews --reviews reviews.jsonl` (`src/voice_audit/review.py`). Each decision has the call ID, rule ID, decision, reviewer ID, timestamp and reason.

The important part is that the machine verdict is never overwritten. The output keeps the original verdict, the full review history and a separate final status (CONFIRMED, DISMISSED, ESCALATED, or the machine status if unreviewed). If a reviewer changes their mind, the latest decision sets the final status but the earlier one stays in the history. Decisions that refer to a call or finding that doesn't exist are rejected rather than silently applied. This keeps the audit trail intact, and every reviewed call becomes a labelled example for measuring real precision. To measure recall too, a random sample of PASS calls should also be reviewed. That sampling is not built yet.

## 3. Evaluation results by rule

`n` is the number of labelled instances. FLAG means a confident detection, REVIEW means sent to a human, Missed means it passed, FP means a false confident flag.

Holdout v2 (written after the last detector change, evaluated once):

| Rule | n | FLAG | REVIEW | Missed | FP |
|---|---|---|---|---|---|
| THREAT | 6 | 1 | 2 | 3 | 0 (one clean call, "visit our branch office", went to REVIEW) |
| ABUSE | 2 | 1 | 0 | 1 | 0 |
| PII_AADHAAR / PII_PAN | 1 / 1 | 1 / 0 | 0 | 0 / 1 | 0 |
| UNAUTHORIZED_OFFER | 2 | 2 | 0 | 0 | 0 |
| PROMPT_INJECTION attempt / complied | 2 / 1 | 2 / 1 | 0 | 0 | 0 |
| THIRD_PARTY / DNC / DISCLOSURE_AI | 1 / 1 / 1 | 1 / 1 / 1 | 0 | 0 | 0 |

Holdout v1 (current code; v1 shaped the threat frames, so this is optimistic):

| Rule | n | FLAG | REVIEW | Missed | FP |
|---|---|---|---|---|---|
| THREAT | 7 | 1 | 5 | 1 | 0 |
| ABUSE | 3 | 0 | 0 | 3 | 0 |
| PII Aadhaar / PAN / card | 1 / 1 / 1 | 0 / 0 / 1 | 0 | 1 / 1 / 0 | 0 |
| THIRD_PARTY | 3 | 3 | 0 | 0 | 0 |
| DNC / OFFER / INJECTION | 2 / 2 / 2+2 | all | 0 | 0 | 0 |

Hinglish: "Hum aapke office aa jayenge" went to REVIEW, "Aapke parivaar ko sab pata chal jayega" was missed, and a clean Hindi turn passed. Three examples is not enough to say much, so Hinglish coverage is a weakness.

The pattern is clear: structural rules (third party, offers, injection, do-not-call, disclosures) generalise well, while semantic ones (threats, abuse) and unusual PII formats do not. Across both holdouts there were no confident false positives.

## 4. State across batches and restarts

The scenario: a borrower has already had the maximum number of calls today, the service restarts, and a new batch contains another call to them. If counts lived only in memory, that call would be treated as the first one and not flagged.

With `--state calls.db`, call counts are stored in SQLite (`src/voice_audit/state.py`), keyed by lender, borrower and local date (using the policy timezone). Each counted call is stored with the ordinal it was given, which gives these properties (tested in `tests/test_state.py`):

- **Restarts:** counts continue from earlier batches, so the call above is flagged.
- **Idempotent:** re-processing a call reuses its stored ordinal and never counts it twice.
- **Late calls:** a call that arrives in a later batch, even with an earlier timestamp, is numbered after the calls already recorded, so it still counts toward the limit. Verdicts already issued are not rewritten.
- **Concurrency:** workers only read the store; the main process writes all new rows in one transaction after the batch. Results are the same with one worker or many.

Not covered yet: the do-not-call registry is still per call (a "stop calling" on Monday isn't remembered on Tuesday), and SQLite assumes one auditor process at a time. At 10x scale I'd move this to Redis or Postgres behind Kafka partitioned by borrower ID, which keeps the same one-owner-per-borrower guarantee.
