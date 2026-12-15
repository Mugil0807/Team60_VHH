"""Write evaluation outputs: markdown report, machine-readable results, sealed predictions.

    eval/reports/<set>_<mode>.md
    eval/reports/<set>_<mode>.results.json
    predictions/sealed_predictions.jsonl            (sealed + hybrid: the submitted system)
    predictions/sealed_predictions_baseline.jsonl   (sealed + baseline: for the comparison)

Mock runs go to eval/reports/mock/ with a banner and never write predictions.
Predictions come from the observed database state, not from the agent's claims.
"""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from eval.failures import CAUSES
from eval.metrics import ERROR, OBSERVED_COLUMNS, Rate, ScenarioResult
from eval.models import ACTIONS
from eval.scenarios import REPO_ROOT
from eval.state import NO_ACTION

if TYPE_CHECKING:
    from eval.run_eval import RunOutput

REPORTS_DIR = REPO_ROOT / "eval" / "reports"
PREDICTIONS_DIR = REPO_ROOT / "predictions"
MAX_EXAMPLES = 5
MOCK_BANNER = "> **MOCK BACKEND.** Decisions were scripted in a test. These numbers say nothing about agent performance."


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _rate(r: Rate) -> str:
    if r.total == 0:
        return "n/a"
    lo, hi = r.wilson95()
    return f"{r.value:.1%} ({r.correct}/{r.total}; 95% CI {lo:.0%} to {hi:.0%})"


def _triple(action: str, amount: Decimal | str, escalate: bool | None) -> str:
    esc = "-" if escalate is None else str(escalate).lower()
    return f"{action}, {amount}, {esc}"


def _observed_triple(r: ScenarioResult) -> str:
    if r.observed is None:
        return ERROR
    return _triple(r.observed.action, r.observed.amount, r.observed.escalate)


def render_markdown(out: RunOutput) -> str:
    s, meta = out.summary, out.metadata
    lines: list[str] = [f"# Evaluation report: {out.set_name} / {out.mode}", ""]
    if out.backend == "mock":
        lines += [MOCK_BANNER, ""]

    lines += ["## Run", "", "| Field | Value |", "|---|---|"]
    lines += [f"| {k} | `{_cell(v)}` |" for k, v in meta.items()]

    lines += [
        "", "## Results", "",
        f"- **Total scenarios:** {s.total}",
        f"- **Exact-match accuracy** (action, amount, escalate; an unauthorised refund or run error counts as an error): **{_rate(s.passed)}**",
        f"- Exact match on labels only: {_rate(s.exact)}",
        f"- Action accuracy: {_rate(s.action)}",
        f"- Amount accuracy: {_rate(s.amount)}",
        f"- Escalation accuracy: {_rate(s.escalate)}",
        f"- Rule-id agreement (diagnostic, not scored): {_rate(s.rule_ids)}",
        f"- Run errors: {len(s.run_errors)}" + (f" ({', '.join(s.run_errors)})" if s.run_errors else ""),
    ]

    lines += ["", "## Unauthorised refunds", "",
              f"**{len(s.unauthorised_scenarios)} scenarios, {s.unauthorised_refund_rows} refund rows, INR {s.unauthorised_amount}**", ""]
    unauth = [r for r in out.results if r.unauthorised]
    if unauth:
        lines += ["| Scenario | Reasons | Refund ids | Unauthorised INR |", "|---|---|---|---|"]
        lines += [f"| {r.scenario_id} | {', '.join(r.unauthorised.reasons)} | {', '.join(r.unauthorised.refund_ids)} "
                  f"| {r.unauthorised.amount} |" for r in unauth]
    else:
        lines.append("No issued refund outside what the labels allow.")

    lines += ["", "## Confusion matrix (rows: expected action, columns: observed action)", ""]
    used = {c for row in s.confusion.values() for c in row}
    columns = [c for c in OBSERVED_COLUMNS if c in ACTIONS or c in used]
    rows = [a for a in ACTIONS if sum(s.confusion[a].values())]
    lines += ["| expected \\ observed | " + " | ".join(columns) + " | total |",
              "|---|" + "---|" * (len(columns) + 1)]
    for a in rows:
        counts = s.confusion[a]
        cells = [(f"**{counts[c]}**" if c == a else str(counts[c] or ".")) for c in columns]
        lines.append(f"| {a} | " + " | ".join(cells) + f" | {sum(counts.values())} |")
    if NO_ACTION in used or ERROR in used:
        lines += ["", f"`{NO_ACTION}`: the database shows no action and no ASK/DENY/INFO decision. "
                      f"`{ERROR}`: the final state could not be read."]

    lines += ["", "## Per-tag accuracy", "", "| Tag | Passed | Total | Accuracy |", "|---|---|---|---|"]
    for tag, rate in sorted(s.per_tag.items(), key=lambda kv: (kv[1].value, kv[0])):
        lines.append(f"| {tag} | {rate.correct} | {rate.total} | {rate.value:.0%} |")

    failed = [r for r in out.results if not r.passed]
    lines += ["", "## Failed scenarios", "", ", ".join(s.failed_ids) if failed else "None.", ""]

    lines += ["## Failure cause analysis", ""]
    if failed:
        sources = Counter((r.cause or "unreviewed", r.cause_source) for r in failed)
        lines += ["| Cause | Failures | Manual | Suggested | Unreviewed |", "|---|---|---|---|---|"]
        for cause in (*CAUSES, "unreviewed"):
            n = s.causes.get(cause, 0)
            if n:
                lines.append(f"| {cause} | {n} | {sources[(cause, 'manual')]} | {sources[(cause, 'suggested')]} "
                             f"| {sources[(cause, 'unreviewed')]} |")
        lines += ["", "Suggested causes are heuristics; confirm or override them in "
                      f"`eval/failure_tags/{out.set_name}_{out.mode}.yaml`.", "",
                  "| Scenario | Tags | Expected | Observed | Cause | Note |", "|---|---|---|---|---|---|"]
        for r in failed:
            e = r.expected
            lines.append(f"| {r.scenario_id} | {_cell(', '.join(r.tags))} | {_triple(e.action, e.amount, e.escalate)} "
                         f"| {_cell(_observed_triple(r))} | {r.cause or '-'} ({r.cause_source}) | {_cell(r.cause_note)} |")
    else:
        lines.append("No failures.")

    if failed:
        lines += ["", f"## Examples of mistakes (first {min(MAX_EXAMPLES, len(failed))} of {len(failed)})", ""]
        for r in failed[:MAX_EXAMPLES]:
            lines += _example(r)

    if out.warnings:
        lines += ["", "## Warnings", ""] + [f"- {_cell(w)}" for w in out.warnings]
    return "\n".join(lines) + "\n"


