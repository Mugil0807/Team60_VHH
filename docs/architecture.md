# Architecture and tool contract
Parcel Desk serves HTML and OpenAPI from a single FastAPI process. The browser receives an HTTP-only synthetic customer session cookie. Every case lookup is scoped by that session. The hosted NVIDIA model receives the current message and pending clarification fields. Typed interpretation selects application-owned PostgreSQL tools. No tool accepts a customer-supplied approval or model-calculated payout.

| Tool | Input and scope | Result |
|---|---|---|
| find_orders | Session customer plus optional order reference | Matching references among the ten most recent orders |
| get_order_items | Matching order IDs and session customer | Candidate lines matched by product name |
| get_shipment_status | Selected order | Current shipment state and delivery evidence |
| get_remedy_history | Locked item | Prior refund or replacement |
| issue_refund | Locked eligible line and verified quantity | Persisted refund reference and integer paise |
| create_replacement | Eligible overdue or damaged line | One replacement record per item |
| update_address | Locked pending shipment and supplied address | New delivery address |
| escalate | Case and rule reason | Open review queue entry |

A changed intent replaces pending context. A session row lock serialises turns. The refund path locks the item row before inspecting prior remedies and holds that lock until the action, case receipt and all tool events commit. A session/request uniqueness constraint lets retries return their original receipt. The same key with a different message returns HTTP 409. PostgreSQL constraints enforce positive amounts and one refund record per item. The application enforces the net price and approval limit in that transaction. A single partial remedy per line is supported.

## API
Open /docs for executable request and response examples. POST /demo/sessions creates a fresh customer with two identical synthetic shirts and sets the cookie. POST /resolve accepts a message and UUID request_id. GET /cases/{id} reads the session-owned receipt. GET /health checks database readiness. GET /version reports deployment SHA, configured model, backend and policy version. The interactive form preserves the request key on retry.

## Data model
Customers own orders. Each order has one shipment and one or more items. Refunds and replacements reference item IDs. Sessions hold only pending context. Cases store customer turns and receipts, and agent_action_log stores ordered tool events. Escalations reference cases. Migration 002 adds review_status. The review query is SELECT case_id,reason FROM escalations WHERE review_status='open'. The small queue can be scanned. Monthly partitions and a second database have no measured benefit for the demonstrated workload.

## Failure handling
A model timeout, invalid model response or quota response returns HTTP 503 and rolls back the turn. A malformed request returns 422. An unknown or ambiguous item prompts for clarification. Provider credentials are server-side. Local development uses loopback ports. Set COOKIE_SECURE=true on an HTTPS host. The public demo uses synthetic sessions and has no staff administration surface.
