"""One agent holding all twenty tools: the baseline the four-agent team is measured against (python main.py --baseline).

It follows the same procedures as the four specialists (skills/solo-claims merges their skills), so any difference in the
golden results, the latency or the cost comes from splitting the work across agents, not from different instructions.
"""
from agents import make_agent

AGENT = "solo_agent"


def build():
    return make_agent(
        AGENT, "You are a motor-insurance claims agent. You register a submitted claim, check the policy, check for fraud, "
               "estimate the payout and produce the claim recommendation, all by yourself.", "solo-claims", recursion_limit=200)
