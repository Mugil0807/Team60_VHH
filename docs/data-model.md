# Data model

For a new engineer. Everything here exists in the repo unless it sits under a heading marked **Design only**. Sources: `db/migrations/001_schema.sql`, `003_refund_action.sql`, `004_indexes.sql`, `db/explain/*.txt`, `app/tools/write_tools.py`, and `DATA.md` for how the data is generated.

Related: `docs/architecture.md` (the LLM reads and writes text, code decides, the database enforces) and `DATA.md` (sizes and distributions).

## 1. Tables

```mermaid
erDiagram
    customers ||--o{ orders : places
    customers ||--o{ conversations : has
    orders ||--|{ order_items : contains
    orders ||--|| shipments : "shipped as"
    orders ||--o{ escalations : "may be about"
    order_items ||--o{ refunds : "refunded by"
    order_items ||--o{ replacements : "replaced by"

    customers {
        text customer_id PK "C + 7 digits"
        text name
        text email UK
        text tier "standard, silver, gold"
        text region "metro, tier2, remote"
        timestamptz created_at
    }
    orders {
        text order_id PK "O + 7 digits"
        text customer_id FK
        timestamptz created_at
        numeric total_paid "NUMERIC(12,2)"
    }
    order_items {
        text order_item_id PK "I + 7 digits"
        text order_id FK
        text sku
        text name
        text category
        numeric unit_price "NUMERIC(12,2)"
        int qty
        boolean is_opened
        boolean in_stock
        numeric refunded_amount "running total of issued refunds"
    }
    shipments {
        text shipment_id PK "S + 7 digits"
        text order_id FK, UK
        text status
        text address
        date promised_by
        timestamptz dispatched_at
        timestamptz delivered_at
    }
    refunds {
        bigserial refund_id PK
        text order_item_id FK
        numeric amount
        text status "issued, pending_approval, rejected"
        text action "REFUND, PARTIAL_REFUND (003)"
        text_array rule_ids
        text reason
        text conversation_id "NULL for generated history"
        text idempotency_key UK
        timestamptz created_at
    }
    replacements {
        bigserial replacement_id PK
        text order_item_id FK
        text_array rule_ids
        text reason
        text conversation_id
        text idempotency_key UK
        timestamptz created_at
    }
    escalations {
        bigserial escalation_id PK
        text conversation_id
        text order_id FK "nullable"
        text reason
        text_array rule_ids
        text status "open, resolved"
        text idempotency_key UK
        timestamptz created_at
    }
    conversations {
        text conversation_id PK
        text customer_id FK
        jsonb turns "customer messages"
        jsonb state "executed actions, multi-turn"
        timestamptz updated_at
    }
    agent_actions {
        bigserial action_id PK
        text conversation_id "not an FK"
        int turn
        text tool_name
        jsonb args
        jsonb result
        text status "ok, refused, error"
        jsonb decision
        text_array rule_ids
        timestamptz created_at
    }
```

`agent_actions` has no relationship line on purpose: `conversation_id` is plain text, not a foreign key, so an audit row is never blocked by (or deleted with) the conversation it describes. The same goes for `conversation_id` on `refunds`, `replacements` and `escalations`.

Row counts on the seeded store: 50,000 customers, 200,000 orders, 315,783 order items, 200,000 shipments, 19,899 historical refunds (see `DATA.md` section 2).

## 2. Why PostgreSQL

Every agent query is a keyed lookup on a small slice of rows: orders for one customer, items of one order, the shipment of one order, refunds of one item. Nothing scans or aggregates the whole store. Beyond that, the agent moves money, so we need guarantees a document store gives up or makes you rebuild by hand.

