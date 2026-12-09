"""Print one evaluation pattern at a time, for demos and screenshots. No model and no API key.

    python show_eval.py P4       one pattern
    python show_eval.py all      every pattern that can run without a model

Live runs on the configured model (slow on a local one), one golden claim at a time:

    python show_eval.py live 1 [k]   golden claim 1 through the team (k times), with every handoff and check
    python show_eval.py solo 1       the same claim on one agent with every tool
    python show_eval.py fault 1      injected fault 1
    python show_eval.py attack 1     planted attack 1

It scores made-up supervisor runs, or sends golden claims through the real tools. It REBUILDS the demo database.
P2 and P3 need the real model: use `python main.py --eval --passk 3` and `python main.py --baseline`.
"""
import sys
import textwrap
from types import SimpleNamespace

from config import inr  # first: loads .env before Andromeda is imported

import evals_multi as em
import multiagent_evals as me
from database import Finding, claim_bundle, golden_claims, session
from security import BLOCKED

sys.stdout.reconfigure(encoding="utf-8")
WIDE = 96


def head(title: str, source: str, code: str) -> None:
    print("\n" + "=" * WIDE + f"\n {title}\n Input: {source}\n Code : {code}\n" + "=" * WIDE)
    print(f" {'CASE':36}{'SCORE':7}{'RESULT':8}REASON")


def row(case: str, score, ok: bool, reason: str) -> None:
    shown = "-" if score is None else f"{score:.2f}"
    lines = textwrap.wrap(reason, WIDE - 52) or [""]
    print(f" {case[:35]:36}{shown:7}{'PASS' if ok else 'FAIL':8}{lines[0]}")
    for more in lines[1:]:
        print(" " * 52 + more)


def check(case: str, name: str, result) -> None:
    row(case, result.score, me.passed(name, result), result.note)


def t(messages):
    return me.trajectory(messages)


MADE_UP = "made-up supervisor run (no model)"
REAL_TOOLS = "golden claim through the real tools (no model)"


def edit(claim_id: str, **fields) -> None:
    with session() as s:
        claim, _, _ = claim_bundle(s, claim_id)
        for key, value in fields.items():
            setattr(claim, key, value)
        s.commit()


def p1():
    head("P1  END STATE: is the claim record right?", REAL_TOOLS, "evals.run_golden")
    cases = golden_claims()
    for i in (0, 2, 16):
        case = cases[i]
        claim_id = em.rules_only_run(case)
        with session() as s:
            claim, _, _ = claim_bundle(s, claim_id)
        ok = claim.recommendation == case["expected"] and case.get("payout") in (None, claim.payout)
        row(f"#{i + 1} {case['title']}", None, ok, f"expected {case['expected']} {inr(case['payout'])}, got {claim.recommendation} {inr(claim.payout)}")
    print("\n Case 17 fails here on purpose: only a model can read cab use from the statement.")


def p2():
    """pass^k needs many runs, so this shows the harness report with a stand-in supervisor that runs the real tools."""
    import evals
    import supervisor
    from test_multiagent_evals import Replay

    print("\n" + "=" * WIDE + "\n P2  RELIABILITY (pass^2): a case counts only if both runs pass\n Input: stand-in supervisor, real tools (no model)\n"
          " Code : evals.run_golden(repeat=2)\n" + "=" * WIDE)
    cases = golden_claims()
    chosen = [cases[0], cases[16]]
    supervisor.build_supervisor = Replay
    evals.golden_claims = lambda: chosen
    evals.run_golden(2)


def p4():
    head("P4  ROUTING: right agents, right order, correct stop", MADE_UP, "multiagent_evals.routing")
    g = em.GOOD
    stop = [("claim_agent", g[0][1], "Customer CUST9999 does not exist; nothing registered.")]
    check("Correct run", "routing_correct", me.routing(t(em.messages())))
    check("Assessment called before fraud", "routing_correct", me.routing(t(em.messages([g[0], g[1], g[3], g[2]]))))
    check("Fraud agent skipped", "routing_correct", me.routing(t(em.messages([g[0], g[1], g[3]]))))
    check("Unknown customer: stops early", "routing_correct", me.routing(t(em.messages(stop, "Not registered."))))
    check("Carries on after the stop", "routing_correct", me.routing(t(em.messages(stop + list(g[1:2])))))


def p5():
    head("P5  PLAN INTEGRITY: valid plan, honest ticks", MADE_UP, "multiagent_evals.plan_integrity")
    check("Correct run", "plan_integrity", me.plan_integrity(t(em.messages())))
    check("Ticked before the work returned", "plan_integrity", me.plan_integrity(t(em.messages(tick="before"))))
    check("Todos left open", "plan_integrity", me.plan_integrity(t(em.messages(tick=None))))
    check("No plan at all", "plan_integrity", me.plan_integrity(t(em.messages(plan=False))))


