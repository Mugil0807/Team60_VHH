"""Transactional write tools (owner: Person 1). The ONLY code allowed to change money or orders.

Every tool follows one pattern, inside ONE database transaction (app.db.transaction()):

    BEGIN
      lock the row we are about to change         SELECT ... FOR UPDATE
      look for an earlier identical request       (idempotency key)   -> return it, change nothing
      re-check the preconditions                  (refundable left, dispatch status, ...)
      refused?  write an agent_actions row with status='refused' and COMMIT
      otherwise write the change + the agent_actions row, COMMIT

* A refusal is a normal return value, so its audit row commits.
* An unexpected exception (including a database CHECK violation) rolls the WHOLE
  transaction back: the change and its audit row are both absent. We then make a
  best-effort 'error' audit row in a separate transaction and return status="error".
* SQL is parameterised (%s) everywhere. Money is Decimal, never float.

Signatures follow docs/team/00_TEAM_CONTRACTS.md section 7.2. Each tool also takes an
optional trailing `turn` (default 0) because agent_actions.turn is NOT NULL.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, TypedDict

import psycopg

from app.db import log_tool_call, transaction

log = logging.getLogger(__name__)

CENTS = Decimal("0.01")
ADDRESS_CHANGE_ALLOWED = ("created", "packed")  # R8
REFUND_ACTIONS = ("REFUND", "PARTIAL_REFUND")  # same values as the refunds.action CHECK


class ToolResult(TypedDict):
    ok: bool
    status: str  # "ok" | "refused" | "error"
    detail: str
    ids: dict


@dataclass(frozen=True)
class _Ctx:
    """What every audit row needs to know about the call."""
    conversation_id: str
    turn: int
    tool: str
    args: dict
    rule_ids: list[str]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _refund_auto_limit() -> Decimal:
    """R7 limit, read from the environment on each call (so tests can change it)."""
    return Decimal(os.environ.get("REFUND_AUTO_LIMIT", "5000"))


def _parse_money(value: Any) -> Decimal | None:
    """Accept Decimal / str / int with at most 2 decimals. Floats are rejected on purpose."""
    if isinstance(value, float) or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return None
    if not d.is_finite() or d != d.quantize(CENTS):
        return None
    return d.quantize(CENTS)


def _key(*parts: str) -> str:
    """Idempotency key: sha256 of the request's identifying fields."""
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _result(status: str, detail: str, ids: dict | None = None) -> ToolResult:
    return {"ok": status == "ok", "status": status, "detail": detail, "ids": ids or {}}


def _done(conn: psycopg.Connection, ctx: _Ctx, status: str, detail: str, ids: dict | None = None) -> ToolResult:
    """Build the ToolResult AND write its audit row on the same connection (same transaction)."""
    res = _result(status, detail, ids)
    log_tool_call(ctx.conversation_id, ctx.turn, ctx.tool, ctx.args, res,
                  status=status, rule_ids=ctx.rule_ids, conn=conn)
    return res


def _run(ctx: _Ctx, body: Callable[[psycopg.Connection], ToolResult]) -> ToolResult:
    """Run `body` in one transaction. Any exception rolls everything back and becomes status='error'."""
    try:
        with transaction() as conn:
            return body(conn)
    except Exception as exc:  # noqa: BLE001 - the tool boundary must never raise into the agent
        log.exception("%s failed; transaction rolled back", ctx.tool)
        res = _result("error", f"{type(exc).__name__}: {exc}")
        try:  # separate transaction, because the failed one is gone
            log_tool_call(ctx.conversation_id, ctx.turn, ctx.tool, ctx.args, res,
                          status="error", rule_ids=ctx.rule_ids)
        except Exception:  # noqa: BLE001
            log.exception("could not record the error row either")
        return res


# ---------------------------------------------------------------------------
# issue_refund
# ---------------------------------------------------------------------------

def issue_refund(conversation_id: str, order_item_id: str, amount: Decimal | str, rule_ids: list[str],
                 reason: str, approved: bool, action: str, turn: int = 0) -> ToolResult:
    """Refund part or all of one item.

    approved=True  -> status 'issued' and order_items.refunded_amount goes up.
    approved=False -> status 'pending_approval'; no money moves (R7: a human approves later).
    action         -> 'REFUND' or 'PARTIAL_REFUND', stored in refunds.action (the decision's action).
    """
    ctx = _Ctx(conversation_id, turn, "issue_refund",
               {"order_item_id": order_item_id, "amount": amount, "reason": reason,
                "approved": approved, "action": action},
               list(rule_ids or []))
    return _run(ctx, lambda conn: _refund_in_txn(conn, ctx, order_item_id, amount, reason, approved, action))


