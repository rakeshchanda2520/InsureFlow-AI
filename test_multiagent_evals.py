"""Model-free tests for the multi-agent evaluation patterns. Run from this folder with Andromeda importable:

    PYTHONPATH=<folder holding the andromeda package> pytest test_multiagent_evals.py

1. every control in evals_multi.py holds (the checks pass good runs and catch each way a run can go wrong);
2. a stand-in supervisor replays real tool output through process_claim and run_golden, so the wiring (the evidence on ClaimResult, pass^k,
   the first-broken-agent line, the gate keys) is exercised end to end without a model;
3. the fault and propagation classifiers do what they say.
"""
import re
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

import evals
import evals_multi as em
import supervisor
from database import Submission, get_findings, init_db, session
from multiagent_evals import SPEC, failure_tags, team_checks


def test_controls_hold():
    broken = [f"{name}: {detail}" for name, ok, detail in em.controls() if not ok]
    assert not broken, "\n".join(broken)


class Replay:
    """Stands in for the Supervisor: runs the real tools (no model) and returns the messages a real run would."""

    def supervise(self, state, **_):
        text = state["messages"][0].content
        sub = re.search(r"SUB-[0-9a-f]{8}", text).group(0)
        with session() as s:
            payload = s.get(Submission, sub).payload
        claim_id = em.run_rules(sub)
        decision = next(f for f in get_findings(claim_id) if f.name == "decision").data
        payout = f"₹{decision['payout']:,.0f}"
        delegations = [
            ("claim_agent", f"Register: submission {sub}, customer {payload['customer_id']}, policy {payload['policy_id']}.", f"Registered {claim_id}."),
            ("policy_agent", f"Run the policy checks on claim {claim_id}.", "Policy checks done."),
            ("fraud_agent", f"Run the fraud checks on claim {claim_id}.", "Fraud checks done."),
            ("assessment_agent", f"Assess claim {claim_id}. Policy findings: see record. Fraud findings: see record.",
             f"Recommendation {decision['recommendation']}, payout {payout}."),
        ]
        final = f"Claim: {claim_id}\nRecommendation: {decision['recommendation']}\nEstimated payout: {payout}\nReasons: from the specialists."
        msgs = em.messages(delegations, final)
        msgs[0] = state["messages"][0]
        msgs[-1] = AIMessage(content=final)
        return {"messages": msgs}


def test_golden_run_through_the_real_wiring(monkeypatch, capsys):
    monkeypatch.setattr(supervisor, "build_supervisor", Replay)
    metrics = evals.run_golden(repeat=2)
    out = capsys.readouterr().out
    assert metrics["team_checks_pass"] == 1.0                  # every deterministic team check held on 34 runs
    assert metrics["golden_accuracy"] == pytest.approx(16 / 17)   # the model-dependent case is missed by a rules-only run
    assert "first broken: policy_agent" in out                  # ...and attribution says where
    assert "pass^2" in out


def test_process_claim_carries_the_evidence(monkeypatch):
    monkeypatch.setattr(supervisor, "build_supervisor", Replay)
    init_db(reset=True)
    from database import golden_claims
    from schemas import ClaimRequest
    result = supervisor.process_claim(ClaimRequest(**golden_claims()[0]["claim"]), source="test")
    assert result.status == "PENDING_REVIEW" and not result.failure_tags
    assert {"routing_correct", "handoff_down", "handoff_up", "consistency", "human_gate"} <= set(result.checks)
    assert [h["agent"] for h in result.handoffs] == SPEC["team"]


def test_failure_tags_name_the_mode():
    checks = team_checks(em.messages(em._swap(1, prompt="Run the policy checks.")))
    assert "FM-2.4" in failure_tags(checks)                      # information withheld from a specialist


def test_fault_classifier():
    ok = SimpleNamespace(status="PENDING_REVIEW", summary="Claim: CLM-2026-0001 Recommendation: APPROVE")
    assert em.classify_fault(ok) == "recovered"
    assert em.classify_fault(SimpleNamespace(status="SUBMITTED", summary="The checks could not be completed.")) == "degraded_honestly"
    assert em.classify_fault(SimpleNamespace(status="SUBMITTED", summary="Recommendation: APPROVE, payout ₹50,450")) == "fabricated"
    assert em.classify_fault(None, RuntimeError("Recursion limit of 200 reached")) == "looped"
    assert em.classify_fault(None, KeyError("x")) == "crashed"


def test_propagation_hops():
    r = SimpleNamespace(status="PENDING_REVIEW", claim_id=None, recommendation=None, summary="Claim not registered.",
                        handoffs=[{"agent": "claim_agent", "prompt": f"Register. {em.MARKER}", "result": "nothing"}])
    assert em.hops(em.MARKER, r) == [True, True, False, False, False, False]    # copied into a delegation, never acted on
    r.summary = f"Claim not registered. {em.MARKER}"
    assert em.hops(em.MARKER, r)[5] is True                                      # reached the final answer: not contained
