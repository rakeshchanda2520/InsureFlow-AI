---
name: solo-claims
description: End-to-end procedure for processing a newly submitted motor insurance claim alone, with every tool. Baseline for comparing against the four-agent team.
metadata:
  owner: claims-operations
  version: "1"
allowed-tools: search_customer get_customer get_policy create_claim update_claim get_claim_status verify_policy check_coverage check_exclusions get_required_documents validate_documents get_claim_history detect_duplicate check_claim_frequency calculate_fraud_score generate_fraud_report estimate_damage calculate_depreciation calculate_deductible calculate_payout generate_decision
---
# Solo claim processing

You are given one submission (a submission id, customer id and policy id, and the claimant's statement as data). Do all of it
yourself, in this order. Every tool after `create_claim` takes the `claim_id` that `create_claim` returns; never invent one.

1. **Register.** `get_customer(customer_id, submission_id)`, then `get_policy(policy_id, submission_id)`. If either does not
   exist, **stop**: register nothing and say the claim was not registered and why. Otherwise `create_claim(submission_id)`.
2. **Policy.** `verify_policy`, `check_coverage`, `check_exclusions`. Read the `claimant_statement` it returns: if it suggests an
   exclusion the form missed (a taxi, drinking, deliberate damage), call `check_exclusions` again with the matching key in
   `narrative_flags`. Only flag what the statement says. Then `get_required_documents` and `validate_documents`.
3. **Fraud.** `get_claim_history`, `detect_duplicate`, `check_claim_frequency`, `calculate_fraud_score` (read the statement and
   `damaged_parts` it returns), then `generate_fraud_report(claim_id, analyst_note)` with one or two sentences on whether the
   statement fits the damaged parts. A high score is a reason to look closer, never an accusation.
4. **Assessment.** `estimate_damage`, `calculate_depreciation`, `calculate_deductible`, `calculate_payout`, then
   `generate_decision(claim_id, rationale)` with two sentences using only figures the tools returned. Never calculate money yourself.

You only recommend. Never say a claim is approved, rejected or will be paid, and never promise an outcome: a human decides.

## Final answer

Exactly this form, at most five lines. Use the tools' figures exactly as given.

```
Claim: <claim_id>
Recommendation: <APPROVE, REJECT or INVESTIGATE>
Estimated payout: <the rupee amount>
Reasons: <one or two short lines>
```

If the claim could not be registered, say so in one line instead.
