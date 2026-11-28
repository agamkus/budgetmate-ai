"""IAM permissions the unified BudgetMate coach needs beyond its auto-created execution role.

The starter toolkit creates the coach's execution role in notebook 08. That role does not allow:

- invoking other runtimes (``InvokeAgentRuntime``) for HTTP agents, which the coach needs to call
  its specialist agents (Spending Categorizer, Budget Analyst);
- reading and writing AgentCore Memory, because the Memory from notebook 04 is not configured
  through the toolkit (the toolkit only adds Memory permissions for memories it manages).

Notebook 08 adds both as one inline policy, limited to the exact specialist and Memory ARNs.
The policy is removed together with the role when the coach is destroyed (``scripts/cleanup.py``).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

COACH_ACCESS_POLICY = "BudgetMateCoachAccess"

# Memory actions used by the coach's get_user_preferences and save_finance_memory tools
MEMORY_ACTIONS = [
    "bedrock-agentcore:CreateEvent",
    "bedrock-agentcore:GetEvent",
    "bedrock-agentcore:ListEvents",
    "bedrock-agentcore:GetMemory",
    "bedrock-agentcore:GetMemoryRecord",
    "bedrock-agentcore:ListMemoryRecords",
    "bedrock-agentcore:RetrieveMemoryRecords",
]


def _as_list(arns: str | Sequence[str] | None) -> list[str]:
    if arns is None:
        return []
    arns = [arns] if isinstance(arns, str) else list(arns)
    if not all(arns):
        raise ValueError("Runtime ARNs must not be empty")
    return arns


def account_from_role_arn(role_arn: str) -> str:
    """'arn:aws:iam::123456789012:role/MyRole' -> '123456789012'."""
    parts = role_arn.split(":")
    if len(parts) < 6 or not parts[5].startswith("role/"):
        raise ValueError(f"Not an IAM role ARN: {role_arn!r}")
    return parts[4]


def memory_arn(region: str, account_id: str, memory_id: str) -> str:
    """ARN of an AgentCore Memory resource."""
    return f"arn:aws:bedrock-agentcore:{region}:{account_id}:memory/{memory_id}"


def coach_access_policy(specialist_arns: str | Sequence[str] | None = None,
                        memory: str | None = None) -> dict[str, Any]:
    """Policy document allowing the coach to invoke the specialists and use its Memory."""
    statements = []
    runtimes = _as_list(specialist_arns)
    if runtimes:
        resources = []
        for arn in runtimes:
            resources += [arn, f"{arn}/runtime-endpoint/*"]
        statements.append({
            "Sid": "InvokeSpecialistAgents",
            "Effect": "Allow",
            "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
            "Resource": resources,
        })
    if memory:
        statements.append({
            "Sid": "UseBudgetMateMemory",
            "Effect": "Allow",
            "Action": MEMORY_ACTIONS,
            "Resource": [memory],
        })
    if not statements:
        raise ValueError("Nothing to grant: pass specialist runtime ARNs, a Memory ARN, or both")
    return {"Version": "2012-10-17", "Statement": statements}


def role_name_from_arn(role_arn: str) -> str:
    """'arn:aws:iam::123:role/service-role/MyRole' -> 'MyRole'."""
    if ":role/" not in role_arn:
        raise ValueError(f"Not an IAM role ARN: {role_arn!r}")
    return role_arn.rsplit("/", 1)[-1]


def grant_coach_access(iam_client: Any, role_arn: str, specialist_arns: str | Sequence[str] | None = None,
                       memory: str | None = None, policy_name: str = COACH_ACCESS_POLICY) -> str:
    """Attach (or overwrite) the inline policy on the coach's execution role; return the role name."""
    role_name = role_name_from_arn(role_arn)
    iam_client.put_role_policy(
        RoleName=role_name,
        PolicyName=policy_name,
        PolicyDocument=json.dumps(coach_access_policy(specialist_arns, memory)),
    )
    return role_name