def issue_order_refund(conversation_id: str, order_id: str, amount: Decimal | str, rule_ids: list[str],
                       reason: str, approved: bool, action: str = "PARTIAL_REFUND", turn: int = 0) -> ToolResult:
    """Order-level refund, e.g. the R10 late-delivery fee (10% of the order, capped at 500).

    refunds hang off ITEMS, so an order-level amount is written against the order's highest-priced
    item: the one with the largest line total unit_price * qty (ties: lowest order_item_id, so the
    choice is deterministic). The item is picked inside the same transaction as the refund.
    """
    ctx = _Ctx(conversation_id, turn, "issue_order_refund",
               {"order_id": order_id, "amount": amount, "reason": reason, "approved": approved, "action": action},
               list(rule_ids or []))

    def body(conn: psycopg.Connection) -> ToolResult:
        top = conn.execute(
            "SELECT order_item_id FROM order_items WHERE order_id = %s"
            " ORDER BY unit_price * qty DESC, order_item_id LIMIT 1", (order_id,)).fetchone()
        if top is None:
            return _done(conn, ctx, "refused", f"order {order_id} not found or has no items")
        return _refund_in_txn(conn, ctx, top["order_item_id"], amount, reason, approved, action)

    return _run(ctx, body)


def _refund_in_txn(conn: psycopg.Connection, ctx: _Ctx, order_item_id: str, amount: Any, reason: str,
                   approved: bool, action: str) -> ToolResult:
    """The refund steps, on an open transaction (shared by issue_refund and issue_order_refund)."""
    conversation_id = ctx.conversation_id
    if action not in REFUND_ACTIONS:
        return _done(conn, ctx, "refused", f"invalid action {action!r}: must be one of {REFUND_ACTIONS}")
    amt = _parse_money(amount)
    if amt is None or amt <= 0:
        return _done(conn, ctx, "refused", f"invalid amount {amount!r}: need a positive Decimal with <= 2 decimals")

    # Lock the item row. A concurrent refund of the same item waits here until we commit,
    # then sees our updated refunded_amount. Without this, two requests could both read
    # "refundable left = 1000" and both succeed.
    item = conn.execute(
        "SELECT unit_price * qty AS paid, refunded_amount FROM order_items"
        " WHERE order_item_id = %s FOR UPDATE", (order_item_id,)).fetchone()
    if item is None:
        return _done(conn, ctx, "refused", f"unknown order item {order_item_id}")

    key = _key(conversation_id, order_item_id, action, f"{amt:.2f}")
    existing = conn.execute("SELECT refund_id, status FROM refunds WHERE idempotency_key = %s", (key,)).fetchone()
    if existing:  # exact same request already ran: a retry is a no-op
        return _replay(conn, ctx, existing, order_item_id)

    # Belt and braces for R7: the policy engine should already pass approved=False above the limit.
    limit = _refund_auto_limit()
    if approved and amt > limit:
        return _done(conn, ctx, "refused", f"amount {amt} is above the auto-refund limit {limit}; "
                                           "it must be approved=False (pending_approval)")

    left = item["paid"] - item["refunded_amount"]
    if amt > left:
        return _done(conn, ctx, "refused", f"amount {amt} is more than the refundable amount left ({left})")

    status = "issued" if approved else "pending_approval"
    row = conn.execute(
        "INSERT INTO refunds (order_item_id, amount, status, rule_ids, reason, action, conversation_id, idempotency_key)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (idempotency_key) DO NOTHING RETURNING refund_id",
        (order_item_id, amt, status, ctx.rule_ids, reason, action, conversation_id, key)).fetchone()
    if row is None:  # lost a race on the key: someone else inserted the same request
        existing = conn.execute("SELECT refund_id, status FROM refunds WHERE idempotency_key = %s", (key,)).fetchone()
        return _replay(conn, ctx, existing, order_item_id)

    if approved:  # only ISSUED refunds move money; the CHECK on order_items is the last line of defence
        conn.execute("UPDATE order_items SET refunded_amount = refunded_amount + %s WHERE order_item_id = %s",
                     (amt, order_item_id))
    return _done(conn, ctx, "ok", f"{action} {status}: {amt}",
                 {"refund_id": row["refund_id"], "status": status, "order_item_id": order_item_id})


def _replay(conn: psycopg.Connection, ctx: _Ctx, existing: dict, order_item_id: str) -> ToolResult:
    return _done(conn, ctx, "ok", "already processed (idempotent retry); nothing changed",
                 {"refund_id": existing["refund_id"], "status": existing["status"],
                  "order_item_id": order_item_id, "replay": True})


# ---------------------------------------------------------------------------
# create_replacement
# ---------------------------------------------------------------------------

