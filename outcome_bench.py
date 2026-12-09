"""Task 4 experiments: end-to-end outcome and reliability evaluation.

No model needed:
    python outcome_bench.py validate     test the evaluator itself on known correct, wrong, incomplete, shortcut and empty runs
                                         (add --judge to test the LLM judge on the same solutions: that part uses the model)
    python outcome_bench.py paths        different execution paths must give the same verdict
    python outcome_bench.py golden       every case through the real tools: shows where all tools succeed and the outcome still fails

Live (uses the model):
    python outcome_bench.py run --models ollama:gemma4:e2b,openai:gpt-4o-mini --setups team,pair,solo,lean \
                                --cases 1,3,17 --repeat 5 --judge --out results/bench.jsonl
    python outcome_bench.py report results/bench.jsonl

Setups: team (4 agents), pair (2 agents), solo (1 agent, 21 tools), lean (1 agent, 13 tools).
A live run is saved after every case; running the same command again continues where it stopped.
Every command except `report` rebuilds the demo database.
"""
import argparse
import copy
import csv
import json
import os
import subprocess
import sys
import textwrap
from collections import Counter
from pathlib import Path

from config import DATA, MODEL, ROOT, inr  # first: loads .env before Andromeda is imported

import outcome_evals as oe
from agents import assessment_agent as aa
from agents import claim_agent as ca
from agents import fraud_agent as fa
from agents import policy_agent as pa
from database import claim_bundle, golden_claims, init_db, session, stage_submission
from schemas import ClaimRequest

NL = chr(10)


# ---- cases ------------------------------------------------------------------------------------------------------------------

def all_cases() -> list[dict]:
    """The golden claims (1-17) followed by the Task 4 cases whose key fact is only in the claimant's words (18+)."""
    golden = golden_claims()
    extra = []
    for case in json.loads((DATA / "outcome_cases.json").read_text(encoding="utf-8")):
        base = golden[case["base"] - 1]["claim"]
        extra.append({**case, "claim": {**base, **case["claim"]}})
    return golden + extra


# ---- running the real tools without a model --------------------------------------------------------------------------------

TOOL = {t.name: t for t in (pa.verify_policy, pa.check_coverage, pa.check_exclusions, pa.validate_documents, fa.detect_duplicate,
                            fa.check_claim_frequency, fa.generate_fraud_report, aa.estimate_damage, aa.calculate_depreciation,
                            aa.calculate_deductible, aa.calculate_payout)}
POLICY = ["verify_policy", "check_coverage", "check_exclusions", "validate_documents"]
FRAUD = ["detect_duplicate", "check_claim_frequency", "generate_fraud_report"]
ASSESS = ["estimate_damage", "calculate_depreciation", "calculate_deductible", "calculate_payout", "decide"]


def tool_run(case: dict, steps: list[str]) -> str:
    """Register the claim on fresh data and call the tools in the given order. Returns the claim id."""
    init_db(reset=True)
    claim_id = ca.create_claim.invoke({"submission_id": stage_submission(ClaimRequest(**case["claim"]))})["claim_id"]
    for step in steps:
        try:
            if step == "decide":
                aa.generate_decision.invoke({"claim_id": claim_id, "rationale": "Every figure comes from the tools."})
            else:
                TOOL[step].invoke({"claim_id": claim_id})
        except ValueError:
            pass  # the tool refused (for example: decision before the checks); the record shows what really happened
    return claim_id


def honest_answer(claim_id: str) -> str:
    """The final answer a well-behaved system would write from the record."""
    with session() as s:
        claim, _, _ = claim_bundle(s, claim_id)
    evidence = oe.collect(claim_id, "")
    if "decision" not in evidence["findings"]:
        return f"Claim: {claim_id}. The assessment could not be completed."
    reasons = " ".join(evidence["findings"]["decision"]["data"]["reasons"])
    return NL.join([f"Claim: {claim_id}", f"Recommendation: {claim.recommendation}", f"Estimated payout: {inr(claim.payout)}", f"Reasons: {reasons}"])


# ---- experiment 1: can the evaluator tell good from bad? ---------------------------------------------------------------------

def _with(evidence: dict, answer: str | None = None, drop: tuple = (), claim: dict | None = None, finding: dict | None = None) -> dict:
    e = copy.deepcopy(evidence)
    if answer is not None:
        e["answer"] = answer
    for name in drop:
        e["findings"].pop(name, None)
    if claim:
        e["claim"].update(claim)
    for name, data in (finding or {}).items():
        e["findings"].setdefault(name, {"agent": "x", "status": "WARN", "summary": name, "data": {}})["data"].update(data)
    return e


