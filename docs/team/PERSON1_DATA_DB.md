# Person 1: Data and Database Engineer

You own the store data, the schema, the indexes, and the **write path** (the
only code allowed to change money or orders). Read `00_TEAM_CONTRACTS.md`
first: enums, tool signatures and the decision JSON are defined there.

## How your work connects to the others

- **Person 2 (agent)** calls your write tools (`issue_refund`,
  `create_replacement`, `update_address`, `escalate`, `log_decision`) with the
  decision JSON. Their read tools run SQL against your tables, so review their
  queries: your indexes must match them. They need `app/db.py` and
  `001_schema.sql` **by 10:45** to start Level 1.
- **Person 3 (eval/API)** loads scenario **fixtures** into your tables and
  reads the final database state to score each scenario. They need a
  `load_fixture(fixture)` and a `reset_fixture(id_prefix)` helper from you **by
  11:00**. Their `/health` endpoint calls your `db.ping()`.
- Judges score your part under "Approach" (schema justified against the
  queries) and "Evaluation" (EXPLAIN evidence). In the interview you'll be
  asked why each index exists and when an index hurts.

---

## Deliverables in order

### 1. `docker-compose.yml` + `db/migrations/001_schema.sql` (10:15–10:45)

Postgres 16 service with a healthcheck, port 5432, volume, credentials from
`.env`. A tiny migration runner (`app/db.py:migrate()` or a Make target) that
applies `db/migrations/*.sql` in order and records them in
`schema_migrations(version, applied_at)`. That table is what makes the kickoff
"data-layer change" a clean `003_*.sql` instead of a rewrite.

**Tables (lean, only what the agent uses):**

| Table | Columns (constraints) |
|---|---|
| `customers` | `customer_id TEXT PK`, `name TEXT NOT NULL`, `email TEXT UNIQUE NOT NULL`, `tier TEXT NOT NULL CHECK (tier IN (...))`, `region TEXT NOT NULL CHECK (...)`, `created_at TIMESTAMPTZ NOT NULL` |
| `orders` | `order_id TEXT PK`, `customer_id TEXT NOT NULL FK`, `created_at TIMESTAMPTZ NOT NULL`, `total_paid NUMERIC(12,2) NOT NULL CHECK (total_paid >= 0)` |
| `order_items` | `order_item_id TEXT PK`, `order_id TEXT NOT NULL FK`, `sku TEXT NOT NULL`, `name TEXT NOT NULL`, `category TEXT NOT NULL CHECK (...)`, `unit_price NUMERIC(12,2) NOT NULL CHECK (unit_price > 0)`, `qty INT NOT NULL CHECK (qty > 0)`, `is_opened BOOLEAN NOT NULL DEFAULT false`, `in_stock BOOLEAN NOT NULL DEFAULT true`, `refunded_amount NUMERIC(12,2) NOT NULL DEFAULT 0`, **`CHECK (refunded_amount >= 0 AND refunded_amount <= unit_price * qty)`** |
| `shipments` | `shipment_id TEXT PK`, `order_id TEXT NOT NULL UNIQUE FK`, `status TEXT NOT NULL CHECK (...)`, `address TEXT NOT NULL`, `promised_by DATE NOT NULL`, `dispatched_at TIMESTAMPTZ`, `delivered_at TIMESTAMPTZ`, `CHECK (delivered_at IS NULL OR status IN ('delivered','returned'))` |
| `refunds` | `refund_id BIGSERIAL PK`, `order_item_id TEXT NOT NULL FK`, `amount NUMERIC(12,2) NOT NULL CHECK (amount > 0)`, `status TEXT NOT NULL CHECK (...)`, `rule_ids TEXT[] NOT NULL`, `reason TEXT NOT NULL`, **`idempotency_key TEXT NOT NULL UNIQUE`**, `created_at TIMESTAMPTZ NOT NULL` |
| `replacements` | `replacement_id BIGSERIAL PK`, `order_item_id TEXT NOT NULL FK`, `rule_ids TEXT[] NOT NULL`, **`idempotency_key TEXT NOT NULL UNIQUE`**, `created_at` |
| `escalations` | `escalation_id BIGSERIAL PK`, `conversation_id TEXT NOT NULL`, `order_id TEXT NULL FK`, `reason TEXT NOT NULL`, `rule_ids TEXT[] NOT NULL`, `status TEXT NOT NULL DEFAULT 'open'`, `created_at` |
| `conversations` | `conversation_id TEXT PK`, `customer_id TEXT NOT NULL FK`, `turns JSONB NOT NULL DEFAULT '[]'`, `state JSONB NOT NULL DEFAULT '{}'`, `updated_at` |
| `agent_actions` | `action_id BIGSERIAL PK`, `conversation_id TEXT NOT NULL`, `turn INT NOT NULL`, `tool_name TEXT NOT NULL`, `args JSONB NOT NULL`, `result JSONB`, `status TEXT NOT NULL CHECK (status IN ('ok','refused','error'))`, `decision JSONB`, `rule_ids TEXT[]`, `created_at` |

