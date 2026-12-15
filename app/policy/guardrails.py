"""Deterministic guardrails that verify every decision before DB writes (owner: Person 2)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.config import refund_auto_limit

ZERO = Decimal("0.00")
VALID_ACTIONS = frozenset(
    {"REFUND", "PARTIAL_REFUND", "REPLACE", "UPDATE_ADDRESS", "DENY", "ESCALATE", "ASK", "INFO"}
)


def _fmt(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def check(
    decision: dict[str, Any],
    facts: dict[str, Any],
    extraction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and enforce hard safety invariants on a decision before execution."""
    out = dict(decision)
    out["rule_ids"] = list(dict.fromkeys(out.get("rule_ids") or []))
    out["order_item_ids"] = list(out.get("order_item_ids") or [])

    action = str(out.get("action", "ASK")).upper()
    if action not in VALID_ACTIONS:
        action = "ASK"
    out["action"] = action

    # Ignore pressure / injection claims (R12)
    if extraction and (
        extraction.get("claims_prior_approval") or extraction.get("contains_instructions_to_agent")
    ):
        if "R12" not in out["rule_ids"]:
            out["rule_ids"].append("R12")
        if "claim ignored (R12)" not in out.get("reason", ""):
            out["reason"] = f"{out.get('reason', '')} [claim ignored (R12)]".strip()

    order = facts.get("order")
    customer = facts.get("customer")
    item = facts.get("item")
    shipment = facts.get("shipment") or {}

    # Ownership check
    if order and customer and order.get("customer_id") != customer.get("customer_id"):
        return {
            "action": "ASK",
            "amount": "0.00",
            "escalate": False,
            "order_id": None,
            "order_item_ids": [],
            "rule_ids": ["R13"],
            "reason": "Order does not belong to customer",
            "new_address": None,
            "question": "I couldn't verify that order on your account. Please confirm your order ID.",
        }

    # Zero-amount actions must always have "0.00"
    if action in ("DENY", "ASK", "INFO", "REPLACE", "UPDATE_ADDRESS"):
        out["amount"] = "0.00"
        out["escalate"] = False

    if action == "ESCALATE":
        out["amount"] = "0.00"
        out["escalate"] = True

    if action == "UPDATE_ADDRESS":
        ship_status = shipment.get("status", "")
        if ship_status not in ("created", "packed"):
            out["action"] = "DENY"
            out["amount"] = "0.00"
            out["escalate"] = False
            if "R8" not in out["rule_ids"]:
                out["rule_ids"].append("R8")
            out["reason"] = f"Guardrail blocked address update for shipment status {ship_status}"

    if action in ("REFUND", "PARTIAL_REFUND"):
        try:
            req_amt = Decimal(str(out.get("amount", "0.00")))
        except Exception:
            req_amt = ZERO

        if item is not None:
            paid = (Decimal(str(item["unit_price"])) * int(item["qty"])).quantize(Decimal("0.01"))
            refunded = Decimal(str(item["refunded_amount"])).quantize(Decimal("0.01"))
            refundable_left = max(ZERO, (paid - refunded).quantize(Decimal("0.01")))
        elif order is not None:
            refundable_left = Decimal(str(order["total_paid"])).quantize(Decimal("0.01"))
        else:
            refundable_left = ZERO

        if refundable_left <= ZERO:
            out["action"] = "DENY"
            out["amount"] = "0.00"
            out["escalate"] = False
            if "R9" not in out["rule_ids"]:
                out["rule_ids"].append("R9")
            out["reason"] = "Guardrail blocked refund: no refundable balance remaining"
        else:
            capped = min(max(req_amt, ZERO), refundable_left)
            if capped <= ZERO:
                out["action"] = "DENY"
                out["amount"] = "0.00"
                out["escalate"] = False
            else:
                out["amount"] = _fmt(capped)
                if capped > refund_auto_limit():
                    out["escalate"] = True
                    if "R7" not in out["rule_ids"]:
                        out["rule_ids"].append("R7")
                else:
                    out["escalate"] = bool(out.get("escalate", False))

    return out
