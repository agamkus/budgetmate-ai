"""Full evaluation report for the BudgetMate agents, printed in the terminal.

For each agent it collects up to three sources and finishes with one combined summary table:
  1. On-demand evaluation of a test conversation (or of --session-id)
  2. Online evaluation results from CloudWatch Logs
  3. Evaluation metrics from CloudWatch Metrics

--agent chooses what to evaluate:
  coach        the unified BudgetMate coach (notebook 08, default); watched by online evaluation
  analyst      the Budget Analyst specialist (notebook 06); on-demand only
  categorizer  the Spending Categorizer specialist (notebook 02); on-demand only
  all          all three, one table each, then an overall result

Examples:
    uv run python scripts/evaluation_report.py                    # coach: everything, summary table at the end
    uv run python scripts/evaluation_report.py --agent analyst    # Budget Analyst with calculation prompts
    uv run python scripts/evaluation_report.py --agent all        # every agent, plus an overall result
    uv run python scripts/evaluation_report.py --details          # also print every individual result
    uv run python scripts/evaluation_report.py --session-id <id>  # evaluate an existing conversation
    uv run python scripts/evaluation_report.py --skip-on-demand   # CloudWatch only (fast, no new traffic)
    uv run python scripts/evaluation_report.py --hours 6 --pass-score 0.8 --fail-under 0.6

Exit status is 1 if any evaluator is FAIL or returned errors, and 2 if there was no evaluation data
at all for an agent (for example it is not deployed), so it can gate a deployment.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from budgetmate.config import get_region, load_state, state_path
from budgetmate.evaluation import AGENT_TARGETS, format_report, load_target, run_on_demand
from budgetmate.online_results import (
    DEFAULT_LOG_LIMIT,
    collect_online,
    filter_metric_rows,
    format_metrics,
    format_online_results,
)
from budgetmate.report import (
    agent_verdict,
    combine,
    exit_code,
    format_overall,
    format_summary_report,
    report_to_dict,
)

ALL_ORDER = ("coach", "analyst", "categorizer")
SINGLE_AGENT_OPTIONS = ("session_id", "prompt", "config_id", "name")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agent", choices=[*sorted(AGENT_TARGETS), "all"], default="coach",
                   help="Agent to evaluate, or all of them (default: coach)")
    p.add_argument("--session-id", help="Evaluate an existing session instead of running a test conversation")
    p.add_argument("--skip-on-demand", action="store_true", help="Only report what is already in CloudWatch")
    p.add_argument("--skip-online", action="store_true", help="Only run the on-demand evaluation")
    p.add_argument("--details", action="store_true", help="Print every individual result before the summary")
    p.add_argument("-e", "--evaluator", action="append", help="On-demand evaluator id (repeatable)")
    p.add_argument("-p", "--prompt", action="append", help="Prompt for the test conversation (repeatable)")
    p.add_argument("--hours", type=int, default=24, help="CloudWatch time window in hours (default: 24)")
    p.add_argument("--limit", type=int, default=DEFAULT_LOG_LIMIT,
                   help=f"Maximum CloudWatch log records to read (default: {DEFAULT_LOG_LIMIT})")
    p.add_argument("--config-id", help="Online evaluation config id (default: from .state/ or by name)")
    p.add_argument("--name", help="Online config name (default: the config that watches --agent, if any)")
    p.add_argument("--pass-score", type=float, default=0.75, help="Average needed for PASS (default: 0.75)")
    p.add_argument("--fail-under", type=float, default=0.5, help="Average below this is FAIL (default: 0.5)")
    args = p.parse_args()
    if args.agent == "all":
        used = [f"--{o.replace('_', '-')}" for o in SINGLE_AGENT_OPTIONS if getattr(args, o)]
        if used:
            p.error(f"{', '.join(used)} can only be used with a single --agent")
    return args


def section(title: str) -> None:
    print(f"\n{'#' * 100}\n# {title}\n{'#' * 100}")


def evaluate_agent(key: str, args: argparse.Namespace, region: str, stamp: datetime):
    """Evaluate one agent, print its summary table and save its report. Returns (agent name, rows)."""
    target = AGENT_TARGETS[key]
    agent = load_target(target, load_state)
    agent_id, agent_arn = agent["agent_id"], agent["agent_arn"]
    header = {"Agent": agent["agent_name"] + (f" ({agent_id})" if agent_id else ""),
              "Region": region, "Generated": stamp.strftime("%Y-%m-%d %H:%M UTC")}

    # 1. On-demand evaluation
    on_demand_results = []
    if args.skip_on_demand:
        header["On-demand"] = "skipped"
    elif not agent_id:
        header["On-demand"] = f"skipped (no deployed agent in .state/{target.state_file}; run {target.deployed_in})"
    else:
        section(f"{agent['agent_name']}: 1. ON-DEMAND EVALUATION")
        output = state_path("evaluation") / "eval_results" / f"eval-{key}-{stamp:%Y%m%dT%H%M%SZ}.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        try:
            session_id, results = run_on_demand(region, agent_id, agent_arn, session_id=args.session_id,
                                                prompts=args.prompt or list(target.prompts),
                                                evaluators=args.evaluator or list(target.evaluators),
                                                output=str(output))
            on_demand_results = results.results
            header["On-demand"] = f"session {session_id}, {len(on_demand_results)} results"
            if args.details:
                print(format_report(on_demand_results, session_id=session_id))
        except Exception as e:  # keep going so the CloudWatch sections still print
            header["On-demand"] = f"FAILED: {e}"
            print(f"ERROR: on-demand evaluation failed: {e}")

    # 2 + 3. CloudWatch Logs and Metrics
    online_results, metric_rows = [], []
    config_name = args.name or target.online_config_name
    config_id = args.config_id
    if not config_id and not args.name and key == "coach":
        config_id = (load_state("online_eval_config.json") or {}).get("config_id")  # saved by notebook 11
    if args.skip_online:
        header["Online (CloudWatch)"] = "skipped"
    elif not (config_name or config_id):
        header["Online (CloudWatch)"] = (f"not configured for {agent['agent_name']} (no online evaluation config; "
                                         "pass --config-id or --name to use one)")
    else:
        section(f"{agent['agent_name']}: 2-3. CLOUDWATCH (last {args.hours}h)")
        collected = collect_online(region, stamp - timedelta(hours=args.hours), stamp,
                                   config_id=config_id, name=config_name, limit=args.limit)
        online_results = collected.results
        config = collected.config or {}
        metric_rows, filtered = filter_metric_rows(collected.metric_rows, [
            agent["agent_name"], agent_id, config.get("onlineEvaluationConfigName"), config.get("onlineEvaluationConfigId")])
        if metric_rows and not filtered:
            header["CloudWatch Metrics"] = "all evaluation metrics in the region (metric dimensions do not identify the agent)"
        if collected.error:
            header["Online (CloudWatch)"] = f"no config found ({collected.error})"
        else:
            sessions = len({r.session_id for r in online_results})
            header["Online (CloudWatch)"] = (f"{config.get('onlineEvaluationConfigName')} "
                                             f"({config.get('status')}), {len(online_results)} results "
                                             f"from {sessions} sessions in the last {args.hours}h")
            if collected.truncated:
                header["Online (CloudWatch)"] += f"  [INCOMPLETE: first {args.limit} records only, raise --limit]"
                print(f"WARNING: stopped at --limit {args.limit} log records; online results are incomplete.")
        print(f"Read {len(online_results)} results from CloudWatch Logs and {len(metric_rows)} metrics.")
        if args.details:
            print(format_online_results(online_results))
            print()
            print(format_metrics(metric_rows, hours=args.hours))

    # Combined summary for this agent
    rows = combine(on_demand_results, online_results, metric_rows, args.pass_score, args.fail_under)
    print(format_summary_report(rows, header, args.pass_score, args.fail_under))

    report_file = state_path("evaluation") / "reports" / f"report-{key}-{stamp:%Y%m%dT%H%M%SZ}.json"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(json.dumps(report_to_dict(rows, header), indent=2))
    print(f"Report saved to {report_file}")
    return agent["agent_name"], rows


def main() -> int:
    load_dotenv()
    args = parse_args()
    region = get_region()
    stamp = datetime.now(timezone.utc)

    keys = ALL_ORDER if args.agent == "all" else (args.agent,)
    results = [evaluate_agent(key, args, region, stamp) for key in keys]
    if len(results) > 1:
        print(format_overall(results))
    return exit_code([agent_verdict(rows) for _, rows in results])


if __name__ == "__main__":
    sys.exit(main())
