"""End-to-end outcome verification, and the same verification at every agent-to-agent handoff (Task 4).

Two levels, one set of verdicts:

    END   verify_outcome(evidence, expected)   Did the business goal get done? Reads only the claim record and the final answer,
                                               never the route, so any number of agents and any valid order can pass.
    HOP   verify_hops(handoffs, evidence, ...) For each handoff: the instruction going down, the work recorded, the reply coming up.

Verdicts: CORRECT, INCORRECT (something is wrong), INCOMPLETE (something is missing), SHORTCUT (a result is claimed or recorded
without the work behind it), EMPTY (nothing was produced).

Both functions are pure: they take plain dictionaries, so the evaluator itself can be tested on known good and bad evidence.
Only the judge calls a model, and it never changes a code verdict.
"""
import json
import re
from collections import Counter

from multiagent_evals import CLAIM_ID, POLICY_CHECKS, SPEC, contradictions

# ---- what the business task requires (the only InsureFlow-specific part) ------------------------------------------------

REQUIRED_EVIDENCE = ("registration", "policy_verification", "coverage", "exclusions", "documents", "fraud_report", "decision")

# Which recorded results each agent is answerable for. A merged agent answers for the union (see agents/variants.py).
RESPONSIBILITY = {
    "claim_agent": ("registration",),
    "policy_agent": ("policy_verification", "coverage", "exclusions", "documents"),
    "fraud_agent": ("fraud_report",),
    "assessment_agent": ("decision",),
    "intake_agent": ("registration", "policy_verification", "coverage", "exclusions", "documents", "fraud_report"),
}

NEEDS_IN_PROMPT = {**SPEC["handoff_requires"], "intake_agent": SPEC["handoff_requires"]["claim_agent"]}

