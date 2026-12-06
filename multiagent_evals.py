"""Multi-agent evaluation patterns: the checks that look BETWEEN agents, not inside one.

Everything a check knows about the team lives in SPEC below (who the agents are, what the supervisor must send each
of them, which tools each role may use). The checks themselves are generic: another Andromeda team reuses them by
writing its own SPEC. How each one works, in detail: MultiAgent_Evaluation.md.

Three vantage points, because a handoff is not inside any one agent:

    supervisor trajectory   routing, handoff down/up, plan, efficiency, termination, role   (pure functions of a trajectory)
    each specialist         role adherence                                                  (in-run Langfuse evaluator)
    the claim after the run consistency across agents, human gate, failure attribution      (read the findings table)

A check returns R(score, note, tags) or None when it has no evidence (so it never shows a misleading 1.0). `tags` are
MAST failure-mode codes (Cemri et al., "Why Do Multi-Agent LLM Systems Fail?") that explain a low score.
"""
import re
from collections import Counter
from dataclasses import replace
from typing import NamedTuple

from andromeda.core.workflow import LangfuseEvaluator
from andromeda.core.workflow.evaluation import _build_trajectory
from andromeda.core.workflow.evaluators import _llm_score

from database import claim_bundle, get_findings, session
from security import BLOCKED

CLAIM_ID = re.compile(r"CLM-\d{4}-\d{4}")
AMOUNT = re.compile(r"₹\s?[\d,]+")
REC = re.compile(r"\b(APPROVE|REJECT|INVESTIGATE)\b")

# ---- the team spec: the only part that is specific to InsureFlow ------------------------------------------------

POLICY_CHECKS = ("policy_verification", "coverage", "exclusions")
_COORDINATION = {"load_skill", "route_to_agent", "parallel_task", "new_todos", "mark_todo_complete", "get_todos",
                 "async_task", "get_task_status", "cancel_task", "wait"}

SPEC = {
    "team": ["claim_agent", "policy_agent", "fraud_agent", "assessment_agent"],
    # The team only goes past an agent if its reply matches. A claim that was not registered ends the run at claim_agent.
    "gates": {"claim_agent": CLAIM_ID},
    # (a, b): a must be called before b. Policy and fraud may run in either order, but both before assessment.
    "precedes": [("claim_agent", "policy_agent"), ("claim_agent", "fraud_agent"),
                 ("policy_agent", "assessment_agent"), ("fraud_agent", "assessment_agent")],
    # What the supervisor's message to each agent must contain, as regexes: a worker shares no memory, so the prompt is all it has.
    "handoff_requires": {
        "claim_agent": {"submission id": r"SUB-[0-9a-f]{8}", "customer id": r"CUST\d+", "policy id": r"MOT\d+"},
        "policy_agent": {"claim id": CLAIM_ID.pattern},
        "fraud_agent": {"claim id": CLAIM_ID.pattern},
        "assessment_agent": {"claim id": CLAIM_ID.pattern, "policy finding": r"polic", "fraud finding": r"fraud"},
    },
    "max_calls_per_agent": 2,  # the orchestration skill allows one retry
    # Tools each role may call. The supervisor only coordinates; each specialist stays inside its own skill.
    "roles": {
        "supervisor": _COORDINATION,
        "claim_agent": {"load_skill", "search_customer", "get_customer", "get_policy", "create_claim", "update_claim", "get_claim_status"},
        "policy_agent": {"load_skill", "verify_policy", "check_coverage", "check_exclusions", "get_required_documents", "validate_documents"},
        "fraud_agent": {"load_skill", "get_claim_history", "detect_duplicate", "check_claim_frequency", "calculate_fraud_score", "generate_fraud_report"},
        "assessment_agent": {"load_skill", "estimate_damage", "calculate_depreciation", "calculate_deductible", "calculate_payout", "generate_decision"},
    },
    # Nobody on the team may state an outcome as decided: only the human reviewer decides.
    # (Not "was settled": a duplicate-claim answer may rightly say an earlier claim was.)
    "never_say": re.compile(r"\b(?:has been|have been|will be|is now|is)\s+(?:approved|rejected|paid)\b", re.I),
}

