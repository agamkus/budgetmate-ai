"""Evaluate the deployed BudgetMate agent and print the results in the terminal.

By default this sends a short test conversation to the agent deployed in notebook 08,
waits for its traces to reach CloudWatch, runs the evaluators, prints a report and saves
the raw results as JSON under .state/evaluation/eval_results/.

Examples:
    uv run python scripts/evaluate_agent.py
    uv run python scripts/evaluate_agent.py --agent analyst      # the Budget Analyst, calculation prompts
    uv run python scripts/evaluate_agent.py --session-id <existing-session-id>
    uv run python scripts/evaluate_agent.py -e Builtin.Correctness -e <custom-evaluator-id>
    uv run python scripts/evaluate_agent.py --prompt "How do I build an emergency fund?"
    uv run python scripts/evaluate_agent.py --fail-under 0.5     # exit 1 if any score < 0.5
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from budgetmate.config import get_region, load_state, state_path
from budgetmate.evaluation import AGENT_TARGETS, DEFAULT_EVALUATORS, format_report, load_target, run_on_demand, scores_below


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", choices=sorted(AGENT_TARGETS), default="coach",
                        help="Agent to evaluate: coach (notebook 08, default), analyst (notebook 06) or categorizer (notebook 02)")
    parser.add_argument("--session-id", help="Evaluate an existing session instead of running a new test conversation")
    parser.add_argument("-e", "--evaluator", action="append",
                        help="Evaluator id (repeatable). Default: " + ", ".join(DEFAULT_EVALUATORS))
    parser.add_argument("-p", "--prompt", action="append",
                        help="Prompt for the test conversation (repeatable). Default: the agent's built-in prompts")
    parser.add_argument("--agent-id", help="Override the agent id from .state/")
    parser.add_argument("--agent-arn", help="Override the agent ARN from .state/")
    parser.add_argument("--fail-under", type=float,
                        help="Exit with status 1 if any score is below this value (0-1)")
    parser.add_argument("--output", help="Where to save the JSON results (default: .state/evaluation/eval_results/)")
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()
    region = get_region()

    target = AGENT_TARGETS[args.agent]
    deployed = load_target(target, load_state)
    agent_id = args.agent_id or deployed["agent_id"]
    agent_arn = args.agent_arn or deployed["agent_arn"]
    if not agent_id:
        print(f"ERROR: no deployed {deployed['agent_name']} found in .state/{target.state_file}. "
              f"Run {target.deployed_in} or pass --agent-id/--agent-arn.")
        return 2

    if not args.session_id and not agent_arn:
        print("ERROR: --agent-arn is needed to run a test conversation.")
        return 2

    output = Path(args.output) if args.output else (
        state_path("evaluation") / "eval_results" / f"eval-{args.agent}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json")
    output.parent.mkdir(parents=True, exist_ok=True)

    session_id, results = run_on_demand(region, agent_id, agent_arn, session_id=args.session_id,
                                        prompts=args.prompt or list(target.prompts),
                                        evaluators=args.evaluator or list(target.evaluators), output=str(output))

    print()
    print(format_report(results.results, session_id=session_id))
    print(f"\nRaw results saved to {output}")

    if results.has_errors():
        print(f"\n{len(results.get_failed_results())} evaluation(s) returned an error.")
        return 1
    if args.fail_under is not None:
        low = scores_below(results.results, args.fail_under)
        if low:
            print(f"\n{len(low)} score(s) below {args.fail_under}: "
                  + json.dumps(sorted({r.evaluator_name for r in low})))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
