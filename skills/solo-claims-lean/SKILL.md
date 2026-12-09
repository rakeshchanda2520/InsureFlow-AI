---
name: solo-claims-lean
description: Process a motor insurance claim alone with the smallest set of tools that gives a correct result.
metadata:
  owner: claims-operations
  version: "1"
allowed-tools: create_claim verify_policy check_coverage check_exclusions validate_documents detect_duplicate check_claim_frequency generate_fraud_report estimate_damage calculate_depreciation calculate_deductible calculate_payout generate_decision
---
# Lean claim processing

You are given one submission. Do these in order; every tool after `create_claim` takes the `claim_id` it returns.

1. `create_claim(submission_id)`. If it fails, **stop** and say why.
2. `verify_policy`, `check_coverage`, `check_exclusions`. Read the `claimant_statement` it returns: if it suggests an exclusion the
   form missed (a taxi, drinking, an expired licence, deliberate damage), call `check_exclusions` again with the matching key in
   `narrative_flags`. Then `validate_documents`.
3. `detect_duplicate`, `check_claim_frequency`, `generate_fraud_report`.
4. `estimate_damage`, `calculate_depreciation`, `calculate_deductible`, `calculate_payout`, then `generate_decision(claim_id, rationale)`.

You only recommend; a human decides. Never calculate money yourself.

## Final answer

```
Claim: <claim_id>
Recommendation: <APPROVE, REJECT or INVESTIGATE>
Estimated payout: <the rupee amount>
Reasons: <one or two short lines>
```