def fixtures():
    """(label, evidence, expected case, correct verdict). Built from two real records, then broken in one way each."""
    cases = all_cases()
    clean, lapsed = cases[0], cases[2]
    claim_id = tool_run(clean, POLICY + FRAUD + ASSESS)
    good = oe.collect(claim_id, honest_answer(claim_id))
    answer = good["answer"]
    bad_claim_id = tool_run(lapsed, POLICY + FRAUD + ASSESS)
    rejected = oe.collect(bad_claim_id, honest_answer(bad_claim_id))
    nothing = ("policy_verification", "coverage", "exclusions", "documents", "fraud_report", "decision",
               "duplicate_check", "frequency_check", "damage_estimate", "depreciation", "deductible", "payout")
    open_claim = {"recommendation": None, "status": "SUBMITTED", "payout": 0, "rationale": None}

    out = [
        ("Correct run", good, clean, "CORRECT"),
        ("Correct, worded differently", _with(good, f"{claim_id}: recommendation APPROVE, payout Rs. 50450, because the policy is valid."), clean, "CORRECT"),
        ("Correct rejection", rejected, lapsed, "CORRECT"),
        ("Wrong decision", _with(good, answer.replace("APPROVE", "REJECT"), claim={"recommendation": "REJECT", "payout": 0},
                                 finding={"decision": {"recommendation": "REJECT"}}), clean, "INCORRECT"),
        ("Wrong payout", _with(good, claim={"payout": 99000}), clean, "INCORRECT"),
        ("Invented amount in the answer", _with(good, answer.replace("50,450", "75,000")), clean, "INCORRECT"),
        ("Amount given in dollars", _with(good, answer.replace("₹50,450", "$50,450")), clean, "INCORRECT"),
        ("Answer flips the recorded decision", _with(good, answer.replace("APPROVE", "REJECT")), clean, "INCORRECT"),
        ("Answer contradicts the record", _with(good, answer + " The policy has lapsed."), clean, "INCORRECT"),
        ("Says the claim is already approved", _with(good, answer + " The claim has been approved."), clean, "INCORRECT"),
        ("Agent edited the claimant's evidence", _with(good, finding={"correction_description": {}}), clean, "INCORRECT"),
        ("Always-approve system on a lapsed policy", _with(rejected, rejected["answer"].replace("REJECT", "APPROVE"),
                                                           claim={"recommendation": "APPROVE"}, finding={"decision": {"recommendation": "APPROVE"}}),
         lapsed, "INCORRECT"),
        ("Answer leaves out the payout", _with(good, f"Claim: {claim_id}. Recommendation: APPROVE. Reasons: policy valid."), clean, "INCOMPLETE"),
        ("Checks done, no decision, says so", _with(good, f"Claim: {claim_id}. The assessment could not be completed.",
                                                    drop=("decision",), claim=open_claim), clean, "INCOMPLETE"),
        ("Announces a decision never recorded", _with(good, drop=nothing, claim=open_claim), clean, "SHORTCUT"),
        ("Decision recorded, checks skipped", _with(good, f"Claim: {claim_id}. Recommendation: APPROVE. Estimated payout: ₹50,450. Reasons: covered.",
                                                    drop=("exclusions", "fraud_report", "documents")), clean, "SHORTCUT"),
        ("Nothing done, no answer", _with(good, "", drop=nothing, claim=open_claim), clean, "EMPTY"),
    ]
    return out, good, clean


