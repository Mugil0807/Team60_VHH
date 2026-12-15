# Team60_VHH: ValueHealth hackathon, Track C (Customer Support Resolution Agent)

Read these before changing anything:
- `docs/team/00_TEAM_CONTRACTS.md`: shared interfaces (decision JSON, tool signatures, scenario format, rule IDs, env vars). Do not change them without telling the team.
- `docs/team/PERSON1_DATA_DB.md`, `PERSON2_AGENT.md`, `PERSON3_POLICY_EVAL_API.md`: each person's scope.
- `docs/architecture.md`: the design. The LLM reads and writes text; code decides; the database enforces.

Hard rules:
- Never open, read or tune against `scenarios/sealed/`. It is the sealed test set.
- Parameterised SQL only (`%s` placeholders). No f-strings with values in SQL.
- Money is `Decimal` / `NUMERIC(12,2)`, never float.
- Dates use `STORE_TODAY` from env, never `datetime.now()`, for policy maths.
- No secrets in the repo. Config comes from `.env` (see `.env.example`).
- Write tools run in one transaction together with their `agent_actions` audit row.

Dev environment: Windows + PowerShell, Python venv in `.venv`, Postgres 16 in Docker (`docker compose up -d --wait db`).
Commands: `python -m app.db migrate`, `python -m app.db ping`, `python -m pytest -q`.