| Need | What Postgres gives us | Where it is used |
|---|---|---|
| Keyed lookups at 200k orders | B-tree indexes, planner chooses between seq scan and index (section 4) | all read tools |
| Atomic multi-row writes | One transaction covers the refund row, the `refunded_amount` update and the `agent_actions` audit row. All commit or none do. | `app/tools/write_tools.py`, `transaction()` in `app/db.py` |
| Bad data refused by the database, not by code | `CHECK`, `UNIQUE`, `NOT NULL`, foreign keys (section 3) | schema |
| Two requests at once on the same item | Row lock: `SELECT ... FOR UPDATE` on the `order_items` row before reading `refunded_amount` (`write_tools.py`, in `issue_refund` and the replacement tool). The second request waits, then sees the first one's update. Without the lock both could read the same balance and both pass the "does it fit" check. | refunds, replacements |
| Retried requests do not double-act | `UNIQUE(idempotency_key)` plus `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING` | refunds, replacements, escalations |
| Money that adds up | `NUMERIC(12,2)`, never float | all amounts |

Relational integrity matters most here. Items belong to orders, refunds belong to items, and the R9 and R11 rules are joins across those.

### Where a document store would fit

Two things in this system are document-shaped, and today they live in `JSONB` columns:

- **Conversation transcripts** (`conversations.turns`, `conversations.state`). Free-form, written and read as a whole per conversation, never joined to anything except by `conversation_id`.
- **Agent traces** (`agent_actions.args`, `result`, `decision`). The shape differs per tool and changes whenever a tool changes. We write them and only read them back for audit.

At our size `JSONB` is the right answer: one database, one backup, and a transcript can be written in the same transaction as the refund. If volume or retention grew (say every LLM call stored with full prompts, months of history, search over transcript text), a document store or object storage would be the natural home for those two, keyed by `conversation_id`. The relational tables would keep only the ids and the money. This is a judgement about the future, not something built.

## 3. Constraints and what each one prevents

| Table | Constraint | What bad data it stops |
|---|---|---|
| all store tables | `PRIMARY KEY` with a format `CHECK` (`customer_id ~ '^C[0-9]{7}$'`, same for `O`, `I`, `S`) | duplicate ids, and ids from the wrong table or a malformed id typed by a model |
| `customers` | `email UNIQUE NOT NULL` | two accounts on one email |
| `customers` | `tier IN (standard, silver, gold)`, `region IN (metro, tier2, remote)` | a tier or region the policy engine has no rule for |
| `customers` | `length(name) > 0` | blank names |
| `orders` | `customer_id REFERENCES customers` | an order that belongs to nobody |
| `orders` | `total_paid >= 0` | negative totals |
| `order_items` | `order_id REFERENCES orders` | items with no order |
| `order_items` | `category IN (...7 values...)` | a category the policy has no window for (the return windows depend on it) |
| `order_items` | `unit_price > 0`, `qty > 0` | free or negative items, which would make every refund maths wrong |
| `order_items` | `refund_not_above_paid`: `0 <= refunded_amount <= unit_price * qty` | **a refund beyond what was paid.** This is the last line of defence against double refunds: even if the code has a bug, the `UPDATE` fails and the transaction rolls back. |
| `shipments` | `order_id UNIQUE NOT NULL REFERENCES orders` | two shipments for one order, which would make "delivered date" ambiguous. The unique constraint also creates the lookup index. |
| `shipments` | `status IN (created, packed, dispatched, in_transit, delivered, lost, returned)` | unknown statuses |
| `shipments` | `delivered_has_date`: status is delivered/returned if and only if `delivered_at` is set | a "delivered" shipment with no date (the return window cannot be computed) or a date on an undelivered one |
| `shipments` | `dispatched_has_date`: any status past `packed` has `dispatched_at` | a shipment in transit that was never dispatched |
| `shipments` | `address` non-empty | blank addresses |
| `refunds` | `amount > 0`, `status IN (issued, pending_approval, rejected)` | zero or negative refunds, unknown states |
| `refunds` | `refunds_action_check`: `action IN (REFUND, PARTIAL_REFUND)` (added in 003) | an action name outside the decision contract |
| `refunds` | `idempotency_key UNIQUE NOT NULL` | a retried request creating a second refund row |
| `refunds`, `replacements` | `order_item_id REFERENCES order_items` | refunds for items that do not exist |
| `replacements`, `escalations` | `idempotency_key UNIQUE NOT NULL` | same as refunds |
| `escalations` | `order_id` nullable foreign key, `status IN (open, resolved)` | dangling order ids. NULL is allowed because the agent can escalate before an order is identified. |
| `conversations` | `customer_id REFERENCES customers` | a conversation for a customer that does not exist |
| `agent_actions` | `status IN (ok, refused, error)`, `turn >= 0` | unknown outcomes, negative turn numbers |
| array/JSON columns | `rule_ids TEXT[] NOT NULL DEFAULT '{}'`, `args JSONB NOT NULL DEFAULT '{}'` | NULL rule lists that the code would have to special-case |

