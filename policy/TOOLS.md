# Tool specification

Owner: Person 3. Signatures are fixed by `docs/team/00_TEAM_CONTRACTS.md`
section 7.2. Read tools are implemented by Person 2 (`app/tools/read_tools.py`),
write tools by Person 1 (`app/tools/write_tools.py`). Every call is logged to
`agent_actions`. All SQL is parameterised.

## Read tools

| Tool | Returns | Notes / failure cases |
|---|---|---|
| `find_orders(customer_id, limit=10)` | the customer's most recent orders, newest first | empty list if none |
| `get_order(order_id, customer_id)` | order with items, or `None` | `None` when the order does not exist **or belongs to another customer**; the agent must not distinguish the two to the customer (R13) |
| `get_shipment(order_id)` | status, address, `promised_by`, `dispatched_at`, `delivered_at`, or `None` | |
| `get_refunds(order_item_id)` | refunds on the item, any status | used for R9 |
| `count_recent_refunds(customer_id, days=90)` | number of issued refunds created in the window | used for R11; window ends at `STORE_TODAY` |

## Write tools

Each write tool runs in **one transaction** together with its `agent_actions`
row, locks the rows it changes (`SELECT ... FOR UPDATE`), re-checks its
preconditions inside the transaction, and refuses if they no longer hold. A
repeated call with the same idempotency key returns the first result and
creates nothing new.

Result: `ToolResult = {ok: bool, status: "ok" | "refused" | "error", detail: str, ids: dict}`.

### `issue_refund(conversation_id, order_item_id, amount, rule_ids, reason, approved, action, turn=0)`

- `action` is `"REFUND"` or `"PARTIAL_REFUND"` and is stored in `refunds.action`.
  The evaluator scores from this column, not by comparing amount to the item price.
- `approved=True` → refund row `issued`, item `refunded_amount` increases.
- `approved=False` → refund row `pending_approval`; `refunded_amount` is not
  changed until a human approves. The write tool also refuses `approved=True`
  when `amount > REFUND_AUTO_LIMIT` (R7 belt-and-braces).
- Preconditions: `amount > 0`; `amount ≤ paid − refunded_amount`.
- Refused when: the amount exceeds what is left to refund (also enforced by
  the `refund_not_above_paid` CHECK), or the item does not exist.

### `issue_order_refund(conversation_id, order_id, amount, rule_ids, reason, approved, action="PARTIAL_REFUND", turn=0)`

- For R10 late-delivery fees (10% of the order, capped at ₹500). Refunds hang
  off items, so this writes against the order's highest-priced item
  (`unit_price * qty` DESC, ties: lowest `order_item_id`).
- Always pass `action="PARTIAL_REFUND"` so a fee that happens to equal that
  item's price is still scored as PARTIAL_REFUND.

### `create_replacement(conversation_id, order_item_id, rule_ids, reason)`

- Preconditions: the item exists and is `in_stock`.
- Refused when: out of stock (the agent then refunds instead, per R2/R6).

### `update_address(conversation_id, order_id, new_address, rule_ids)`

- Preconditions: shipment status is `created` or `packed` at the moment of the
  write; `new_address` is non-empty.
- Refused when: the shipment was dispatched in the meantime (R8).

### `escalate(conversation_id, order_id | None, reason, rule_ids)`

- Opens an escalation (`status='open'`). `order_id` is `None` when no order
  was identified.

### `log_decision(conversation_id, turn, decision)`

- Writes the turn's decision JSON (contract section 7.1) to
  `agent_actions.decision`. Used for every turn, so ASK / DENY / INFO outcomes
  are recorded even though no action row exists.

## Evaluation support (Person 1, `app/db.py`)

- `load_fixture(fixture)`: insert one scenario's rows (reserved ids `C9`, `O9`,
  `I9`, `S9`) in one transaction; unknown columns are rejected.
- `reset_fixtures()`: delete all fixture rows and everything written for them.
- `ping()`: database health check for `/health`.
