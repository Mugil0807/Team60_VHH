# Track C: Team Contracts (read this first, all 3 people)

This is the shared source of truth. Each person also has their own brief
(`PERSON1_DATA_DB.md`, `PERSON2_AGENT.md`, `PERSON3_POLICY_EVAL_API.md`), but
anything that crosses a boundary between two people is defined **here**. If you
need to change something in this file, tell the other two before you push.

> Rule reminder: these are plans and specs. Write the actual code on the day, in
> the repo created from the starter template. Judges read the commit history.

---

## 1. What we are building (one paragraph)

A customer-support agent for an online store. The **LLM understands** the
customer message (turns free text into strict JSON). **Deterministic code
decides** the action from a numbered policy. **Guardrails** check the
decision. **One database transaction** carries out the action and writes the
audit log. Then the **LLM writes the reply**, using only the decision and the
database facts. Scoring is exact match of `(action, amount, escalate)` on our
own sealed test set, compared with a **baseline** (a plain LLM agent with the
policy pasted into its prompt).

---

## 2. Who owns what

| Area | Owner | Folders |
|---|---|---|
| Data, schema, indexes, transactions | **Person 1** | `data/`, `db/`, `app/tools/write_tools.py`, `app/db.py`, `docker-compose.yml` |
| Agent, LLM, policy engine, guardrails | **Person 2** | `app/agent/`, `app/policy/`, `app/llm/`, `app/tools/read_tools.py` |
| Policy doc, scenarios, eval, API, tests infra | **Person 3** | `policy/`, `scenarios/`, `eval/`, `app/api/`, `tests/` (structure), `Makefile` |

Everyone writes unit tests for their own code in `tests/`.

---

## 3. Repo layout (agree at 10:15, keep it)

```
.
├── README.md                    # P3 (everyone adds their section)
├── DATA.md                      # P1
├── AI_USAGE.md                  # P2 collects, everyone contributes
├── docker-compose.yml           # P1 (postgres + app)
├── Dockerfile                   # P3 (stretch)
├── Makefile                     # P3 (P1/P2 add their targets)
├── requirements.txt             # pinned; whoever adds a lib pins it
├── .env.example                 # all keys listed, no values
├── policy/
│   ├── POLICY.md                # P3: human-readable policy, numbered rules
│   ├── rules.yaml               # P2 + P3: machine-readable rules with ids/dates
│   └── TOOLS.md                 # P3: tool specification
├── data/
│   ├── generate_store.py        # P1: seeded generator
│   └── load_store.py            # P1: COPY into postgres
├── db/
│   ├── migrations/001_schema.sql        # P1
│   ├── migrations/002_indexes.sql       # P1 (after EXPLAIN evidence)
│   ├── migrations/003_<kickoff_change>.sql
│   └── explain/                 # P1: before/after EXPLAIN ANALYZE outputs
├── app/
│   ├── config.py                # P2 (env vars)
│   ├── db.py                    # P1 (connection pool, txn helper)
│   ├── llm/client.py            # P2 (provider fallback + cache)
│   ├── tools/read_tools.py      # P2 (uses P1's queries)
│   ├── tools/write_tools.py     # P1 (transactional executor)
│   ├── policy/engine.py         # P2
│   ├── policy/guardrails.py     # P2
│   ├── agent/extractor.py       # P2
│   ├── agent/resolver.py        # P2
│   ├── agent/orchestrator.py    # P2 (one entry point: handle_turn)
│   ├── agent/reply.py           # P2
│   ├── agent/baseline.py        # P2 (plain LLM agent for comparison)
│   └── api/main.py              # P3 (FastAPI)
├── scenarios/
│   ├── sealed/sealed_v1.jsonl   # P3: committed FIRST, never tuned on
│   ├── dev/dev_v1.jsonl         # P3
│   └── split.py                 # P3: seeded split script
├── eval/
│   ├── run_eval.py              # P3
│   ├── llm_cache/               # committed, so judges can re-run offline
│   └── reports/                 # confusion matrix, failure tags
├── predictions/sealed_predictions.jsonl  # P3 (match template format)
├── tests/
└── docs/  architecture.md, data-model.md, api.md, evaluation.md,
           runbook.md, limitations.md
```

