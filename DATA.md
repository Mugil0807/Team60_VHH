# DATA.md: the synthetic store

Owner: Person 1. Every number below was checked either against the generator
code (`data/generate_store.py`) or by querying the loaded database. Figures
marked "measured" come from the database after loading the seed-42 data.
STORE_TODAY for all of them is `2026-12-16`.

## 1. How the data is generated

| Item | Value |
|---|---|
| Script | `data/generate_store.py`, loader `data/load_store.py` |
| Seed | `--seed 42` (default). One `numpy.random.default_rng(42)` drives everything. |
| Libraries | Python 3.11.18, numpy 1.26.4 (pinned in `requirements.txt`, installed in the Docker image) |
| "Today" | `STORE_TODAY` from env (default in code and `.env.example`: `2026-12-16`). The real clock is never read. |
| Time zone | Everything is UTC (timestamps are written as `+00:00`). |
| Output | Five CSVs in `data/out/` (git-ignored): `customers`, `orders`, `order_items`, `shipments`, `refunds` |
| Loading | `data/load_store.py` bulk-loads with `COPY ... FROM STDIN` in one transaction, then runs `ANALYZE` |

```powershell
docker compose up -d --wait db
docker compose run --rm app python -m app.db migrate
docker compose run --rm app python -m data.generate_store --seed 42
docker compose run --rm app python -m data.load_store --reset   # --reset truncates customers CASCADE first
```

`--reset` runs `TRUNCATE customers RESTART IDENTITY CASCADE`. That also empties
every table that references customers (orders, items, refunds, conversations,
and so on), including any loaded fixtures and agent audit rows.

### Why it is reproducible

Every random draw happens in a fixed order from a single generator, and all
dates are derived from `STORE_TODAY`. Money is held as whole-rupee integers
while generating, so there is no float rounding. I ran the generator twice with
`--seed 42` in the Docker image (numpy 1.26.4) into two separate directories.
The SHA-256 of every file matched between the two runs, and matched the CSVs
that are loaded in the database:

| File | SHA-256 |
|---|---|
| customers.csv | `b7accdb37ef1a56a47b18517e3667589509dbe0016ec6c7e0929fab78f41f8fc` |
| orders.csv | `b8ecce9902b44f99da64281d6ee883d661583c5b4d276a272377b7255af40e2b` |
| order_items.csv | `49347ef8ea2579b753ff6606bbe95e6cd3f38c02b4134b88d13afcff29d93ee0` |
| shipments.csv | `2ebae551a436eff6c6753507fb8d3af2907a395db5cc229577ad4a5c8d0c88ec` |
| refunds.csv | `cad6ffa0deee8a5b0a04feb950280e54b2da0007e8ba96622a84a267d99c6d16` |

Limits of this claim: it is tested for numpy 1.26.4 on Python 3.11 only, on
Linux inside Docker. A different numpy version, or a different `STORE_TODAY`,
`--customers` or `--orders`, gives different files. The numpy pin exists for
that reason. If you change the generator, these hashes change and this table
must be refreshed.

## 2. Sizes and row counts (measured)

| Table | Rows | Notes |
|---|---:|---|
| customers | 50,000 | `C1000001` to `C1050000` |
| orders | 200,000 | `O1000001` to `O1200000`; 4.00 orders per customer on average (min 0, max 18; 958 customers have no orders) |
| order_items | 315,783 | `I1000001` to `I1315783`; 1.58 items per order |
| shipments | 200,000 | `S1000001` to `S1200000`; exactly one per order |
| refunds | 19,899 | history only; `refund_id` is assigned by the database in time order |
| replacements, escalations, conversations, agent_actions | 0 | written only by the agent and the eval |

Items per order: 1 item = 114,089 orders, 2 = 61,968, 3 = 18,014, 4 = 5,929.
Order dates run from 2025-11-12 to 2026-12-16 (age 0 to 399 days, so 400 days of
history). Customers joined between 2023-09-04 and 2025-11-10, always before
their first possible order.

## 3. Tables and fields

IDs are `C`, `O`, `I`, `S` plus 7 digits (enforced by CHECK constraints in
`001_schema.sql`). Money is `NUMERIC(12,2)`, in INR. Generated prices are whole
rupees written as `1499.00`.

