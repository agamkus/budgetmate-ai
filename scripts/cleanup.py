"""Delete every AWS resource the BudgetMate notebooks created, using the IDs saved in .state/.

Shows what would be deleted by default; pass --yes to delete.

    uv run python scripts/cleanup.py          # preview
    uv run python scripts/cleanup.py --yes    # delete

Order: evaluation resources (notebook 11) -> agent runtimes with their ECR repositories,
CodeBuild projects and IAM roles (notebooks 02, 06, 08) -> Gateway with its targets and Cognito
user pool (notebook 03) -> API-key credential providers -> Memory (notebook 04) -> local state.
Notebooks 09 and 10 delete their own resources in their last cell.
"""

import argparse
import sys
from pathlib import Path

import boto3
from dotenv import load_dotenv

from budgetmate import config
from budgetmate.gateway.targets import TARGETS, find_gateway, provider_name

GATEWAY_NAME = "BudgetMateGateway"
AGENT_DIRS = {"unified_finance_coach": "agents/unified", "budget_analyst": "agents/analyst",
              "spending_categorizer": "agents/categorizer"}
STATE_FILES = ["categorizer_info.json", "analyst_info.json", "final_deployment_info.json", "gateway_info.json", "cognito_config.json",
               "memory_info.json", "online_eval_config.json", "evaluation_resources.json",
               "identity_info.json", "code_interpreter_config.json", "browser_tools_info.json"]


def step(title, apply, action, describe):
    """Print what a step does; run it only when applying."""
    print(f"\n- {title}: {describe}")
    if not apply:
        return
    try:
        result = action()
        print(f"  done{f': {result}' if result else ''}")
    except Exception as e:  # keep going so one missing resource doesn't block the rest
        print(f"  WARNING: {type(e).__name__}: {str(e)[:200]}")


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yes", action="store_true", help="Actually delete (default: preview only)")
    parser.add_argument("--keep-state", action="store_true", help="Keep the local .state/ files")
    args = parser.parse_args()
    apply = args.yes
    region = config.get_region()
    print(f"{'DELETING' if apply else 'PREVIEW (nothing is deleted; run with --yes to delete)'} - region {region}")
    control = boto3.client("bedrock-agentcore-control", region_name=region)

    # 1. Evaluation resources from notebook 11
    evaluation = {**(config.load_state("online_eval_config.json") or {}),
                  **(config.load_state("evaluation_resources.json") or {})}
    if evaluation.get("config_id"):
        step("Online evaluation config", apply,
             lambda: control.delete_online_evaluation_config(onlineEvaluationConfigId=evaluation["config_id"]),
             evaluation["config_id"])
    if evaluation.get("evaluator_id"):
        step("Custom evaluator", apply,
             lambda: control.delete_evaluator(evaluatorId=evaluation["evaluator_id"]), evaluation["evaluator_id"])

    # 2. Agent runtimes (+ ECR repository, CodeBuild project, IAM roles)
    from bedrock_agentcore_starter_toolkit.operations.runtime.destroy import destroy_bedrock_agentcore
    for agent_name, folder in AGENT_DIRS.items():
        config_path = config.PROJECT_ROOT / folder / ".bedrock_agentcore.yaml"
        if not config_path.exists():
            print(f"\n- Runtime {agent_name}: not deployed ({config_path.relative_to(config.PROJECT_ROOT)} missing)")
            continue
        preview = destroy_bedrock_agentcore(config_path, agent_name, dry_run=True, force=True, delete_ecr_repo=True)
        step(f"Runtime {agent_name}", apply,
             lambda p=config_path, n=agent_name: "; ".join(
                 destroy_bedrock_agentcore(p, n, force=True, delete_ecr_repo=True).resources_removed),
             ", ".join(preview.resources_removed) or "nothing deployed")

    # 3. Gateway, its targets and the Cognito user pool
    gateway = find_gateway(control, GATEWAY_NAME)
    cognito = config.load_state("cognito_config.json") or {}
    if gateway:
        from bedrock_agentcore_starter_toolkit.operations.gateway.client import GatewayClient
        client_info = cognito.get("client_info")
        step(f"Gateway {GATEWAY_NAME}", apply,
             lambda: GatewayClient(region_name=region).cleanup_gateway(gateway["gatewayId"], client_info),
             f"{gateway['gatewayId']} with its targets"
             + (f" and Cognito user pool {client_info['user_pool_id']}" if client_info else ""))
    else:
        print(f"\n- Gateway {GATEWAY_NAME}: not found")

    # 4. API-key credential providers created for the targets
    for target in TARGETS:
        name = provider_name(GATEWAY_NAME, target)
        try:
            control.get_api_key_credential_provider(name=name)
        except control.exceptions.ResourceNotFoundException:
            continue
        step("Credential provider", apply, lambda n=name: control.delete_api_key_credential_provider(name=n), name)

    # 5. Memory
    memory = config.load_state("memory_info.json") or {}
    if memory.get("memory_id"):
        from bedrock_agentcore.memory import MemoryClient
        step("Memory", apply, lambda: MemoryClient(region_name=region).delete_memory_and_wait(memory["memory_id"]),
             memory["memory_id"])

    # 6. Local state
    files = [config.STATE_DIR / f for f in STATE_FILES if (config.STATE_DIR / f).exists()]
    if files and not args.keep_state:
        step("Local state files", apply, lambda: [f.unlink() for f in files] and None,
             ", ".join(Path(f).name for f in files))

    if not apply:
        print("\nRun again with --yes to delete these resources.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