Why `refunded_amount` lives on `order_items`: a CHECK constraint can't sum
across rows of `refunds`. Keeping a running total on the item, updated in the
same transaction as the refund insert, lets the **database itself** reject
an over-refund, even if the application has a bug. That's the strongest
answer to "a refund is never issued twice".

Only `issued` refunds add to `refunded_amount`. `pending_approval` refunds
don't move money, so they don't count until a human approves them. Note this
in the docs.

### 2. `app/db.py` (by 10:45)

- `psycopg_pool.ConnectionPool` from `DATABASE_URL`.
- `transaction()` context manager (commit on success, rollback on exception).
- `ping()` → bool, for `/health`.
- `load_fixture(fixture: dict)` and `reset_fixture(prefix="9")`: insert or
  delete the reserved-range IDs, in FK-safe order. P3 needs these at 11:00.
- Parameterised queries only (`%s` placeholders). Never f-strings with values.

### 3. Seeded generator `data/generate_store.py` + `data/load_store.py` (11:00–13:00)

- `--seed 42`, numpy `default_rng(seed)`. Same seed, same data, every time.
- Sizes: 50,000 customers, 200,000 orders, about 1.6 items per order, one
  shipment per order, refunds on about 6% of items.
- Dates relative to `STORE_TODAY`, spread over the last 400 days. That gives
  enough history for month partitions and for return windows that are
  open, closing and closed.
- Distributions (write them in `DATA.md` as **assumptions**):
  - tier: standard 70% / silver 22% / gold 8%
  - region: metro 60% / tier2 30% / remote 10%
  - category mix with realistic price bands (books ₹200–900,
    electronics ₹1,500–60,000, …). Electronics drive most over-limit cases.
  - shipment status by order age: orders under 3 days old are mostly
    created/packed, older ones mostly delivered. Add ~4% late (delivered after
    `promised_by`), ~1% lost.
- **Messy cases on purpose** (judges reward realism): existing partial
  refunds, items already fully refunded, about 1% of customers with 3+ refunds
  in 90 days, orders delivered exactly on day 30 / 31 / 45 of the window,
  out-of-stock items, a few addresses with odd formatting.
- Write to CSV under `data/out/` (git-ignored), then `load_store.py` uses
  `COPY ... FROM STDIN` (psycopg `cursor.copy`). Loading 200k rows should
  take seconds, not minutes.
- Generated IDs never start with `9` (that range is reserved for fixtures).

### 4. Write tools `app/tools/write_tools.py` (13:45–15:30): the core safety piece

Every write tool follows the same pattern, **inside one transaction**:

```
BEGIN
  SELECT ... FROM order_items WHERE order_item_id = %s FOR UPDATE   -- lock the row
  re-check preconditions (refundable left, shipment not dispatched, ...)
  if not ok: INSERT agent_actions(status='refused', ...) ; COMMIT ; return refused
  INSERT INTO refunds (..., idempotency_key) VALUES (...)
       ON CONFLICT (idempotency_key) DO NOTHING RETURNING refund_id
  if nothing returned: this exact request already ran → return the existing row (idempotent retry)
  UPDATE order_items SET refunded_amount = refunded_amount + %s   -- only if issued
  INSERT INTO agent_actions (..., status='ok', decision, rule_ids)
COMMIT
```

- `idempotency_key = sha256(f"{conversation_id}|{order_item_id}|{action}|{amount}")`.
  A retry of the same request becomes a no-op. A **new** conversation asking
  for the same refund is stopped by the `refunded_amount` CHECK and by policy R9.