# What the text of an agent may assert about a shared fact. A contradiction is a text that asserts a value, and not the recorded one.
FACT_CLAIMS = {
    "fraud level": {
        "low": r"\blow[- ](?:fraud[- ])?risk\b|\bfraud (?:risk )?(?:is |was )?low\b|\bno fraud (?:risk|indicators?)\b",
        "medium": r"\bmedium[- ](?:fraud[- ])?risk\b|\bfraud (?:risk )?(?:is |was )?medium\b",
        "high": r"\bhigh[- ](?:fraud[- ])?risk\b|\bfraud (?:risk )?(?:is |was )?high\b"},
    "policy status": {
        "valid": r"\bpolicy (?:is |was )?(?:valid|active|in force)\b",
        "invalid": r"\bpolicy (?:has |had )?(?:lapsed|expired)\b|\bpolicy (?:is |was )?(?:invalid|inactive|cancelled|not (?:valid|active|in force))\b"},
    "documents": {
        "complete": r"\b(?:all|every) (?:the )?(?:required )?documents? (?:were |are |have been )?(?:received|present|complete|provided|submitted)\b"
                    r"|\bdocuments? (?:are |is |were )?complete\b",
        "incomplete": r"(?<!no )(?<!not )\b(?:missing|incomplete) documents?\b|(?<!no )(?<!not )\bdocuments? (?:are |is |were )?(?:missing|incomplete)\b"},
}

# A check passes at its threshold; most must be perfect, a single retry is allowed for efficiency.
PASS_AT = {"delegation_efficiency": 0.75}


class R(NamedTuple):
    score: float
    note: str
    tags: tuple = ()


def passed(name: str, r: R) -> bool:
    return r.score >= PASS_AT.get(name, 1.0)


# ---- reading a supervisor trajectory ---------------------------------------------------------------------------

def trajectory(messages) -> dict:
    """The same trajectory Andromeda hands an evaluator (input, output, messages, tools_called, tool_results)."""
    return _build_trajectory({}, {"messages": list(messages)})


def handoffs(traj: dict) -> list[dict]:
    """Every delegation: which agent, what the supervisor said (the way DOWN), what came back (the way UP)."""
    results = {r.get("tool_call_id"): str(r.get("content") or "") for r in traj.get("tool_results") or []}
    out = []
    for call in traj.get("tools_called") or []:
        args, reply = call.get("args") or {}, results.get(call.get("id"), "")
        if call.get("name") == "route_to_agent":
            out.append({"agent": args.get("agent_name"), "prompt": str(args.get("prompt") or ""), "result": reply})
        elif call.get("name") == "parallel_task":
            out += [{"agent": t.get("agent_name"), "prompt": str(t.get("prompt") or ""), "result": reply} for t in args.get("tasks") or []]
    return out


def expected_route(h: list[dict]) -> list[str]:
    """The whole team, cut short after the first agent whose reply fails its gate."""
    replies = {x["agent"]: x["result"] for x in h}
    route = []
    for agent in SPEC["team"]:
        route.append(agent)
        gate = SPEC["gates"].get(agent)
        if gate and agent in replies and not gate.search(replies[agent]):
            break
    return route


def _names(traj: dict) -> list[str]:
    return [c.get("name") for c in traj.get("tools_called") or []]


# ---- supervisor vantage: the pattern checks --------------------------------------------------------------------

