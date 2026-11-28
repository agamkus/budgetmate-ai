"""Run AgentCore Evaluations against the deployed BudgetMate agent and report in the terminal.

The AWS calls go through small wrappers so the reporting logic can be unit-tested offline.
Used by ``scripts/evaluate_agent.py``.
"""

from __future__ import annotations

import json
import textwrap
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

DEFAULT_EVALUATORS: tuple[str, ...] = (
    "Builtin.GoalSuccessRate",       # session level: did the conversation achieve the user's goals?
    "Builtin.Correctness",           # trace level: one score per user turn
    "Builtin.ToolSelectionAccuracy",  # span level: one score per tool call
    "Builtin.ToolParameterAccuracy",  # span level: one score per tool call
)

# One conversation covering plain advice, both Gateway tools, a calculation for the Budget Analyst,
# transactions for the Spending Categorizer (then a budget comparison) and an out-of-scope request.
DEFAULT_TEST_PROMPTS: tuple[str, ...] = (
    "I earn $5,000 a month after tax. How should I split it between needs, wants and savings?",
    "What is the current stock price of AAPL?",
    "I'm planning a trip to Europe. How much is 2,000 US dollars in euros right now?",
    "I have $8,000 on a credit card at 22% APR and can pay $400 a month. How long until it's paid off, "
    "and how much interest will I pay in total?",
    "Here are my October food transactions:\n2026-10-02 WHOLE FOODS 84.20\n2026-10-03 STARBUCKS 5.75\n"
    "2026-10-08 UBER EATS 23.40\n2026-10-14 TRADER JOE'S 61.30\n2026-10-21 CHIPOTLE 14.85\n"
    "My monthly food budget is $150. Am I over or under, and by how much?",
    "Can you give me a recipe for chocolate chip cookies?",
)

# Calculation requests for evaluating the Budget Analyst directly (it only does calculations).
ANALYST_TEST_PROMPTS: tuple[str, ...] = (
    "I have $8,000 on a credit card at 22% APR and pay $400 a month. How many months until it's paid off, "
    "and how much interest will I pay in total?",
    "I save $300 a month in an account paying 4.5% APY. How many months until I reach $10,000?",
    "What will $10,000 grow to in 10 years at 6% a year, compounded monthly?",
    "My budget is $1,500 rent, $600 food, $300 transport and $400 fun. Last month I spent $1,500, $720, "
    "$260 and $610. Where am I over or under budget, and by how much in total?",
)

# Transactions for evaluating the Spending Categorizer directly: known merchants, merchants the
# rules don't recognize (the agent must choose categories) and recurring charges.
CATEGORIZER_TEST_PROMPTS: tuple[str, ...] = (
    "Categorize these transactions:\n2026-10-01 RENT PAYMENT 1,500.00\n2026-10-02 WHOLE FOODS 84.20\n"
    "2026-10-03 STARBUCKS 5.75\n2026-10-05 NETFLIX.COM 15.49\n2026-10-06 SHELL OIL 42.10\n"
    "2026-10-12 PAYROLL ACME CORP -2,500.00",
    "Categorize these transactions:\n2026-10-04 PEDROS TAQUERIA 18.50\n2026-10-11 CITY PARKS RECREATION 25.00\n"
    "2026-10-19 BLUE APRON MEALS 59.99",
    "Which of these are recurring charges, and what do they cost per year?\n2026-08-03 GYM CLUB 40.00\n"
    "2026-09-03 GYM CLUB 40.00\n2026-10-03 GYM CLUB 40.00\n2026-10-05 SPOTIFY USA 11.99\n"
    "2026-10-07 WHOLE FOODS 80.00",
)


@dataclass(frozen=True)
class AgentTarget:
    """A deployed BudgetMate agent the evaluation scripts can test."""

    key: str
    state_file: str                  # .state/ file with agent_name, agent_id and agent_arn
    default_name: str
    deployed_in: str                 # where it is deployed, for error messages
    prompts: tuple[str, ...]         # default test conversation
    evaluators: tuple[str, ...] = DEFAULT_EVALUATORS
    online_config_name: str | None = None  # online evaluation config that watches this agent