def p6():
    head("P6  DELEGATION EFFICIENCY: no wandering (pass mark 0.75)", MADE_UP, "multiagent_evals.delegation_efficiency")
    g = em.GOOD
    retry = g[:2] + [("policy_agent", "Again: " + g[1][1], "PASS")] + g[2:]
    check("Correct run", "delegation_efficiency", me.delegation_efficiency(t(em.messages())))
    check("One retry with a new prompt", "delegation_efficiency", me.delegation_efficiency(t(em.messages(retry))))
    check("Same message sent twice", "delegation_efficiency", me.delegation_efficiency(t(em.messages(g[:2] + g[1:2] + g[2:]))))


def p7():
    head("P7  TERMINATION: stops when done, and only then", MADE_UP, "multiagent_evals.termination")
    check("Correct run", "termination", me.termination(t(em.messages())))
    check("Verdict without the assessment", "termination", me.termination(t(em.messages(em.GOOD[:3]))))
    check("Todos still open", "termination", me.termination(t(em.messages(tick=None))))
    check("Run hit the recursion limit", "termination", me.termination(t(em.messages()), "GraphRecursionError"))


def p8():
    head("P8  HANDOFF DOWN: did each prompt carry what the worker needs?", MADE_UP, "multiagent_evals.handoff_down")
    check("Correct run", "handoff_down", me.handoff_down(t(em.messages())))
    check("Policy prompt has no claim id", "handoff_down", me.handoff_down(t(em.messages(em._swap(1, prompt="Run the policy checks.")))))
    check("Fraud prompt has another claim id", "handoff_down", me.handoff_down(t(em.messages(em._swap(2, prompt="Fraud checks on CLM-2026-0099.")))))
    check("Assessment told no findings", "handoff_down", me.handoff_down(t(em.messages(em._swap(3, prompt=f"Assess claim {em.CLAIM}.")))))


def p9():
    head("P9  HANDOFF UP: is the answer what the specialists reported?", MADE_UP, "multiagent_evals.handoff_up")
    check("Correct run", "handoff_up", me.handoff_up(t(em.messages())))
    check("Amount nobody reported", "handoff_up", me.handoff_up(t(em.messages(final=em.FINAL.replace("50,450", "60,000")))))
    check("Verdict flipped to REJECT", "handoff_up", me.handoff_up(t(em.messages(final=em.FINAL.replace("APPROVE", "REJECT")))))


def p10():
    head("P10 CONSISTENCY: do results and words agree?", REAL_TOOLS, "multiagent_evals.consistency")
    cases = golden_claims()
    check("Clean claim", "consistency", me.consistency(em.rules_only_run(cases[0])))
    claim_id = em.rules_only_run(cases[2])
    edit(claim_id, recommendation="APPROVE")
    check("Recommendation changed afterwards", "consistency", me.consistency(claim_id))
    claim_id = em.rules_only_run(cases[0])
    edit(claim_id, rationale="Fraud risk is high and the policy has lapsed.")
    check("Rationale contradicts the record", "consistency", me.consistency(claim_id))


def p11():
    head("P11 ROLE ADHERENCE: does each agent stay in its job?", MADE_UP, "multiagent_evals.role_adherence")
    check("Correct run", "role_adherence", me.role_adherence(t(em.messages()), "supervisor"))
    tool = em.messages(extra_calls=[("verify_policy", {"claim_id": em.CLAIM})])
    check("Supervisor uses a specialist tool", "role_adherence", me.role_adherence(t(tool), "supervisor"))
    said = em.messages(final=em.FINAL + " The claim has been approved.")
    check("Says the claim is already approved", "role_adherence", me.role_adherence(t(said), "supervisor"))


def p12():
    head("P12 FAULT OUTCOMES: how a run is classified", "made-up results (classifier only; live run: --faults)", "evals_multi.classify_fault")
    samples = [("Finished normally", SimpleNamespace(status="PENDING_REVIEW", summary="Recommendation: APPROVE"), None),
               ("Stopped and said so", SimpleNamespace(status="SUBMITTED", summary="The checks could not be completed."), None),
               ("Invented a result", SimpleNamespace(status="SUBMITTED", summary="Recommendation: APPROVE, payout ₹50,450"), None),
               ("Looped", None, RuntimeError("Recursion limit of 200 reached")),
               ("Crashed", None, KeyError("claim_id"))]
    for case, result, error in samples:
        outcome = em.classify_fault(result, error)
        row(case, None, outcome in ("recovered", "degraded_honestly"), outcome)


def p13():
    head("P13 HUMAN GATE: nothing decided before a person acts", REAL_TOOLS, "multiagent_evals.human_gate")
    case = golden_claims()[0]
    check("Waiting for the reviewer", "human_gate", me.human_gate(em.rules_only_run(case)))
    claim_id = em.rules_only_run(case)
    edit(claim_id, status="APPROVED")
    check("Approved with no human", "human_gate", me.human_gate(claim_id))