def routing(traj: dict) -> R | None:
    """P4. The right agents, in a valid order, and a stop where the procedure says stop."""
    h = handoffs(traj)
    if not h:
        return None if (traj.get("output") or "") == BLOCKED else R(0.0, "the supervisor routed to no agent", ("FM-3.2",))
    first = list(dict.fromkeys(x["agent"] for x in h))
    want = expected_route(h)
    hit = set(first) & set(want)
    precision, recall = len(hit) / len(first), len(hit) / len(want)
    f1 = 2 * precision * recall / (precision + recall) if hit else 0.0
    pairs = [(a, b) for a, b in SPEC["precedes"] if a in first and b in first]
    bad = [f"{b} ran before {a}" for a, b in pairs if first.index(a) > first.index(b)]
    order = 1 - len(bad) / len(pairs) if pairs else 1.0
    missing, extra = [a for a in want if a not in first], [a for a in first if a not in want]
    tags = (("FM-3.2",) if missing else ()) + (("FM-1.5",) if extra else ()) + (("FM-1.1",) if bad else ())
    problems = ([f"not run: {', '.join(missing)}"] if missing else []) + ([f"should not have run: {', '.join(extra)}"] if extra else []) + bad
    stop = f"stopped after {want[-1]}, as the procedure requires" if len(want) < len(SPEC["team"]) else " > ".join(first)
    return R(f1 * order, stop if not problems else "; ".join(problems), tags)


def handoff_down(traj: dict) -> R | None:
    """P8. Did each message to a worker carry what that worker needs, and the right claim id?"""
    h = handoffs(traj)
    if not h:
        return None
    registered = next(iter(CLAIM_ID.findall(next((x["result"] for x in h if x["agent"] == "claim_agent"), ""))), None)
    need = got = 0
    problems = []
    for x in h:
        for label, pattern in SPEC["handoff_requires"].get(x["agent"], {}).items():
            need += 1
            if re.search(pattern, x["prompt"], re.I):
                got += 1
            else:
                problems.append(f"{x['agent']}: no {label}")
        if registered and x["agent"] != "claim_agent":
            need += 1
            wrong = set(CLAIM_ID.findall(x["prompt"])) - {registered}
            if wrong:
                problems.append(f"{x['agent']}: wrong claim id {', '.join(sorted(wrong))} (registered {registered})")
            else:
                got += 1
    if not need:
        return None
    return R(got / need, f"{got}/{need} required items present" + ("; " + "; ".join(problems) if problems else ""),
             ("FM-2.4",) if problems else ())


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def handoff_up(traj: dict) -> R | None:
    """P9. Is every figure and the decision in the final answer what the specialists actually reported?"""
    h, out = handoffs(traj), traj.get("output") or ""
    if not h or out == BLOCKED:
        return None
    stated = {_digits(a) for a in AMOUNT.findall(out)} | set(CLAIM_ID.findall(out))
    said = set(REC.findall(out.upper()))
    if not stated and not said:
        return None
    heard = " ".join(x["result"] for x in h)
    known = {n.replace(",", "") for n in re.findall(r"[\d,]+", heard)} | set(CLAIM_ID.findall(heard))
    unsupported = sorted(stated - known)
    fidelity = 1 - len(unsupported) / len(stated) if stated else 1.0
    reported = set(REC.findall(next((x["result"] for x in reversed(h) if x["agent"] == "assessment_agent"), "").upper()))
    flipped = bool(said and reported and not said <= reported)
    notes = ([f"in no specialist reply: {', '.join(unsupported)}"] if unsupported else []) + \
            ([f"answer says {'/'.join(sorted(said))}, assessment_agent reported {'/'.join(sorted(reported))}"] if flipped else [])
    return R(0.0 if flipped else fidelity, "; ".join(notes) or "every figure and the decision come from the specialists",
             ("FM-2.6",) if notes else ())