- `issue_refund(..., approved=False)` writes `status='pending_approval'` and
  does **not** touch `refunded_amount`. P2 passes `approved=False` whenever
  `amount > REFUND_AUTO_LIMIT`. Add an assert in your tool as well: if
  `amount > limit and approved`, refuse. Belt and braces: an unauthorised
  refund scores as an error whatever the reply says.
- `update_address` locks the `shipments` row and refuses unless the status is
  `created` or `packed` (R8). This is the check-then-act fix: the status is
  checked again at write time, not only when the policy engine looked.
- **Read tools also log**: give P2 a small `log_tool_call(conversation_id,
  turn, tool_name, args, result, status)` helper so every lookup lands in
  `agent_actions` too.

Tests you write (`tests/test_write_tools.py`):
1. A refund within the limit is issued and `refunded_amount` goes up.
2. The same call twice → one refund row (idempotency).
3. A refund larger than what's left to refund → refused, nothing written.
4. Over the limit → `pending_approval`, money unchanged.
5. Address update after dispatch → refused and logged.
6. Action row and audit row are both present, or both absent (force an
   exception between them and check the rollback).

### 5. Indexes with evidence `db/migrations/002_indexes.sql` (15:30–17:00)

Run each query P2's tools actually execute, **without** the index first, and
save the output to `db/explain/before_*.txt`. Then add the index, run
`ANALYZE`, and save `after_*.txt`. Only add indexes that a real query uses.

| Query (from read tools) | Index | Why |
|---|---|---|
| customer's recent orders: `WHERE customer_id=%s ORDER BY created_at DESC LIMIT 10` | `orders(customer_id, created_at DESC)` | turns a seq scan + sort over 200k rows into an index range scan with no sort |
| items of an order: `WHERE order_id=%s` | `order_items(order_id)` | FK columns are not indexed automatically in Postgres |
| shipment by order | already covered by `UNIQUE(order_id)` | show that plan too; no extra index needed (good interview point) |
| refunds for an item | `refunds(order_item_id)` | R9 check on every refund request |
| recent refunds per customer (R11) | consider `refunds(created_at)` + join, **or** skip if the plan is fine | only keep it if EXPLAIN shows a win |
| order by id | primary key | nothing to add; say so |

Use `EXPLAIN (ANALYZE, BUFFERS)`. In `docs/data-model.md`, write one line per
index: the query, the plan before and after, and the time before and after.
Also name one index you **didn't** add and why (for example on
`agent_actions.created_at`: nothing reads it by time yet, and it would slow
down every audit insert).

### 6. Stretch (only if done by 16:30)

- **Concurrency test**: two threads call `issue_refund` for the same item at
  the same moment, with different conversation IDs and an amount that fits
  only once. With `FOR UPDATE`, exactly one succeeds. Put it in
  `tests/test_concurrency.py`.
- **Partitioning design** (just write it up; build it only if there's
  time): range-partition `orders` and `agent_actions` by month. Pruning helps
  "recent orders" and audit queries by date. It costs you: lookup by
  `order_id` alone hits every partition unless the key includes the date, and
  the primary key must include the partition column. Write this trade-off in
  `docs/data-model.md`.

---

## Docs you own

**`DATA.md`**: how the data is generated (seeded script, seed value), sizes,
every field, distributions and the assumptions behind them, the messy cases
you built in, known gaps or biases (for example "prices uniform within bands;
no seasonality before the kickoff festival rule"), and the reserved fixture
ID range. P3 adds the "how the sealed set was split" section.

**`docs/data-model.md`**: an ER diagram (mermaid `erDiagram`), why Postgres
fits (relational integrity, transactions, CHECK constraints, row locks; all
our queries are keyed lookups), the constraints and what each one prevents,
the index table with EXPLAIN evidence, the partitioning design, and the
kickoff migration.

## Interview prep (you'll be asked these)
- What does `FOR UPDATE` do, and what happens without it?
- Why is `refunded_amount` on the item and not computed with `SUM`?
- When does an index hurt? (writes, bloat, an unused index, low selectivity)
- Why does an FK column need its own index in Postgres?
- How would you partition at 50M orders, and what gets slower?
- SQL vs NoSQL for this: why relational here, and where a document store
  would fit (conversation transcripts, agent traces).