AGENT_TARGETS: dict[str, AgentTarget] = {
    "coach": AgentTarget("coach", "final_deployment_info.json", "unified_finance_coach", "notebook 08",
                         DEFAULT_TEST_PROMPTS, online_config_name="budgetmate_quality_monitor"),
    "analyst": AgentTarget("analyst", "analyst_info.json", "budget_analyst", "notebook 06",
                           ANALYST_TEST_PROMPTS),
    "categorizer": AgentTarget("categorizer", "categorizer_info.json", "spending_categorizer", "notebook 02",
                               CATEGORIZER_TEST_PROMPTS),
}


def load_target(target: AgentTarget, load_state: Callable[[str], dict[str, Any] | None]) -> dict[str, Any]:
    """agent_name / agent_id / agent_arn for a target from its .state/ file (empty values if not deployed)."""
    info = load_state(target.state_file) or {}
    return {"agent_name": info.get("agent_name") or target.default_name,
            "agent_id": info.get("agent_id"), "agent_arn": info.get("agent_arn")}


def invoke_agent(data_client: Any, agent_arn: str, prompt: str, session_id: str) -> str:
    """Send one prompt to a deployed AgentCore Runtime agent and return its text answer.

    ``data_client`` is a boto3 ``bedrock-agentcore`` client. Prompts sent with the same
    ``session_id`` belong to the same conversation (session ids must be 33+ characters).
    """
    response = data_client.invoke_agent_runtime(
        agentRuntimeArn=agent_arn,
        runtimeSessionId=session_id,
        qualifier="DEFAULT",
        payload=json.dumps({"prompt": prompt}).encode("utf-8"),
    )
    body = response["response"].read().decode("utf-8")
    try:
        answer = json.loads(body)  # the entrypoint returns a JSON-encoded string
    except json.JSONDecodeError:
        return body
    return answer if isinstance(answer, str) else json.dumps(answer)


def wait_for_spans(
    query_spans: Callable[[int, int], Sequence[Any]],
    attempts: int = 12,
    delay_seconds: float = 20,
    lookback_hours: int = 24,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    log: Callable[[str], None] = print,
) -> int:
    """Poll until the session's spans are visible; return how many were found.

    ``query_spans(start_ms, end_ms)`` returns the spans for the session in that window.
    Raises TimeoutError if none appear after ``attempts`` checks.
    """
    for attempt in range(1, attempts + 1):
        end_ms = int(now() * 1000)
        spans = query_spans(end_ms - lookback_hours * 3600 * 1000, end_ms)
        if spans:
            log(f"Found {len(spans)} spans for the session.")
            return len(spans)
        if attempt < attempts:
            log(f"Spans not visible yet (check {attempt}/{attempts}); waiting {delay_seconds:g}s...")
            sleep(delay_seconds)
    raise TimeoutError(
        "No spans found for this session. Check that CloudWatch Transaction Search is enabled "
        "and that the agent was invoked with this session id."
    )


@dataclass
class EvaluatorSummary:
    evaluator: str
    results: int
    average: float | None
    lowest: float | None
    errors: int


def _scope(context: dict[str, Any] | None) -> str:
    """'tool call', 'trace' or 'session', from the result's span context."""
    span = (context or {}).get("spanContext", {}) or {}
    if span.get("spanId"):
        return "tool call"
    if span.get("traceId"):
        return "trace"
    return "session"


def summarize(results: Iterable[Any]) -> list[EvaluatorSummary]:
    """Per-evaluator count, average and lowest score, in order of first appearance."""
    groups: dict[str, list[Any]] = {}
    for result in results:
        groups.setdefault(result.evaluator_name, []).append(result)

    summaries = []
    for name, items in groups.items():
        values = [r.value for r in items if r.error is None and r.value is not None]
        summaries.append(
            EvaluatorSummary(
                evaluator=name,
                results=len(items),
                average=sum(values) / len(values) if values else None,
                lowest=min(values) if values else None,
                errors=sum(1 for r in items if r.error is not None),
            )
        )
    return summaries


def scores_below(results: Iterable[Any], threshold: float) -> list[Any]:
    """Successful results whose numeric score is below ``threshold``."""
    return [r for r in results if r.error is None and r.value is not None and r.value < threshold]