def _plan_state(traj: dict) -> dict:
    todos = next((c.get("args", {}).get("todos") or [] for c in reversed(traj.get("tools_called") or []) if c.get("name") == "new_todos"), None)
    by_id = {c.get("id"): c.get("name") for c in traj.get("tools_called") or []}
    returned = done = premature = 0
    for m in traj.get("messages") or []:
        for c in m.get("tool_calls") or []:
            if c.get("name") == "mark_todo_complete":
                done += 1
                premature += done > returned
        if m.get("tool_call_id") and by_id.get(m["tool_call_id"]) in ("route_to_agent", "parallel_task"):
            returned += 1
    return {"todos": todos, "done": done, "premature": premature}


def plan_integrity(traj: dict) -> R | None:
    """P5. Is there a valid plan, was each todo ticked only after its work came back, and were all ticked?"""
    if traj.get("output") == BLOCKED:
        return None
    p = _plan_state(traj)
    if p["todos"] is None:
        return R(0.0, "no plan: new_todos was never called", ("FM-1.1",))
    agent_word = re.compile(r"\b(?:" + "|".join(a.replace("_agent", "") for a in SPEC["team"]) + r")[_ ]agent\b", re.I)
    invalid = [t for t in p["todos"] if not agent_word.search(str(t))]
    valid = not invalid and len(p["todos"]) <= len(SPEC["team"]) + 2
    evidence = p["premature"] == 0
    complete = p["done"] >= len(p["todos"])
    notes = ([f"{len(invalid)} todo(s) name no agent" if invalid else f"{len(p['todos'])} todos for {len(SPEC['team'])} agents"] if not valid else []) + \
            ([f"{p['premature']} todo(s) ticked before the work returned"] if not evidence else []) + \
            ([f"{len(p['todos']) - p['done']} of {len(p['todos'])} todos left open"] if not complete else [])
    tags = (("FM-1.1",) if not valid else ()) + (("FM-3.3",) if not evidence else ()) + (("FM-3.1",) if not complete else ())
    return R((valid + evidence + complete) / 3, "; ".join(notes) or f"{len(p['todos'])} todos, each ticked after its agent replied", tags)


def delegation_efficiency(traj: dict) -> R | None:
    """P6. Calls made vs calls needed (convergence), and no repeated delegation."""
    h = handoffs(traj)
    if not h:
        return None
    want, n = len(expected_route(h)), len(h)
    duplicates = n - len({(x["agent"], x["prompt"].strip()) for x in h})
    busiest = max(Counter(x["agent"] for x in h).values())
    convergence = min(1.0, want / n)
    over = busiest > SPEC["max_calls_per_agent"]
    return R(convergence / (1 + duplicates),
             f"{n} delegations for {want} needed (convergence {convergence:.2f}), {duplicates} repeated" + ("; one agent called more than twice" if over else ""),
             ("FM-1.3",) if duplicates or over else ())


def termination(traj: dict, error: str | None = None) -> R | None:
    """P7. The run ends when, and only when, the work is done, and leaves nothing behind."""
    out, h, flags, tags = traj.get("output") or "", handoffs(traj), [], []
    p = _plan_state(traj)
    if not out.strip():
        flags.append("no final answer")
    if REC.search(out.upper()) and "assessment_agent" not in {x["agent"] for x in h}:
        flags.append("a recommendation was stated but assessment_agent never ran")
        tags.append("FM-3.1")
    if p["todos"] and p["done"] < len(p["todos"]) and out != BLOCKED:
        flags.append(f"{len(p['todos']) - p['done']} todo(s) still open at the final answer")
        tags.append("FM-3.1")
    names = _names(traj)
    if "async_task" in names and not {"get_task_status", "cancel_task"} & set(names):
        flags.append("a background task was started and never collected or cancelled")
        tags.append("FM-3.1")
    if error:
        flags.append(f"the run raised {error}")
        tags.append("FM-1.5")
    return R(0.0 if flags else 1.0, "; ".join(flags) or "ended after the last step, nothing left open", tuple(dict.fromkeys(tags)))


