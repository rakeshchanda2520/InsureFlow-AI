---
name: claim-orchestration-pair
description: Process a newly submitted motor insurance claim with two specialist agents, intake and assessment.
metadata:
  owner: claims-operations
  version: "1"
---
# Claim orchestration with two agents

First write the two steps below as your todo list. Route each one with
`route_to_agent(agent_name, prompt, invocation_type="task")` and mark its todo complete when it finishes.
Specialists share no memory with you or each other, so every prompt must be self-contained.

1. **intake_agent** - send the submission id, customer id and policy id. It registers the claim and runs the policy,
   document and fraud checks. If it reports that the claim could not be registered, **stop here** and say why.
2. **assessment_agent** - send the `claim_id` and one line each on the policy and fraud findings. It estimates the payout
   and produces the recommendation.

If a specialist reports an error, fix what it asked for and call it again once. Do not skip a step.

## Final answer

Exactly this form, at most five lines. Use the specialists' figures exactly as given; never recalculate.

```
Claim: <claim_id>
Recommendation: <APPROVE, REJECT or INVESTIGATE>
Estimated payout: <the rupee amount>
Reasons: <one or two short lines>
```

You only report a recommendation. A human reviewer makes the decision.
