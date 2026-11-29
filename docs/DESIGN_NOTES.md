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