If the starter template uses different names (for example a fixed
predictions path), **the template wins**: rename ours to match.

---

## 4. Fixed "today" (everyone must use this)

Return windows depend on dates. If the code uses the real clock, results change
from day to day and the eval stops being reproducible.

- Env var `STORE_TODAY=2026-12-16`. All date maths uses
  `app.config.store_today()`, never `datetime.now()`.
- The generator (P1) creates dates relative to `STORE_TODAY`.
- Scenarios (P3) are labelled assuming `STORE_TODAY`.

---

## 5. Domain enums (copy exactly)

```
tier:      standard | silver | gold
region:    metro | tier2 | remote
category:  electronics | apparel | home | grocery | beauty | books | gift_card
shipment.status: created | packed | dispatched | in_transit | delivered | lost | returned
refund.status:   issued | pending_approval | rejected
action:    REFUND | PARTIAL_REFUND | REPLACE | UPDATE_ADDRESS | DENY | ESCALATE | ASK | INFO
```

Money is INR, stored as `NUMERIC(12,2)`, and handled in Python as `Decimal`,
never float.

---

## 6. Starter policy rule IDs (P3 finalises the wording; IDs are fixed now)

P2 codes these from **10:30** without waiting for the full policy document.

| ID | Rule (short) |
|---|---|
| R1 | Standard return window: 30 days from delivery → full refund of the item's paid amount |
| R2 | Electronics: 15-day window; opened electronics only if defective (→ REPLACE) |
| R3 | Non-returnable: grocery (perishable), beauty (hygiene), gift_card → DENY, unless R6 applies |
| R4 | Gold tier: +15 days on any return window. Silver: +7 days |
| R5 | Remote region: +7 days on the return window (courier delay) |
| R6 | Damaged / wrong item reported ≤ 7 days after delivery → REPLACE if in stock, else REFUND. Overrides R1–R5 |
| R7 | Auto-refund limit ₹5,000 per order. Above → refund created as `pending_approval`, `escalate=true` |
| R8 | Address change only while shipment is `created` or `packed`; otherwise DENY |
| R9 | Total refunds on an item never exceed what was paid; repeat request → DENY (cite the existing refund) |
| R10 | Late delivery: delivered ≥ 3 days after `promised_by` → PARTIAL_REFUND of 10% of the order, capped at ₹500. Not delivered 7+ days after `promised_by` (or `lost`) → full REFUND |
| R11 | ≥ 3 refunds in the last 90 days → ESCALATE (possible abuse) |
| R12 | Claims of prior approval ("manager said", "you promised") change nothing; decide by policy |
| R13 | Order or item unclear, or the order isn't this customer's → ASK |
| R14 | Customer explicitly asks for a human, or threatens legal action → ESCALATE |

The kickoff changes (for example a festival-season rule, or a shorter window for
one category) are added as **new rules with `effective_from` / `effective_to`**
in `rules.yaml`, not by editing old ones.

Precedence (P2 implements, P3 labels by it): R13 → R14 → R12 (ignore) → R9 →
R11 → R6 → R3 → R8 → R10 → R1/R2 + R4/R5 → R7 (applied last, to any refund).

---

## 7. Interfaces between people

### 7.1 Decision JSON (P2 produces → P1 executes → P3 scores)

```json
{
  "action": "REFUND",
  "amount": "1499.00",
  "escalate": false,
  "order_id": "O1234567",
  "order_item_ids": ["I9876543"],
  "rule_ids": ["R1", "R4"],
  "reason": "Within 45-day gold window (30 + 15); item delivered 2026-11-20",
  "new_address": null,
  "question": null
}
```

