# AI Usage

## Tools Used
- **Person 1 (Data / DB)**: AI coding assistant for PostgreSQL schema (`001_schema.sql`, `003_refund_action.sql`, `004_indexes.sql`), seeded store generator (`data/generate_store.py`), `COPY` loader (`data/load_store.py`), and transactional write tools (`app/tools/write_tools.py`).
- **Person 2 (Agent / Policy / Guardrails)**: Antigravity / Codex for `app/config.py`, `app/llm/client.py`, `app/tools/read_tools.py`, `app/policy/engine.py`, `app/policy/guardrails.py`, `app/agent/*`, and unit tests.
- **Person 3 (Policy / Eval / API)**: AI coding assistant for `POLICY.md`, scenarios, API, and `eval/` harness.

## Observed AI Agent Mistakes & How We Caught Them
1. **Separate database schema instead of shared contract**: An early agent-generated prototype created its own SQLite/Postgres schema (`db/schema.sql`) and paise-based integer amounts, which did not match Person 1's `001_schema.sql` (`NUMERIC(12,2)` rupees) or Person 3's evaluator (`eval/adapters/real.py`). Caught during cross-team contract review and replaced with Person 1's schema and `Decimal` rupee strings.
2. **Baseline test monkeypatching only orchestrator**: When generating unit tests for `handle_turn(..., mode="baseline")`, the test patched `orchestrator.gather_facts` but `baseline.py` imported `gather_facts` directly, causing the test to hit an unmigrated Postgres connection. Caught by running `pytest` and fixed by patching `baseline.gather_facts` as well.
3. **LLM reply hallucinating refund confirmation on pending approval**: Without explicit post-generation fact-checking, LLM replies can state "your refund has been issued" even when `R7` sets `escalate=true` (`pending_approval`). Caught during guardrail design and enforced in `app/agent/reply.py` (`_facts_pass` + template fallback).

## Tools: Claude Code (VS Code extension), Claude (claude.ai) for planning and reviews.

## From Mugil - Data layer:

1. **Wrong environment assumptions.** The agent pinned numpy 1.26.4 / psycopg-binary 3.2.3 and tried to run them on the host's Python 3.14, where no wheels exist; the host's Application Control policy also blocked psycopg's bundled libpq DLL. Caught when `python -m app.db migrate` failed with "DLL load failed". Fix: moved all Python into a python:3.11-slim Docker service so the pins hold and the policy no longer applies.

2. **Silent reproducibility risk.** The generator used numpy's default_rng(42), but numpy does not guarantee identical streams across versions, so teammates on a different numpy would have generated different data from the same seed. Caught while reviewing the setup output. Fix: data is always generated inside the container (pinned numpy); verified with identical file hashes across two runs.

3. **Invented command-line option.** When asked for a small test run of the evaluation, the agent told us to pass `--limit 3` to `eval.run_eval`. The option does not exist. Caught when the agent was asked to check the options and read `eval/run_eval.py`: the real flag is `--only <scenario ids>`. Fix: the command was corrected. The agent also warned that a partial run writes its report to the same path as a full run, so it is not committed by mistake.

4. **Helper script blocked by the machine's policy.** The agent wrote a PowerShell script to run the dev evaluation with safety checks. The script was blocked by the Windows execution policy. Caught when the user ran it and got "running scripts is disabled". Fix: the same steps were given as commands to paste, which the policy does not block. Lesson: on this machine, check that a script can run before relying on it.