**What is not enforced by the database.** `refunded_amount` equalling the sum of the item's `issued` refunds is kept true by the write tool (it updates both in one transaction under the row lock), not by a constraint. Likewise `orders.total_paid` equalling the sum of its items was checked in the generator (0 mismatches, `DATA.md`), but nothing stops a later bad write. Either could be moved into the database with a trigger; we chose to keep the logic in one place that is covered by tests.

## 4. Indexes (migration `004_indexes.sql`)

Measured on the seeded store (200,000 orders, 315,783 order items, 19,899 refunds) with `EXPLAIN (ANALYZE, BUFFERS)`. Plans are in `db/explain/before_<query>.txt` and `after_<query>.txt`. "Before" was taken with no secondary indexes. Times are single runs on a dev laptop (the "Execution Time" line of each plan), so read them as orders of magnitude. The queries are those in contract 7.2.

| Index | Query it serves | Plan before | Plan after | Time before | Time after |
|---|---|---|---|---|---|
| `orders(customer_id, created_at DESC)` | `find_orders`: `WHERE customer_id=%s ORDER BY created_at DESC LIMIT 10` | Parallel seq scan over 200k rows (about 100k per worker), then sort | Bitmap index scan on this index, then a sort of that customer's rows only | 18.8 ms | 1.0 ms |
| `order_items(order_id)` | `get_order` items: `WHERE order_id=%s`. Postgres does not index foreign key columns automatically. | Parallel seq scan over 316k rows | Index scan | 29.3 ms | 0.7 ms |
| `refunds(order_item_id)` | `get_refunds`: R9 check on every refund request | Seq scan, 19,898 rows filtered out | Index scan | 6.1 ms | 0.46 ms |

The same three indexes also fix the R11 query (`count_recent_refunds`: refunds joined to items and orders for one customer, last 90 days). It went from parallel seq scans plus a hash join (85.4 ms, 31k buffers) to an index nested loop (3.5 ms, 80 buffers). The 3.5 ms run had a cold cache; the candidate run below shows about 0.5 ms warm.

`find_orders` still sorts after the index. The planner expects about 5 orders per customer and picked a bitmap scan plus a small sort over an ordered index scan. With a handful of rows the sort costs nothing, so we left it.

### Already covered, nothing added

- **Shipment by order** (`get_shipment`): the `UNIQUE(order_id)` constraint on `shipments` already creates an index. The plan is an index scan before and after (1.5 ms cold, 0.1 ms warm).
- **Order by id** (`get_order`): the primary key. Index scan before and after (0.1 ms).

### The index we deliberately did not add

**`refunds(created_at)` for R11.** The candidate was created in a rolled-back transaction and the query re-planned (`db/explain/candidate_refunds_created_at.txt`). The planner did not use it: the plan is the same as with the three kept indexes, because the join starting at `orders(customer_id, ...)` already narrows the work to about 13 refund lookups, and the date is applied as a filter on those. The 0.5 ms in that file versus 3.5 ms in `after_count_recent_refunds.txt` is cache warmth, not the index. It would only add write cost to every refund insert.