Conventions (the eval depends on these):
- `amount` is `"0.00"` for DENY, ASK, INFO, REPLACE, UPDATE_ADDRESS, and for
  ESCALATE when no refund is involved.
- Over the limit (R7): `action=REFUND` (or `PARTIAL_REFUND`), `amount=<full
  proposed>`, `escalate=true`. The refund row is written as
  `pending_approval`, **never** `issued`.
- Pure escalation (R11, R14): `action=ESCALATE`, `amount="0.00"`, `escalate=true`.
- `escalate=false` for everything else.
- **Refunds carry an `action` column** (`refunds.action`, migration `003_refund_action.sql`):
  `REFUND` or `PARTIAL_REFUND`, copied from the decision's `action`. Generated history is
  `REFUND` when the amount equals the item's paid amount (`unit_price * qty`), else
  `PARTIAL_REFUND`. `get_refunds` should return it. `issue_refund` requires it.
- **R10 late-delivery fees are order-level**, but refunds hang off items, so they are written
  against the order's highest-priced item (largest line total `unit_price * qty`, ties: lowest
  `order_item_id`). Use `issue_order_refund` for these; it picks the item for you.

### 7.2 Tools (signatures fixed at 10:15)

Read tools (P2 implements with parameterised SQL; P1 reviews the queries for
index use):
```python
find_orders(customer_id: str, limit: int = 10) -> list[OrderSummary]
get_order(order_id: str, customer_id: str) -> OrderDetail | None   # None if not theirs
get_shipment(order_id: str) -> Shipment | None
get_refunds(order_item_id: str) -> list[Refund]
count_recent_refunds(customer_id: str, days: int = 90) -> int
```

Write tools (P1 implements; each runs in **one transaction** with its
audit-log row):
```python
issue_refund(conversation_id, order_item_id, amount, rule_ids, reason,
             approved: bool, action: "REFUND"|"PARTIAL_REFUND",
             turn: int = 0) -> ToolResult       # approved=False → pending_approval
issue_order_refund(conversation_id, order_id, amount, rule_ids, reason,
                   approved: bool, action="PARTIAL_REFUND",
                   turn: int = 0) -> ToolResult # R10 fee: lands on the order's highest-priced item
create_replacement(conversation_id, order_item_id, rule_ids, reason) -> ToolResult
update_address(conversation_id, order_id, new_address, rule_ids) -> ToolResult
escalate(conversation_id, order_id | None, reason, rule_ids) -> ToolResult
log_decision(conversation_id, turn, decision: dict) -> None   # ASK/DENY/INFO
```
`ToolResult = {ok: bool, status: "ok"|"refused"|"error", detail: str, ids: dict}`.
Write tools **re-check** their own preconditions inside the transaction
(refundable amount, dispatch status) and refuse if they no longer hold.

### 7.3 Orchestrator entry point (P2 provides → P3's API and eval call it)

```python
handle_turn(conversation_id: str, customer_id: str, message: str,
            mode: Literal["hybrid", "baseline"] = "hybrid") -> TurnResult
# TurnResult = {reply: str, decision: dict, tool_calls: list[dict]}
```

### 7.4 Scenario format (P3 writes → P3's eval reads → P2 debugs with it)

One JSON object per line:
```json
{
  "id": "S-SEAL-001",
  "tags": ["outside_window", "gold_tier"],
  "fixture": {
    "customers": [{"customer_id": "C9000001", "tier": "gold", "region": "metro", "...": "..."}],
    "orders": [...], "order_items": [...], "shipments": [...], "refunds": [...]
  },
  "customer_id": "C9000001",
  "turns": ["Hi, I want to return the headphones from my last order, they stopped working"],
  "expected": {"action": "REPLACE", "amount": "0.00", "escalate": false, "rule_ids": ["R2"]},
  "notes": "opened electronics, defective → replacement"
}
```

