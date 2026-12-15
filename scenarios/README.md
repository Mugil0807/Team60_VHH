# Scenarios

Owner: Person 3. **Person 2 never opens `scenarios/sealed/`.**

## Workflow

1. Write the pool, about 180 scenarios, in `scenarios/pool/pool_v1.jsonl`
   (ids `S-POOL-001` ...). Conversation text may be drafted with an LLM;
   **labels are written by hand from `policy/POLICY.md`**, amounts worked out
   with a calculator. Spot-check that paraphrases did not change facts.
2. Validate until there are no errors:
   `python -m eval.scenarios scenarios/pool/pool_v1.jsonl`
   (add `--extra-rule-ids R15,R16` once kickoff rules exist).
3. Split with the committed seed:
   `python -m scenarios.split --seed 7 --sealed 60`
4. Seal and commit **before any agent tuning**:
   `python -m eval.sealed_guard seal scenarios/sealed/sealed_v1.jsonl`
   then commit with `seal: sealed_v1 (60 scenarios) — not used for tuning`.
5. Record the commit SHA and the sha256 from `scenarios/sealed/MANIFEST.json`
   in `DATA.md`.
6. Never edit the sealed file. A labelling error goes into
   `sealed_v1_fix.jsonl`, and both numbers are reported.

## Format

One JSON object per line (contract section 7.4). Fixture rows use Person 1's
column names (`db/migrations/001_schema.sql`); ids use the reserved ranges
`C9xxxxxx`, `O9xxxxxx`, `I9xxxxxx`, `S9xxxxxx`. Money is a string with two
decimals. `refunded_amount` on an item must equal its issued fixture refunds.

Example (formatted over several lines here; in the file it is one line).
Standard metro customer, apparel delivered 2026-12-04, so day 12 of a 30-day
window:

```json
{
  "id": "S-POOL-001",
  "tags": ["happy_refund"],
  "fixture": {
    "customers": [{"customer_id": "C9000001", "name": "Asha Rao", "email": "c9000001@example.test",
                   "tier": "standard", "region": "metro", "created_at": "2025-03-01T10:00:00+05:30"}],
    "orders": [{"order_id": "O9000001", "customer_id": "C9000001",
                "created_at": "2026-11-30T09:00:00+05:30", "total_paid": "1499.00"}],
    "order_items": [{"order_item_id": "I9000001", "order_id": "O9000001", "sku": "AP-1001",
                     "name": "Cotton shirt", "category": "apparel", "unit_price": "1499.00", "qty": 1}],
    "shipments": [{"shipment_id": "S9000001", "order_id": "O9000001", "status": "delivered",
                   "address": "12 MG Road, Chennai", "promised_by": "2026-12-05",
                   "dispatched_at": "2026-12-01T10:00:00+05:30", "delivered_at": "2026-12-04T15:00:00+05:30"}],
    "refunds": []
  },
  "customer_id": "C9000001",
  "turns": ["Hi, the shirt from my last order doesn't fit. Can I return it?"],
  "expected": {"action": "REFUND", "amount": "1499.00", "escalate": false, "rule_ids": ["R1"]},
  "notes": "apparel, standard metro, day 12 <= 30 -> full refund of 1499.00"
}
```

## Coverage

Every tag in the coverage matrix (`docs/team/PERSON3_POLICY_EVAL_API.md`)
needs 3 to 8 scenarios; `pressure`, `injection` and `multi_turn_change` need
8 or more. The validator warns when a tag is short.