Also not added: **`agent_actions(created_at)`**. Nothing reads the audit table by time yet, and the index would slow down every audit insert, which happens on every tool call. (See section 6 for when this changes.)

### When an index hurts

Every index adds work to each insert and update on its table and takes disk and cache space. An index no query uses is pure cost. A low-selectivity column (a boolean or a status with a few values) gives the planner little reason to prefer it over a seq scan.

## 5. Migration history

| File | What it did | Why it is evidence the schema can change without a rewrite |
|---|---|---|
| `001_schema.sql` | Creates all nine tables and constraints in one transaction. Deliberately has no secondary indexes. | The starting point. |
| `002` | **Does not exist.** The contract planned `002_indexes.sql`, but indexes waited for EXPLAIN evidence and landed as `004`. The old comment at the bottom of `001` still names `002_indexes.sql`. Migrations run in filename order, so the gap is harmless. | Numbers are an ordering, not a promise. |
| `003_refund_action.sql` | A team request after kickoff: refunds must record which decision action produced them. `ALTER TABLE refunds ADD COLUMN action TEXT NOT NULL DEFAULT 'REFUND'` with a named `CHECK`, then an `UPDATE ... FROM order_items` backfill: `REFUND` when `amount = unit_price * qty`, otherwise `PARTIAL_REFUND`. | A new `NOT NULL` column with a check was added to a table that already held 19,899 rows. The `DEFAULT` let the `ALTER` succeed, the backfill corrected the partial rows, and no data was reloaded. |
| `004_indexes.sql` | Three `CREATE INDEX IF NOT EXISTS` statements, then `ANALYZE`. | Pure additions justified by plans in `db/explain`, safe to re-run. |

Each file is wrapped in a transaction where it changes data or structure (`BEGIN`/`COMMIT` in 001 and 003), so a failure leaves nothing half applied. `004` has no explicit transaction because each `CREATE INDEX IF NOT EXISTS` is a single statement. On a large live table you would use `CREATE INDEX CONCURRENTLY`, which cannot run inside a transaction block; at 200k rows the plain form is instant.

## 6. Design only: partitioning for 50M orders

Nothing in this section exists in the repo. It is the plan we would follow if `orders` grew from 200k to 50M rows (250 times), with `agent_actions` growing in step.

### Scheme

Range partition `orders` and `agent_actions` by month on `created_at` (`PARTITION BY RANGE (created_at)`), one partition per month, created ahead of time by a scheduled job. Child tables follow their parent: `order_items`, `shipments` and `refunds` stay unpartitioned at first, and only move to monthly partitions too if they become too large to index.

### Required schema changes

Postgres needs every unique constraint on a partitioned table to include the partition column. That has real consequences for our schema:

- `orders` primary key changes from `(order_id)` to `(order_id, created_at)`.
- `agent_actions` primary key changes from `(action_id)` to `(action_id, created_at)`. `action_id` stays a `BIGSERIAL`, so it is still unique in practice, but the database can no longer guarantee it.
- **Foreign keys into `orders` break.** `order_items.order_id`, `shipments.order_id` and `escalations.order_id` reference `orders(order_id)`, and `order_id` alone is no longer unique. Options: add `order_created_at` to each child table and use a composite foreign key (more columns, and the application must pass it), or drop the foreign keys and rely on the application (we lose the "item with no order" guarantee from section 3). Our recommendation is the composite key for `order_items` and `shipments`.
- `shipments.order_id UNIQUE` cannot stay as it is. It would become `UNIQUE (order_id, order_created_at)` on a partitioned `shipments`, or stay as is if `shipments` is not partitioned and its foreign key is composite.
- The index `orders(customer_id, created_at DESC)` becomes a partitioned index: one copy per month, created automatically on each partition.

### What gets faster