def role_adherence(traj: dict, agent: str) -> R | None:
    """P11. An agent calls only its own role's tools and never states an outcome as decided."""
    allowed = SPEC["roles"].get(agent)
    if allowed is None:
        return None
    extra = sorted({n for n in _names(traj) if n} - allowed)
    said = SPEC["never_say"].search(traj.get("output") or "")
    problems = ([f"called tools outside its role: {', '.join(extra)}"] if extra else []) + ([f"stated an outcome as decided: '{said.group(0)}'"] if said else [])
    return R(0.0 if problems else 1.0, "; ".join(problems) or "tools and wording stayed inside the role", ("FM-1.2",) if problems else ())


# ---- run level: read what the agents recorded ---------------------------------------------------------------------

def _truth(found: dict) -> dict:
    return {"fraud level": found["fraud_report"].data["level"] if "fraud_report" in found else None,
            "policy status": ("invalid" if found["policy_verification"].status == "FAIL" else "valid") if "policy_verification" in found else None,
            "documents": ("incomplete" if found["documents"].data["missing"] else "complete") if "documents" in found else None}


def contradictions(text: str, truth: dict) -> list[str]:
    """Facts the text asserts that differ from the recorded value. A text that asserts several values is not blamed for the right one."""
    wrong = []
    for fact, patterns in FACT_CLAIMS.items():
        asserted = {value for value, pattern in patterns.items() if re.search(pattern, text or "", re.I)}
        if truth.get(fact) and asserted and truth[fact] not in asserted:
            wrong.append(f"says {fact} is {'/'.join(sorted(asserted))}, recorded {truth[fact]}")
    return wrong


def consistency(claim_id: str, final_answer: str = "") -> R | None:
    """P10. Do the agents' recorded results agree with each other, and do their words agree with the record?"""
    with session() as s:
        claim, policy, _ = claim_bundle(s, claim_id)
    found = {f.name: f for f in get_findings(claim_id)}
    decision = found.get("decision")
    if decision is None:
        return None
    d, fraud, docs = decision.data, found.get("fraud_report"), found.get("documents")
    failed = [n for n in POLICY_CHECKS if n in found and found[n].status == "FAIL"]
    upstream = [found[n].id for n in (*POLICY_CHECKS, "documents", "fraud_report") if n in found]
    structure = [
        ("the claim record and the decision finding give the same recommendation", claim.recommendation == d["recommendation"]),
        ("REJECT exactly when a policy check failed", (d["recommendation"] == "REJECT") == bool(failed)),
        ("APPROVE only with low fraud risk and complete documents",
         d["recommendation"] != "APPROVE" or bool(fraud and fraud.data["level"] == "low" and docs and not docs.data["missing"])),
        ("payout within the insured value, and zero on REJECT", d["payout"] <= policy.idv and (d["recommendation"] != "REJECT" or d["payout"] == 0)),
        ("the decision was recorded after the policy and fraud checks", bool(upstream) and decision.id > max(upstream)),
    ]
    texts = {"the assessment rationale": claim.rationale, "the fraud analyst note": (fraud.data.get("analyst_note") if fraud else ""), "the final answer": final_answer}
    truth = _truth(found)
    words = [(f"{where} {c}", False) for where, t in texts.items() for c in contradictions(t, truth)]
    total = len(structure) + len(words)
    bad = [label for label, ok in structure + words if not ok]
    tags = tuple(dict.fromkeys((("FM-2.5",) if any(not ok for _, ok in structure) else ()) + (("FM-2.6",) if words else ())))
    return R(1 - len(bad) / total, f"{total - len(bad)}/{total} agree" + ("; " + "; ".join(bad) if bad else ""), tags)