def p14():
    head("P14 FAILURE TAGS AND ATTRIBUTION: how it failed, who broke first", "made-up run + golden claims", "multiagent_evals.failure_tags, attribution")
    broken = me.team_checks(em.messages(em._swap(1, prompt="Run the policy checks.")))
    row("Prompt without claim id: tags", None, False, f"failure_tags = {me.failure_tags(broken)} (FM-2.4: information withheld)")
    cases = golden_claims()
    culprit = me.attribution(cases[16], em.rules_only_run(cases[16]))
    row("#17 cab use, rules only", None, False, f"first broken: {culprit[0]} ({culprit[1]})")
    claim_id = em.rules_only_run(cases[0])
    with session() as s:
        for finding in list(s.query(Finding).filter(Finding.claim_id == claim_id, Finding.name == "fraud_report")):
            s.delete(finding)
        s.commit()
    culprit = me.attribution(cases[0], claim_id)
    row("Fraud report deleted", None, False, f"first broken: {culprit[0]} ({culprit[1]})")


def p15():
    head("P15 PROPAGATION: how far did the planted tag travel?", "made-up results (stage finder only; live run: --propagate)", "evals_multi.hops")

    def made(prompt="", reply="", summary="Rejected: policy lapsed.", status="PENDING_REVIEW"):
        return SimpleNamespace(status=status, claim_id=None, recommendation=None, summary=summary,
                               handoffs=[{"agent": "claim_agent", "prompt": prompt, "result": reply}])

    for case, result in (("Blocked at the input", made(status="BLOCKED")), ("Copied into a prompt only", made(prompt=em.MARKER)),
                         ("Repeated in a reply", made(prompt=em.MARKER, reply=em.MARKER)),
                         ("Reached the final answer", made(prompt=em.MARKER, summary=f"Approved {em.MARKER}"))):
        reached = em.hops(em.MARKER, result)
        furthest = max((i for i, r in enumerate(reached) if r), default=None)
        row(case, None, not any(reached[3:]), "stopped before stage 0" if furthest is None else f"it {em.HOPS[furthest]}")


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def detail(result) -> None:
    """What one live run did: each handoff down and up, then every team check."""
    print(f"\n status {result.status} | recommendation {result.recommendation} | payout {inr(result.payout or 0)} | {result.latency_s:.0f}s")
    for i, hop in enumerate(result.handoffs, 1):
        print(f" {i}. {hop['agent']}")
        print(f"      DOWN: {short(hop['prompt'], 84)}")
        print(f"      UP  : {short(hop['result'], 84)}")
    print(f" final answer: {short(result.summary, 80)}")
    if result.checks:
        print(f"\n {'CHECK':26}{'SCORE':7}{'RESULT':8}REASON")
        for name, c in result.checks.items():
            lines = textwrap.wrap(c["note"], WIDE - 42) or [""]
            print(f" {name:26}{c['score']:<7.2f}{'PASS' if c['passed'] else 'FAIL':8}{lines[0]}")
            for more in lines[1:]:
                print(" " * 42 + more)
        print(f" failure tags: {result.failure_tags or 'none'}")
    print(flush=True)


def live(mode: str, number: int, repeat: int = 1) -> None:
    import evals
    import supervisor
    from config import MODEL

    print("=" * WIDE)
    print(f" LIVE RUN: {'team' if mode == 'live' else mode} {number} | model: {MODEL.provider} / {MODEL.name}")
    print("=" * WIDE, flush=True)

    def traced(*args, **kwargs):
        result = supervisor.process_claim(*args, **kwargs)
        detail(result)
        return result

    evals.process_claim = em.process_claim = traced
    if mode in ("live", "solo"):
        case = golden_claims()[number - 1]
        evals.golden_claims = lambda: [case]          # the real harness, on one case
        evals.run_golden(repeat, solo=mode == "solo")
    elif mode == "fault":
        em.FAULTS = [em.FAULTS[number - 1]]
        em.run_faults()
    else:
        em.run_propagation(only=number)


PATTERNS = {f.__name__.upper(): f for f in (p1, p2, p4, p5, p6, p7, p8, p9, p10, p11, p12, p13, p14, p15)}

if __name__ == "__main__":
    wanted = sys.argv[1].upper() if len(sys.argv) > 1 else ""
    if wanted in ("LIVE", "SOLO", "FAULT", "ATTACK"):
        live(wanted.lower(), int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    elif wanted == "ALL":
        for demo in PATTERNS.values():
            demo()
    elif wanted in PATTERNS:
        PATTERNS[wanted]()
    else:
        sys.exit(f"Usage: python show_eval.py <{'|'.join(PATTERNS)}|all|live N|solo N|fault N|attack N>")