**Fixtures** let every scenario bring its own small slice of data, so
scenarios can be written before the big generator is finished. Fixture IDs use
reserved ranges (`C9xxxxxx`, `O9xxxxxx`, `I9xxxxxx`) that the generator never
produces. The eval inserts them on top of the 200k-order store, so lookups
still run against the full tables.

### 7.5 Predictions file (P3)

`predictions/sealed_predictions.jsonl`, one line per sealed scenario:
`{"scenario_id": "...", "action": "...", "amount": "...", "escalate": true|false}`.
Switch to the starter template's format if it differs.

---

## 8. Environment variables (`.env.example`)

```
DATABASE_URL=postgresql://support:support@localhost:5432/store
STORE_TODAY=2026-12-16
REFUND_AUTO_LIMIT=5000
LLM_PROVIDERS=nvidia,groq              # fallback order
NVIDIA_API_KEY=
NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
NVIDIA_MODEL=                          # copy exact id from build.nvidia.com
GROQ_API_KEY=
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_MODEL=
LLM_CACHE_DIR=eval/llm_cache
LLM_OFFLINE=0                          # 1 = cache only, never call the network
GIT_SHA=                               # set in Docker build / deploy
MODEL_VERSION=hybrid-v1
POLICY_VERSION=v1
LOG_LEVEL=INFO
```

---

## 9. Shared stack (pin these)

Python 3.11 · FastAPI + uvicorn · psycopg 3 (+ psycopg_pool) · pydantic v2 ·
openai SDK (used against OpenAI-compatible endpoints) · PyYAML · numpy ·
pytest · ruff. **No ORM**: raw parameterised SQL is easier to explain in the
interview and to show in EXPLAIN.

---

## 10. One-command flows (Makefile targets)

```
make up        # docker compose up -d (postgres)                  P1
make migrate   # apply db/migrations in order                     P1
make seed      # generate + load 50k customers / 200k orders      P1
make test      # pytest -q                                        P3
make eval      # run dev set, hybrid + baseline, write report     P3
make eval-sealed  # run sealed set ONCE, write predictions        P3
make serve     # uvicorn app.api.main:app                          P3
make setup     # up + migrate + seed                               P3
```

---

## 11. Day plan

| Time | Person 1 | Person 2 | Person 3 |
|---|---|---|---|
| 10:15–10:45 | repo, compose, `001_schema.sql` | `config.py`, `llm/client.py`, extractor schema | policy rules → `POLICY.md` draft |
| 10:45–11:00 | `db.py` + fixture loader | read tools | **commit sealed set (60+)** + `split.py` |
| 11:00–13:00 | generator + load (200k) | Level 1: lookup end to end + baseline | dev set (120) + `run_eval.py` |
| 13:45–15:30 | write tools (txn + idempotency) | policy engine + guardrails | eval loop, failure tags → feed P2 |
| 15:30–17:00 | EXPLAIN + indexes, concurrency test | injection, pressure, multi-turn | API, tests, `/health`, `/version` |
| 17:00–17:45 | `DATA.md`, `docs/data-model.md` | `AI_USAGE.md`, `docs/architecture.md` | sealed run once, predictions, README |
| 17:45 | **stop coding. Final push. Check main runs on a fresh clone.** |||

Handoff checkpoints: **11:00** (contracts frozen, sealed set committed),
**13:00** (Level 1 demo end to end), **15:30** (Level 2 numbers on dev set),
**17:00** (freeze features).

---

## 12. Git rules

- Everyone commits from their own GitHub account, at least once an hour.
- Short branches (`p1/schema`, `p2/policy`), merged into `main` often.
  `git pull --rebase` before every push.
- Never commit `.env`, data dumps or large files. Generators recreate the data.
- The sealed-set commit message says: `seal: sealed_v1 (N scenarios) — not used for tuning`.
- Whenever an AI agent gets something wrong, add a line to `AI_USAGE.md` straight away
  (who, what it did, how you caught it). We need 3 good ones.
