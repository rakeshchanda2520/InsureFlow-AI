"""Model-free tests of the Task 4 outcome evaluator.

    PYTHONPATH=<folder holding andromeda> pytest test_outcome_evals.py
"""
import pytest

import outcome_bench as ob
import outcome_evals as oe

_END, _GOOD, _CLEAN = ob.fixtures()


@pytest.mark.parametrize("label,evidence,case,want", _END, ids=[f[0] for f in _END])
def test_known_outcomes(label, evidence, case, want):
    assert oe.verify_outcome(evidence, case)["verdict"] == want


@pytest.mark.parametrize("label,chain,evidence,number,want", ob.hop_fixtures(_GOOD)[1], ids=[f[0] for f in ob.hop_fixtures(_GOOD)[1]])
def test_known_handoffs(label, chain, evidence, number, want):
    assert oe.verify_hops(chain, evidence, _CLEAN)[number - 1]["verdict"] == want


def test_different_paths_same_verdict():
    assert ob.run_paths() == 1


def test_no_false_alarms_on_honest_runs():
    """Every case the tools can decide alone must pass; the ones whose key fact is only in the statement must fail."""
    for case in ob.all_cases():
        claim_id = ob.tool_run(case, ob.POLICY + ob.FRAUD + ob.ASSESS)
        r = oe.verify_outcome(oe.collect(claim_id, ob.honest_answer(claim_id)), case)
        assert r["passed"] == (not case.get("model_dependent")), (case["title"], r)


def test_summary_of_repeats():
    run = {"case": 1, "verdict": "CORRECT", "recommendation": "APPROVE", "payout": 50450, "seconds": 10, "path": "a", "hops": [{"verdict": "CORRECT"}]}
    bad = {**run, "verdict": "INCORRECT", "recommendation": "REJECT", "payout": 0, "seconds": 20, "path": "b", "hops": [{"verdict": "EMPTY"}]}
    s = oe.summarize([run, run, run, bad])
    assert (s["pass_rate"], s["pass_all_repeats"], s["same_result"], s["paths"], s["hop_pass_rate"]) == (0.75, 0.0, 0.75, 2, 0.75)


def test_benchmark_wiring_with_a_stand_in_supervisor(monkeypatch, tmp_path, capsys):
    """The live runner end to end without a model: run, save, resume without repeating, report."""
    import supervisor
    from test_multiagent_evals import Replay

    monkeypatch.setattr(supervisor, "build_supervisor", Replay)
    out = tmp_path / "bench.jsonl"
    ob.worker("team", [1, 17], 2, out, judge=False)
    ob.worker("team", [1, 17], 2, out, judge=False)          # same command again: nothing is repeated
    assert len(out.read_text(encoding="utf-8").splitlines()) == 4
    ob.report(out)
    printed = capsys.readouterr().out
    assert "'CORRECT': 2" in printed and "'INCORRECT': 2" in printed
    assert "first broken handoff" in printed and out.with_suffix(".summary.csv").exists()


def test_inherited_error_is_traced_to_its_source():
    """The policy agent misses an exclusion; the assessor then decides correctly from wrong findings."""
    case = ob.all_cases()[16]                                  # cab use that only the statement reveals
    claim_id = ob.tool_run(case, ob.POLICY + ob.FRAUD + ob.ASSESS)
    evidence = oe.collect(claim_id, ob.honest_answer(claim_id))
    chain = [{"agent": "policy_agent", "prompt": f"Run the policy checks on claim {claim_id}.", "result": "Policy is valid, no exclusion."},
             {"agent": "assessment_agent", "prompt": f"Assess claim {claim_id}. Policy findings: pass. Fraud findings: low.", "result": "Recommendation APPROVE."}]
    first, second = oe.verify_hops(chain, evidence, case)
    assert (first["verdict"], first["inherited"]) == ("INCORRECT", False)
    assert (second["verdict"], second["inherited"]) == ("INCORRECT", True)
