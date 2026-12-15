# AI Usage

## Tools Used
- **Person 1 (Data / DB)**: AI coding assistant for PostgreSQL schema (`001_schema.sql`, `003_refund_action.sql`, `004_indexes.sql`), seeded store generator (`data/generate_store.py`), `COPY` loader (`data/load_store.py`), and transactional write tools (`app/tools/write_tools.py`).
- **Person 2 (Agent / Policy / Guardrails)**: Antigravity / Codex for `app/config.py`, `app/llm/client.py`, `app/tools/read_tools.py`, `app/policy/engine.py`, `app/policy/guardrails.py`, `app/agent/*`, and unit tests.
- **Person 3 (Policy / Eval / API)**: AI coding assistant for `POLICY.md`, scenarios, API, and `eval/` harness.

## Observed AI Agent Mistakes & How We Caught Them
1. **Separate database schema instead of shared contract**: An early agent-generated prototype created its own SQLite/Postgres schema (`db/schema.sql`) and paise-based integer amounts, which did not match Person 1's `001_schema.sql` (`NUMERIC(12,2)` rupees) or Person 3's evaluator (`eval/adapters/real.py`). Caught during cross-team contract review and replaced with Person 1's schema and `Decimal` rupee strings.
2. **Baseline test monkeypatching only orchestrator**: When generating unit tests for `handle_turn(..., mode="baseline")`, the test patched `orchestrator.gather_facts` but `baseline.py` imported `gather_facts` directly, causing the test to hit an unmigrated Postgres connection. Caught by running `pytest` and fixed by patching `baseline.gather_facts` as well.
3. **LLM reply hallucinating refund confirmation on pending approval**: Without explicit post-generation fact-checking, LLM replies can state "your refund has been issued" even when `R7` sets `escalate=true` (`pending_approval`). Caught during guardrail design and enforced in `app/agent/reply.py` (`_facts_pass` + template fallback).
