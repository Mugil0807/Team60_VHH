# Data model

> Work in progress (Person 1). This file currently holds the index evidence. ER diagram,
> constraints, partitioning design and the kickoff migration still to be added.

## Indexes (migration `004_indexes.sql`)

Measured on the seeded store (200,000 orders, 315,783 order items, 19,899 refunds) with
`EXPLAIN (ANALYZE, BUFFERS)`. Plans are in `db/explain/before_<query>.txt` and
`after_<query>.txt`. "Before" was taken with no secondary indexes. Times are single runs on
a dev laptop, so read them as orders of magnitude. The queries are those in contract 7.2.

| Index | Query it serves | Plan before | Plan after | Time before | Time after |
|---|---|---|---|---|---|
| `orders(customer_id, created_at DESC)` | `find_orders`: `WHERE customer_id=%s ORDER BY created_at DESC LIMIT 10` | Parallel seq scan over 200k rows, then sort | Bitmap index scan on this index, then a sort of that customer's rows only | 18.8 ms | 1.0 ms |
| `order_items(order_id)` | `get_order` items: `WHERE order_id=%s` (FK columns are not indexed automatically in Postgres) | Parallel seq scan over 316k rows | Index scan | 29.3 ms | 0.7 ms |
| `refunds(order_item_id)` | `get_refunds`: R9 check on every refund request | Seq scan | Index scan | 6.1 ms | 0.46 ms |

The same three indexes also fix the R11 query (`count_recent_refunds`: refunds joined to
items and orders for one customer, last 90 days). It went from seq scans plus a hash join
(85.4 ms) to an index nested loop (3.5 ms, about 0.4-0.9 ms when warm).

`find_orders` still sorts after the index. The planner expects about 5 orders per customer
and picked a bitmap scan plus a small sort over an ordered index scan. With a handful of
rows the sort costs nothing, so we left it.

### Already covered, nothing added

- **Shipment by order** (`get_shipment`): the `UNIQUE(order_id)` constraint on `shipments`
  already creates an index. The plan is an index scan before and after (0.1 ms warm).
- **Order by id** (`get_order`): the primary key. Index scan before and after.

### Considered and not added

- **`refunds(created_at)` for R11.** Tested in a rolled-back transaction
  (`db/explain/candidate_refunds_created_at.txt`). The planner did not use it, because the
  join through `orders(customer_id, ...)` is already selective. It would only add write cost
  to every refund insert.
- **`agent_actions(created_at)`.** Nothing reads the audit table by time yet, and the index
  would slow down every audit insert, which happens on every tool call.

### When an index hurts

Every index adds work to each insert and update on its table and takes disk and cache space.
An index no query uses is pure cost. A low-selectivity column (a boolean or a status with a
few values) gives the planner little reason to prefer it over a seq scan.
