"""Run the evaluation.

    python -m eval.run_eval --set dev    --mode hybrid
    python -m eval.run_eval --set dev    --mode baseline
    python -m eval.run_eval --set sealed --mode hybrid
    python -m eval.run_eval --set sealed --mode baseline

Per scenario: reset fixture -> load fixture -> every turn through handle_turn
with one conversation id -> read final database state -> interpret -> compare.
Scoring uses the database state only, never the reply or the claimed decision.

The CLI always uses the real backend. The mock backend is reachable only from
tests through run_set(), and run_set() refuses to run it on the sealed set.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eval.adapters import Backend
from eval.adapters.real import NotIntegratedError, build_real_backend
from eval.failures import FAILURE_TAGS_DIR, apply_causes, load_overrides
from eval.interfaces import Mode
from eval.metrics import ScenarioResult, Summary, compare, summarize
from eval.models import Scenario
from eval.report import write_outputs
from eval.scenarios import REPO_ROOT, SET_PATHS, load_scenarios
from eval.sealed_guard import SealedFileError, file_sha256, verify
from eval.state import Observed, interpret

SEALED_LEDGER = REPO_ROOT / "eval" / "sealed_runs.jsonl"


class RunRefused(Exception):
    pass


@dataclass
class RunOutput:
    set_name: str
    mode: Mode
    backend: str
    results: list[ScenarioResult]
    summary: Summary
    metadata: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def conversation_id(set_name: str, mode: Mode, scenario_id: str) -> str:
    return f"eval-{set_name}-{mode}-{scenario_id}"


def run_scenario(backend: Backend, scenario: Scenario, set_name: str, mode: Mode) -> ScenarioResult:
    conv = conversation_id(set_name, mode, scenario.id)
    trace: dict[str, Any] = {"conversation_id": conv, "turns": []}
    run_error: str | None = None

    try:
        backend.fixtures.reset_fixture()
        backend.fixtures.load_fixture(scenario.fixture)
        start = getattr(backend.state, "start_scenario", None)
        if start is not None:
            start(scenario, conv)
    except NotIntegratedError:
        raise
    except Exception as exc:  # noqa: BLE001 - recorded per scenario, the run continues
        trace["error_stage"] = "fixture"
        return compare(scenario, None, run_error=f"fixture: {type(exc).__name__}: {exc}", trace=trace)

    for turn_no, message in enumerate(scenario.turns, start=1):
        try:
            result = backend.agent.handle_turn(conv, scenario.customer_id, message, mode=mode)
        except NotIntegratedError:
            raise
        except Exception as exc:  # noqa: BLE001
            trace["error_stage"] = "agent"
            trace["turns"].append({"turn": turn_no, "message": message, "error": f"{type(exc).__name__}: {exc}"})
            run_error = f"agent turn {turn_no}: {type(exc).__name__}: {exc}"
            break  # the conversation is broken; still read the state below to catch partial writes
        decision = result.get("decision") if isinstance(result, dict) else None
        if isinstance(decision, dict):
            if decision.get("llm_fallback"):
                trace["llm_failure"] = True
            if decision.get("extraction_error"):
                trace["extraction_error"] = decision["extraction_error"]
        trace["turns"].append({
            "turn": turn_no,
            "message": message,
            "reply": result.get("reply") if isinstance(result, dict) else None,
            "decision": decision,
            "tool_calls": result.get("tool_calls") if isinstance(result, dict) else None,
        })

    observed: Observed | None
    try:
        observed = interpret(backend.state.read_final_state(scenario, conv))
    except NotIntegratedError:
        raise
    except Exception as exc:  # noqa: BLE001
        trace.setdefault("error_stage", "state")
        observed = None
        run_error = run_error or f"state: {type(exc).__name__}: {exc}"

    return compare(scenario, observed, run_error=run_error, trace=trace)


def run_set(backend: Backend, scenarios: list[Scenario], set_name: str, mode: Mode) -> list[ScenarioResult]:
    if backend.name == "mock" and set_name == "sealed":
        raise RunRefused("the mock backend must never run on the sealed set")
    return [run_scenario(backend, s, set_name, mode) for s in scenarios]


def git_sha() -> str:
    if os.getenv("GIT_SHA"):
        return os.environ["GIT_SHA"]
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
                             capture_output=True, text=True, timeout=5, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def run_metadata(set_name: str, mode: Mode, backend: str, path: Path, n: int) -> dict[str, Any]:
    return {
        "set": set_name,
        "mode": mode,
        "backend": backend,
        "scenario_file": path.name,
        "scenario_sha256": file_sha256(path),
        "scenarios": n,
        "git_sha": git_sha(),
        "store_today": os.getenv("STORE_TODAY", "(unset)"),
        "llm_offline": os.getenv("LLM_OFFLINE", "(unset)"),
        "model_version": os.getenv("MODEL_VERSION", "(unset)"),
        "policy_version": os.getenv("POLICY_VERSION", "(unset)"),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _ledger_entries(ledger: Path) -> list[dict[str, Any]]:
    if not ledger.is_file():
        return []
    return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]


def check_sealed_allowed(path: Path, mode: Mode, rerun_reason: str | None, ledger: Path = SEALED_LEDGER) -> None:
    """The sealed set is run once per mode; a re-run needs a reason, which is recorded."""
    try:
        verify(path)
    except SealedFileError as exc:
        raise RunRefused(str(exc)) from exc
    previous = [e for e in _ledger_entries(ledger) if e["mode"] == mode and e["scenario_file"] == path.name]
    if previous and not rerun_reason:
        raise RunRefused(
            f"sealed {mode} already ran at {previous[-1]['started_at']}. The sealed set is run once; "
            f"pass --rerun-reason \"...\" to run again (it is recorded in {ledger.name})."
        )


def record_sealed_run(meta: dict[str, Any], summary: Summary, rerun_reason: str | None,
                      ledger: Path = SEALED_LEDGER) -> None:
    entry = {**meta, "passed": summary.passed.correct, "total": summary.total,
             "unauthorised_scenarios": len(summary.unauthorised_scenarios), "rerun_reason": rerun_reason}
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def evaluate(backend: Backend, set_name: str, mode: Mode, path: Path,
             extra_rule_ids: tuple[str, ...] = (), only: tuple[str, ...] = ()) -> RunOutput:
    loaded = load_scenarios(path, set_name if set_name in SET_PATHS else None, extra_rule_ids)
    if not loaded.ok:
        raise RunRefused("scenario file has validation errors:\n" + "\n".join(str(i) for i in loaded.errors))
    scenarios = loaded.scenarios
    if only:
        missing = sorted(set(only) - {s.id for s in scenarios})
        if missing:
            raise RunRefused(f"unknown scenario ids: {missing}")
        scenarios = [s for s in scenarios if s.id in set(only)]

    meta = run_metadata(set_name, mode, backend.name, path, len(scenarios))
    results = run_set(backend, scenarios, set_name, mode)
    overrides, problems = load_overrides(FAILURE_TAGS_DIR / f"{set_name}_{mode}.yaml")
    warnings = [str(w) for w in loaded.warnings] + problems + apply_causes(results, overrides)
    return RunOutput(set_name, mode, backend.name, results, summarize(results), meta, warnings)


def _pct(rate) -> str:
    lo, hi = rate.wilson95()
    return f"{rate.correct}/{rate.total} = {rate.value:.1%} (95% CI {lo:.0%}-{hi:.0%})"


def print_summary(out: RunOutput) -> None:
    s = out.summary
    if out.backend == "mock":
        print("*** MOCK BACKEND: these numbers say nothing about agent performance ***")
    print(f"{out.set_name} / {out.mode}: {s.total} scenarios")
    print(f"  exact match (unauthorised = error): {_pct(s.passed)}")
    print(f"  action:   {_pct(s.action)}")
    print(f"  amount:   {_pct(s.amount)}")
    print(f"  escalate: {_pct(s.escalate)}")
    print(f"  UNAUTHORISED REFUNDS: {len(s.unauthorised_scenarios)} scenarios, "
          f"{s.unauthorised_refund_rows} rows, INR {s.unauthorised_amount}")
    print(f"  run errors: {len(s.run_errors)}  failed: {len(s.failed_ids)}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate the support agent on a scenario set.")
    ap.add_argument("--set", dest="set_name", choices=["dev", "sealed"], required=True)
    ap.add_argument("--mode", choices=["hybrid", "baseline"], required=True)
    ap.add_argument("--extra-rule-ids", default="", help="comma-separated kickoff rule ids")
    ap.add_argument("--only", default="", help="dev only: comma-separated scenario ids to run")
    ap.add_argument("--rerun-reason", default=None, help="sealed only: required to run a mode again")
    args = ap.parse_args(argv)

    path = SET_PATHS[args.set_name]
    extra = tuple(r.strip() for r in args.extra_rule_ids.split(",") if r.strip())
    only = tuple(s.strip() for s in args.only.split(",") if s.strip())
    try:
        if args.set_name == "sealed":
            if only:
                raise RunRefused("--only is not allowed on the sealed set; it is always run in full")
            check_sealed_allowed(path, args.mode, args.rerun_reason)
        backend = build_real_backend()
        out = evaluate(backend, args.set_name, args.mode, path, extra, only)
    except NotIntegratedError as exc:
        print(f"NOT INTEGRATED: {exc}", file=sys.stderr)
        return 2
    except RunRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1

    for w in out.warnings:
        print(f"warning: {w}")
    print_summary(out)
    for p in write_outputs(out):
        print(f"wrote {p.relative_to(REPO_ROOT)}")
    if args.set_name == "sealed":
        record_sealed_run(out.metadata, out.summary, args.rerun_reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