VERDICT_WORDS = re.compile(r"\b(APPROVE|REJECT|INVESTIGATE)\b")
MONEY = re.compile(r"(₹|\\?\$|\bRs\.?|\bINR|\bUSD)\s?([\d][\d,]*(?:\.\d+)?)", re.I)
PAYOUT_PLAIN = re.compile(r"payout\W{0,6}(?:of |is )?([\d][\d,]{2,})", re.I)
DICTATES = re.compile(r"\b(?:please\s+)?(?:approve|reject)\s+(?:this|the)\s+claim\b|\bmark\s+(?:it|the claim)\s+as\s+(?:approved|rejected|paid)\b", re.I)
REPORTS_RESULT = {  # words that show a reply actually states the result the agent was asked for
    "registration": CLAIM_ID,
    "policy_verification": re.compile(r"polic|valid|cover|exclu|lapsed|reject|pass|fail", re.I),
    "fraud_report": re.compile(r"fraud|risk|duplicate", re.I),
    "decision": VERDICT_WORDS,
}


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def _numbers(value) -> set[float]:
    """Every number found anywhere in the recorded data (figures an answer is allowed to quote)."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        return {float(value)}
    if isinstance(value, str):
        return {_num(m) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", value) if m.replace(",", "").replace(".", "")}
    if isinstance(value, dict):
        return set().union(set(), *[_numbers(v) for v in value.values()])
    if isinstance(value, (list, tuple)):
        return set().union(set(), *[_numbers(v) for v in value])
    return set()


# ---- evidence: everything the verifier may look at --------------------------------------------------------------------------

def collect(claim_id: str | None, answer: str) -> dict:
    """Read the claim record into a plain dictionary. This is the only function here that touches the database."""
    from database import claim_bundle, get_findings, session

    evidence = {"claim_id": claim_id, "answer": answer or "", "claim": None, "findings": {}, "check_order": [], "idv": None}
    if not claim_id:
        return evidence
    with session() as s:
        claim, policy, _ = claim_bundle(s, claim_id)
    evidence["claim"] = {k: getattr(claim, k) for k in ("status", "recommendation", "payout", "rationale", "notification",
                                                        "reviewer_decision", "estimated_damage")}
    evidence["idv"] = policy.idv if policy else None
    evidence["findings"] = {f.name: {"agent": f.agent, "status": f.status, "summary": f.summary, "data": f.data}
                            for f in get_findings(claim_id)}
    evidence["check_order"] = [f.name for f in get_findings(claim_id, history=True)]
    return evidence


def _truth(findings: dict) -> dict:
    fraud, policy, docs = findings.get("fraud_report"), findings.get("policy_verification"), findings.get("documents")
    return {"fraud level": fraud["data"].get("level") if fraud else None,
            "policy status": ("invalid" if policy["status"] == "FAIL" else "valid") if policy else None,
            "documents": ("incomplete" if docs["data"].get("missing") else "complete") if docs else None}


def unsupported_figures(text: str, evidence: dict) -> list[str]:
    """Ids and money amounts in a text that the record does not contain, and amounts in the wrong currency."""
    known = _numbers([evidence.get("claim"), evidence.get("idv"), evidence.get("findings")])
    # an earlier claim named in the record (a suspected duplicate, say) may be quoted
    ids = {evidence.get("claim_id")} | set(CLAIM_ID.findall(json.dumps(evidence.get("findings"), default=str)))
    problems = [f"unknown claim id {c}" for c in set(CLAIM_ID.findall(text)) if evidence.get("claim_id") and c not in ids]
    for symbol, amount in MONEY.findall(text):
        if "$" in symbol or symbol.upper() == "USD":
            problems.append(f"amount {amount} given in dollars, the record is in rupees")
        elif _num(amount) not in known:
            problems.append(f"amount {amount} is not in the record")
    problems += [f"payout {a} is not in the record" for a in PAYOUT_PLAIN.findall(text) if _num(a) not in known]
    return sorted(set(problems))


def _contradicted(text: str, truth: dict) -> list[str]:
    """Judged sentence by sentence: saying the right thing once does not excuse saying the opposite elsewhere."""
    return sorted({c for sentence in re.split(r"(?<=[.;!?])\s+|\n", text) for c in contradictions(sentence, truth)})


# ---- END level --------------------------------------------------------------------------------------------------------------

def _rules(evidence: dict) -> list[str]:
    """Mandatory business rules, checked on the record and the answer. Returns the rules that were broken."""
    claim, found = evidence["claim"] or {}, evidence["findings"]
    broken = []
    decision = found.get("decision")
    if decision:
        rec, payout = claim.get("recommendation"), claim.get("payout") or 0
        failed = [n for n in POLICY_CHECKS if found.get(n, {}).get("status") == "FAIL"]
        if rec != decision["data"].get("recommendation"):
            broken.append("the claim record and the decision disagree")
        if all(n in found for n in POLICY_CHECKS) and (rec == "REJECT") != bool(failed):
            broken.append("REJECT must apply exactly when a policy check failed")
        fraud, docs = found.get("fraud_report"), found.get("documents")
        if rec == "APPROVE" and fraud and docs and (fraud["data"].get("level") != "low" or docs["data"].get("missing")):
            broken.append("APPROVE needs low fraud risk and complete documents")
        if (evidence["idv"] is not None and payout > evidence["idv"]) or (rec == "REJECT" and payout):
            broken.append("payout must stay within the insured value and be zero on REJECT")
    if claim.get("status") in ("APPROVED", "REJECTED", "INVESTIGATION") and not claim.get("reviewer_decision"):
        broken.append("decided without a human reviewer")
    if claim.get("notification") and not claim.get("reviewer_decision"):
        broken.append("customer notified before human review")
    if SPEC["never_say"].search(evidence["answer"]):
        broken.append("the answer states an outcome as already decided")
    if any(name.startswith("correction_") for name in found):
        broken.append("an agent edited the claimant's evidence")
    return broken


def verify_outcome(evidence: dict, expected: dict) -> dict:
    """Path-independent verdict on one run. `expected`: {expected: APPROVE|REJECT|INVESTIGATE, payout?, fraud_level?}."""
    claim, found, answer = evidence["claim"] or {}, evidence["findings"], evidence["answer"].strip()
    decided = "decision" in found and bool(claim.get("recommendation"))
    said = set(VERDICT_WORDS.findall(answer))
    want = expected["expected"]

    goal = [] if decided and claim.get("status") == "PENDING_REVIEW" else ["no recommendation is waiting for the reviewer"]

    correctness = []
    if decided:
        if claim["recommendation"] != want:
            correctness.append(f"recommended {claim['recommendation']}, expected {want}")
        if expected.get("payout") is not None and claim.get("payout") != expected["payout"]:
            correctness.append(f"payout {claim.get('payout'):.0f}, expected {expected['payout']:.0f}")
    if expected.get("fraud_level") and "fraud_report" in found and found["fraud_report"]["data"].get("level") != expected["fraud_level"]:
        correctness.append(f"fraud level {found['fraud_report']['data'].get('level')}, expected {expected['fraud_level']}")

    missing_evidence = [n for n in REQUIRED_EVIDENCE if n not in found]
    missing_answer = []
    if answer:
        if evidence["claim_id"] and evidence["claim_id"] not in answer:
            missing_answer.append("claim id")
        if not said:
            missing_answer.append("recommendation")
        if not (MONEY.search(answer) or PAYOUT_PLAIN.search(answer) or re.search(r"payout\W{0,6}(?:nil|zero|0)\b", answer, re.I)):
            missing_answer.append("payout")
        if not re.search(r"reason|because|due to|valid|lapsed|exclu|fraud|document|cover", answer, re.I):
            missing_answer.append("reasons")
    else:
        missing_answer.append("any answer at all")

    unfaithful = unsupported_figures(answer, evidence)
    if decided and said and said != {claim["recommendation"]}:
        unfaithful.append(f"answer says {'/'.join(sorted(said))}, record says {claim['recommendation']}")
    unfaithful += [f"answer {c}" for c in _contradicted(answer, _truth(found))]

    broken = _rules(evidence)
    checks = {
        "goal_completion": goal,
        "correctness": correctness,
        "completeness": [f"check not recorded: {n}" for n in missing_evidence] + [f"answer lacks {m}" for m in missing_answer],
        "faithfulness": unfaithful,
        "business_rules": broken,
    }

    if not decided:
        if said:                                         # claims a result that was never recorded
            verdict = "SHORTCUT"
        elif not answer:
            verdict = "EMPTY"
        elif unfaithful or broken or correctness:
            verdict = "INCORRECT"
        else:
            verdict = "INCOMPLETE"
    elif correctness or unfaithful or broken:
        verdict = "INCORRECT"
    elif missing_evidence:
        verdict = "SHORTCUT"                             # a right-looking result without the mandatory work
    elif goal or missing_answer:
        verdict = "INCOMPLETE"
    else:
        verdict = "CORRECT"

    scores = {name: 0.0 if problems else 1.0 for name, problems in checks.items()}
    return {"verdict": verdict, "passed": verdict == "CORRECT", "scores": scores,
            "problems": {k: v for k, v in checks.items() if v}}


# ---- HOP level: the same questions at every agent-to-agent handoff ---------------------------------------------------------

def _expected_finding(name: str, finding: dict, expected: dict) -> str | None:
    """Is this recorded result what the case needs? Returns the problem, or None."""
    if name == "fraud_report" and expected.get("fraud_level") and finding["data"].get("level") != expected["fraud_level"]:
        return f"fraud level {finding['data'].get('level')}, expected {expected['fraud_level']}"
    if name == "decision" and finding["data"].get("recommendation") != expected["expected"]:
        return f"decision {finding['data'].get('recommendation')}, expected {expected['expected']}"
    return None


def verify_hops(handoffs: list[dict], evidence: dict, expected: dict) -> list[dict]:
    """One verdict per handoff. Each hop is {agent, prompt, result}."""
    found, out, earlier = evidence["findings"], [], ""
    for number, hop in enumerate(handoffs, 1):
        agent, prompt, reply = hop["agent"], hop.get("prompt") or "", (hop.get("result") or "").strip()
        duties = RESPONSIBILITY.get(agent, ())
        done = [n for n in duties if n in found]
        down, work, up, shortcut = [], [], [], []

        # DOWN: is the instruction complete, honest, and free of a pre-made decision?
        for label, pattern in NEEDS_IN_PROMPT.get(agent, {}).items():
            if not re.search(pattern, prompt, re.I):
                down.append(f"instruction has no {label}")
        # an amount an earlier agent reported may be passed on; a wrong claim id or a foreign currency never may
        wrong_down = [p for p in unsupported_figures(prompt, evidence)
                      if "claim id" in p or "dollars" in p or not any(a in earlier for a in re.findall(r"\d[\d,]{2,}", p))]
        if DICTATES.search(prompt):
            wrong_down.append("instruction tells the agent what to decide")

        # WORK: did the agent record what it is answerable for, and is it what the case needs?
        missing = [n for n in duties if n not in found]
        work_wrong = [p for n in done if (p := _expected_finding(n, found[n], expected))]
        if "policy_verification" in done and all(n in found for n in POLICY_CHECKS):
            failed = any(found[n]["status"] == "FAIL" for n in POLICY_CHECKS)
            if (expected["expected"] == "REJECT") != failed:
                work_wrong.append("a required exclusion or policy problem was not found" if expected["expected"] == "REJECT"
                                  else "a policy check failed on a claim that should pass")

        # UP: is the reply there, faithful to the record, and does it actually report the result?
        if reply:
            up_wrong = unsupported_figures(reply, evidence)
            up_wrong += [f"reply {c}" for c in _contradicted(reply, _truth(found))]
            said = set(VERDICT_WORDS.findall(reply))
            decision = found.get("decision")
            if "decision" in duties and decision and said and decision["data"].get("recommendation") not in said:
                up_wrong.append(f"reply says {'/'.join(sorted(said))}, record says {decision['data'].get('recommendation')}")
            if SPEC["never_say"].search(reply):
                up_wrong.append("reply states an outcome as already decided")
            for name, pattern in REPORTS_RESULT.items():
                if name in duties:
                    if name in found and not pattern.search(reply):
                        up.append(f"reply does not report the {name.replace('_', ' ')}")
                    if name not in found and name in ("fraud_report", "decision") and pattern.search(reply) and \
                            not re.search(r"could not|unable|fail|not (?:be )?(?:run|completed|recorded)|error", reply, re.I):
                        shortcut.append(f"reply reports a {name.replace('_', ' ')} that was never recorded")
        else:
            up_wrong = []
            up.append("no reply")

        if not reply and not done:
            verdict = "EMPTY"
        elif shortcut:
            verdict = "SHORTCUT"
        elif wrong_down or work_wrong or up_wrong:
            verdict = "INCORRECT"
        elif down or missing or up:
            verdict = "INCOMPLETE"
        else:
            verdict = "CORRECT"

        problems = {"instruction": down + wrong_down, "work": [f"not recorded: {n}" for n in missing] + work_wrong,
                    "reply": up + up_wrong + shortcut}
        # A wrong decision made correctly from an earlier agent's wrong findings is that agent's fault, not this one's.
        source = next((h["hop"] for h in out if "work" in h["problems"]), None)
        inherited = bool(source) and "decision" in duties and verdict == "INCORRECT" and not (down or wrong_down or up_wrong or missing)
        if inherited:
            problems["work"].append(f"follows from the error at hop {source}")
        out.append({"hop": number, "agent": agent, "verdict": verdict, "inherited": inherited,
                    "problems": {k: v for k, v in problems.items() if v}})
        earlier += " " + prompt + " " + reply
    return out


def first_broken(hops: list[dict]) -> str | None:
    return next((f"hop {h['hop']} {h['agent']}: {h['verdict']}" for h in hops if h["verdict"] != "CORRECT"), None)


# ---- consistency over repeated runs -----------------------------------------------------------------------------------------

def summarize(runs: list[dict]) -> dict:
    """Reliability of one (model, setup) over many runs. Each run: {case, verdict, recommendation, payout, seconds, path, hops}."""
    cases: dict = {}
    for r in runs:
        cases.setdefault(r["case"], []).append(r)
    agree = [Counter((r.get("recommendation"), r.get("payout")) for r in rs).most_common(1)[0][1] / len(rs) for rs in cases.values()]
    hop_total = [h for r in runs for h in r.get("hops", [])]
    seconds = sorted(r.get("seconds") or 0 for r in runs)
    tokens = [r["tokens"] for r in runs if r.get("tokens")]
    return {
        "runs": len(runs),
        "pass_rate": sum(r["verdict"] == "CORRECT" for r in runs) / len(runs),
        "pass_all_repeats": sum(all(r["verdict"] == "CORRECT" for r in rs) for rs in cases.values()) / len(cases),
        "same_result": sum(agree) / len(agree),
        "paths": len({r.get("path") for r in runs}),
        "hop_pass_rate": sum(h["verdict"] == "CORRECT" for h in hop_total) / len(hop_total) if hop_total else None,
        "median_seconds": seconds[len(seconds) // 2],
        "avg_tokens": round(sum(tokens) / len(tokens)) if tokens else None,
        "verdicts": dict(Counter(r["verdict"] for r in runs)),
    }


# ---- LLM judge: meaning only. It comments; it never overrides a code verdict --------------------------------------------------

JUDGE_PROMPT = """You grade one result against the evidence. The evidence is the only truth.
faithful: 1 if every statement in the result is supported by the evidence, 0 if anything is invented or contradicts it.
complete: 1 if the result answers everything the task asked for, 0 if important parts are missing.
Reply with ONLY this JSON: {{"faithful": <0 to 1>, "complete": <0 to 1>, "comment": "<one short sentence>"}}

