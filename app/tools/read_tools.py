"""Parameterised read tools against Person 1's PostgreSQL schema (owner: Person 2)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.config import store_today
from app.db import fetch_all, fetch_one, log_tool_call


def _log(
    conversation_id: str | None,
    turn: int,
    tool_name: str,
    args: dict[str, Any],
    result: Any,
    status: str = "ok",
) -> None:
    if conversation_id:
        log_tool_call(
            conversation_id=conversation_id,
            turn=turn,
            tool_name=tool_name,
            args=args,
            result=result,
            status=status,
        )


def get_customer(customer_id: str) -> dict[str, Any] | None:
    """Fetch customer profile (tier, region, name, email)."""
    return fetch_one(
        """
        SELECT customer_id, name, email, tier, region, created_at
        FROM customers
        WHERE customer_id = %s
        """,
        (customer_id,),
    )


def find_orders(
    customer_id: str,
    limit: int = 10,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> list[dict[str, Any]]:
    """Return recent orders for a customer, ordered newest first, with their items."""
    orders = fetch_all(
        """
        SELECT o.order_id, o.customer_id, o.created_at, o.total_paid,
               s.status AS shipment_status, s.promised_by, s.delivered_at
        FROM orders o
        LEFT JOIN shipments s ON s.order_id = o.order_id
        WHERE o.customer_id = %s
        ORDER BY o.created_at DESC
        LIMIT %s
        """,
        (customer_id, limit),
    )
    if orders:
        order_ids = [o["order_id"] for o in orders]
        items = fetch_all(
            """
            SELECT order_item_id, order_id, sku, name, category, unit_price, qty,
                   is_opened, in_stock, refunded_amount
            FROM order_items
            WHERE order_id = ANY(%s)
            ORDER BY order_item_id
            """,
            (order_ids,),
        )
        by_order: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_order.setdefault(item["order_id"], []).append(item)
        for o in orders:
            o["items"] = by_order.get(o["order_id"], [])
    _log(
        conversation_id,
        turn,
        "find_orders",
        {"customer_id": customer_id, "limit": limit},
        {"count": len(orders), "order_ids": [o["order_id"] for o in orders]},
    )
    return orders


def get_order(
    order_id: str,
    customer_id: str,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> dict[str, Any] | None:
    """Fetch order + items if and only if the order belongs to `customer_id`."""
    order = fetch_one(
        """
        SELECT order_id, customer_id, created_at, total_paid
        FROM orders
        WHERE order_id = %s AND customer_id = %s
        """,
        (order_id, customer_id),
    )
    if order is None:
        _log(
            conversation_id,
            turn,
            "get_order",
            {"order_id": order_id, "customer_id": customer_id},
            None,
            status="ok",
        )
        return None

    items = fetch_all(
        """
        SELECT order_item_id, order_id, sku, name, category, unit_price, qty,
               is_opened, in_stock, refunded_amount
        FROM order_items
        WHERE order_id = %s
        ORDER BY order_item_id
        """,
        (order_id,),
    )
    order["items"] = items
    _log(
        conversation_id,
        turn,
        "get_order",
        {"order_id": order_id, "customer_id": customer_id},
        {"order_id": order_id, "item_count": len(items)},
    )
    return order


def get_shipment(
    order_id: str,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> dict[str, Any] | None:
    """Fetch shipment details for an order."""
    shipment = fetch_one(
        """
        SELECT shipment_id, order_id, status, address, promised_by, dispatched_at, delivered_at
        FROM shipments
        WHERE order_id = %s
        """,
        (order_id,),
    )
    _log(
        conversation_id,
        turn,
        "get_shipment",
        {"order_id": order_id},
        shipment,
    )
    return shipment


def get_refunds(
    order_item_id: str,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> list[dict[str, Any]]:
    """Fetch all refund rows for an order item."""
    refunds = fetch_all(
        """
        SELECT refund_id, order_item_id, amount, status, rule_ids, reason, conversation_id, created_at
        FROM refunds
        WHERE order_item_id = %s
        ORDER BY created_at ASC, refund_id ASC
        """,
        (order_item_id,),
    )
    _log(
        conversation_id,
        turn,
        "get_refunds",
        {"order_item_id": order_item_id},
        {"count": len(refunds)},
    )
    return refunds


def count_recent_refunds(
    customer_id: str,
    days: int = 90,
    *,
    conversation_id: str | None = None,
    turn: int = 0,
) -> int:
    """Count non-rejected refunds for a customer in the last `days` relative to STORE_TODAY."""
    cutoff = store_today() - timedelta(days=days)
    row = fetch_one(
        """
        SELECT COUNT(*) AS cnt
        FROM refunds r
        JOIN order_items oi ON oi.order_item_id = r.order_item_id
        JOIN orders o ON o.order_id = oi.order_id
        WHERE o.customer_id = %s
          AND r.status = 'issued'
          AND r.created_at::date >= %s
        """,
        (customer_id, cutoff),
    )
    cnt = int(row["cnt"]) if row else 0
    _log(
        conversation_id,
        turn,
        "count_recent_refunds",
        {"customer_id": customer_id, "days": days, "cutoff": str(cutoff)},
        {"count": cnt},
    )
    return cnt
