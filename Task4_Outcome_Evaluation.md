# Task 4: End-to-End Outcome and Reliability Evaluation

**Question:** did the multi-agent system achieve the user's business goal, whatever path it took?

## 1. Two levels, one set of verdicts

| Level | What is judged | Reads |
|---|---|---|
| **End** | The whole run | Claim record and final answer only. Never the route |
| **Handoff** | Every agent-to-agent exchange | Instruction going down, work recorded, reply coming up |

| Verdict | Meaning |
|---|---|
| CORRECT | Everything required is there and right |
| INCORRECT | Something is wrong |
| INCOMPLETE | Something is missing |
| SHORTCUT | A result is claimed or recorded without the work behind it |
| EMPTY | Nothing was produced |

Code decides every verdict. The LLM judge only comments on meaning.

## 2. The metrics at both levels

| Metric | End level | Handoff level |
|---|---|---|
| Goal completion | A decision is recorded and waits for the reviewer | The agent recorded what it is responsible for |
| Correctness | Decision, payout, fraud level match the expected values | The agent's own results match them |
| Completeness | All mandatory checks recorded; answer has id, decision, payout, reasons | Instruction has the ids; reply reports the result |
| Faithfulness | Ids, amounts, decision and statements agree with the record | Same, for the reply and the instruction |
| Business rules | Reject only on a failed policy check; no action without a human; evidence not edited | Instruction never dictates the decision |
| Outcome verification | One verdict for the run | One verdict per handoff, and the first broken one |
| Consistency | Pass rate, pass on all repeats, same result, number of paths | Handoff pass rate across repeats |
| Evaluator validation | 17 known solutions | 10 known handoffs |

## 3. The experiments

Run inside `insureflow-ai`, after `$env:PYTHONPATH = ".."`.

| Senior's item | Command | Model |
|---|---|:-:|
| Validate the evaluator: correct, incorrect, empty, shortcut | `python outcome_bench.py validate` | No |
| Validate the LLM judge on the same solutions | `python outcome_bench.py validate --judge` | Yes |
| Different execution paths, same outcome | `python outcome_bench.py paths` | No |
| All tools succeed but the business outcome fails | `python outcome_bench.py golden` | No |
| Same task 5 to 10 times | `python outcome_bench.py run --cases 1,3,17 --repeat 5` | Yes |
| Different LLMs | `... run --models ollama:gemma4:e2b,openai:gpt-4o-mini` | Yes |
| Different numbers of agents and tools | `... run --setups team,pair,solo,lean` | Yes |

Full benchmark:

```powershell
python outcome_bench.py run --models openai:gpt-4o-mini,openai:gpt-4o --setups team,pair,solo,lean --cases 1,3,5,8,17 --repeat 5 --judge --out results/bench.jsonl
```

That is 200 runs. Results are saved after each run, and the same command continues where it stopped.
`python outcome_bench.py report results/bench.jsonl` prints the table and writes a CSV.

## 4. The setups

| Setup | Agents | Tools |
|---|---|---|
| team | Supervisor and 4 specialists | 21 |
| pair | Supervisor and 2 agents (intake does registration, policy and fraud) | 21 |
| solo | 1 agent | 21 |
| lean | 1 agent | 13 |

## 5. Cases

The 17 golden claims, plus two new ones (18 and 19) in `data/outcome_cases.json`. In cases 17 to 19 the deciding fact
is only in the claimant's words: cab use, drinking, an expired licence. Every tool succeeds, and only a model that reads
the statement can reach the right result.

## 6. Results without a model

| Experiment | Result |
|---|---|
| Known solutions labelled correctly | 27 of 27 |
| Execution paths judged correctly | 6 of 6 (7 to 20 tool calls) |
| Cases through the real tools | 16 correct; 3 incorrect (cases 17 to 19, as intended) |
| Automated tests | Pass |

Building the tests found two bugs in the evaluator itself, now fixed:
an answer saying both "policy valid" and "policy lapsed" passed, and quoting an earlier duplicate claim id was called an error.

## 7. Live results

Model: `gemma4:e2b` on Ollama, on a laptop with no GPU.

**One live team run, case 17 (cab use only in the statement), 700 s, 81,475 tokens**

| Level | Verdict | Reason |
|---|---|---|
| End | **INCORRECT** | Recommended APPROVE ₹8,750; expected REJECT |
| Handoff 1, claim agent | CORRECT | |
| Handoff 2, policy agent | **INCORRECT** (first broken) | Missed the cab-use exclusion |
| Handoff 3, fraud agent | CORRECT | |
| Handoff 4, assessment agent | INCORRECT, inherited | Decided correctly from wrong findings (label added after this run) |

All four agents ran, every tool succeeded, and the answer was complete and faithful to the record. The business outcome was still wrong.

**LLM judge on the 17 known solutions: agreed with the truth on 10 of 17.** It passed a wrong payout, an invented amount, a dollar amount,
"already approved" wording, edited evidence and skipped checks, and failed one correct answer. With this model the judge cannot be used as a gate.
Part of the gap is by design: it sees only the recorded evidence, not the expected result. Repeat this test with any stronger judge model.

One run is not a reliability figure. Consistency, model comparison and agent-count results are still to be run.

## 8. Limits

- Reason completeness and contradiction checks use word patterns, so unusual wording can be missed.
- A reply that claims work never done is detected for the fraud and decision steps.
- Required checks and rules are written for motor claims. Another task replaces that block at the top of `outcome_evals.py`.
- The `pair` and `lean` setups and hosted models have not been run live.

## 9. Files

| File | Purpose |
|---|---|
| `outcome_evals.py` | End and handoff verifiers, consistency summary, judge |
| `outcome_bench.py` | Experiments and benchmark runner |
| `agents/variants.py`, `skills/claim-checks`, `skills/claim-orchestration-pair`, `skills/solo-claims-lean` | The other setups |
| `data/outcome_cases.json` | Cases 18 and 19 |
| `test_outcome_evals.py` | Tests of the evaluator |