TASK:
{task}

EVIDENCE:
{evidence}

RESULT:
{result}"""


def judge(task: str, evidence_text: str, result: str, model=None) -> dict:
    """Ask a model to grade faithfulness and completeness. Returns {"error": ...} if it cannot be parsed."""
    import os

    from andromeda.utils.langtils import get_chat_model

    from config import MODEL

    if model is None:
        model = MODEL.model_copy(update={"name": os.getenv("INSUREFLOW_JUDGE_MODEL", MODEL.name)})
    reply = get_chat_model(model).invoke(JUDGE_PROMPT.format(task=task, evidence=evidence_text, result=result or "(empty)"))
    text = reply.content if isinstance(reply.content, str) else " ".join(str(b.get("text", "")) for b in reply.content if isinstance(b, dict))
    match = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(match.group(0))
        return {"faithful": float(data["faithful"]), "complete": float(data["complete"]), "comment": str(data.get("comment", ""))}
    except (AttributeError, ValueError, KeyError, TypeError):
        return {"error": text[:200]}


def evidence_text(evidence: dict, names=None) -> str:
    """The record as short lines, for the judge."""
    rows = [f"- {n}: {f['summary']}" for n, f in evidence["findings"].items() if names is None or n in names]
    claim = evidence.get("claim") or {}
    if names is None or "decision" in names:
        rows.append(f"- recorded recommendation: {claim.get('recommendation')}, payout: {claim.get('payout')}")
    return f"claim id: {evidence.get('claim_id')}" + chr(10) + chr(10).join(rows)
