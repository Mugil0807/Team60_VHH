# Team60_VHH: Customer Support Resolution Agent (Track C)

An agent that resolves customer support conversations for an online store:
refunds, returns, replacements, late and lost deliveries, and address changes.
The **LLM understands** the message, **deterministic code decides** from a
numbered policy, **guardrails check** the decision, and **one database
transaction** carries out the action together with its audit-log row.

Deployed URL: *none yet*.

## Quick start

```powershell
cp .env.example .env        # fill in LLM keys (or use LLM_OFFLINE=1 with the committed cache)
make setup                  # Postgres in Docker, migrations, seeded store (50k customers / 200k orders)
make test                   # unit tests;  make test-db  also runs the PostgreSQL integration tests
make eval                   # dev set, hybrid and baseline, writes eval/reports/
make serve                  # API on http://localhost:8000  (OpenAPI docs at /docs)
```

`make` is not installed on most Windows machines, and host Python often cannot load the
PostgreSQL driver. The exact `docker compose` command sequence for a fresh clone (no make,
no host Python) is in [docs/runbook.md](docs/runbook.md#first-time-setup-from-a-fresh-clone-windows-powershell).

## Results

> **Not yet available.** The evaluation will be run on the dev set during
> development and on the sealed set **once** after the code freeze. Numbers
> are copied here from `eval/reports/`; they are not re-run for a better score.

| Set | Mode | Exact match (95% CI) | Action accuracy | Unauthorised refunds |
|---|---|---|---|---|
| dev | hybrid | pending | pending | pending |
| dev | baseline | pending | pending | pending |
| sealed | hybrid | pending | pending | pending |
| sealed | baseline | pending | pending | pending |

Metric: exact match of (action, amount, escalate), read from the final
database state; an unauthorised refund counts as an error. Hybrid vs baseline
is compared with a paired McNemar test. Details: [docs/evaluation.md](docs/evaluation.md).

## How it works

- **Policy**: 14 numbered rules with a fixed precedence, in
  [policy/POLICY.md](policy/POLICY.md) and [policy/rules.yaml](policy/rules.yaml).
  Tools are specified in [policy/TOOLS.md](policy/TOOLS.md).
- **Agent** (`app/agent/`, Person 2): extraction → resolution → read tools →
  policy engine → guardrails → write tools → reply. A `baseline` mode (plain
  LLM with the policy in its prompt) is the comparison.
- **Data layer** (`db/`, `app/db.py`, Person 1): PostgreSQL 16, lean schema
  with CHECK constraints (a refund can never exceed what was paid),
  idempotency keys against double refunds, an `agent_actions` audit log.
  Indexes for the agent's lookups (customer's recent orders, items by order,
  refunds by item) are in `db/migrations/004_indexes.sql`; before/after
  `EXPLAIN ANALYZE` on the 200k-order store is in `db/explain/` and summarised
  in [docs/data-model.md](docs/data-model.md).
- **API** (`app/api/main.py`): conversation messages, audit trail, `/health`,
  `/version`. See [docs/api.md](docs/api.md).
- **Evaluation** (`eval/`): replays each scenario through the agent, scores
  from the database (not the reply), reports confusion matrix, per-tag
  accuracy, unauthorised refunds and failure causes.

Architecture: [docs/architecture.md](docs/architecture.md).

## LLM providers and offline mode

The agent talks to hosted models through the OpenAI-compatible client in `app/llm/`
(settings in `app/config.py`, copy the keys from `.env.example`):

- `LLM_PROVIDERS=nvidia,groq` is the fallback order; each provider reads
  `<NAME>_API_KEY`, `<NAME>_BASE_URL` and `<NAME>_MODEL`. Keys stay server-side in `.env`.
- `LLM_OFFLINE=1` replays responses from the committed cache in `LLM_CACHE_DIR`
  (default `eval/llm_cache`), so tests and demos need no key or network.
- `STORE_TODAY` and `REFUND_AUTO_LIMIT` drive the policy maths (never the wall clock).

AI tool usage and corrections are recorded in [AI_USAGE.md](AI_USAGE.md).

## Test sets

Scenarios are written and labelled by hand from the policy, split with a
committed seed (`scenarios/split.py --seed 7`), and the sealed set is hashed
and committed before any agent tuning. See [scenarios/README.md](scenarios/README.md)
and [docs/evaluation.md](docs/evaluation.md).

## Known limitations

See [docs/limitations.md](docs/limitations.md).

## Who built what

| Member | Area |
|---|---|
| Mugil0807 (Person 1) | data generator, schema, indexes, transactions, write tools, Docker |
| Yashyashwanth07 (Person 2) | agent, LLM client, policy engine, guardrails, baseline |
| T-ROHITH-BALAJI (Person 3) | policy document, scenarios and sealed set, evaluation framework, API, tests infrastructure, docs |

## Documentation

[docs/architecture.md](docs/architecture.md) ·
[docs/evaluation.md](docs/evaluation.md) ·
[docs/api.md](docs/api.md) ·
[docs/runbook.md](docs/runbook.md) ·
[docs/limitations.md](docs/limitations.md) ·
[docs/data-model.md](docs/data-model.md) ·
[docs/handoff-p2.md](docs/handoff-p2.md) ·
[DATA.md](DATA.md) · `AI_USAGE.md` (Person 2)
