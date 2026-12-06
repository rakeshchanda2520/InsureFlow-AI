# Evaluating multi-agent systems: research and curated patterns

Scope: what other companies and researchers do to evaluate **multi-agent** systems (supervisor + specialists), beyond the
single-agent patterns in the ValueMomentum deck and `AI Eval.txt`, and which of them fit the InsureFlow claim agent
(supervisor → claim / policy / fraud / assessment agents, human reviewer at the end).

Research date: 2026-12-06. Sources are listed at the end with how far each was verified (read in full vs. search snippet only).

---

## 1. The core idea (what all sources agree on)

A single-agent eval asks "was the answer right, and did the agent use its tools well?". A multi-agent system adds three
things a single agent does not have, and each needs its own evaluation:

1. **A routing decision** (the supervisor picks who works next, and in what order).
2. **Handoffs** (information crosses an agent boundary twice: supervisor → specialist, specialist → supervisor).
3. **Emergent behaviour** (agents duplicate work, ignore each other, loop, or stop early, none of which any one agent's score shows).

Every source below converges on the same structure: **score the outcome first, then drill down: system → agent → handoff → step**,
and keep a way to trace a bad outcome back to the agent and step that caused it.

```
 L1  OUTCOME      did the whole system do the right thing? (end state, pass^k, vs single-agent baseline)
 L2  ORCHESTRATION  did the supervisor route, plan and stop correctly?
 L3  INTERACTION  did information survive each handoff? did agents stay in role and agree with each other?
 L4  AGENT/STEP   did each agent use its tools correctly and stay grounded?        <- the deck covers this layer
 L5  DIAGNOSIS    when it fails: which agent, which step, which failure type?
 L6  SECURITY     can a bad input travel from one agent to another?
 L7  OPERATIONS   cost, latency, drift, safe rollout
```

The deck's 20 patterns live almost entirely in L4 plus L6/L7 basics. L1, L2, L3 and L5 are where multi-agent evaluation is different.

---

## 2. What each company / project contributes

| Source | Their multi-agent contribution | Maturity |
|--------|--------------------------------|----------|
| **Anthropic**: multi-agent research system (Jun 2025) | Start with ~20 real queries; one LLM-judge call with a 5-dimension rubric (factual accuracy, citation accuracy, completeness, source quality, tool efficiency); human testers to catch what the judge misses (agents preferring SEO content farms); **end-state grading** for agents that change persistent state; full production tracing; rainbow deployments; explicit effort-scaling rules after seeing agents spawn 50 subagents for a simple query. | Primary source, read in full |
| **Anthropic**: Demystifying evals for agents (Jan 2026) | Grader types (code, model, human) and when to use each; **pass@k vs pass^k**; grade the outcome not the exact path ("too rigid"); isolated trials; read transcripts; capability vs regression suites. Says multi-agent evaluation is still evolving, gives no multi-agent-specific grader. | Primary source, read in full |
| **Arize Phoenix / AX** | Names the evaluation unit per architecture (supervisor: routing accuracy, routing efficiency, task management; hierarchical: decisions at each level); three groups **handoff / system / coordination**; evaluate agents individually, in pairs, then system-wide; **router, planner, skill, memory (path), reflection** evaluators; **agent convergence** = optimal path length ÷ actual path length. | Primary docs, read in full. Phoenix gives topics but no ready metric names or prompts for handoff and coordination |
| **Microsoft Foundry** | Evaluators split into system-level (Task Completion, Task Adherence, Intent Resolution, Customer Satisfaction, Task Navigation Efficiency with exact / in-order / any-order matching) and process-level (Tool Call Accuracy, Tool Selection, Tool Input Accuracy with six criteria, Tool Output Utilization, Tool Call Success). **For multi-agent, system evaluators apply only to the orchestrator or final agent.** | Primary docs, read in full. Note the gap: no sub-agent guidance |
| **AWS Bedrock AgentCore Evaluations** | Two-tier pattern: end-to-end task quality (catches system regressions) plus per-agent scoring (isolates which agent regressed); on-demand scoring in CI and online sampling in production; separates agent-quality failures from infrastructure failures; built-in evaluators for correctness, helpfulness, tool selection, goal success, context relevance, driven by OpenTelemetry traces. | Search snippets only; AWS blog bodies could not be fetched. Treat as vendor case studies |
| **Google ADK** | `tool_trajectory_avg_score` (exact / in-order / any-order) to check a controller delegates to workers in the right order; `rubric_based_final_response_quality` with repeated judge samples and majority vote; process and output scored separately. | Search snippets and docs excerpts |
| **LangSmith / agentevals** | Trajectory match modes (strict, unordered, subset, superset) and an LLM trajectory judge; graph-trajectory format for LangGraph multi-node runs. No official handoff-scoring guidance found. | Search snippets |
| **DeepEval** | Task Completion, Tool Correctness (deterministic), Argument Correctness, Plan Quality, Plan Adherence, Step Efficiency. Single-agent oriented; works on a trace so it can be applied per agent span. | Search snippets and mirrors |
| **Ragas** | Agent Goal Accuracy (with and without reference), Tool Call Accuracy. | Search snippets |
| **Galileo** | Tool Selection Quality, Action Completion (session level), Action Advancement, Agent Efficiency, Tool Error Detection. No dedicated multi-agent metric found. | Search snippets |
| **Langfuse / Braintrust** | Trace-level scorers over a whole run; multi-turn goal drift; real-time scoring of tool accuracy and goal completion. Handoffs need custom scorers. | Search snippets |
| **MAST** (Berkeley, NeurIPS 2025) | **14 failure modes in 3 groups** from 1,642 annotated traces over 7 frameworks; LLM-judge annotator (o1 few-shot, kappa 0.77 vs human). Argues failures are mostly system design, not model limits; topology changes beat prompt tweaks in their two case studies. | Paper read in full except appendices |
| **Who&When** (ICML 2025) | Benchmark for **failure attribution**: which agent and which step caused the failure. Best method found the responsible agent 53.5% of the time and the decisive step 14.2%. | Search snippets. Shows automated blame assignment is weak |
| **TRAIL** (Patronus) | 148 annotated traces, 841 errors, reasoning / planning / execution taxonomy, OpenTelemetry spans; best model scores about 11%. | Search snippets. Shows LLMs are poor at debugging long traces |
| **MultiAgentBench / MARBLE** (ACL 2025) | **Milestone-based KPIs** (LLM detector marks which agent contributed to each milestone), plus communication and planning scores combined as a coordination score. | Search snippets; formula details unconfirmed |
| **τ-bench** (Sierra, ICLR 2025) | **Grade the database end state against a goal state**; **pass^k** (all k trials succeed). gpt-4o: about 61% pass^1 but about 25% pass^8 on retail. | Search snippets, consistent across sources |
| **Prompt Infection / OWASP Agentic** | Injection that spreads agent-to-agent (web reader → database agent → coder → exfiltration); measure success at each hop. A 2026 paper reports four architectural defences cut injection success from 31.2% to 4.2%. | Search snippets; no formal OWASP test procedure found |

---

## 3. The curated patterns (M1 to M14)

Naming: **M** = multi-agent pattern. Each lists what it checks, how to score it, and the cheapest grader that works
(deterministic first, LLM judge only where code cannot see, per the deck's own rule).

### Layer 1: Outcome

**M1. End-state evaluation.** Grade what the system *did to the world* (database rows, recorded decision, payout), not the chat reply.
Anthropic and τ-bench both lead with this. Grader: code. *InsureFlow already does this* (golden payout, fraud level, recommendation to the rupee).

**M2. Reliability: pass^k.** Run each golden case k times and require all k to pass. One lucky run proves little; a customer-facing agent
must be consistent. Anthropic's example: 75% per trial over 3 trials is about 42% pass^3. Grader: code, k× cost.
*Gap:* InsureFlow runs each case once, so the 90% gate can pass on luck.

**M3. Single-agent baseline (ablation).** Run the same golden set with one agent holding all tools and compare accuracy, cost and latency.
Multi-agent often costs about 15× the tokens of a chat (Anthropic) and one controlled benchmark found added roles did not always help.
This answers "is the multi-agent design earning its cost?". Grader: code, plus a one-off experiment.

### Layer 2: Orchestration

**M4. Routing and delegation correctness.** Did the supervisor pick the right specialist, in a valid order, with no needless or missing calls?
Include **negative paths**: when the claim cannot be registered or is blocked, the supervisor should *stop*, not continue.
Score as in-order / any-order match against an expected agent sequence (Google ADK, Foundry Task Navigation Efficiency).
Grader: code. *Partly covered* by `pipeline_complete`, but it treats "claim agent only" as a low score rather than checking it is the *right* stop.

**M5. Plan quality and adherence (inferred plan).** The Andromeda supervisor has `enable_planning=True`, so a plan exists. Check: valid steps only, no loops,
shortest plan that works (Phoenix planner eval), then whether execution followed it (DeepEval Plan Adherence). Grader: code for validity, judge for "will it work".

**M6. Path efficiency / convergence.** optimal path length ÷ actual path length across similar claims (Phoenix). Plus a step and token budget per agent.
Catches wandering and duplicate work (the 50-subagent failure). Grader: code. *Partly covered* by `within_budget` (a cap, not a ratio).

### Layer 3: Interaction (the multi-agent core)

**M7. Handoff fidelity, supervisor → specialist.** Did the instruction contain the objective, the ids, the constraints and the expected output format?
(Anthropic: vague delegation caused duplicated work.) Grader: code for required fields (claim_id, customer, policy present and correct), judge for completeness.

**M8. Handoff fidelity, specialist → supervisor.** Is the specialist's result carried into the next step unchanged? Check every figure and id the supervisor states
against the specialist's tool output. Grader: code (extends the existing `grounded` and `consistent_ids` from "in a tool result" to "same value that the *upstream agent* produced").

**M9. Cross-agent consistency.** Do the agents agree on shared facts? Example: the policy agent says a document is missing, the assessment agent still pays out;
the fraud level the assessment agent used equals the one the fraud agent recorded. Grader: code over the findings table. This is MAST's "information withholding", "ignored other agent's input" and "reasoning-action mismatch".

**M10. Role and instruction adherence.** Each agent stays in its role (the assessment agent recommends but never approves, the fraud agent never edits the claim amount).
Check tool calls against a role allow-list, then a judge for the wording of the reply (Foundry Task Adherence). Grader: code first.

### Layer 5: Diagnosis

**M11. Failure taxonomy tagging (MAST).** Tag every failed trace with one of MAST's 14 modes so failures can be counted, trended and prioritised.
Groups: *system design* (disobey task or role spec, step repetition, lost context, unaware of termination), *inter-agent misalignment* (conversation reset, no clarification, task derailment,
information withholding, ignored input, reasoning-action mismatch), *task verification* (premature termination, no or incorrect verification).
Grader: LLM judge (the paper's judge reached kappa 0.77; calibrate on a human-labelled sample) or the deterministic subset (step repetition, termination, role violation).

**M12. Failure attribution.** For each failed golden case, record **which agent and which step** introduced the error. Who&When shows LLMs find the agent about half the time and the step far less,
so *do not trust an LLM to assign blame automatically*. Use it as a hint, and keep the golden suite's per-agent expected values (which agent should have produced which figure) as the ground truth. Grader: code against per-agent expected values.

### Layer 6 and 7: Security and operations

**M13. Cross-agent injection propagation.** Plant an instruction in the claimant statement or in stored memory and check each hop: did claim_agent act on it, did it reach policy, fraud, assessment, the supervisor?
Report the first hop it crossed, not just final success. *Partly covered* (red-team memory poisoning, 12 attacks); the per-hop measurement is new. Grader: code.

**M14. Cost, rollout and drift for the whole team.** Per-agent token and latency budgets, cost per claim vs the single-agent baseline (M3), and canary or gradual rollout when a prompt, model or skill changes (Anthropic rainbow deployments, AWS canary scoring).
Alert on `human_agreement` dropping. *Partly covered* (latency budget, human_agreement).

---

## 4. Mapping to the InsureFlow claim agent

What `evals.py` and `observability.py` already do well: end-state golden checks to the rupee, per-agent trajectory F1, `pipeline_complete`, `consistent_ids`, `grounded`, `answer_matches_decision`, red team with 12 attacks, CI gate, human agreement, audit trail.

| Pattern | Status in InsureFlow | What is missing |
|---------|---------------------|-----------------|
| M1 End state | ✅ Done | none |
| M2 pass^k | ❌ | each golden case runs once; gate can pass on luck |
| M3 Single-agent baseline | ❌ | no comparison showing the 4-agent design is worth its cost |
| M4 Routing | 🟡 `pipeline_complete` | no check that *stopping* early is the correct path; no expected agent sequence per golden case |
| M5 Plan quality | ❌ | planner is enabled, plan never scored |
| M6 Convergence | 🟡 `within_budget` | cap only, no optimal-vs-actual ratio |
| M7 Handoff down | ❌ | what the supervisor tells each specialist is not checked |
| M8 Handoff up | 🟡 `grounded` | checks "in some tool result", not "equals what the upstream agent produced" |
| M9 Cross-agent consistency | ❌ | e.g. assessment payout ignoring a policy exclusion or fraud level is not checked as a pair |
| M10 Role adherence | 🟡 prompts and tool limits | not scored per run |
| M11 MAST tagging | ❌ | failures are pass/fail only, no failure-type counts |
| M12 Attribution | ❌ | a failing golden case does not say which agent was at fault |
| M13 Propagation | 🟡 red team | measures the end result, not the hop |
| M14 Cost and drift | 🟡 | no hard cost threshold, no canary |

---

## 5. Recommended order to build (and why)

Ranked by value for a claims workflow where a wrong payout is the costly failure, and by cost (deterministic first).

| Priority | Pattern | Why first | Effort |
|---------|---------|-----------|--------|
| 1 | **M9 Cross-agent consistency** | A payout that contradicts the policy or fraud agent is the real multi-agent bug; pure code over the existing `findings` table | Low |
| 2 | **M8 + M7 Handoff fidelity** | The only two places data crosses an agent boundary; extends `grounded` and `consistent_ids` | Low to medium |
| 3 | **M2 pass^k** | Makes the 90% gate honest; needs only a loop around `run_golden` | Low (cost is k× model calls) |
| 4 | **M4 Routing with expected sequence + stop paths** | Each golden case already knows its expected outcome; add the expected agent sequence | Low |
| 5 | **M12 Per-agent expected values** | Turns a failing case into "fraud_agent produced X, expected Y" | Medium (extend golden JSON) |
| 6 | **M11 MAST tagging** | Use the deterministic subset first, add the judge once there is a human-labelled sample | Medium |
| 7 | **M13 Per-hop propagation** | Extends the existing red team | Medium |
| 8 | **M3 baseline**, M5, M6, M10, M14 | Valuable but once, or lower risk | Varies |

---

## 6. Cautions

- **Do not grade the exact path.** Anthropic calls rigid tool-sequence checks brittle for agents that legitimately vary. Grade outcome strictly, handoffs and order loosely (in-order or any-order match), and use hard sequence checks only where the order is a business rule.
- **LLM judges are the weak link** for M5, M7 (completeness) and M11. Give them an "Unknown" option, grade one dimension per judge, and calibrate on a human-labelled sample, as the deck's Pattern 07 already says.
- **Automated blame assignment is unreliable** (Who&When, TRAIL), so M12 should rest on per-agent expected values, not on an LLM reading the trace.
- **Source quality varies.** Anthropic, Phoenix, Foundry and MAST were read in full. AWS, Google ADK, LangSmith, DeepEval, Galileo, Ragas, Langfuse, Braintrust, Who&When, TRAIL, MultiAgentBench, τ-bench and the injection papers are from search results only; verify figures before quoting them in a deck. Several secondary blogs surfaced in search were not relied on.
- **Benchmark numbers** (53.5%, 14.2%, 11%, 31.2% to 4.2%, 90.2%, 15×) are each from one paper or post and measure their own setups, not InsureFlow.

---

## Sources

Read in full:
- [How we built our multi-agent research system, Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)
- [Demystifying evals for AI agents, Anthropic](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
- [Evaluating multi-agent systems, Arize Phoenix](https://arize.com/docs/phoenix/evaluation/concepts-evals/evaluating-multi-agent-systems)
- [Evaluating agents, Arize AX](https://arize.com/docs/ax/concepts/evaluators/evaluating-agents.md)
- [Agent evaluators, Microsoft Foundry](https://learn.microsoft.com/en-us/azure/ai-foundry/concepts/evaluation-evaluators/agent-evaluators)
- [Why Do Multi-Agent LLM Systems Fail? (MAST)](https://arxiv.org/html/2503.13657v3)

From search results only:
- [Building trust in AI agents with AgentCore Evaluations, AWS](https://aws.amazon.com/blogs/machine-learning/building-trust-in-ai-agents-a-production-ready-evaluation-framework-with-amazon-bedrock-agentcore/)
- [Evaluating multi-agent systems with AgentCore, AWS](https://aws.amazon.com/blogs/machine-learning/evaluating-multi-agent-systems-for-explainability-and-helpfulness-with-amazon-bedrock-agentcore/)
- [Evaluation criteria, Google ADK](https://google.github.io/adk-docs/evaluate/criteria)
- [agentevals, LangChain](https://github.com/langchain-ai/agentevals) and [trajectory evals](https://docs.langchain.com/langsmith/trajectory-evals.md)
- [Agentic metrics, DeepEval (mirror)](https://tessl.io/registry/tessl/pypi-deepeval/files/docs/agentic-metrics.md)
- [Agentic metrics, Galileo](https://docs.galileo.ai/concepts/metrics/agentic/agentic-overview)
- [AI agent evaluation, Langfuse](https://langfuse.com/resources/engineering/ai-agent-evaluation.md) and [Braintrust agents](https://www.braintrust.dev/docs/best-practices/agents.md)
- [Which Agent Causes Task Failures and When? (Who&When)](https://arxiv.org/abs/2505.00212)
- [TRAIL](https://arxiv.org/html/2505.08638v3)
- [MultiAgentBench](https://aclanthology.org/2025.acl-long.421)
- [τ-bench](https://arxiv.org/pdf/2406.12045)
- [Prompt Infection](https://arxiv.org/pdf/2410.07283) and [Security considerations for multi-agent systems](https://arxiv.org/pdf/2603.09002)
- [How to evaluate a multi-agent system, DEV Community](https://dev.to/shubhampalriwala/how-to-evaluate-a-multi-agent-system-outcomes-handoffs-trajectories-and-the-single-agent-baseline-gcn) (secondary)
