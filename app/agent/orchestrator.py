"""Single entry point for customer support turns (owner: Person 2).

Contract (§7.3):
  handle_turn(conversation_id, customer_id, message, mode="hybrid") -> TurnResult
  TurnResult = {"reply": str, "decision": dict, "tool_calls": list[dict]}
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from psycopg.types.json import Jsonb

from app.agent.baseline import run_baseline
from app.agent.extractor import extract
from app.agent.reply import write_reply
from app.agent.resolver import gather_facts
from app.db import fetch_all, transaction
from app.policy import engine, guardrails
from app.tools.write_tools import (
    create_replacement,
    escalate,
    issue_order_refund,
    issue_refund,
    log_decision,
    update_address,
)

log = logging.getLogger(__name__)


def _load_or_update_conversation(
    conversation_id: str,
    customer_id: str,
    message: str,
) -> tuple[list[str], dict[str, Any], int]:
    """Append message to conversation and return (turns, state, 1-based turn_idx)."""
    with transaction() as conn:
        row = conn.execute(
            "SELECT turns, state FROM conversations WHERE conversation_id = %s FOR UPDATE",
            (conversation_id,),
        ).fetchone()
        if row is None:
            turns = [message]
            state: dict[str, Any] = {"executed": []}
            conn.execute(
                """
                INSERT INTO conversations (conversation_id, customer_id, turns, state)
                VALUES (%s, %s, %s, %s)
                """,
                (conversation_id, customer_id, Jsonb(turns), Jsonb(state)),
            )
            return turns, state, 1

        turns = list(row["turns"] or [])
        turns.append(message)
        state = dict(row["state"] or {})
        state.setdefault("executed", [])
        conn.execute(
            """
            UPDATE conversations
            SET turns = %s, updated_at = now()
            WHERE conversation_id = %s
            """,
            (Jsonb(turns), conversation_id),
        )
        return turns, state, len(turns)


def _save_state(conversation_id: str, state: dict[str, Any]) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE conversations SET state = %s, updated_at = now() WHERE conversation_id = %s",
            (Jsonb(state), conversation_id),
        )


def _execute_decision(
    conversation_id: str,
    turn_idx: int,
    decision: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any] | None:
    action = decision["action"]
    order_id = decision.get("order_id")
    item_ids = decision.get("order_item_ids") or []
    item_id = item_ids[0] if item_ids else None
    rule_ids = decision.get("rule_ids") or []
    reason = decision.get("reason") or ""

    executed = list(state.get("executed") or [])
    action_sig = f"{action}:{order_id}:{item_id}"
    if action in ("REFUND", "PARTIAL_REFUND", "REPLACE", "UPDATE_ADDRESS") and action_sig in executed:
        return {"ok": True, "status": "ok", "detail": "already executed in prior turn", "ids": {}}

    res: dict[str, Any] | None = None
    if action in ("REFUND", "PARTIAL_REFUND"):
        approved = not bool(decision.get("escalate", False))
        if action == "PARTIAL_REFUND" and "R10" in rule_ids and order_id:
            res = issue_order_refund(
                conversation_id=conversation_id,
                order_id=order_id,
                amount=decision["amount"],
                rule_ids=rule_ids,
                reason=reason,
                approved=approved,
                action="PARTIAL_REFUND",
                turn=turn_idx,
            )
        elif item_id:
            res = issue_refund(
                conversation_id=conversation_id,
                order_item_id=item_id,
                amount=decision["amount"],
                rule_ids=rule_ids,
                reason=reason,
                approved=approved,
                action=action,
                turn=turn_idx,
            )
        if not approved:
            escalate(
                conversation_id=conversation_id,
                order_id=order_id,
                reason=reason,
                rule_ids=rule_ids,
                turn=turn_idx,
            )
    elif action == "REPLACE" and item_id:
        res = create_replacement(
            conversation_id=conversation_id,
            order_item_id=item_id,
            rule_ids=rule_ids,
            reason=reason,
            turn=turn_idx,
        )
    elif action == "UPDATE_ADDRESS" and order_id and decision.get("new_address"):
        res = update_address(
            conversation_id=conversation_id,
            order_id=order_id,
            new_address=decision["new_address"],
            rule_ids=rule_ids,
            turn=turn_idx,
        )
    elif action == "ESCALATE":
        res = escalate(
            conversation_id=conversation_id,
            order_id=order_id,
            reason=reason,
            rule_ids=rule_ids,
            turn=turn_idx,
        )

    if res and res.get("ok") and action in ("REFUND", "PARTIAL_REFUND", "REPLACE", "UPDATE_ADDRESS"):
        executed.append(action_sig)
        state["executed"] = executed
        _save_state(conversation_id, state)

    return res


def _turn_tool_calls(conversation_id: str, turn_idx: int) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT tool_name, args, result, status, rule_ids
        FROM agent_actions
        WHERE conversation_id = %s AND turn = %s AND tool_name <> 'decision'
        ORDER BY action_id ASC
        """,
        (conversation_id, turn_idx),
    )
    return [dict(r) for r in rows]


def handle_turn(
    conversation_id: str,
    customer_id: str,
    message: str,
    mode: Literal["hybrid", "baseline"] = "hybrid",
) -> dict[str, Any]:
    """Process one customer message and return {reply, decision, tool_calls}."""
    turn_idx = 1
    try:
        turns, state, turn_idx = _load_or_update_conversation(conversation_id, customer_id, message)

        if mode == "baseline":
            decision, facts = run_baseline(conversation_id, customer_id, turns, turn_idx)
        else:
            extraction, llm_fallback, extraction_err = extract(turns)
            facts = gather_facts(extraction, customer_id, conversation_id=conversation_id, turn=turn_idx)
            raw_decision = engine.decide(extraction, facts)
            decision = guardrails.check(raw_decision, facts, extraction)
            decision["llm_fallback"] = llm_fallback
            decision["extraction_error"] = extraction_err

        tool_result = _execute_decision(conversation_id, turn_idx, decision, state)
        log_decision(conversation_id, turn_idx, decision)
        reply = write_reply(decision, facts, tool_result)
        tool_calls = _turn_tool_calls(conversation_id, turn_idx)
        return {
            "reply": reply,
            "decision": decision,
            "tool_calls": tool_calls,
        }
    except Exception as exc:
        log.exception("handle_turn failed safely: %s", exc)
        safe_decision = {
            "action": "ESCALATE",
            "amount": "0.00",
            "escalate": True,
            "order_id": None,
            "order_item_ids": [],
            "rule_ids": ["R14"],
            "reason": f"Internal error handled safely: {type(exc).__name__}",
            "new_address": None,
            "question": None,
            "llm_fallback": True,
            "extraction_error": str(exc),
        }
        try:
            escalate(conversation_id, None, safe_decision["reason"], ["R14"], turn=turn_idx)
            log_decision(conversation_id, turn_idx, safe_decision)
        except Exception:
            pass
        return {
            "reply": "I have escalated your request to a human specialist who will assist you shortly.",
            "decision": safe_decision,
            "tool_calls": [],
        }
