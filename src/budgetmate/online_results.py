"""Read AgentCore *online* evaluation results from CloudWatch and format them for the terminal.

Online evaluation writes one log record per evaluation to the config's output log group
(default ``/aws/bedrock-agentcore/evaluations/results/<config-id>``). Records follow the
OpenTelemetry GenAI evaluation conventions (``gen_ai.evaluation.name``,
``gen_ai.evaluation.score.value``, ``gen_ai.evaluation.score.label``) and are also published
as CloudWatch metrics (default namespace ``Bedrock-AgentCore/Evaluations``).

AWS documents only some of the record fields, so parsing looks fields up by name wherever
they appear in the record instead of relying on one fixed layout. Used by
``scripts/show_online_results.py`` and notebook 11.
"""

from __future__ import annotations

import json
import textwrap
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

DEFAULT_RESULTS_LOG_GROUP = "/aws/bedrock-agentcore/evaluations/results/{config_id}"
# The AWS docs spell the default namespace both ways, so both are checked.
METRIC_NAMESPACES: tuple[str, ...] = ("Bedrock-AgentCore/Evaluations", "Bedrock AgentCore/Evaluations")

_FIELDS: dict[str, tuple[str, ...]] = {
    "evaluator": ("gen_ai.evaluation.name",),
    "value": ("gen_ai.evaluation.score.value",),
    "label": ("gen_ai.evaluation.score.label",),
    "explanation": ("gen_ai.evaluation.explanation", "explanation"),
    "session_id": ("session.id", "gen_ai.conversation.id", "sessionId", "session_id"),
    "trace_id": ("traceId", "trace_id"),
    "span_id": ("spanId", "span_id"),
    "error": ("error.message", "error.type", "exception.message"),
}