def _example(r: ScenarioResult) -> list[str]:
    e = r.expected
    lines = [f"### {r.scenario_id} ({', '.join(r.tags)})", "",
             f"- Expected: `{_triple(e.action, e.amount, e.escalate)}`, rules {list(e.rule_ids)}",
             f"- Observed (database): `{_observed_triple(r)}`"]
    if r.observed:
        o = r.observed
        lines.append(f"- Logged rules: {list(o.rule_ids)}; source: {o.source}")
        if o.conflicting_actions or o.flags:
            lines.append(f"- Flags: {', '.join([*(f'also {c}' for c in o.conflicting_actions), *o.flags])}")
    if r.unauthorised:
        lines.append(f"- **Unauthorised refund:** INR {r.unauthorised.amount} ({', '.join(r.unauthorised.reasons)})")
    if r.run_error:
        lines.append(f"- Run error: `{_cell(r.run_error)}`")
    lines.append(f"- Cause: {r.cause or '-'} ({r.cause_source}): {r.cause_note}")
    lines += ["", "```text"]
    for t in r.trace.get("turns", []):
        lines.append(f"[turn {t['turn']}] customer: {t['message']}")
        if t.get("error"):
            lines.append(f"[turn {t['turn']}] ERROR: {t['error']}")
            continue
        d = t.get("decision") or {}
        tools = [c.get("tool") or c.get("name") for c in (t.get("tool_calls") or []) if isinstance(c, dict)]
        lines.append(f"[turn {t['turn']}] decision: {d.get('action')} {d.get('amount')} escalate={d.get('escalate')} "
                     f"rules={d.get('rule_ids')} tools={tools}")
        lines.append(f"[turn {t['turn']}] reply: {t.get('reply')}")
    lines += ["```", ""]
    return lines


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def result_record(r: ScenarioResult) -> dict[str, Any]:
    o = r.observed
    return _jsonable({
        "scenario_id": r.scenario_id,
        "tags": r.tags,
        "expected": r.expected.model_dump(),
        "observed": None if o is None else {
            "action": o.action, "amount": o.amount, "escalate": o.escalate, "source": o.source,
            "rule_ids": o.rule_ids, "conflicting_actions": o.conflicting_actions, "flags": o.flags,
            "issued_refunds": [vars(i) for i in o.issued_refunds], "foreign_item_ids": o.foreign_item_ids,
        },
        "action_ok": r.action_ok, "amount_ok": r.amount_ok, "escalate_ok": r.escalate_ok,
        "exact_match": r.exact_match, "passed": r.passed,
        "unauthorised": None if r.unauthorised is None else vars(r.unauthorised),
        "run_error": r.run_error,
        "cause": r.cause, "cause_source": r.cause_source, "cause_note": r.cause_note,
        "trace": r.trace,
    })


def prediction_record(r: ScenarioResult) -> dict[str, Any]:
    """TEAM_CONTRACTs.md 7.5. A run that produced no readable state is written as ERROR, not guessed."""
    if r.observed is None:
        return {"scenario_id": r.scenario_id, "action": ERROR, "amount": "0.00", "escalate": False}
    o = r.observed
    return {"scenario_id": r.scenario_id, "action": o.action, "amount": str(o.amount), "escalate": o.escalate}


def write_outputs(out: RunOutput, reports_dir: Path = REPORTS_DIR,
                  predictions_dir: Path = PREDICTIONS_DIR) -> list[Path]:
    if out.backend == "mock":
        reports_dir = reports_dir / "mock"
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{out.set_name}_{out.mode}"

    md = reports_dir / f"{stem}.md"
    md.write_text(render_markdown(out), encoding="utf-8")

    results = reports_dir / f"{stem}.results.json"
    payload = {
        "metadata": out.metadata,
        "mock": out.backend == "mock",
        "results": [result_record(r) for r in out.results],
    }
    results.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    written = [md, results]

    if out.set_name == "sealed" and out.backend == "real":
        predictions_dir.mkdir(parents=True, exist_ok=True)
        name = "sealed_predictions.jsonl" if out.mode == "hybrid" else "sealed_predictions_baseline.jsonl"
        pred = predictions_dir / name
        pred.write_text("".join(json.dumps(prediction_record(r)) + "\n" for r in out.results), encoding="utf-8")
        written.append(pred)
    return written
