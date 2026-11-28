"""Combined evaluation summary: on-demand results, online results (CloudWatch Logs) and
CloudWatch Metrics in one table, printed at the end of ``scripts/evaluation_report.py``."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

PASS, WARN, FAIL, NO_DATA, ERROR = "PASS", "WARN", "FAIL", "NO DATA", "ERROR"


@dataclass
class Stats:
    count: int = 0              # results (or metric samples)
    average: float | None = None
    lowest: float | None = None
    highest: float | None = None
    errors: int = 0


@dataclass
class CombinedRow:
    evaluator: str
    on_demand: Stats | None
    online: Stats | None
    metrics: Stats | None
    overall: float | None
    status: str


def stats_by_evaluator(results: Iterable[Any]) -> dict[str, Stats]:
    """Group evaluation results (on-demand or online) by evaluator name."""
    grouped: dict[str, list[Any]] = {}
    for r in results:
        grouped.setdefault(r.evaluator_name, []).append(r)
    stats = {}
    for name, items in grouped.items():
        values = [r.value for r in items if r.error is None and r.value is not None]
        stats[name] = Stats(
            count=len(items),
            average=sum(values) / len(values) if values else None,
            lowest=min(values) if values else None,
            highest=max(values) if values else None,
            errors=sum(1 for r in items if r.error is not None),
        )
    return stats


def stats_by_metric(rows: Iterable[Any]) -> dict[str, Stats]:
    """Merge CloudWatch metric rows (one per dimension set) into one entry per metric name."""
    merged: dict[str, Stats] = {}
    for row in rows:
        if not row.samples:
            continue
        s = merged.setdefault(row.metric, Stats())
        total = (s.average or 0) * s.count + (row.average or 0) * row.samples
        s.count += row.samples
        s.average = total / s.count
        s.lowest = row.minimum if s.lowest is None else min(s.lowest, row.minimum)
        s.highest = row.maximum if s.highest is None else max(s.highest, row.maximum)
    return merged


def status_for(score: float | None, errors: int, pass_score: float, fail_under: float) -> str:
    if score is None:
        return ERROR if errors else NO_DATA
    if score >= pass_score:
        return PASS
    return WARN if score >= fail_under else FAIL


def combine(on_demand: Iterable[Any], online: Iterable[Any], metric_rows: Iterable[Any],
            pass_score: float = 0.75, fail_under: float = 0.5) -> list[CombinedRow]:
    """One row per evaluator across all three sources.

    The overall score averages the individual on-demand and online results. CloudWatch Metrics
    are built from the same online results, so they are only used when no results are available.
    """
    od, on, cw = stats_by_evaluator(on_demand), stats_by_evaluator(online), stats_by_metric(metric_rows)
    names = list(dict.fromkeys([*od, *on, *cw]))

    rows = []
    for name in names:
        scored = [(s.average, s.count - s.errors) for s in (od.get(name), on.get(name)) if s and s.average is not None]
        weight = sum(n for _, n in scored)
        overall = sum(avg * n for avg, n in scored) / weight if weight else (cw[name].average if name in cw else None)
        errors = sum(s.errors for s in (od.get(name), on.get(name)) if s)
        rows.append(CombinedRow(name, od.get(name), on.get(name), cw.get(name), overall,
                                status_for(overall, errors, pass_score, fail_under)))
    return rows


def _num(value: float | None, width: int = 6) -> str:
    return f"{value:>{width}.2f}" if value is not None else f"{'-':>{width}}"


def _cnt(value: int | float | None, width: int) -> str:
    return f"{value:>{width}g}" if value else f"{'-':>{width}}"


def _source_cells(s: Stats | None, with_max: bool = False, count_width: int = 4) -> str:
    if s is None:
        cells = [f"{'-':>{count_width}}", _num(None), _num(None)] + ([_num(None)] if with_max else [])
    else:
        cells = [_cnt(s.count, count_width), _num(s.average), _num(s.lowest)] + ([_num(s.highest)] if with_max else [])
    return " ".join(cells)


def format_summary_report(rows: Sequence[CombinedRow], header: dict[str, str],
                          pass_score: float = 0.75, fail_under: float = 0.5) -> str:
    """Final summary: header block, the combined table, totals and the items needing attention."""
    name_w = 29
    sep = f"{'-' * name_w}-+-{'-' * 18}-+-{'-' * 18}-+-{'-' * 28}-+-{'-' * 15}"
    width = len(sep)

    out = ["", "=" * width, "BUDGETMATE AI - EVALUATION SUMMARY".center(width), "=" * width]
    out += [f"  {k + ':':<22}{v}" for k, v in header.items()]
    out += [f"  {'Thresholds:':<22}PASS >= {pass_score:.2f}   WARN >= {fail_under:.2f}   FAIL < {fail_under:.2f}", ""]

    out.append(f"{'':<{name_w}} | {'ON-DEMAND':^18} | {'ONLINE (CW Logs)':^18} | {'CLOUDWATCH METRICS':^28} | {'RESULT':^15}")
    out.append(f"{'Evaluator':<{name_w}} | {'n':>4} {'avg':>6} {'min':>6} | {'n':>4} {'avg':>6} {'min':>6} | "
               f"{'samples':>7} {'avg':>6} {'min':>6} {'max':>6} | {'overall':>7} {'status':>7}")
    out.append(sep)
    if not rows:
        out.append("  No evaluation data from any source.")
    for r in rows:
        display = r.evaluator.removeprefix("Builtin.")
        name = display if len(display) <= name_w else display[: name_w - 3] + "..."
        out.append(f"{name:<{name_w}} | {_source_cells(r.on_demand)} | {_source_cells(r.online)} | "
                   f"{_source_cells(r.metrics, with_max=True, count_width=7)} | {_num(r.overall, 7)} {r.status:>7}")
    out.append(sep)

    def total(pick) -> Stats | None:
        parts = [pick(r) for r in rows if pick(r) is not None and pick(r).average is not None]
        if not parts:
            return None
        n = sum(p.count - p.errors for p in parts) or 1
        return Stats(count=sum(p.count for p in parts),
                     average=sum(p.average * (p.count - p.errors) for p in parts) / n,
                     lowest=min(p.lowest for p in parts),
                     highest=max(p.highest for p in parts if p.highest is not None) if any(p.highest is not None for p in parts) else None)

    scored = [r.overall for r in rows if r.overall is not None]
    overall_all = sum(scored) / len(scored) if scored else None
    out.append(f"{'ALL EVALUATORS':<{name_w}} | {_source_cells(total(lambda r: r.on_demand))} | "
               f"{_source_cells(total(lambda r: r.online))} | "
               f"{_source_cells(total(lambda r: r.metrics), with_max=True, count_width=7)} | "
               f"{_num(overall_all, 7)} {status_for(overall_all, 0, pass_score, fail_under):>7}")
    out.append("=" * width)
    if any(r.evaluator.startswith("Builtin.") for r in rows):
        out.append("  Built-in evaluators are listed without their 'Builtin.' prefix.")

    counts = {s: sum(1 for r in rows if r.status == s) for s in (PASS, WARN, FAIL, NO_DATA, ERROR)}
    out.append("  " + "   ".join(f"{s}: {n}" for s, n in counts.items() if n or s in (PASS, WARN, FAIL)))
    attention = [r for r in rows if r.status in (WARN, FAIL, ERROR)]
    if attention:
        out.append("  Needs attention:")
        for r in sorted(attention, key=lambda r: (r.overall is None, r.overall or 0)):
            lows = [s.lowest for s in (r.on_demand, r.online, r.metrics) if s and s.lowest is not None]
            detail = f"overall {r.overall:.2f}, lowest {min(lows):.2f}" if r.overall is not None and lows else "evaluation errors"
            out.append(f"    - {r.evaluator} ({r.status}: {detail})")
    else:
        out.append("  All evaluators are at or above the PASS threshold." if rows else "")
    out.append("=" * width)
    return "\n".join(out)


def report_to_dict(rows: Sequence[CombinedRow], header: dict[str, str]) -> dict[str, Any]:
    """JSON-serialisable version of the combined summary."""
    return {"header": header, "rows": [asdict(r) for r in rows]}


def agent_verdict(rows: Sequence[CombinedRow]) -> str:
    """One status for an agent: FAIL if any evaluator failed or errored, WARN if any warned, NO DATA if empty."""
    if not rows:
        return NO_DATA
    statuses = {r.status for r in rows}
    if statuses & {FAIL, ERROR}:
        return FAIL
    return WARN if WARN in statuses else PASS


def exit_code(verdicts: Sequence[str]) -> int:
    """1 if any agent failed, else 2 if any agent had no evaluation data, else 0 (WARN still passes)."""
    if FAIL in verdicts:
        return 1
    return 2 if NO_DATA in verdicts else 0


def format_overall(results: Sequence[tuple[str, Sequence[CombinedRow]]], width: int = 100) -> str:
    """Final table when several agents are evaluated in one run (``--agent all``)."""
    out = ["", "=" * width, f"OVERALL RESULT ({len(results)} agents)".center(width), "=" * width,
           f"  {'Agent':<32}{'Evaluators':>11}{'Overall':>10}{'Lowest':>9}   Result", "  " + "-" * (width - 4)]
    verdicts = []
    for name, rows in results:
        verdict = agent_verdict(rows)
        verdicts.append(verdict)
        scores = [r.overall for r in rows if r.overall is not None]
        lows = [s.lowest for r in rows for s in (r.on_demand, r.online, r.metrics) if s and s.lowest is not None]
        overall = f"{sum(scores) / len(scores):.2f}" if scores else "-"
        lowest = f"{min(lows):.2f}" if lows else "-"
        out.append(f"  {name:<32}{len(rows):>11}{overall:>10}{lowest:>9}   {verdict}")
    out.append("=" * width)
    code = exit_code(verdicts)
    attention = [name for (name, _), v in zip(results, verdicts) if v != PASS]
    summary = {0: "All agents PASS" if not attention else "No failures", 1: "FAIL", 2: "Incomplete (an agent has no data)"}[code]
    out.append(f"  Result: {summary}" + (f" - check: {', '.join(attention)}" if attention else ""))
    out.append("=" * width)
    return "\n".join(out)