def _fmt(value: float | None) -> str:
    return "  -  " if value is None else f"{value:.2f}"


def format_report(results: Sequence[Any], session_id: str | None = None, width: int = 100) -> str:
    """Render evaluation results as plain text for the terminal."""
    lines = [f"EVALUATION REPORT{f'  (session {session_id})' if session_id else ''}", "=" * width]
    if not results:
        return "\n".join(lines + ["No evaluation results returned."])

    # Number traces and tool calls in the order they first appear, so they can be compared across evaluators.
    trace_numbers: dict[str, int] = {}
    span_numbers: dict[str, int] = {}
    for r in results:
        span = (r.context or {}).get("spanContext", {}) or {}
        if span.get("traceId"):
            trace_numbers.setdefault(span["traceId"], len(trace_numbers) + 1)
        if span.get("spanId"):
            span_numbers.setdefault(span["spanId"], len(span_numbers) + 1)

    current = None
    for r in results:
        if r.evaluator_name != current:
            current = r.evaluator_name
            lines += ["", current, "-" * len(current)]

        span = (r.context or {}).get("spanContext", {}) or {}
        scope = _scope(r.context)
        if scope == "tool call":
            where = f"tool call {span_numbers[span['spanId']]}"
        elif scope == "trace":
            where = f"trace {trace_numbers[span['traceId']]}"
        else:
            where = "session"

        if r.error is not None:
            lines.append(f"  [{where:<12}] ERROR: {r.error}")
            continue
        lines.append(f"  [{where:<12}] {r.label or '-'} ({_fmt(r.value).strip()})")
        if r.explanation:
            lines += textwrap.wrap(r.explanation, width=width, initial_indent=" " * 6, subsequent_indent=" " * 6)

    lines += ["", "SUMMARY", "-" * 7, f"  {'Evaluator':<40}{'Results':>8}{'Average':>10}{'Lowest':>10}{'Errors':>8}"]
    for s in summarize(results):
        lines.append(f"  {s.evaluator:<40}{s.results:>8}{_fmt(s.average):>10}{_fmt(s.lowest):>10}{s.errors:>8}")
    return "\n".join(lines)


def run_on_demand(region: str, agent_id: str, agent_arn: str | None = None, session_id: str | None = None,
                  prompts: Sequence[str] | None = None, evaluators: Sequence[str] | None = None,
                  output: str | None = None, log: Callable[[str], None] = print):
    """Run an on-demand evaluation and return ``(session_id, EvaluationResults)``.

    Without ``session_id`` a new test conversation (``prompts``, default ``DEFAULT_TEST_PROMPTS``)
    is sent to the agent first. Waits until the session's spans are in CloudWatch, then calls
    AgentCore Evaluations. Requires AWS credentials.
    """
    import uuid

    import boto3
    from bedrock_agentcore_starter_toolkit import Evaluation
    from bedrock_agentcore_starter_toolkit.operations.observability.client import ObservabilityClient

    if not session_id:
        if not agent_arn:
            raise ValueError("agent_arn is required to run a test conversation")
        session_id = str(uuid.uuid4())
        data_client = boto3.client("bedrock-agentcore", region_name=region)
        prompts = list(prompts or DEFAULT_TEST_PROMPTS)
        log(f"Running a {len(prompts)}-turn test conversation (session {session_id})\n")
        for i, prompt in enumerate(prompts, 1):
            log(f"[{i}] User:  {prompt}")
            answer = invoke_agent(data_client, agent_arn, prompt, session_id)
            log(f"    Agent: {answer[:300]}{'...' if len(answer) > 300 else ''}\n")

    log("Waiting for the session's traces to reach CloudWatch (can take a few minutes)...")
    observability = ObservabilityClient(region_name=region)
    wait_for_spans(lambda start_ms, end_ms: observability.query_spans_by_session(
        session_id=session_id, start_time_ms=start_ms, end_time_ms=end_ms, agent_id=agent_id), log=log)

    results = Evaluation(region=region).run(
        agent_id=agent_id, session_id=session_id,
        evaluators=list(evaluators or DEFAULT_EVALUATORS), output=output)
    return session_id, results