@dataclass
class OnlineResult:
    """One online evaluation result. Attribute names match the on-demand results, so
    ``budgetmate.evaluation.summarize`` and ``scores_below`` work on these too."""

    timestamp: datetime | None
    evaluator_name: str
    value: float | None
    label: str | None
    explanation: str
    session_id: str | None
    trace_id: str | None
    span_id: str | None
    error: str | None


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts into dotted keys: {"a": {"b": 1}} -> {"a.b": 1}."""
    flat: dict[str, Any] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, dict):
                flat.update(_flatten(value, name))
            else:
                flat[name] = value
    return flat


def _lookup(flat: dict[str, Any], names: Sequence[str]) -> Any:
    """First value whose key is one of ``names`` or ends with ``.<name>``."""
    for name in names:
        for key, value in flat.items():
            if (key == name or key.endswith("." + name)) and value not in (None, ""):
                return value
    return None


def parse_result_record(message: str, timestamp_ms: int | None = None) -> OnlineResult | None:
    """Parse one log record; return None if it is not an evaluation result."""
    try:
        record = json.loads(message)
    except (TypeError, ValueError):
        return None
    flat = _flatten(record)
    evaluator = _lookup(flat, _FIELDS["evaluator"])
    if not evaluator:
        return None

    value = _lookup(flat, _FIELDS["value"])
    try:
        value = float(value) if value is not None else None
    except (TypeError, ValueError):
        value = None
    error = _lookup(flat, _FIELDS["error"])

    return OnlineResult(
        timestamp=datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc) if timestamp_ms else None,
        evaluator_name=str(evaluator),
        value=value,
        label=_lookup(flat, _FIELDS["label"]),
        explanation=str(_lookup(flat, _FIELDS["explanation"]) or ""),
        session_id=_lookup(flat, _FIELDS["session_id"]),
        trace_id=_lookup(flat, _FIELDS["trace_id"]),
        span_id=_lookup(flat, _FIELDS["span_id"]),
        error=str(error) if error is not None else None,
    )


def parse_log_events(events: Iterable[dict[str, Any]]) -> tuple[list[OnlineResult], int]:
    """Parse CloudWatch ``filter_log_events`` events; return (results oldest first, skipped count)."""
    results, skipped = [], 0
    for event in events:
        parsed = parse_result_record(event.get("message", ""), event.get("timestamp"))
        if parsed is None:
            skipped += 1
        else:
            results.append(parsed)
    results.sort(key=lambda r: r.timestamp or datetime.min.replace(tzinfo=timezone.utc))
    return results, skipped


def _short(identifier: str | None, length: int = 8) -> str:
    return identifier[:length] if identifier else "-"


def format_online_results(results: Sequence[OnlineResult], width: int = 100) -> str:
    """Render online results grouped by session, oldest session first."""
    from budgetmate.evaluation import summarize  # same summary table as on-demand runs

    lines = ["ONLINE EVALUATION RESULTS (CloudWatch Logs)", "=" * width]
    if not results:
        return "\n".join(lines + ["No evaluation results in this time window yet."])

    sessions: dict[str | None, list[OnlineResult]] = {}
    for r in results:
        sessions.setdefault(r.session_id, []).append(r)

    for session_id, items in sessions.items():
        first = items[0].timestamp
        when = first.strftime("%Y-%m-%d %H:%M:%S UTC") if first else "unknown time"
        lines += ["", f"Session {session_id or '(not recorded)'}  -  {when}", "-" * min(width, 80)]
        for r in items:
            where = f"trace {_short(r.trace_id)}" + (f" / span {_short(r.span_id)}" if r.span_id else "")
            if r.error:
                lines.append(f"  {r.evaluator_name:<34} ERROR: {r.error}   ({where})")
                continue
            score = f"{r.value:.2f}" if r.value is not None else "-"
            lines.append(f"  {r.evaluator_name:<34} {str(r.label or '-'):<20} {score:>5}   ({where})")
            if r.explanation:
                lines += textwrap.wrap(r.explanation, width=width, initial_indent=" " * 6, subsequent_indent=" " * 6)

    lines += ["", "SUMMARY", "-" * 7,
              f"  Sessions evaluated: {len(sessions)}",
              f"  {'Evaluator':<40}{'Results':>8}{'Average':>10}{'Lowest':>10}{'Errors':>8}"]
    for s in summarize(results):
        avg = f"{s.average:.2f}" if s.average is not None else "-"
        low = f"{s.lowest:.2f}" if s.lowest is not None else "-"
        lines.append(f"  {s.evaluator:<40}{s.results:>8}{avg:>10}{low:>10}{s.errors:>8}")
    return "\n".join(lines)


@dataclass
class MetricRow:
    namespace: str
    metric: str
    dimensions: dict[str, str]
    samples: float
    average: float | None
    minimum: float | None
    maximum: float | None


def metric_row(namespace: str, metric: dict[str, Any], datapoints: Sequence[dict[str, Any]]) -> MetricRow:
    """Combine ``list_metrics`` + ``get_metric_statistics`` output into one row for the window."""
    samples = sum(dp.get("SampleCount", 0) for dp in datapoints)
    weighted = sum(dp.get("Average", 0) * dp.get("SampleCount", 0) for dp in datapoints)
    return MetricRow(
        namespace=namespace,
        metric=metric["MetricName"],
        dimensions={d["Name"]: d["Value"] for d in metric.get("Dimensions", [])},
        samples=samples,
        average=weighted / samples if samples else None,
        minimum=min((dp["Minimum"] for dp in datapoints if "Minimum" in dp), default=None),
        maximum=max((dp["Maximum"] for dp in datapoints if "Maximum" in dp), default=None),
    )


def filter_metric_rows(rows: Sequence[MetricRow], terms: Sequence[str | None]) -> tuple[list[MetricRow], bool]:
    """Keep metrics whose dimension values mention one of ``terms`` (agent name/ID, config name/ID).

    AWS does not document the evaluation metric dimensions. If no metric has a dimension that
    matches, every row is returned and the second value is False ("could not filter by agent").
    """
    terms = [t.lower() for t in terms if t]
    matching = [r for r in rows if any(t in str(v).lower() for v in r.dimensions.values() for t in terms)]
    return (matching, True) if matching else (list(rows), False)


def format_metrics(rows: Sequence[MetricRow], hours: int, width: int = 100) -> str:
    """Render CloudWatch evaluation metrics as a table."""
    lines = [f"EVALUATION METRICS (CloudWatch Metrics, last {hours}h)", "=" * width]
    rows = [r for r in rows if r.samples]
    if not rows:
        return "\n".join(lines + ["No metric data points in this time window yet."])

    lines.append(f"  {'Metric':<40}{'Samples':>9}{'Average':>10}{'Min':>8}{'Max':>8}")
    for r in sorted(rows, key=lambda r: (r.metric, sorted(r.dimensions.items()))):
        fmt = lambda v: f"{v:.2f}" if v is not None else "-"  # noqa: E731
        lines.append(f"  {r.metric[:39]:<40}{r.samples:>9g}{fmt(r.average):>10}{fmt(r.minimum):>8}{fmt(r.maximum):>8}")
        if r.dimensions:
            dims = ", ".join(f"{k}={v}" for k, v in sorted(r.dimensions.items()))
            lines += textwrap.wrap(dims, width=width, initial_indent=" " * 6, subsequent_indent=" " * 6)
    return "\n".join(lines)


# ── AWS access (clients are passed in so the functions can be tested with fakes) ─────────────

def find_online_config(control_client: Any, config_id: str | None = None,
                       name: str | None = None) -> dict[str, Any]:
    """Return ``get_online_evaluation_config`` output, found by id or else by name.

    ``control_client`` is a boto3 ``bedrock-agentcore-control`` client.
    """
    if not config_id:
        configs, token = [], None
        while True:
            page = control_client.list_online_evaluation_configs(**({"nextToken": token} if token else {}))
            configs += page.get("onlineEvaluationConfigs", [])
            token = page.get("nextToken")
            if not token:
                break
        matches = [c for c in configs if not name or c.get("onlineEvaluationConfigName") == name]
        if not matches:
            available = ", ".join(c.get("onlineEvaluationConfigName", "?") for c in configs) or "none"
            raise LookupError(f"No online evaluation config named {name!r} (available: {available}).")
        config_id = matches[0]["onlineEvaluationConfigId"]
    return control_client.get_online_evaluation_config(onlineEvaluationConfigId=config_id)


def results_log_group(config: dict[str, Any]) -> str:
    """Output log group of an online config, falling back to the documented default."""
    configured = config.get("outputConfig", {}).get("cloudWatchConfig", {}).get("logGroupName")
    return configured or DEFAULT_RESULTS_LOG_GROUP.format(config_id=config["onlineEvaluationConfigId"])


DEFAULT_LOG_LIMIT = 20000


def fetch_log_events(logs_client: Any, log_group: str, start_ms: int, end_ms: int,
                     limit: int = DEFAULT_LOG_LIMIT) -> list[dict[str, Any]]:
    """Up to ``limit`` events from a log group (empty list if the group doesn't exist yet)."""
    events: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {"logGroupName": log_group, "startTime": start_ms, "endTime": end_ms}
    try:
        while len(events) < limit:
            page = logs_client.filter_log_events(**kwargs, limit=min(10000, limit - len(events)))
            events += page.get("events", [])
            if not page.get("nextToken"):
                break
            kwargs["nextToken"] = page["nextToken"]
    except logs_client.exceptions.ResourceNotFoundException:
        return []
    return events[:limit]


def fetch_metric_rows(cloudwatch_client: Any, start: datetime, end: datetime,
                      namespaces: Sequence[str] = METRIC_NAMESPACES) -> list[MetricRow]:
    """Every metric in the evaluation namespaces, aggregated over [start, end]."""
    period = max(60, int((end - start).total_seconds()) // 60 * 60)  # one datapoint for the window
    rows = []
    for namespace in namespaces:
        for page in cloudwatch_client.get_paginator("list_metrics").paginate(Namespace=namespace):
            for metric in page.get("Metrics", []):
                stats = cloudwatch_client.get_metric_statistics(
                    Namespace=namespace, MetricName=metric["MetricName"],
                    Dimensions=metric.get("Dimensions", []), StartTime=start, EndTime=end,
                    Period=period, Statistics=["Average", "Minimum", "Maximum", "SampleCount"],
                )
                rows.append(metric_row(namespace, metric, stats.get("Datapoints", [])))
    return rows


@dataclass
class OnlineCollection:
    """Everything read from CloudWatch for one online evaluation config."""

    config: dict[str, Any] | None
    log_group: str | None
    events: list[dict[str, Any]]
    results: list[OnlineResult]
    skipped: int
    metric_rows: list[MetricRow]
    error: str | None = None
    truncated: bool = False  # True if the log record limit was reached (results are incomplete)


def collect_online(region: str, start: datetime, end: datetime, config_id: str | None = None,
                   name: str | None = None, limit: int = DEFAULT_LOG_LIMIT,
                   include_metrics: bool = True) -> OnlineCollection:
    """Read an online config's results (CloudWatch Logs) and the evaluation metrics (CloudWatch Metrics).

    Requires AWS credentials. A missing config is reported in ``error`` instead of raising,
    so callers can still print the metrics and any other sections.
    """
    import boto3

    config, log_group, events, error = None, None, [], None
    try:
        config = find_online_config(boto3.client("bedrock-agentcore-control", region_name=region),
                                    config_id=config_id, name=name)
        log_group = results_log_group(config)
        events = fetch_log_events(boto3.client("logs", region_name=region), log_group,
                                  int(start.timestamp() * 1000), int(end.timestamp() * 1000), limit=limit)
    except LookupError as e:
        error = str(e)
    results, skipped = parse_log_events(events)
    metric_rows = fetch_metric_rows(boto3.client("cloudwatch", region_name=region), start, end) if include_metrics else []
    return OnlineCollection(config, log_group, events, results, skipped, metric_rows, error,
                            truncated=len(events) >= limit)