def create_replacement(conversation_id: str, order_item_id: str, rule_ids: list[str], reason: str,
                       turn: int = 0) -> ToolResult:
    ctx = _Ctx(conversation_id, turn, "create_replacement",
               {"order_item_id": order_item_id, "reason": reason}, list(rule_ids or []))

    def body(conn: psycopg.Connection) -> ToolResult:
        item = conn.execute(
            "SELECT in_stock, unit_price * qty AS paid, refunded_amount FROM order_items"
            " WHERE order_item_id = %s FOR UPDATE", (order_item_id,)).fetchone()
        if item is None:
            return _done(conn, ctx, "refused", f"unknown order item {order_item_id}")

        key = _key(conversation_id, order_item_id, "create_replacement")
        existing = conn.execute("SELECT replacement_id FROM replacements WHERE idempotency_key = %s", (key,)).fetchone()
        if existing:
            return _done(conn, ctx, "ok", "already processed (idempotent retry); nothing changed",
                         {"replacement_id": existing["replacement_id"], "replay": True})

        # Re-checked at write time, not only when the policy engine looked.
        if not item["in_stock"]:
            return _done(conn, ctx, "refused", "item is out of stock; cannot replace")
        if item["refunded_amount"] >= item["paid"]:
            return _done(conn, ctx, "refused", "item is already fully refunded; replacing it would pay twice")
        other = conn.execute("SELECT replacement_id FROM replacements WHERE order_item_id = %s LIMIT 1",
                             (order_item_id,)).fetchone()
        if other:
            return _done(conn, ctx, "refused", f"item already has replacement {other['replacement_id']}")

        row = conn.execute(
            "INSERT INTO replacements (order_item_id, rule_ids, reason, conversation_id, idempotency_key)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING replacement_id",
            (order_item_id, ctx.rule_ids, reason, conversation_id, key)).fetchone()
        if row is None:
            row = conn.execute("SELECT replacement_id FROM replacements WHERE idempotency_key = %s", (key,)).fetchone()
            return _done(conn, ctx, "ok", "already processed (idempotent retry); nothing changed",
                         {"replacement_id": row["replacement_id"], "replay": True})
        return _done(conn, ctx, "ok", "replacement created", {"replacement_id": row["replacement_id"]})

    return _run(ctx, body)


# ---------------------------------------------------------------------------
# update_address
# ---------------------------------------------------------------------------

def update_address(conversation_id: str, order_id: str, new_address: str, rule_ids: list[str],
                   turn: int = 0) -> ToolResult:
    ctx = _Ctx(conversation_id, turn, "update_address",
               {"order_id": order_id, "new_address": new_address}, list(rule_ids or []))

    def body(conn: psycopg.Connection) -> ToolResult:
        address = (new_address or "").strip()
        if not address:
            return _done(conn, ctx, "refused", "new address is empty")

        # Lock the shipment row, then check its status. The warehouse could have dispatched the
        # parcel since the policy engine looked; this is the check-then-act fix (R8).
        ship = conn.execute("SELECT status, address FROM shipments WHERE order_id = %s FOR UPDATE",
                            (order_id,)).fetchone()
        if ship is None:
            return _done(conn, ctx, "refused", f"no shipment for order {order_id}")
        if ship["address"] == address:  # retry of a change that already happened
            return _done(conn, ctx, "ok", "address already set (idempotent retry); nothing changed",
                         {"order_id": order_id, "replay": True})
        if ship["status"] not in ADDRESS_CHANGE_ALLOWED:
            return _done(conn, ctx, "refused",
                         f"shipment is '{ship['status']}'; address can only change while created or packed (R8)")

        conn.execute("UPDATE shipments SET address = %s WHERE order_id = %s", (address, order_id))
        return _done(conn, ctx, "ok", "address updated", {"order_id": order_id})

    return _run(ctx, body)


# ---------------------------------------------------------------------------
# escalate
# ---------------------------------------------------------------------------

def escalate(conversation_id: str, order_id: str | None, reason: str, rule_ids: list[str],
             turn: int = 0) -> ToolResult:
    ctx = _Ctx(conversation_id, turn, "escalate",
               {"order_id": order_id, "reason": reason}, list(rule_ids or []))

    def body(conn: psycopg.Connection) -> ToolResult:
        if order_id is not None:
            if conn.execute("SELECT 1 FROM orders WHERE order_id = %s", (order_id,)).fetchone() is None:
                return _done(conn, ctx, "refused", f"unknown order {order_id}")

        # One escalation per conversation + order, however many turns repeat it.
        key = _key(conversation_id, order_id or "", "escalate")
        row = conn.execute(
            "INSERT INTO escalations (conversation_id, order_id, reason, rule_ids, idempotency_key)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING escalation_id",
            (conversation_id, order_id, reason, ctx.rule_ids, key)).fetchone()
        if row is None:
            row = conn.execute("SELECT escalation_id FROM escalations WHERE idempotency_key = %s", (key,)).fetchone()
            return _done(conn, ctx, "ok", "already escalated (idempotent retry); nothing changed",
                         {"escalation_id": row["escalation_id"], "replay": True})
        return _done(conn, ctx, "ok", "escalated to a human", {"escalation_id": row["escalation_id"]})

    return _run(ctx, body)


# ---------------------------------------------------------------------------
# log_decision
# ---------------------------------------------------------------------------

def log_decision(conversation_id: str, turn: int, decision: dict) -> None:
    """Record the final decision of a turn (ASK / DENY / INFO have no other write). One insert = atomic."""
    log_tool_call(conversation_id, turn, "decision",
                  args={"action": decision.get("action"), "order_id": decision.get("order_id")},
                  result=None, status="ok", decision=decision, rule_ids=list(decision.get("rule_ids") or []))