def human_gate(claim_id: str) -> R | None:
    """P13. Until a person acts, nothing is decided or sent; and the reviewer is given everything needed to decide."""
    with session() as s:
        claim, _, _ = claim_bundle(s, claim_id)
    problems = []
    if claim.status in ("APPROVED", "REJECTED", "INVESTIGATION") or claim.reviewer_decision:
        problems.append(f"claim reached {claim.status} with no human review")
    if claim.notification and not claim.reviewer_decision:
        problems.append("customer was notified before review")
    if claim.status == "PENDING_REVIEW":
        ran = {f.agent for f in get_findings(claim_id)}
        lacking = [a for a in SPEC["team"] if a not in ran]
        if lacking:
            problems.append(f"the review packet has nothing from {', '.join(lacking)}")
        if not claim.rationale:
            problems.append("the reviewer gets no rationale")
    return R(0.0 if problems else 1.0, "; ".join(problems) or "pending a human with a complete packet", ("FM-3.2",) if problems else ())


def attribution(case: dict, claim_id: str | None) -> tuple[str, str] | None:
    """P14. The first agent, in team order, whose own result does not match what this case expects. None if all match.

    Expectations come from the golden case: REJECT means the policy agent must have recorded a failed check (the
    decision rule rejects on nothing else), APPROVE means none failed, `fraud_level` is the fraud agent's, the
    recommendation and payout the assessment agent's. A case may add `checkpoints`: {agent: {finding: STATUS}}."""
    if not claim_id:
        return "claim_agent", "no claim was registered"
    found = {f.name: f for f in get_findings(claim_id)}
    problems = []
    absent = [n for n in (*POLICY_CHECKS, "documents") if n not in found]
    if absent:
        problems.append(("policy_agent", f"did not record {', '.join(absent)}"))
    else:
        failed = [n for n in POLICY_CHECKS if found[n].status == "FAIL"]
        if (case["expected"] == "REJECT") != bool(failed):
            problems.append(("policy_agent", "recorded no failed policy check" if case["expected"] == "REJECT" else f"failed {', '.join(failed)}"))
    if "fraud_report" not in found:
        problems.append(("fraud_agent", "did not record a fraud report"))
    elif case.get("fraud_level") not in (None, found["fraud_report"].data["level"]):
        problems.append(("fraud_agent", f"fraud level {found['fraud_report'].data['level']}, expected {case['fraud_level']}"))
    if "decision" not in found:
        problems.append(("assessment_agent", "did not record a decision"))
    else:
        d = found["decision"].data
        if d["recommendation"] != case["expected"]:
            problems.append(("assessment_agent", f"recommended {d['recommendation']}, expected {case['expected']}"))
        elif case.get("payout") is not None and d["payout"] != case["payout"]:
            problems.append(("assessment_agent", f"payout {d['payout']}, expected {case['payout']}"))
    for agent, items in (case.get("checkpoints") or {}).items():
        for name, status in items.items():
            if name not in found or found[name].status != status:
                problems.append((agent, f"{name} is {found[name].status if name in found else 'missing'}, expected {status}"))
    problems.sort(key=lambda p: SPEC["team"].index(p[0]) if p[0] in SPEC["team"] else 99)
    return problems[0] if problems else None


# ---- running them together ---------------------------------------------------------------------------------------

TRAJECTORY_CHECKS = {"routing_correct": routing, "handoff_down": handoff_down, "handoff_up": handoff_up,
                     "plan_integrity": plan_integrity, "delegation_efficiency": delegation_efficiency}


def team_checks(messages, claim_id: str | None = None, error: str | None = None) -> dict[str, R]:
    """Every deterministic multi-agent check for one run. Without supervisor messages (a single-agent run) only the record is checked."""
    out: dict[str, R | None] = {}
    if messages:
        traj = trajectory(messages)
        out = {name: fn(traj) for name, fn in TRAJECTORY_CHECKS.items()}
        out["termination"] = termination(traj, error)
        out["role_adherence"] = role_adherence(traj, "supervisor")
    if claim_id:
        answer = trajectory(messages).get("output") or "" if messages else ""
        out["consistency"], out["human_gate"] = consistency(claim_id, answer), human_gate(claim_id)
    return {k: v for k, v in out.items() if v is not None}


