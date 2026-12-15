"""Order and item resolution + fact gathering using read tools (owner: Person 2)."""

from __future__ import annotations

import re
from typing import Any

from app.config import store_today
from app.tools.read_tools import (
    count_recent_refunds,
    find_orders,
    get_customer,
    get_order,
    get_refunds,
    get_shipment,
)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1}


def _match_item(items: list[dict[str, Any]], item_ref: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if not items:
        return None, "Order has no items"
    if len(items) == 1:
        return items[0], None
    if not item_ref:
        return None, "Multiple items in order and no item specified"

    ref_tokens = _tokens(item_ref)
    if not ref_tokens:
        return None, "Item description is unclear"

    scored: list[tuple[int, dict[str, Any]]] = []
    for it in items:
        name_tokens = _tokens(str(it.get("name", ""))) | _tokens(str(it.get("category", "")))
        overlap = len(ref_tokens & name_tokens)
        if overlap > 0:
            scored.append((overlap, it))

    if not scored:
        return None, f"Could not match '{item_ref}' to any item in the order"
    scored.sort(key=lambda x: x[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, f"'{item_ref}' matches multiple items in the order"
    return scored[0][1], None


def gather_facts(
    extraction: dict[str, Any],
    customer_id: str,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> dict[str, Any]:
    """Resolve order, item, shipment, and refund history into a facts dict."""
    customer = get_customer(customer_id)
    facts: dict[str, Any] = {
        "customer": customer,
        "order": None,
        "item": None,
        "shipment": None,
        "refunds": [],
        "recent_refunds_count": 0,
        "store_today": store_today().isoformat(),
        "ambiguous_reason": None,
        "clarification_question": None,
    }

    order_ref = extraction.get("order_ref")
    item_ref = extraction.get("item_ref")
    order: dict[str, Any] | None = None

    if order_ref:
        order = get_order(order_ref, customer_id, conversation_id=conversation_id, turn=turn)
        if order is None:
            facts["ambiguous_reason"] = f"Order {order_ref} was not found on customer {customer_id}'s account"
            facts["clarification_question"] = (
                f"I couldn't find order {order_ref} on your account. Please double-check the order ID."
            )
            return facts
    else:
        recent = find_orders(customer_id, limit=10, conversation_id=conversation_id, turn=turn)
        if not recent:
            facts["ambiguous_reason"] = "Customer has no orders"
            facts["clarification_question"] = "I couldn't find any orders on your account. Could you share an order ID?"
            return facts
        if len(recent) == 1:
            order = recent[0]
        elif item_ref:
            matches = []
            for cand in recent:
                matched_item, err = _match_item(cand.get("items", []), item_ref)
                if matched_item is not None and err is None:
                    matches.append(cand)
            if len(matches) == 1:
                order = matches[0]
            else:
                listing = ", ".join(o["order_id"] for o in recent[:5])
                facts["ambiguous_reason"] = "Multiple recent orders found and item reference is ambiguous"
                facts["clarification_question"] = (
                    f"You have multiple recent orders ({listing}). Which order ID would you like help with?"
                )
                return facts
        else:
            listing = ", ".join(o["order_id"] for o in recent[:5])
            facts["ambiguous_reason"] = "Multiple recent orders found without an order ID"
            facts["clarification_question"] = (
                f"You have multiple recent orders ({listing}). Which order ID is this about?"
            )
            return facts

    facts["order"] = order
    facts["shipment"] = get_shipment(order["order_id"], conversation_id=conversation_id, turn=turn)
    facts["recent_refunds_count"] = count_recent_refunds(
        customer_id, days=90, conversation_id=conversation_id, turn=turn
    )

    items = order.get("items", [])
    matched_item, item_err = _match_item(items, item_ref)
    if matched_item is None:
        # Order-level intents (e.g., order_status, address_change, late_delivery) don't always need a single item
        intents = extraction.get("intents") or []
        primary = intents[0] if intents else "other"
        if primary in ("order_status", "address_change", "late_delivery"):
            facts["item"] = items[0] if len(items) == 1 else None
            return facts
        names = ", ".join(it["name"] for it in items[:5])
        facts["ambiguous_reason"] = item_err or "Item unclear"
        facts["clarification_question"] = (
            f"Your order {order['order_id']} contains multiple items ({names}). Which item is this regarding?"
        )
        return facts

    facts["item"] = matched_item
    facts["refunds"] = get_refunds(matched_item["order_item_id"], conversation_id=conversation_id, turn=turn)
    return facts