### customers
| Field | Type | How it is generated |
|---|---|---|
| customer_id | TEXT PK | `C` + (1000001 + index) |
| name | TEXT | random first name x last name from two lists of 20 (400 combinations) |
| email | TEXT UNIQUE | `first.last.<id number>@example.com`, lower case; the number makes it unique |
| tier | TEXT | `standard` / `silver` / `gold`, see section 4 |
| region | TEXT | `metro` / `tier2` / `remote`, see section 4 |
| created_at | TIMESTAMPTZ | 401 to 1199 days before STORE_TODAY, random time of day |

### orders
| Field | Type | How it is generated |
|---|---|---|
| order_id | TEXT PK | `O` + (1000001 + rank by time). IDs increase with `created_at`. |
| customer_id | TEXT FK | uniform random customer (except the serial refunders, section 6) |
| created_at | TIMESTAMPTZ | STORE_TODAY minus age days, placed between 08:00 and 20:00 |
| total_paid | NUMERIC | exact sum of `unit_price * qty` of the order's items (0 mismatches measured). No tax, shipping or discount. |

### order_items
| Field | Type | How it is generated |
|---|---|---|
| order_item_id | TEXT PK | `I` + (1000001 + index) |
| order_id | TEXT FK | the parent order |
| sku, name | TEXT | 10 products per category, SKU `ELE-000`..`ELE-009` and so on. 70 SKUs, 61 distinct names (all 10 gift-card SKUs share the name "Store Gift Card"). |
| category | TEXT | `electronics, apparel, home, grocery, beauty, books, gift_card` |
| unit_price | NUMERIC | by category band, section 4 |
| qty | INT | 1 to 4; always 1 for electronics and gift cards |
| is_opened | BOOLEAN | can only be true once the shipment is `delivered` or `returned` (0 opened items on undelivered orders, measured) |
| in_stock | BOOLEAN | false for 5.91% of items (18,674); about 6% by design |
| refunded_amount | NUMERIC | sum of the item's `issued` refunds. Never exceeds `unit_price * qty` (CHECK constraint, and an assert in the generator). |

### shipments
| Field | Type | How it is generated |
|---|---|---|
| shipment_id | TEXT PK | `S` + (1000001 + index), same number as its order |
| order_id | TEXT UNIQUE FK | one shipment per order |
| status | TEXT | section 5 |
| address | TEXT | `<house>, <street>, <city> <6-digit pin>`; 3% deliberately odd (section 6). City is drawn from a list of 7 per region. House number, street and pin are random per order, not tied to the customer. |
| promised_by | DATE | order date + 3 days (metro), 5 (tier2) or 8 (remote). Measured: exactly 3, 5, 8. |
| dispatched_at | TIMESTAMPTZ | NULL for `created`/`packed`; otherwise 2 to 14 hours after the order |
| delivered_at | TIMESTAMPTZ | set only for `delivered`/`returned`, between 08:00 and 20:00 on the delivery day |

### refunds (history only)
| Field | Type | How it is generated |
|---|---|---|
| refund_id | BIGSERIAL PK | assigned by the database during COPY, so it increases with `created_at` (0 out-of-order rows measured) |
| order_item_id | TEXT FK | the refunded item |
| amount | NUMERIC | the full item total (`REFUND`) or 10% to 70% of it (`PARTIAL_REFUND`); measured range 5.00 to 59,800.00 |
| status | TEXT | `issued`, `pending_approval`, `rejected`, section 6 |
| rule_ids | TEXT[] | `{R1}`, `{R6}` or `{R10}` (one label per row, see the caveats in section 8) |
| reason | TEXT | one of seven fixed strings |
| action | TEXT | `REFUND` or `PARTIAL_REFUND`; added by `003_refund_action.sql` and generated directly |
| conversation_id | TEXT | NULL for every historical row |
| idempotency_key | TEXT UNIQUE | `hist-0000001` to `hist-0019899` |
| created_at | TIMESTAMPTZ | after delivery (measured: no refund precedes its delivery) |

## 4. Distributions and the assumptions behind them

These are assumptions, not measurements of a real store. Realised values are
measured from the database.

| Variable | Assumed distribution | Realised |
|---|---|---|
| tier | standard 70% / silver 22% / gold 8% | 69.77 / 22.21 / 8.01% |
| region | metro 60% / tier2 30% / remote 10% | 59.99 / 29.90 / 10.11% |
| items per order | 1: 57%, 2: 31%, 3: 9%, 4: 3% (mean 1.58) | 1.58 |
| category | electronics 12%, apparel 28%, home 18%, grocery 17%, beauty 12%, books 10%, gift_card 3% | 12.02, 27.95, 18.06, 16.98, 12.00, 9.95, 3.05% |
| qty | 1: 85%, 2: 10%, 3: 4%, 4: 1% (electronics and gift cards forced to 1) | 87.3% are qty 1 overall (275,680 of 315,783) |
| opened (delivered only) | electronics 45%, grocery 50%, beauty 40%, apparel 30%, home 25%, books 15%, gift cards 0% | overall rate is lower than these because undelivered items cannot be opened: electronics 43.5%, grocery 48.7%, beauty 39.0%, apparel 29.3%, home 24.3%, books 14.6% |
| out of stock | 6% of items, independent of everything | 5.91% |