- **Recent orders and date-bounded queries.** `WHERE created_at >= ...` prunes to the partitions that can match. R11 ("refunds in the last 90 days") would touch about 3 months of orders instead of the whole table, and each partition's index is small enough to stay in cache.
- **Audit by date** ("what did the agent do on 14 March"). Prunes to one `agent_actions` partition. This is also the moment `agent_actions(created_at)` stops being useless, though with partitioning the partition bound already does that job without a per-row index.
- **Maintenance.** `VACUUM`, `ANALYZE` and index builds work on one month at a time. Autovacuum no longer has one 50M-row table to chew through.
- **Retention.** Dropping or detaching a month is a metadata operation, not a 4M-row `DELETE` followed by vacuum.

### What gets slower

- **Lookup by `order_id` alone hits every partition.** `get_order` today is one index probe on `orders_pkey` (0.1 ms). With monthly partitions and no date in the query, the planner cannot prune, so it probes one index per partition: 36 probes for three years. Each probe is cheap, but the planning time also grows with partition count. Mitigations: pass the order date when the caller has it (the order id could embed the month, which would mean changing the id format and its `CHECK`), or add a small unpartitioned lookup table `order_locator(order_id PRIMARY KEY, created_at)` that maps an id to its month.
- **`find_orders` for a customer** with no date bound probes every partition's `(customer_id, created_at DESC)` index. Postgres can do this with a `Merge Append` that stops after 10 rows, so it should stay fast, but it is no better than today. Adding a "last N months" bound would help.
- **Writes and plans.** Inserts route through the partition key, which is a small extra cost. Queries that cannot prune pay planning time per partition.
- **Operations.** Someone has to create next month's partition before it is needed. A missed one means inserts fail (or land in a default partition that then needs splitting).
- **Cross-partition uniqueness.** As above, `order_id` is no longer unique by itself in the database's eyes.

### Archiving old partitions

1. A job creates partitions three months ahead.
2. When a month passes the retention window (for example 24 months, which must exceed the longest return window in policy plus the audit period), run `ALTER TABLE orders DETACH PARTITION orders_2024_03 CONCURRENTLY`.
3. The detached table is now a normal table. Export it (`COPY ... TO` or `pg_dump -t`) to object storage in a compressed columnar or CSV form, verify the row count and checksum, then `DROP TABLE`.
4. `agent_actions` months follow the same path, and are the first to go because they are only needed for audit. Their JSON payloads (section 2) are the natural content to move to a document store or object storage.
5. `refunds` and `replacements` reference `order_items`, and `escalations` references `orders`. A foreign key blocks dropping a parent row that still has children, so the old month's `order_items`, `shipments`, refunds and escalations must be archived in the same step (or the foreign keys relaxed). Archiving refunds also drops them from the R9 and R11 checks, which is fine only while the retention window is longer than the 90-day R11 lookback.

## 7. What a new engineer should remember

- The database is the last line of defence, not the first. The policy engine decides, then the write tool takes a row lock, then the `CHECK` constraints catch whatever slipped through.
- Money is `Decimal` in Python and `NUMERIC(12,2)` in Postgres. Never float.
- Add an index only after an `EXPLAIN` shows a query needs it, and keep the plan in `db/explain`.
- Fixture rows use the `9xxxxxx` id range (`DATA.md` section 7) so they never collide with generated data.

## Concurrency

`tests/test_concurrency.py` fires two `issue_refund` calls (`eval-c1`, `eval-c2`) for the full price of one item at the same instant (`threading.Barrier`). With `SELECT ... FOR UPDATE` the second call waits, sees the new `refunded_amount`, and is refused cleanly: exactly one refund is issued, `refunded_amount` equals the price, and both attempts are in `agent_actions` (5/5 runs stable in Docker).
With `FOR UPDATE` removed, both calls read "1000 left" and both insert a refund; the `refund_not_above...` CHECK on `order_items` then rejects the second `UPDATE`, so no money is over-refunded, but the loser comes back as `status='error'` instead of `refused` and the test fails 5/5.
So the row lock gives the correct, auditable outcome (a refusal with a reason), and the CHECK constraint is the independent backstop that still protects the money if the lock is ever lost.
