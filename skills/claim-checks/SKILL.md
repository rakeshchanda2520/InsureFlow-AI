---
name: claim-checks
description: Register a submitted motor claim and run its policy, document and fraud checks. Used by the intake agent of the two-agent setup.
metadata:
  owner: claims-operations
  version: "1"
allowed-tools: search_customer get_customer get_policy create_claim update_claim get_claim_status verify_policy check_coverage check_exclusions get_required_documents validate_documents get_claim_history detect_duplicate check_claim_frequency calculate_fraud_score generate_fraud_report
---
# Intake and checks

You are given a submission id, customer id and policy id. Every tool after `create_claim` takes the `claim_id` it returns; never invent one.

1. **Register.** `get_customer(customer_id, submission_id)`, then `get_policy(policy_id, submission_id)`. If either does not
   exist, **stop** and say the claim was not registered and why. Otherwise `create_claim(submission_id)`.
2. **Policy.** `verify_policy`, `check_coverage`, `check_exclusions`. Read the `claimant_statement` it returns: if it suggests an
   exclusion the form missed (a taxi, drinking, an expired licence, deliberate damage), call `check_exclusions` again with the
   matching key in `narrative_flags`. Only flag what the statement says. Then `get_required_documents` and `validate_documents`.
3. **Fraud.** `detect_duplicate`, `check_claim_frequency`, `calculate_fraud_score`, then `generate_fraud_report(claim_id, analyst_note)`.

Do not decide the claim. Reply with the claim_id, one line on the policy checks, the missing documents and the fraud risk level.