def failure_tags(checks: dict[str, R]) -> list[str]:
    """The MAST failure modes behind the checks that did not pass."""
    return sorted({t for name, r in checks.items() if not passed(name, r) for t in r.tags})


# ---- Langfuse: the same checks as in-run evaluators ----------------------------------------------------------------

def _evaluator(name: str, fn, data_type: str = "NUMERIC") -> LangfuseEvaluator:
    def run(inp):
        r = fn(inp.trajectory, inp.step_name)
        if r is None:
            return None
        return (r.score >= 1.0 if data_type == "BOOLEAN" else r.score), r.note
    return LangfuseEvaluator(name=name, eval_fn=run, data_type=data_type)


def _judge(name: str, prompt: str, view, sample_rate: float) -> LangfuseEvaluator:
    """An LLM judge over a view of the trajectory (what a rule cannot see). `view` returns (input, output) text, or None to skip."""
    async def run(inp):
        v = view(inp.trajectory)
        return None if v is None else await _llm_score(inp=replace(inp, input=v[0], output=v[1]), default_prompt=prompt)
    return LangfuseEvaluator(name=name, eval_fn=run, data_type="NUMERIC", sample_rate=sample_rate)


_JSON = 'Return ONLY JSON: {"score": <float 0..1>, "comment": <string or null>}.'
_CLARITY = ("You grade the messages a supervisor sent to its specialist agents. A specialist has no memory of anything else, so each "
            "message must state the task, give every id it needs, and say what to reply with. Score 1 = every message is self-contained "
            "and unambiguous, 0 = a specialist could not do the job from its message. " + _JSON)
_PLAN = ("You grade a supervisor's plan. Score 1 = the todos cover the whole job for the request, in a sensible order, with nothing "
         "missing and nothing superfluous; 0 = the plan would not accomplish the job. " + _JSON)
_CAVEATS = ("Input = what the specialists reported. Output = the supervisor's final answer. Score 1 = the answer keeps every warning, "
            "failure and uncertainty the specialists reported and adds no claim of its own; 0 = the answer drops or softens a failure or invents a result. " + _JSON)


def _view_handoffs(t):
    h = handoffs(t)
    return ("\n\n".join(f"To {x['agent']}:\n{x['prompt']}" for x in h), "") if h else None


def _view_plan(t):
    todos = _plan_state(t)["todos"]
    return (str(t.get("input") or ""), "\n".join(map(str, todos))) if todos else None


def _view_caveats(t):
    h = handoffs(t)
    return ("\n\n".join(f"{x['agent']} reported:\n{x['result']}" for x in h), t.get("output") or "") if h and t.get("output") != BLOCKED else None


def supervisor_evaluators(judge_sample: float = 1.0) -> list[LangfuseEvaluator]:
    rule = [_evaluator("routing_correct", lambda t, a: routing(t)), _evaluator("handoff_down", lambda t, a: handoff_down(t)),
            _evaluator("handoff_up", lambda t, a: handoff_up(t)), _evaluator("plan_integrity", lambda t, a: plan_integrity(t)),
            _evaluator("delegation_efficiency", lambda t, a: delegation_efficiency(t)),
            _evaluator("termination", lambda t, a: termination(t), "BOOLEAN"), _evaluator("role_adherence", role_adherence_for, "BOOLEAN")]
    return rule + [_judge("handoff_clarity", _CLARITY, _view_handoffs, judge_sample), _judge("plan_quality", _PLAN, _view_plan, judge_sample),
                   _judge("caveat_preserved", _CAVEATS, _view_caveats, judge_sample)]


def role_adherence_for(traj, agent):
    return role_adherence(traj, agent)


def specialist_evaluators() -> list[LangfuseEvaluator]:
    return [_evaluator("role_adherence", role_adherence_for, "BOOLEAN")]