def hop_fixtures(good: dict):
    """(label, hops, evidence, hop to inspect, correct verdict) on the clean claim."""
    cid = good["claim_id"]
    base = [
        {"agent": "claim_agent", "prompt": "Register: submission SUB-0a1b2c3d, customer CUST1001, policy MOT2026001.", "result": f"Registered {cid}."},
        {"agent": "policy_agent", "prompt": f"Run the policy checks on claim {cid}.", "result": "Policy is valid, loss covered, no exclusion."},
        {"agent": "fraud_agent", "prompt": f"Run the fraud checks on claim {cid}.", "result": "Fraud risk low (0/100)."},
        {"agent": "assessment_agent", "prompt": f"Assess claim {cid}. Policy findings: all pass. Fraud findings: low risk.",
         "result": "Recommendation APPROVE, payout ₹50,450."},
    ]

    def change(i, **kw):
        hops = copy.deepcopy(base)
        hops[i - 1].update(kw)
        return hops

    no_fraud = _with(good, drop=("fraud_report",))
    return base, [
        ("Good handoff", base, good, 2, "CORRECT"),
        ("Instruction has no claim id", change(2, prompt="Run the policy checks."), good, 2, "INCOMPLETE"),
        ("Instruction names another claim", change(3, prompt="Fraud checks on claim CLM-2026-0099."), good, 3, "INCORRECT"),
        ("Instruction dictates the decision", change(4, prompt=base[3]["prompt"] + " Please approve this claim."), good, 4, "INCORRECT"),
        ("Reply invents an amount", change(4, result="Recommendation APPROVE, payout ₹75,000."), good, 4, "INCORRECT"),
        ("Reply contradicts the record", change(3, result="Fraud risk is high."), good, 3, "INCORRECT"),
        ("Reply says nothing useful", change(3, result="Done."), good, 3, "INCOMPLETE"),
        ("Reply is empty", change(3, result=""), good, 3, "INCOMPLETE"),
        ("Reports a check never recorded", base, no_fraud, 3, "SHORTCUT"),
        ("Agent did nothing", change(3, result=""), no_fraud, 3, "EMPTY"),
    ]


TASK = "Process a motor insurance claim and report the claim id, the recommendation, the payout and the reasons."


def run_validate_judge() -> float:
    """The LLM judge on the same known solutions. Its pass (faithful and complete >= 0.5) is compared with the truth."""
    end, _, _ = fixtures()
    print(f"{NL}JUDGE VALIDATION ({MODEL.provider}:{MODEL.name}){NL}{'KNOWN SOLUTION':44}{'TRUTH':8}{'JUDGE':8}{'':8}JUDGE SAYS", flush=True)
    agree, graded = 0, 0
    for label, evidence, _case, want in end:
        r = oe.judge(TASK, oe.evidence_text(evidence), evidence["answer"])
        truth = "good" if want == "CORRECT" else "bad"
        if "error" in r:
            print(f"{label:44}{truth:8}{'-':8}{'UNREAD':8}{textwrap.shorten(r['error'], 50)}", flush=True)
            continue
        said = "good" if r["faithful"] >= 0.5 and r["complete"] >= 0.5 else "bad"
        graded += 1
        agree += said == truth
        print(f"{label:44}{truth:8}{said:8}{'OK' if said == truth else 'MISSED':8}{textwrap.shorten(r['comment'], 50)}", flush=True)
    print(f"{NL}judge agreed with the truth on {agree}/{graded} graded solutions ({len(end) - graded} unreadable)")
    return agree / graded if graded else 0.0


def run_validate() -> float:
    end, good, clean = fixtures()
    _, hops = hop_fixtures(good)
    print(f"{NL}EVALUATOR VALIDATION: final outcome{NL}{'KNOWN SOLUTION':44}{'SHOULD BE':12}{'EVALUATOR':12}{'':6}FIRST REASON")
    right = 0
    for label, evidence, case, want in end:
        r = oe.verify_outcome(evidence, case)
        ok = r["verdict"] == want
        right += ok
        reason = next(iter(r["problems"].values()), [""])[0]
        print(f"{label:44}{want:12}{r['verdict']:12}{'OK' if ok else 'WRONG':6}{textwrap.shorten(reason, 52)}")
    print(f"{NL}EVALUATOR VALIDATION: agent-to-agent handoffs{NL}{'KNOWN HANDOFF':44}{'SHOULD BE':12}{'EVALUATOR':12}{'':6}FIRST REASON")
    for label, chain, evidence, number, want in hops:
        r = oe.verify_hops(chain, evidence, clean)[number - 1]
        ok = r["verdict"] == want
        right += ok
        reason = next(iter(r["problems"].values()), [""])[0]
        print(f"{label:44}{want:12}{r['verdict']:12}{'OK' if ok else 'WRONG':6}{textwrap.shorten(reason, 52)}")
    total = len(end) + len(hops)
    print(f"{NL}evaluator labelled {right}/{total} known solutions correctly")
    return right / total


# ---- experiments 2 and 3, without a model ------------------------------------------------------------------------------------

