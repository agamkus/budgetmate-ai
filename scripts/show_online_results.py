"""Print AgentCore online evaluation results from CloudWatch in the terminal.

Shows three sections for the online evaluation config of the BudgetMate agent:
  1. the config (status, sampling rate, evaluators, output log group)
  2. every evaluation result from CloudWatch Logs, grouped by session, with a summary
  3. every evaluation metric from CloudWatch Metrics (samples, average, min, max)

Examples:
    uv run python scripts/show_online_results.py
    uv run python scripts/show_online_results.py --hours 6
    uv run python scripts/show_online_results.py --config-id <online-evaluation-config-id>
    uv run python scripts/show_online_results.py --raw      # also print the raw log records
"""

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from budgetmate.config import get_region, load_state
from budgetmate.online_results import DEFAULT_LOG_LIMIT, collect_online, format_metrics, format_online_results

DEFAULT_CONFIG_NAME = "budgetmate_quality_monitor"  # created in notebook 11


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config-id", help="Online evaluation config id (default: from .state/ or by name)")
    parser.add_argument("--name", default=DEFAULT_CONFIG_NAME, help=f"Config name to look up (default: {DEFAULT_CONFIG_NAME})")
    parser.add_argument("--hours", type=int, default=24, help="How far back to look (default: 24)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LOG_LIMIT,
                        help=f"Maximum log records to read (default: {DEFAULT_LOG_LIMIT})")
    parser.add_argument("--raw", action="store_true", help="Also print the raw log records as stored")
    parser.add_argument("--no-metrics", action="store_true", help="Skip the CloudWatch Metrics section")
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()
    region = get_region()
    config_id = args.config_id or (load_state("online_eval_config.json") or {}).get("config_id")

    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=args.hours)
    collected = collect_online(region, start, end, config_id=config_id, name=args.name,
                               limit=args.limit, include_metrics=not args.no_metrics)
    if collected.error:
        print(f"ERROR: {collected.error}\nCreate one in notebook 11 (Part 6) or pass --config-id.")
        return 2
    config, log_group, events = collected.config, collected.log_group, collected.events
    results, skipped = collected.results, collected.skipped

    evaluators = [e.get("evaluatorId", "?") for e in config.get("evaluators", [])]
    print("ONLINE EVALUATION CONFIG")
    print("=" * 100)
    print(f"  Name:            {config.get('onlineEvaluationConfigName')}")
    print(f"  ID:              {config.get('onlineEvaluationConfigId')}")
    print(f"  Status:          {config.get('status')} (execution: {config.get('executionStatus', '-')})")
    print(f"  Sampling rate:   {config.get('rule', {}).get('samplingConfig', {}).get('samplingPercentage', '-')}%")
    print(f"  Evaluators:      {', '.join(evaluators)}")
    print(f"  Results log:     {log_group}")
    if config.get("failureReason"):
        print(f"  Failure reason:  {config['failureReason']}")
    print()

    print(format_online_results(results))
    if collected.truncated:
        print(f"\n  WARNING: stopped at --limit {args.limit} log records; results above are incomplete.")
    if skipped:
        print(f"\n  ({skipped} log record(s) were not evaluation results; use --raw to see them)")
    if not events:
        print("  Results usually appear a few minutes after a conversation ends. Run again later,")
        print("  or increase --hours.")

    if args.raw and events:
        print("\nRAW LOG RECORDS")
        print("=" * 100)
        for event in events:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(event.get("timestamp", 0) / 1000))
            try:
                body = json.dumps(json.loads(event.get("message", "")), indent=2)
            except ValueError:
                body = event.get("message", "")
            print(f"--- {stamp} UTC\n{body}")

    if not args.no_metrics:
        print()
        print(format_metrics(collected.metric_rows, hours=args.hours))
    return 0


if __name__ == "__main__":
    sys.exit(main())
