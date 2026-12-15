"""Failure cause tags: automatic suggestions, then human overrides.

Suggestions are heuristics from the observation and the run trace; they are
always marked "suggested". A person confirms or overrides each failure in
eval/failure_tags/<set>_<mode>.yaml:

    S-DEV-014:
      cause: label_error
      note: "item was delivered on day 31, label assumed day 29"

`label_error` is never suggested automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from eval.metrics import ScenarioResult

CAUSES: tuple[str, ...] = ("extraction", "resolution", "policy_logic", "guardrail", "label_error", "llm_failure")
FAILURE_TAGS_DIR = Path(__file__).resolve().parent / "failure_tags"


def suggest_cause(r: ScenarioResult) -> tuple[str | None, str]:
    """Return (cause, reason) for a failed scenario, or (None, reason) if nothing fits."""
    if r.passed:
        return None, "passed"
    trace = r.trace
    if r.run_error and trace.get("error_stage") in ("fixture", "state"):
        return None, f"infrastructure error, not an agent failure: {r.run_error}"
    if r.run_error:
        return "llm_failure", f"run error: {r.run_error}"
    if trace.get("llm_failure"):
        return "llm_failure", "agent reported an LLM failure or fallback"
    if trace.get("extraction_error"):
        return "extraction", f"extractor error: {trace['extraction_error']}"

    obs = r.observed
    if obs is None:
        return None, "no observation"
    if r.unauthorised:
        return "guardrail", f"unauthorised refund ({', '.join(r.unauthorised.reasons)})"
    write_flags = [f for f in obs.flags if f.startswith(("decision_not_executed", "logged_decision_differs"))]
    if obs.conflicting_actions or write_flags:
        detail = ", ".join([*(f"also {c}" for c in obs.conflicting_actions), *write_flags])
        return "guardrail", f"database state disagrees with the decision ({detail})"
    if (obs.action == "ASK") != (r.expected.action == "ASK"):
        return "resolution", f"expected {r.expected.action}, observed {obs.action} (order/item resolution)"
    if obs.rule_ids and set(obs.rule_ids) != set(r.expected.rule_ids):
        return "policy_logic", f"cited {list(obs.rule_ids)}, label cites {list(r.expected.rule_ids)}"
    if not r.action_ok or not r.amount_ok or not r.escalate_ok:
        return "policy_logic", "same rules cited but outcome differs"
    return None, "needs review"


@dataclass(frozen=True)
class Override:
    cause: str
    note: str


def load_overrides(path: Path) -> tuple[dict[str, Override], list[str]]:
    if not path.is_file():
        return {}, []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    overrides: dict[str, Override] = {}
    problems: list[str] = []
    if not isinstance(raw, dict):
        return {}, [f"{path.name}: top level must be a mapping of scenario id to cause"]
    for sid, entry in raw.items():
        cause = entry.get("cause") if isinstance(entry, dict) else entry
        if cause not in CAUSES:
            problems.append(f"{path.name}: {sid} has unknown cause {cause!r}; use one of {', '.join(CAUSES)}")
            continue
        note = entry.get("note", "") if isinstance(entry, dict) else ""
        overrides[str(sid)] = Override(cause, str(note))
    return overrides, problems


def apply_causes(results: list[ScenarioResult], overrides: dict[str, Override]) -> list[str]:
    """Fill cause fields in place; return warnings (e.g. overrides for scenarios that now pass)."""
    warnings: list[str] = []
    failing = {r.scenario_id for r in results if not r.passed}
    for sid in sorted(set(overrides) - failing):
        warnings.append(f"failure tag for {sid} ignored: scenario passed or is not in this run")
    for r in results:
        if r.passed:
            continue
        if r.scenario_id in overrides:
            o = overrides[r.scenario_id]
            r.cause, r.cause_source, r.cause_note = o.cause, "manual", o.note
        else:
            cause, reason = suggest_cause(r)
            r.cause, r.cause_source, r.cause_note = cause, ("suggested" if cause else "unreviewed"), reason
    return warnings