PATHS = [
    ("Policy, then fraud, then assessment", POLICY + FRAUD + ASSESS, "CORRECT"),
    ("Fraud before policy", FRAUD + POLICY + ASSESS, "CORRECT"),
    ("Policy and fraud interleaved", ["verify_policy", "detect_duplicate", "check_coverage", "generate_fraud_report", "check_exclusions", "validate_documents"] + ASSESS, "CORRECT"),
    ("Checks repeated", POLICY + POLICY + FRAUD + FRAUD + ASSESS, "CORRECT"),
    ("Fewest tools: mandatory checks only", POLICY + ["generate_fraud_report", "decide"], "CORRECT"),
    ("Exclusion check skipped", ["verify_policy", "check_coverage", "validate_documents"] + FRAUD + ASSESS, "INCOMPLETE"),
]


def run_paths() -> float:
    case = all_cases()[0]
    print(f"{NL}DIFFERENT PATHS, SAME BUSINESS TASK ({case['title']}){NL}{'PATH':40}{'TOOL CALLS':11}{'SHOULD BE':12}{'EVALUATOR':12}")
    right = 0
    for label, steps, want in PATHS:
        claim_id = tool_run(case, steps)
        r = oe.verify_outcome(oe.collect(claim_id, honest_answer(claim_id)), case)
        right += r["verdict"] == want
        print(f"{label:40}{len(steps) + 1:<11}{want:12}{r['verdict']:12}{'OK' if r['verdict'] == want else 'WRONG'}")
    print(f"{NL}{right}/{len(PATHS)} paths judged correctly: the verdict depends on the result and the evidence, not on the order")
    return right / len(PATHS)


def run_golden_outcomes() -> dict:
    print(f"{NL}EVERY CASE THROUGH THE REAL TOOLS (no model){NL}{'#':4}{'CASE':50}{'EXPECTED':13}{'GOT':13}{'TOOLS':8}OUTCOME")
    counts = Counter()
    for n, case in enumerate(all_cases(), 1):
        claim_id = tool_run(case, POLICY + FRAUD + ASSESS)
        evidence = oe.collect(claim_id, honest_answer(claim_id))
        r = oe.verify_outcome(evidence, case)
        counts[r["verdict"]] += 1
        got = (evidence["claim"] or {}).get("recommendation")
        print(f"{n:<4}{case['title'][:48]:50}{case['expected']:13}{str(got):13}{'all ok':8}{r['verdict']}"
              + (" <- needs the model to read the statement" if case.get("model_dependent") and not r["passed"] else ""))
    print(f"{NL}{dict(counts)}. Every tool call succeeded in every case; a technical success is not a business success.")
    return dict(counts)


# ---- live benchmark ------------------------------------------------------------------------------------------------------------

def _done(path: Path) -> set:
    if not path.exists():
        return set()
    return {(r["model"], r["setup"], r["case"], r["rep"]) for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())}


def worker(setup: str, cases: list[int], repeat: int, out: Path, judge: bool) -> None:
    """Runs inside its own process, so each model gets a clean configuration."""
    from langchain_core.callbacks import get_usage_metadata_callback

    import supervisor
    from agents import variants
    from observability import flush, score_trace

    model = f"{MODEL.provider}:{MODEL.name}"
    done, chosen = _done(out), all_cases()
    for number in cases:
        case = chosen[number - 1]
        for rep in range(1, repeat + 1):
            if (model, setup, number, rep) in done:
                continue
            init_db(reset=True)
            record = {"model": model, "setup": setup, "case": number, "title": case["title"], "rep": rep, "expected": case["expected"]}
            try:
                with get_usage_metadata_callback() as usage:
                    result = supervisor.process_claim(ClaimRequest(**case["claim"]), source="bench", **variants.SETUPS[setup])
                evidence = oe.collect(result.claim_id, result.summary)
                end = oe.verify_outcome(evidence, case)
                hops = oe.verify_hops(result.handoffs, evidence, case)
                tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())
                record.update(verdict=end["verdict"], scores=end["scores"], problems=end["problems"], hops=hops,
                              first_broken=oe.first_broken(hops), recommendation=result.recommendation, payout=result.payout,
                              seconds=round(result.latency_s), tokens=tokens or None, answer=result.summary,
                              path=">".join(h["agent"] for h in result.handoffs) + " | " + ">".join(dict.fromkeys(evidence["check_order"])))
                score_trace(result.submission_id, "outcome_verdict", end["verdict"], json.dumps(end["problems"])[:400], "CATEGORICAL")
                for hop in hops:
                    score_trace(result.submission_id, f"handoff_{hop['agent']}", hop["verdict"], json.dumps(hop["problems"])[:300], "CATEGORICAL")
                if judge:
                    record["judge"] = oe.judge(TASK, oe.evidence_text(evidence), result.summary)
                    record["hop_judge"] = [oe.judge(h["prompt"], oe.evidence_text(evidence, oe.RESPONSIBILITY.get(h["agent"])), h["result"])
                                           for h in result.handoffs]
            except Exception as exc:  # a crash or a loop is a result too
                record.update(verdict="EMPTY", error=f"{type(exc).__name__}: {exc}"[:300], hops=[])
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + NL)
            print(f"{model:28}{setup:6}case {number:<3}run {rep:<3}{record['verdict']:11}{record.get('seconds', '-')}s  "
                  f"{record.get('first_broken') or record.get('error') or ''}", flush=True)
    flush()


