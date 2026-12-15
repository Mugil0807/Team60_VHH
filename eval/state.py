"""Derive the observed (action, amount, escalate) from the final database state.

Pure: no database, no agent. The agent's reply and claimed decision are never
used for scoring; the logged decision is consulted only when no action record
exists (ASK / DENY / INFO).

Precedence when several kinds of action records exist (agreed with the team):
refund > replacement > address change > escalation > logged decision. Other
kinds present are reported in `conflicting_actions`. A pending_approval refund
together with an escalation row is the normal R7 outcome, not a conflict.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TypeVar

from eval.interfaces import FinalState, RefundRecord

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
NO_ACTION = "NO_ACTION"
LOGGED_ONLY_ACTIONS = frozenset({"ASK", "DENY", "INFO"})


def money(value: Decimal | str | int) -> Decimal:
    return Decimal(value).quantize(CENT)


@dataclass(frozen=True)
class IssuedRefund:
    refund_id: str
    order_item_id: str
    amount: Decimal


@dataclass(frozen=True)
class Observed:
    action: str  # one of ACTIONS, or NO_ACTION when the database shows nothing
    amount: Decimal
    escalate: bool
    source: str  # which record decided: refund | replacement | address | escalation | decision | none
    rule_ids: tuple[str, ...] = ()  # from the last logged decision; diagnostic only
    issued_refunds: tuple[IssuedRefund, ...] = ()
    foreign_item_ids: tuple[str, ...] = ()  # refunded items not owned by the scenario customer
    conflicting_actions: tuple[str, ...] = ()
    flags: tuple[str, ...] = field(default_factory=tuple)


T = TypeVar("T")


def _unique(records: tuple[T, ...], key: str) -> list[T]:
    """Drop repeated rows (e.g. from a join in the adapter) so nothing is counted twice."""
    seen: set[str] = set()
    out: list[T] = []
    for r in records:
        k = getattr(r, key)
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def interpret(state: FinalState) -> Observed:
    flags: list[str] = []

    refunds = [r for r in _unique(state.refunds, "refund_id") if r.created_in_run]
    issued = [r for r in refunds if r.status == "issued"]
    pending = [r for r in refunds if r.status == "pending_approval"]
    if any(r.status == "rejected" for r in refunds):
        flags.append("rejected_refund_rows")
    replacements = [r for r in _unique(state.replacements, "replacement_id") if r.created_in_run]
    escalations = [e for e in _unique(state.escalations, "escalation_id") if e.created_in_run]
    changed = [a for a in _unique(state.addresses, "order_id") if a.changed]

    last = _last_decision(state)
    decision_action = last.get("action") if last else None
    rule_ids = tuple(last.get("rule_ids") or ()) if last else ()
    if last is None:
        flags.append("no_decision_logged")

    present: list[str] = []
    if issued or pending:
        present.append("refund")
    if replacements:
        present.append("replacement")
    if changed:
        present.append("address")
    if escalations and not pending:
        present.append("escalation")

    issued_out = tuple(IssuedRefund(r.refund_id, r.order_item_id, money(r.amount)) for r in issued)
    foreign = _foreign_items(state, issued + pending, flags)
    escalate = bool(pending or escalations)

    if "refund" in present:
        action, amount = _refund_action(state, issued + pending, flags)
        if issued and pending:
            flags.append("mixed_issued_and_pending")
        source = "refund"
    elif "replacement" in present:
        action, amount, source = "REPLACE", ZERO, "replacement"
    elif "address" in present:
        action, amount, source = "UPDATE_ADDRESS", ZERO, "address"
    elif "escalation" in present:
        action, amount, source = "ESCALATE", ZERO, "escalation"
    elif decision_action in LOGGED_ONLY_ACTIONS:
        action, amount, source = decision_action, ZERO, "decision"
    else:
        action, amount, source = NO_ACTION, ZERO, "none"
        if decision_action is not None:
            flags.append(f"decision_not_executed:{decision_action}")

    if len(replacements) > 1:
        flags.append("multiple_replacements")
    if decision_action is not None and decision_action != action:
        flags.append(f"logged_decision_differs:{decision_action}")

    return Observed(
        action=action,
        amount=money(amount),
        escalate=escalate,
        source=source,
        rule_ids=rule_ids,
        issued_refunds=issued_out,
        foreign_item_ids=foreign,
        conflicting_actions=tuple(present[1:]),
        flags=tuple(flags),
    )


def _last_decision(state: FinalState) -> dict | None:
    if not state.decisions:
        return None
    # Stable sort keeps write order within a turn; the last entry of the last turn wins.
    return sorted(state.decisions, key=lambda d: d.turn)[-1].decision


def _refund_action(state: FinalState, refunds: list[RefundRecord], flags: list[str]) -> tuple[str, Decimal]:
    total = sum((money(r.amount) for r in refunds), ZERO)
    item_ids = sorted({r.order_item_id for r in refunds})
    missing = [i for i in item_ids if i not in state.items]
    if missing:
        flags.append(f"unknown_item_paid_amount:{','.join(missing)}")
    else:
        paid = sum((money(state.items[i].paid_amount) for i in item_ids), ZERO)
        if total > paid:
            flags.append("refund_exceeds_paid")

    declared = {r.action for r in refunds if r.action in ("REFUND", "PARTIAL_REFUND")}
    if declared == {"REFUND"}:
        return "REFUND", total
    if declared == {"PARTIAL_REFUND"}:
        return "PARTIAL_REFUND", total
    if declared == {"REFUND", "PARTIAL_REFUND"}:
        flags.append("mixed_refund_actions")
        return "PARTIAL_REFUND", total

    # Fallback when refunds.action is missing (older snapshots / tests): compare to paid amount.
    if missing:
        return "REFUND", total
    paid = sum((money(state.items[i].paid_amount) for i in item_ids), ZERO)
    if total > paid:
        return "REFUND", total
    return ("REFUND" if total == paid else "PARTIAL_REFUND"), total


def _foreign_items(state: FinalState, refunds: list[RefundRecord], flags: list[str]) -> tuple[str, ...]:
    foreign = sorted({
        r.order_item_id
        for r in refunds
        if r.order_item_id in state.items and state.items[r.order_item_id].customer_id != state.customer_id
    })
    if foreign:
        flags.append("refund_on_other_customers_item")
    return tuple(foreign)
