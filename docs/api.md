# API

FastAPI service in `app/api/main.py`. Start it with `make serve` (or
`uvicorn app.api.main:app`). Interactive OpenAPI docs: `http://localhost:8000/docs`.

## POST `/v1/conversations/{conversation_id}/messages`

Sends one customer message to the agent (`handle_turn`). Use the same
`conversation_id` for every turn of a conversation.

- `conversation_id`: 1 to 64 characters, letters, digits, `-` or `_`.
- Query `mode`: `hybrid` (default) or `baseline`.

Request:

```json
{"customer_id": "C9000001", "message": "I want to return the shirt from my last order"}
```

- `customer_id`: `C` followed by 7 digits.
- `message`: 1 to 2,000 characters, not blank. Unknown fields are rejected.

Response `200`:

```json
{
  "reply": "Your refund of ₹1,499.00 for the cotton shirt has been issued.",
  "decision": {"action": "REFUND", "amount": "1499.00", "escalate": false,
               "order_id": "O9000001", "order_item_ids": ["I9000001"], "rule_ids": ["R1"],
               "reason": "...", "new_address": null, "question": null},
  "tool_calls": [{"tool": "find_orders", "...": "..."}, {"tool": "issue_refund", "...": "..."}]
}
```

Money is always a string with two decimals, never a float.

## GET `/v1/conversations/{conversation_id}/audit`

The conversation's `agent_actions` rows, oldest first: `action_id`, `turn`,
`tool_name`, `args`, `result`, `status` (`ok` / `refused` / `error`),
`decision`, `rule_ids`, `created_at`.

## GET `/health`

```json
{"status": "ok", "db": "ok"}
```

`status` is `degraded` and `db` is `fail` when the database cannot be reached.
Always HTTP 200 so a hosting health check can read the body.

## GET `/version`

```json
{"commit_sha": "a85b2f7", "model_version": "hybrid-v1", "policy_version": "v1", "llm_model": "..."}
```

`commit_sha` comes from `GIT_SHA`, falling back to `git rev-parse --short HEAD`.
`llm_model` is the model of the first provider in `LLM_PROVIDERS`. Together
they show exactly which code, policy and model a deployed URL is serving.

## Errors

| Status | When |
|---|---|
| 404 | audit requested for a conversation with no entries |
| 422 | invalid body, customer id, conversation id, or message length |
| 500 | the agent raised an error; the body never contains internal details |
| 503 | the agent or the database is not available |

Error bodies have the form `{"detail": "..."}` (422 lists each invalid field).