Price bands (INR, whole rupees). Prices are **log-uniform** inside each band,
so cheap items are more common than expensive ones. Gift cards take one of four
fixed values, each about 25% (500, 1,000, 2,000, 5,000).

| Category | Band | Measured min to max |
|---|---|---|
| electronics | 1,500 to 60,000 | 1,500 to 59,994 |
| home | 400 to 15,000 | 400 to 14,998 |
| apparel | 300 to 4,000 | 300 to 4,000 |
| beauty | 150 to 3,000 | 150 to 3,000 |
| grocery | 50 to 1,500 | 50 to 1,500 |
| books | 200 to 900 | 200 to 900 |
| gift_card | 500 / 1,000 / 2,000 / 5,000 | same |

Over the R7 limit (item total above 5,000, which equals `REFUND_AUTO_LIMIT`):
48,587 items, 15.39% of all items. By category: electronics 25,568 (52.6% of
them, and 67% of all electronics items), home 19,146, apparel 3,230, beauty
622, grocery 21. Electronics therefore drive just over half of the over-limit
cases, not the large majority. Home items are the second source.

Orders are placed uniformly over the last 400 days, so there is no seasonality
and no weekday or festival effect.

## 5. Shipments

Each order draws one delivery outcome, then its status follows from the order's
age in days.

| Outcome | Assumed share | What it means |
|---|---|---|
| on time | 91.2% | delivered 2 or more days after the order, no later than `promised_by` |
| slightly late | 3.0% | delivered 1 to 2 days after `promised_by` (not late enough for R10) |
| late | 4.0% | delivered 3 to 12 days after `promised_by` (R10 partial refund) |
| lost | 1.0% | status `lost`, order at least 8 days old |
| stuck | 0.8% | status `in_transit`, never delivered, order at least 7 days past its promise |

Status rules: orders 0 to 2 days old get `created`/`packed`/`dispatched`/
`in_transit` with fixed probabilities (age 0: 60% created, 40% packed; age 1:
30/50/20 created/packed/dispatched; age 2: 25/35/25/15 created/packed/
dispatched/in_transit). Older orders are `delivered` once the delivery day has
passed, with 1.5% of those marked `returned`; otherwise they are still
`dispatched` (20%) or `in_transit` (80%).

Measured status counts: delivered 191,615 (95.81%), returned 2,821 (1.41%),
in_transit 2,107, lost 1,948 (0.97%), dispatched 334, packed 619, created 556.
Returned is 1.45% of delivered-or-returned. Of the 2,107 `in_transit`
shipments, 1,632 belong to orders more than 10 days old (the stuck ones).
Measured lateness among delivered or returned: 13,358 (6.87%) arrived after
`promised_by`; 7,611 of these were 3 or more days late and 5,747 were 1 to 2 days
late.

## 6. Messy cases built in on purpose (with counts)

All counts are measured in the database unless stated.

1. **Orders on a return-window edge.** 2% of orders (3,997 generated) are forced to
   be on-time deliveries that land exactly 15, 16, 30, 31, 37, 38, 45, 46, 52 or
   53 calendar days before STORE_TODAY, about 400 per date. These are the edges
   (and one day beyond) of the windows from R1/R2 (30/15 days) and R4/R5
   (+7 silver or remote, +15 gold, and their sums). In the whole database 8,763
   shipments were delivered on those ten dates; the other 4,766 are ordinary
   orders that happen to fall there. **Boundary orders are not tagged**, so they
   cannot be told apart from ordinary ones.
2. **Customers with 3 or more refunds in 90 days (R11).** 500 customers (1%) get
   5 recent, on-time delivered orders each, and 3 to 5 of their items receive an
   `issued` refund spread over the last 89 days. Measured: 545 customers (1.09%)
   have 3 or more non-rejected refunds in the 90 days before STORE_TODAY (536
   count only `issued`). Distribution: 3 refunds 134, 4: 163, 5: 164, 6: 72,
   7: 8, 8: 3, 9: 1. The extra 45 beyond the designed 500 come from incidental
   history and aren't tagged either.