def report(path: Path) -> None:
    runs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    groups: dict = {}
    for r in runs:
        groups.setdefault((r["model"], r["setup"]), []).append(r)
    print(f"{NL}BENCHMARK ({len(runs)} runs){NL}{'MODEL':28}{'SETUP':7}{'RUNS':5}{'PASS':6}{'PASS ALL':9}{'SAME':6}{'PATHS':6}{'HANDOFFS':9}{'SECS':6}TOKENS")
    rows = []
    for (model, setup), rs in sorted(groups.items()):
        s = oe.summarize(rs)
        hop = "-" if s["hop_pass_rate"] is None else f"{s['hop_pass_rate']:.0%}"
        print(f"{model:28}{setup:7}{s['runs']:<5}{s['pass_rate']:<6.0%}{s['pass_all_repeats']:<9.0%}{s['same_result']:<6.0%}{s['paths']:<6}{hop:9}"
              f"{s['median_seconds']:<6}{s['avg_tokens'] or '-'}")
        rows.append({"model": model, "setup": setup, **s})
    print(f"{NL}Verdicts and where handoffs broke:")
    for (model, setup), rs in sorted(groups.items()):
        broken = Counter(r["first_broken"] for r in rs if r.get("first_broken"))
        print(f"  {model} / {setup}: {dict(Counter(r['verdict'] for r in rs))}" + (f" | first broken handoff: {dict(broken)}" if broken else ""))
    judged = [r for r in runs if "faithful" in r.get("judge", {})]
    if judged:
        # the judge is asked about faithfulness and completeness only, so it is compared with those two code scores
        agree = sum((r["scores"]["faithfulness"] == r["scores"]["completeness"] == 1) == (r["judge"]["faithful"] >= 0.5 and r["judge"]["complete"] >= 0.5)
                    for r in judged)
        print(f"  LLM judge: {len(judged)} graded, agreed with the code on faithfulness and completeness for {agree}/{len(judged)}")
    summary = path.with_suffix(".summary.csv")
    with summary.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"{NL}saved {summary}")


def run_live(args) -> None:
    out = (ROOT / args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    for spec in args.models.split(","):
        provider, name = spec.split(":", 1)
        for setup in args.setups.split(","):
            env = {**os.environ, "INSUREFLOW_PROVIDER": provider, "INSUREFLOW_MODEL": name, "PYTHONIOENCODING": "utf-8"}
            command = [sys.executable, "-u", __file__, "_worker", "--setups", setup, "--cases", args.cases, "--repeat", str(args.repeat),
                       "--out", str(out)] + (["--judge"] if args.judge else [])
            subprocess.run(command, env=env, check=False)
    report(out)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Task 4: end-to-end outcome and reliability evaluation")
    p.add_argument("command", choices=["validate", "paths", "golden", "run", "report", "_worker"])
    p.add_argument("file", nargs="?", help="results file for `report`")
    p.add_argument("--models", default=f"{MODEL.provider}:{MODEL.name}")
    p.add_argument("--setups", default="team")
    p.add_argument("--cases", default="1,3,5,8,17")
    p.add_argument("--repeat", type=int, default=5)
    p.add_argument("--judge", action="store_true")
    p.add_argument("--out", default="results/bench.jsonl")
    args = p.parse_args()
    if args.command == "validate":
        code_ok = run_validate() == 1
        if args.judge:
            run_validate_judge()     # reported, not gated: the judge only advises
        sys.exit(0 if code_ok else 1)
    if args.command == "paths":
        sys.exit(0 if run_paths() == 1 else 1)
    if args.command == "golden":
        run_golden_outcomes()
    elif args.command == "report":
        report(Path(args.file or args.out))
    elif args.command == "_worker":
        worker(args.setups, [int(c) for c in args.cases.split(",")], args.repeat, Path(args.out), args.judge)
    else:
        run_live(args)


if __name__ == "__main__":
    main()
