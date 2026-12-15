# Handoff for Person 2 (agent, policy engine, baseline)

Person 3's eval and API are ready. They call **one function** and score **the
database**, not the reply. This is everything you need to plug in.

## 1. The one function the rest of the team calls

```python
# app/agent/orchestrator.py
def handle_turn(conversation_id: str, customer_id: str, message: str,
                mode: Literal["hybrid", "baseline"] = "hybrid") -> dict:
    ...
# returns {reply: str, decision: dict, tool_calls: list[dict]}
```

- Eval: `python -m eval.run_eval --set dev --mode hybrid` (and `baseline`).
- API: `POST /v1/conversations/{conversation_id}/messages?mode=hybrid`.

Do **not** use a private schema, paise amounts, or a `resolve(session, ...)`
entry point. Use Person 1's tables and write tools.

## 2. Decision JSON (contract 7.1)

```json
{
  "action": "REFUND",
  "amount": "1499.00",
  "escalate": false,
  "order_id": "O9000001",
  "order_item_ids": ["I9000001"],
  "rule_ids": ["R1"],
  "reason": "...",
  "new_address": null,
  "question": null
}
```

- `action` is one of `REFUND | PARTIAL_REFUND | REPLACE | UPDATE_ADDRESS | DENY | ESCALATE | ASK | INFO`.
- `amount` is a **string of rupees with two decimals**, never paise, never a float. `"0.00"` for DENY, ASK, INFO, REPLACE, UPDATE_ADDRESS, and pure ESCALATE.
- R7 over the limit: `action=REFUND` (or `PARTIAL_REFUND`), full proposed amount, `escalate=true`, write with `approved=False`.
- Pure R11/R14: `action=ESCALATE`, `amount="0.00"`, `escalate=true`.

Optional fields that improve eval failure tags: `"llm_fallback": true`, `"extraction_error": "..."`.

## 3. Write tools (Person 1, `app/tools/write_tools.py`)

Call these. Do not INSERT yourself.

| Tool | When |
|---|---|
| `issue_refund(..., approved, action, turn=0)` | item refund. **`action` is required:** `"REFUND"` or `"PARTIAL_REFUND"`. |
| `issue_order_refund(..., approved, action="PARTIAL_REFUND", turn=0)` | **R10 late fee** (10% of order, cap ₹500). Always `PARTIAL_REFUND`. |
| `create_replacement(...)` | R2/R6 when in stock |
| `update_address(...)` | R8, shipment `created` or `packed` |
| `escalate(...)` | R7 pending, R11, R14 |
| `log_decision(conversation_id, turn, decision)` | **every turn**, including ASK / DENY / INFO |

`approved=False` → refund row is `pending_approval` (never issued). The write
tool also refuses `approved=True` above `REFUND_AUTO_LIMIT`.

Turn numbers: `agent_actions.turn` is NOT NULL. Pass `turn=` starting at 1.

## 4. Policy (must match `policy/POLICY.md` and `policy/rules.yaml`)

Rule ids R1–R16, precedence:

`R13 → R14 → R12 (ignore) → R9 → R11 → R6 → R3 → R8 → R10 → R15 → R1/R2 → R4/R5 → R16 → R7 last` (matches `precedence` in `policy/rules.yaml`)

Decisions already taken in POLICY.md section 10 (do not relitigate):

1. Days since delivery `N = STORE_TODAY − delivery date`; eligible when `N ≤ window`. Never `datetime.now()`.
2. Opened defective electronics: REPLACE if `in_stock`, else REFUND.
3. R7: amount of one decision for one order **strictly greater** than ₹5000 → pending + escalate.
4. R9: any new refund on an item that already has an **issued** refund → DENY (including after an R10 partial).
5. R11: count **issued** refunds in 90 days; applies to refund/return/replace/late-lost, not address or INFO.
6. R10 partial: 10% of `orders.total_paid`, rounded half up, cap ₹500, via `issue_order_refund`.

Kickoff rules (R15+) are placeholders in POLICY.md section 8 until announced.

## 5. Dates, money, env

- `STORE_TODAY=2026-12-16` from env (`app.config.store_today()` if you add it).
- Money is `Decimal` / `"1499.00"`.
- LLM cache: `LLM_CACHE_DIR=eval/llm_cache`, `LLM_OFFLINE=1` must never hit the network (judges re-run this way).
- Baseline: `mode="baseline"` is a plain LLM agent with the policy in the prompt and the **same** read tools and output contract.

## 6. Do not

- Open, read, or tune against `scenarios/sealed/`.
- Label scenarios (Person 3 does that).
- Invent a second schema.
- Score from the reply text.

## 7. How to check you are wired

Once `handle_turn` imports:

```powershell
make test                  # Person 3's tests stay green
make test-db               # needs Docker; includes tests/api/test_refund_limits.py
make eval                  # needs labelled scenarios/dev/dev_v1.jsonl
```

`python -m eval.run_eval --set dev --mode hybrid` currently prints
`NOT INTEGRATED: app.agent.orchestrator.handle_turn` until you add the function.
That is expected.