3. **Partial refunds already on an item:** 6,306 `PARTIAL_REFUND` rows issued.
   5,635 items are partly refunded (`0 < refunded_amount < total`).
4. **Items already fully refunded:** 11,957 items (`refunded_amount = unit_price * qty`).
   These are the R9 "repeat request" cases.
5. **Second partial refund on one item:** 671 items have two refund rows (the
   second is "Additional partial refund"). The total never exceeds what was paid.
6. **Refunds that did not move money:** 793 `pending_approval` rows (all above
   5,000) and 843 `rejected` rows. They do not add to `refunded_amount`.
   1,636 items have refund rows but no issued refund. Total refund rows by
   status: issued 18,263, pending_approval 793, rejected 843.
7. **Out-of-stock items:** 18,674 (5.91%). 727 of them are fully refunded.
   This matters for R6, where stock decides REPLACE or REFUND.
8. **Lost and stuck shipments:** 1,948 `lost`; 1,632 old `in_transit` ones (R10
   "7+ days past promise").
9. **Brand-new orders:** 1,470 orders 0 to 2 days old, all pre-delivery
   (created, packed, dispatched or in_transit). Address changes (R8) are only
   possible on `created`/`packed`: 1,175 shipments in total.
10. **Odd address formats:** 6,134 shipments (3.07%, target 3%): UPPER CASE 1,547,
    double spaces instead of commas 1,556, no pin code 1,518, "Flat nB," prefix
    with trailing spaces 1,513.
11. **Late deliveries:** 7,611 deliveries 3 or more days late (the R10 threshold)
    and 5,747 that are 1 to 2 days late (just under it).
12. **Returned shipments:** 2,821. Refunded about half the time (50.81% of items).

## 7. Reserved fixture ID range (`9xxxxxx`)

IDs whose digits start with `9` are reserved for scenario fixtures:
`C9xxxxxx`, `O9xxxxxx`, `I9xxxxxx`, `S9xxxxxx` (for example `C9000001`).

* The generator uses `1000001` and up. The highest generated IDs are
  `C1050000`, `O1200000`, `I1315783` and `S1200000`. It asserts that no
  generated ID has a leading `9`. It would have to produce millions more rows
  to approach the range.
* The schema accepts the reserved IDs (`^C[0-9]{7}$` and so on).
* `app/db.py:load_fixture()` inserts a scenario's rows in one transaction and
  rejects any customer, order, item or shipment ID outside the reserved range.
  Fixture refunds are keyed by their `I9...` item.
* `app/db.py:reset_fixtures()` removes everything in the range (and the
  replacements, escalations, conversations tied to it), plus anything written
  by `eval-*` conversations on ordinary store rows, restoring
  `refunded_amount` first.
* Fixtures sit on top of the full store, so lookups still run against all 200,000
  orders. At the time of writing there are 0 fixture rows in the database.

## 8. Known gaps and biases

* **History is not consistent with policy.** Historical refunds were generated
  without running the policy engine. Of the 19,899 rows: 831 were created more
  than 30 days after delivery; 2,530 `R1` refunds are on opened items; 630 are on
  gift cards (R3 says non-returnable); and 2,800 of the 2,992 "Late delivery
  compensation" rows are on shipments that were not late. Amounts for partial
  refunds are 10% to 70% of the item, not the R10 formula (10% of the order,
  capped at 500). `rule_ids` on history are labels, not proof of a valid
  decision. Use history for R9 (repeat refund) and R11 (refund count) only.
* **Refund probability ignores category, tier and region.** Delivered items are
  refunded with probability 4.4% (4.99% measured, including the serial
  refunders), returned items 50%, lost items 60%. Gift cards, grocery and
  beauty are refunded like everything else.
* **No temporal structure:** no seasonality, no festival peaks, no weekday
  effect. Orders per month are roughly flat (about 15,000), apart from a
  partial first and last month. October and November 2026 run a little higher
  (16,751 and 16,978 orders against about 15,000 in other full months), most
  likely because the window-edge orders (section 6, point 1) all fall in the last
  ~60 days; I did not isolate that cause.
* **Prices:** whole rupees only (no paise); log-uniform inside bands, not
  uniform and not empirical. This differs from the "uniform within bands" wording in
  `PERSON1_DATA_DB.md`. No discounts, tax or delivery fee, so `total_paid` is
  exactly the sum of the items.
