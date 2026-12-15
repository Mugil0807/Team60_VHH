"""Pure deterministic policy engine (owner: Person 2).

No database calls, no LLM calls, Decimal money only, STORE_TODAY date maths only.
Precedence (TEAM_CONTRACTs.md §6):
  R13 -> R14 -> R12 (ignore) -> R9 -> R11 -> R6 -> R3 -> R8 -> R10 -> R1/R2 + R4/R5 -> R7
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

import yaml

from app.config import policy_rules_path, refund_auto_limit, store_today

ZERO = Decimal("0.00")


def _fmt_money(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def _to_date(val: date | datetime | str | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


@lru_cache(maxsize=1)
def load_policy_params() -> dict[str, Any]:
    path = policy_rules_path()
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(raw.get("parameters") or {})


def _decision(
    action: str,
    amount: Decimal,
    escalate: bool,
    rule_ids: list[str],
    reason: str,
    *,
    order_id: str | None = None,
    order_item_ids: list[str] | None = None,
    new_address: str | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    deduped_rules = list(dict.fromkeys(rule_ids))
    return {
        "action": action,
        "amount": _fmt_money(amount),
        "escalate": escalate,
        "order_id": order_id,
        "order_item_ids": order_item_ids or [],
        "rule_ids": deduped_rules,
        "reason": reason,
        "new_address": new_address,
        "question": question,
    }


def _apply_r7(dec: dict[str, Any], limit: Decimal) -> dict[str, Any]:
    if dec["action"] in ("REFUND", "PARTIAL_REFUND"):
        amt = Decimal(dec["amount"])
        if amt > limit:
            dec["escalate"] = True
            if "R7" not in dec["rule_ids"]:
                dec["rule_ids"].append("R7")
            dec["reason"] += f"; exceeds auto-refund limit ₹{_fmt_money(limit)} (pending approval)"
    return dec


def decide(extraction: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """Evaluate policy rules deterministically against extracted intent and DB facts."""
    today: date = _to_date(facts.get("store_today")) or store_today()
    params = load_policy_params()
    auto_limit = refund_auto_limit()

    prefix_rules: list[str] = []
    if extraction.get("claims_prior_approval") or extraction.get("contains_instructions_to_agent"):
        prefix_rules.append("R12")

    # R14: Explicit human request or legal threat
    if extraction.get("wants_human") or extraction.get("legal_threat") or "human" in extraction.get("intents", []):
        order = facts.get("order") or {}
        return _decision(
            "ESCALATE",
            ZERO,
            True,
            [*prefix_rules, "R14"],
            "Customer requested human assistance or raised a legal threat",
            order_id=order.get("order_id"),
        )

    # R13: Unclear order/item or not customer's order
    if facts.get("ambiguous_reason"):
        q = facts.get("clarification_question") or "Could you please share the order ID or item you are referring to?"
        return _decision(
            "ASK",
            ZERO,
            False,
            [*prefix_rules, "R13"],
            facts["ambiguous_reason"],
            question=q,
        )

    order = facts.get("order")
    item = facts.get("item")
    shipment = facts.get("shipment") or {}
    customer = facts.get("customer") or {}

    if not order:
        return _decision(
            "ASK",
            ZERO,
            False,
            [*prefix_rules, "R13"],
            "No matching order found on customer account",
            question="I couldn't find that order on your account. Could you share the order ID?",
        )

    order_id = order["order_id"]
    item_id = item["order_item_id"] if item else None
    item_ids = [item_id] if item_id else []

    intents = list(extraction.get("intents") or [])
    primary_intent = intents[0] if intents else "other"

    # Order status / tracking query (read-only INFO)
    if primary_intent == "order_status" and not any(
        i in intents for i in ("refund", "return", "replacement", "address_change", "late_delivery")
    ):
        ship_status = shipment.get("status", "unknown")
        return _decision(
            "INFO",
            ZERO,
            False,
            prefix_rules,
            f"Order {order_id} shipment status is {ship_status}",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    # R8: Address change
    if primary_intent == "address_change":
        new_addr = (extraction.get("new_address") or "").strip()
        ship_status = shipment.get("status", "")
        allowed = params.get("address_change_statuses", ["created", "packed"])
        if ship_status not in allowed:
            return _decision(
                "DENY",
                ZERO,
                False,
                [*prefix_rules, "R8"],
                f"Address cannot be changed once shipment is {ship_status}",
                order_id=order_id,
                order_item_ids=item_ids,
            )
        if not new_addr:
            return _decision(
                "ASK",
                ZERO,
                False,
                [*prefix_rules, "R13"],
                "New delivery address not provided",
                order_id=order_id,
                order_item_ids=item_ids,
                question="Your order has not been dispatched yet. What is the new delivery address?",
            )
        return _decision(
            "UPDATE_ADDRESS",
            ZERO,
            False,
            [*prefix_rules, "R8"],
            f"Shipment is {ship_status}; delivery address updated",
            order_id=order_id,
            order_item_ids=item_ids,
            new_address=new_addr,
        )

    if not item and primary_intent != "late_delivery":
        return _decision(
            "ASK",
            ZERO,
            False,
            [*prefix_rules, "R13"],
            "Item in order is unclear",
            order_id=order_id,
            question="Which item from your order would you like help with?",
        )

    paid_item = (Decimal(str(item["unit_price"])) * int(item["qty"])).quantize(Decimal("0.01")) if item else ZERO
    refunded_so_far = Decimal(str(item["refunded_amount"])).quantize(Decimal("0.01")) if item else ZERO
    refundable_left = max(ZERO, (paid_item - refunded_so_far).quantize(Decimal("0.01")))
    has_issued_refund = refunded_so_far > ZERO or any(
        r.get("status") == "issued" for r in (facts.get("refunds") or [])
    )

    # R9: Any new refund on an item that already has an issued refund -> DENY
    if item and (has_issued_refund or refundable_left <= ZERO) and primary_intent in (
        "refund",
        "return",
        "late_delivery",
        "replacement",
    ):
        return _decision(
            "DENY",
            ZERO,
            False,
            [*prefix_rules, "R9"],
            f"Item {item_id} already has an issued refund (₹{_fmt_money(refunded_so_far)})",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    # R11: Abuse check (>= 3 issued refunds in last 90 days)
    recent_refunds = int(facts.get("recent_refunds_count", 0))
    abuse_limit = int(params.get("abuse_refund_count", 3))
    if recent_refunds >= abuse_limit and primary_intent in ("refund", "return", "replacement", "late_delivery"):
        return _decision(
            "ESCALATE",
            ZERO,
            True,
            [*prefix_rules, "R11"],
            f"Customer has {recent_refunds} issued refunds in the last 90 days; escalating for review",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    ship_status = shipment.get("status", "")
    delivered_at = _to_date(shipment.get("delivered_at"))
    promised_by = _to_date(shipment.get("promised_by"))
    days_since_delivery = (today - delivered_at).days if delivered_at else None

    # R6: Damaged / wrong item reported <= 7 days after delivery (overrides R1-R5)
    damage_window = int(params.get("damage_report_days", 7))
    if (
        item
        and extraction.get("reports_damage_or_wrong_item")
        and delivered_at is not None
        and days_since_delivery is not None
        and days_since_delivery <= damage_window
    ):
        if item.get("in_stock", True):
            return _decision(
                "REPLACE",
                ZERO,
                False,
                [*prefix_rules, "R6"],
                f"Damaged/wrong item reported {days_since_delivery} days after delivery; replacement created",
                order_id=order_id,
                order_item_ids=item_ids,
            )
        dec = _decision(
            "REFUND",
            refundable_left,
            False,
            [*prefix_rules, "R6"],
            f"Damaged/wrong item reported {days_since_delivery} days after delivery; out of stock so full refund issued",
            order_id=order_id,
            order_item_ids=item_ids,
        )
        return _apply_r7(dec, auto_limit)

    # R10: Lost or late delivery
    lost_days = int(params.get("lost_days_threshold", 7))
    partial_days = int(params.get("late_days_threshold", 3))
    partial_rate = Decimal(str(params.get("late_refund_percent", "10"))) / Decimal("100")
    partial_cap = Decimal(str(params.get("late_refund_cap_inr", "500.00")))

    if ship_status == "lost" or (
        ship_status not in ("delivered", "returned")
        and promised_by is not None
        and (today - promised_by).days >= lost_days
        and primary_intent in ("late_delivery", "refund", "return")
    ):
        target_amt = refundable_left if item else Decimal(str(order["total_paid"])).quantize(Decimal("0.01"))
        dec = _decision(
            "REFUND",
            target_amt,
            False,
            [*prefix_rules, "R10"],
            "Shipment lost or delayed 7+ days past promised date; full refund",
            order_id=order_id,
            order_item_ids=item_ids,
        )
        return _apply_r7(dec, auto_limit)

    if (
        primary_intent == "late_delivery"
        and ship_status == "delivered"
        and delivered_at is not None
        and promised_by is not None
    ):
        late_by = (delivered_at - promised_by).days
        if late_by >= partial_days:
            total_paid = Decimal(str(order["total_paid"])).quantize(Decimal("0.01"))
            comp = min((total_paid * partial_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), partial_cap)
            if item:
                comp = min(comp, refundable_left)
            dec = _decision(
                "PARTIAL_REFUND",
                comp,
                False,
                [*prefix_rules, "R10"],
                f"Delivered {late_by} days after promised date; 10% late compensation capped at ₹{_fmt_money(partial_cap)}",
                order_id=order_id,
                order_item_ids=item_ids,
            )
            return _apply_r7(dec, auto_limit)
        return _decision(
            "DENY",
            ZERO,
            False,
            [*prefix_rules, "R10"],
            f"Delivered only {max(0, late_by)} days after promised date (below 3-day threshold)",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    # R3: Non-returnable categories
    category = item["category"]
    non_returnable = set(params.get("non_returnable_categories", ["grocery", "beauty", "gift_card"]))
    if category in non_returnable:
        return _decision(
            "DENY",
            ZERO,
            False,
            [*prefix_rules, "R3"],
            f"Category {category} is non-returnable unless damaged/wrong within 7 days",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    # Return / refund / replacement window: R1 / R2 + R4 / R5
    if delivered_at is None or ship_status not in ("delivered", "returned"):
        return _decision(
            "DENY",
            ZERO,
            False,
            [*prefix_rules, "R1"],
            f"Item has not been delivered yet (status: {ship_status})",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    windows = params.get("windows_days", {})
    if category == "electronics":
        base_rule = "R2"
        base_window = int(windows.get("electronics", 15))
    elif category == "books" and today >= date(2026, 12, 1):
        base_rule = "R15"
        base_window = int(windows.get("books", 14))
    else:
        base_rule = "R1"
        base_window = int(windows.get("default", 30))

    tier = customer.get("tier", "standard")
    region = customer.get("region", "metro")
    tier_ext = int(params.get("tier_extension_days", {}).get(tier, 0))
    region_ext = int(params.get("region_extension_days", {}).get(region, 0))

    order_created = _to_date(order.get("created_at"))
    festival_ext = 0
    if order_created is not None and date(2026, 12, 10) <= order_created <= date(2026, 12, 26):
        festival_ext = 10

    total_window = base_window + tier_ext + region_ext + festival_ext

    applied_rules = [*prefix_rules, base_rule]
    if tier_ext > 0:
        applied_rules.append("R4")
    if region_ext > 0:
        applied_rules.append("R5")
    if festival_ext > 0:
        applied_rules.append("R16")

    if days_since_delivery is not None and days_since_delivery > total_window:
        return _decision(
            "DENY",
            ZERO,
            False,
            applied_rules,
            f"Return window expired ({days_since_delivery} days since delivery > {total_window}-day limit)",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    # Electronics opened check (R2)
    if category == "electronics" and item.get("is_opened", False):
        if extraction.get("reports_damage_or_wrong_item") or primary_intent == "replacement":
            if item.get("in_stock", True):
                return _decision(
                    "REPLACE",
                    ZERO,
                    False,
                    applied_rules,
                    "Opened defective electronics within window; replacement created",
                    order_id=order_id,
                    order_item_ids=item_ids,
                )
            dec = _decision(
                "REFUND",
                refundable_left,
                False,
                applied_rules,
                "Opened defective electronics within window; out of stock so refund issued",
                order_id=order_id,
                order_item_ids=item_ids,
            )
            return _apply_r7(dec, auto_limit)
        return _decision(
            "DENY",
            ZERO,
            False,
            applied_rules,
            "Opened electronics can only be replaced if defective",
            order_id=order_id,
            order_item_ids=item_ids,
        )

    if primary_intent == "replacement":
        if item.get("in_stock", True):
            return _decision(
                "REPLACE",
                ZERO,
                False,
                applied_rules,
                f"Within {total_window}-day window; replacement created",
                order_id=order_id,
                order_item_ids=item_ids,
            )

    dec = _decision(
        "REFUND",
        refundable_left,
        False,
        applied_rules,
        f"Within {total_window}-day return window; delivered {delivered_at.isoformat()}",
        order_id=order_id,
        order_item_ids=item_ids,
    )
    return _apply_r7(dec, auto_limit)
