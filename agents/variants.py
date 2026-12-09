"""The same business task with different numbers of agents and tools (Task 4).

    team   supervisor + 4 specialists, 21 tools      (the product)
    pair   supervisor + 2 agents, 21 tools           one agent does intake, policy and fraud; the assessor stays separate
    solo   1 agent, 21 tools
    lean   1 agent, 13 tools                         only the tools a correct result needs
"""
from config import MODEL, ROOT

from andromeda.config import SupervisorConfig
from andromeda.core.middleware.skills import SkillsMiddleware
from andromeda.core.supervisor import Supervisor

from agents import assessment_agent, make_agent
from security import SUPERVISOR_RULES, supervisor_middleware

PAIR_PROMPT = f"""You run motor-insurance claim processing for InsureFlow AI. Load the claim-orchestration-pair skill
first and follow it exactly. You hold no claim data yourself: every fact comes from your two specialists.

- intake_agent: registers the claim, then runs the policy, document and fraud checks.
- assessment_agent: damage estimate, depreciation, deductible, payout and the recommendation.

The specialists unlock their own tools by loading their skills; you never call those tools.

{SUPERVISOR_RULES}"""


def build_pair() -> Supervisor:
    skills = SkillsMiddleware(backend="filesystem", repo_root=ROOT, sources=["/skills/claim-orchestration-pair"])
    config = SupervisorConfig(name="supervisor", model=MODEL, prompt=PAIR_PROMPT, enable_planning=True, allowed_route_types=["task"],
                              recursion_limit=200, middleware=supervisor_middleware(skills))
    intake = make_agent("intake_agent", "You are the Intake Agent of a motor-insurance claims team. You register a submitted claim and "
                                        "check its policy, documents and fraud risk.", "claim-checks", recursion_limit=150)
    return Supervisor(agents=[intake, assessment_agent.build()], config=config)


def build_lean():
    return make_agent("solo_agent", "You are a motor-insurance claims agent. You register a submitted claim, check it and produce the "
                                    "claim recommendation, all by yourself.", "solo-claims-lean", recursion_limit=200)


# keyword arguments for supervisor.process_claim
SETUPS = {"team": {}, "pair": {"team": build_pair}, "solo": {"solo": True}, "lean": {"agent": build_lean}}