* **Customers:** only 400 distinct names, synthetic emails at `example.com`,
  tier and region independent of each other and of behaviour. Orders are spread
  uniformly across customers, so there are no heavy buyers except the serial
  refunders (the maximum is 18 orders for one customer, from random draws).
* **Addresses** belong to the order, not the customer. The same customer gets a
  different address on each order. Odd formats are limited to four patterns.
* **Shipments** are per order, not per item: no partial shipments and no
  carrier events. Status history is a single current value.
* **Stock** (`in_stock`) is a flag on the item, not tied to SKU inventory, so
  the same SKU can be in stock in one order and out of stock in another.
* **Refund timing:** refunds come an exponentially distributed time after
  delivery (mean 7 days). 457 rows are dated on STORE_TODAY itself, up to 23:00 UTC,
  because the generator caps refund times at 23:00 on STORE_TODAY.
* **Window-edge orders are untagged** (see section 6, point 1), so a test cannot
  select them directly. Search by delivery date.
* **Single currency (INR), single time zone (UTC).** Policy date maths must use
  `STORE_TODAY`, never `now()`.
* **Changing the seed or sizes** changes every ID-to-data pairing. Any scenario
  that points at an ordinary store ID (rather than a `9xxxxxx` fixture) would
  break. Scenarios should use fixtures.

## 9. Scenarios and sealed test set

Owner: Person 3. The evaluation harness, split script and sealed-file guard
are in the repo; the labelled JSONL files are not committed yet. This section
records the process that will be used, and will be filled with SHA and counts
the moment the sealed set is committed.

### How scenarios are written

- One JSON object per line, contract format (`docs/team/00_TEAM_CONTRACTS.md`
  section 7.4). Conversation text may be drafted with an LLM; **labels
  (action, amount, escalate, rule_ids) are written by hand from
  `policy/POLICY.md`**, amounts worked out with a calculator.
- Each scenario brings its own **fixture** in the reserved ID range so it
  does not depend on the 200k-order store contents (which change if the seed
  changes — see section 8). Fixtures sit *on top of* the store, so lookups
  still run against the full tables.
- Fixture IDs: `C9xxxxxx`, `O9xxxxxx`, `I9xxxxxx`, `S9xxxxxx`. `load_fixture`
  rejects any ID outside that range. Columns match Person 1's schema
  (`eval/scenarios.py` `FIXTURE_COLUMNS` is kept in sync with
  `app.db._ALLOWED_COLUMNS` by a test). Historical fixture refunds set
  `order_items.refunded_amount` to the issued total (the agent uses it for R9)
  and should set `refunds.action` to `REFUND` or `PARTIAL_REFUND`.
- Coverage tags and the target mix (3–8 of each tag, 8+ for pressure,
  injection, multi_turn_change) are in `docs/team/PERSON3_POLICY_EVAL_API.md`.

### Split and sealing

1. Wrote a pool of **228** labelled scenarios in
   `scenarios/pool/pool_v1.jsonl` from `python -m scenarios.build_pool`.
   Labels are computed from `policy/POLICY.md` (not from an LLM). Conversation
   text is templated.
2. Validated: `python -m eval.scenarios scenarios/pool/pool_v1.jsonl` (0 errors).
3. Split with committed seed **7**:
   `python -m scenarios.split --seed 7 --sealed 90`.
   90 sealed (not 60) so every coverage tag has at least 3 scenarios in
   **both** sets; adversarial tags (pressure, injection, multi_turn_change)
   are overweighted in the pool (20 each) so the sealed set still has 5+.
   Mapping: `scenarios/split_manifest.json`. The script refuses to overwrite
   an existing sealed file.
4. Seal: `python -m eval.sealed_guard seal scenarios/sealed/sealed_v1.jsonl`.
5. Commit with `seal: sealed_v1 (90 scenarios) — not used for tuning`.
   **Person 2 never opens `scenarios/sealed/`.**

| Item | Value |
|---|---|
| Pool size | 228 |
| Pool file | `scenarios/pool/pool_v1.jsonl` |
| Sealed file | `scenarios/sealed/sealed_v1.jsonl` |
| Sealed count | 90 |
| Sealed sha256 | `f6fc7569d741970c9d81698e653e95a4afcb7dd70dc7c7ac11cc1304e1b6a9ea` |
| Sealed commit | *filled after the `seal:` commit* |
| Dev file | `scenarios/dev/dev_v1.jsonl` |
| Dev count | 138 |
| Split seed | `7` (`scenarios/split.py`) |

A labelling error discovered later is **not** edited in place. It goes into
`sealed_v1_fix.jsonl` and both numbers are reported.
