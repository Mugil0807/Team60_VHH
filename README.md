# Team60_VHH · Customer Support Resolution Agent (Track C)

> **Live Full-Stack App:** https://team60-vhh-api.onrender.com  
> **Interactive API Docs (Swagger):** https://team60-vhh-api.onrender.com/docs · **Health:** [/health](https://team60-vhh-api.onrender.com/health) · **Version:** [/version](https://team60-vhh-api.onrender.com/version)

An end-to-end customer support resolution system for an online store covering **refunds, returns, replacements, late/lost deliveries, and address changes**.
The **LLM understands** the message (strict JSON extraction), **deterministic code decides** from a numbered policy (`R1`–`R16`), **guardrails enforce** invariants, and **one PostgreSQL transaction** executes the write together with its `agent_actions` audit log.

```text
Web UI (/) ─▶ FastAPI (/v1/conversations/{id}/messages)
                   │
                   ▼
   Extractor (NVIDIA LLM + cache) ─▶ Resolver (read_tools.py) ─▶ Policy Engine (R1–R16) ─▶ Guardrails
                                                                                                 │
   Reply (fact-checked) ◀────────────────── PostgreSQL Transaction (write_tools.py + audit) ◀────┘
```

Deployed URL: https://team60-vhh-api.onrender.com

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

> **Accuracy numbers: not run yet, so none are claimed.** The evaluation harness, the
> 138-scenario dev set and the hashed 90-scenario sealed set are in the repo, but no dev or
> sealed run has been completed and committed. The sealed set is run **once**, after the code
> freeze, and numbers are copied here from `eval/reports/`; they are not re-run for a better score.
>
> What *has* been checked: 177 automated tests (policy engine, guardrails, database
> constraints, concurrency) pass in CI and on a fresh clone, and the deployed app answers real
> requests end to end (see [docs/demo-script.md](docs/demo-script.md)).

| Set | Mode | Exact match (95% CI) | Action accuracy | Unauthorised refunds |
|---|---|---|---|---|
| dev | hybrid | not run yet | not run yet | not run yet |
| dev | baseline | not run yet | not run yet | not run yet |
| sealed | hybrid | not run yet | not run yet | not run yet |
| sealed | baseline | not run yet | not run yet | not run yet |

Metric: exact match of (action, amount, escalate), read from the final
database state; an unauthorised refund counts as an error. Hybrid vs baseline
is compared with a paired McNemar test. Details: [docs/evaluation.md](docs/evaluation.md).

## How it works

- **Policy**: 16 numbered rules (R1–R16) with a fixed precedence, in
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
- **API & Web UI** (`app/api/main.py`, `app/api/ui.html`): interactive 3-pane support desk UI at `/`, conversation messages, audit trail, `/health`, `/version`. See [docs/api.md](docs/api.md).
- **Evaluation** (`eval/`): replays each scenario through the agent, scores
  from the database (not the reply), reports confusion matrix, per-tag
  accuracy, unauthorised refunds and failure causes.

Architecture: [docs/architecture.md](docs/architecture.md).

## Data layer

**Why PostgreSQL.** The agent moves money, and every query is a keyed lookup on a few rows
(one customer's orders, one order's items). That needs atomic multi-row writes, row locks,
and constraints the database enforces itself, which a document store makes you rebuild by hand.
The two document-shaped parts (transcripts, agent traces) live in `JSONB`.

**Key constraints** (full list: [docs/data-model.md](docs/data-model.md#3-constraints-and-what-each-one-prevents)):

- `refund_not_above_paid`: `0 <= refunded_amount <= unit_price * qty` on `order_items`, the last defence against over-refunding.
- `UNIQUE(idempotency_key)` on refunds, replacements and escalations, so a retry cannot act twice.
- `SELECT ... FOR UPDATE` on the item row, so two simultaneous refunds cannot both pass the "does it fit" check (`tests/test_concurrency.py`).
- `CHECK` on ids, tiers, regions, categories and shipment dates; `NUMERIC(12,2)` for all money.

**Indexes** (migration `004_indexes.sql`; plans in [db/explain/](db/explain/), single runs on a dev laptop, 200k orders):

| Query | Index | Before | After |
|---|---|---|---|
| `find_orders` (customer's latest orders) | `orders(customer_id, created_at DESC)` | 18.8 ms | 1.0 ms |
| `get_order` items | `order_items(order_id)` | 29.3 ms | 0.7 ms |
| `get_refunds` (R9 check) | `refunds(order_item_id)` | 6.1 ms | 0.46 ms |
| `count_recent_refunds` (R11, uses all three) | the three above | 85.4 ms | 3.5 ms |

Order by id and shipment by order were already covered by the primary key and a `UNIQUE`
constraint. An index on `refunds(created_at)` was tested and not kept, because the planner ignored it.
Details, migration history and the partitioning design (not built) are in [docs/data-model.md](docs/data-model.md).

**Docker on Windows.** Host Python often cannot load the PostgreSQL driver, so run migrations,
the loader and tests through `docker compose` ([runbook](docs/runbook.md#first-time-setup-from-a-fresh-clone-windows-powershell)).

## LLM providers and offline mode

The agent talks to hosted models through the OpenAI-compatible client in
`app/llm/` (settings in `app/config.py`). Copy `.env.example` to `.env` and
fill in keys if you want live calls; leave them blank if you use offline mode.

- `LLM_PROVIDERS=nvidia,groq` is the fallback order. Each provider reads
  `<NAME>_API_KEY`, `<NAME>_BASE_URL` and `<NAME>_MODEL`. Keys stay in `.env`
  and are never sent to the browser.
- `LLM_OFFLINE=1` replays responses from the committed cache in `LLM_CACHE_DIR`
  (default `eval/llm_cache`), so tests and demos need no key or network.
- `STORE_TODAY` and `REFUND_AUTO_LIMIT` drive the policy maths (never the wall
  clock).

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
| Mugil0807 (Person 1) | schema and migrations, seeded generator and loader, transactional write tools, indexes with EXPLAIN evidence, concurrency test, Docker setup, DATA.md, data-model and runbook docs |
| Yashyashwanth07 (Person 2) | agent orchestrator, NVIDIA/Groq LLM client & offline cache, deterministic policy engine (`R1`–`R16`), guardrails, baseline, web chat UI (`/`), branch integration & Render deployment |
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
