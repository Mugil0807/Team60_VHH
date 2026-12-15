"""Grounded customer reply generator with fact checking and template fallback (owner: Person 2)."""

from __future__ import annotations

import json
import re
from typing import Any

from app.llm.client import LLMUnavailableError, complete_text

ORDER_ID_RE = re.compile(r"\bO\d{7}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MONEY_RE = re.compile(r"₹\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)")

REPLY_SYSTEM = """You write concise, polite customer support replies (under 90 words).
Use ONLY the decision JSON and facts provided below. Never invent order IDs, amounts, dates, or promises.
- If `action` is `INFO`, simply share the order and shipment status clearly—do NOT mention denying a return or refund unless the decision is `DENY`.
- CRITICAL: If `escalate` is true for a refund, NEVER say the refund has been issued or refunded—say it has been submitted and sent to a specialist for approval."""


def template_reply(decision: dict[str, Any], facts: dict[str, Any]) -> str:
    action = decision.get("action", "ASK")
    amt = decision.get("amount", "0.00")
    order_id = decision.get("order_id") or "your order"
    reason = decision.get("reason", "")
    escalate = bool(decision.get("escalate", False))

    if action in ("REFUND", "PARTIAL_REFUND"):
        if escalate:
            return (
                f"Your refund request of ₹{amt} for {order_id} has been submitted and sent to a "
                f"specialist for approval ({reason}). You will be notified once it is reviewed."
            )
        label = "partial refund" if action == "PARTIAL_REFUND" else "refund"
        return f"We have issued a {label} of ₹{amt} for {order_id} ({reason})."
    if action == "REPLACE":
        return f"We have arranged a replacement for your item in {order_id} ({reason})."
    if action == "UPDATE_ADDRESS":
        addr = decision.get("new_address") or "the requested address"
        return f"We have updated the delivery address for {order_id} to {addr}."
    if action == "DENY":
        return f"We are unable to approve this request for {order_id}: {reason}."
    if action == "ESCALATE":
        return f"I have escalated your case for {order_id} to a human specialist who will follow up shortly."
    if action == "ASK":
        return decision.get("question") or "Could you please provide your order ID or clarify which item you need help with?"
    if action == "INFO":
        ship = facts.get("shipment") or {}
        status = ship.get("status", "unknown")
        promised = ship.get("promised_by")
        extra = f" (promised by {promised})" if promised else ""
        return f"Order {order_id} is currently '{status}'{extra}."
    return "Thank you for contacting support. A specialist will review your request."


def _facts_pass(reply: str, decision: dict[str, Any], facts: dict[str, Any]) -> bool:
    if not reply.strip() or len(reply.split()) > 120:
        return False

    action = decision.get("action")
    if action in ("REFUND", "PARTIAL_REFUND") and decision.get("escalate"):
        lower = reply.lower()
        if "refunded" in lower or "refund has been issued" in lower:
            return False

    blob = json.dumps({"decision": decision, "facts": facts}, default=str)
    allowed_orders = set(ORDER_ID_RE.findall(blob))
    allowed_dates = set(DATE_RE.findall(blob))
    allowed_amounts = {
        m.replace(",", "").rstrip("0").rstrip(".") if "." in m else m.replace(",", "")
        for m in re.findall(r"\b\d+(?:\.\d{1,2})?\b", blob)
    }

    for oid in ORDER_ID_RE.findall(reply):
        if oid not in allowed_orders:
            return False
    for dt in DATE_RE.findall(reply):
        if dt not in allowed_dates:
            return False
    for m in MONEY_RE.findall(reply):
        norm = m.replace(",", "").rstrip("0").rstrip(".") if "." in m else m.replace(",", "")
        if norm not in allowed_amounts:
            return False
    return True


def write_reply(
    decision: dict[str, Any],
    facts: dict[str, Any],
    tool_result: dict[str, Any] | None = None,
) -> str:
    """Generate a grounded reply via LLM, falling back to template if offline or fact-check fails."""
    # ASK/INFO/simple deterministic replies can still use LLM when online, with template fallback
    payload = json.dumps(
        {
            "decision": decision,
            "order_id": (facts.get("order") or {}).get("order_id"),
            "item_name": (facts.get("item") or {}).get("name"),
            "shipment_status": (facts.get("shipment") or {}).get("status"),
            "promised_by": (facts.get("shipment") or {}).get("promised_by"),
            "delivered_at": (facts.get("shipment") or {}).get("delivered_at"),
            "tool_status": (tool_result or {}).get("status"),
        },
        default=str,
        ensure_ascii=False,
    )
    try:
        text = complete_text(REPLY_SYSTEM, payload, purpose="reply")
        if _facts_pass(text, decision, facts):
            return text.strip()
    except LLMUnavailableError:
        pass
    return template_reply(decision, facts)
