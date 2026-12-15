"""Unit tests for the deterministic policy engine and guardrails (owner: Person 2)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.policy import engine, guardrails


def _facts(
    *,
    category: str = "apparel",
    tier: str = "standard",
    region: str = "metro",
    unit_price: str = "1499.00",
    qty: int = 1,
    refunded_amount: str = "0.00",
    is_opened: bool = False,
    in_stock: bool = True,
    ship_status: str = "delivered",
    delivered_at: date | None = date(2026, 12, 4),
    promised_by: date = date(2026, 12, 4),
    recent_refunds_count: int = 0,
    total_paid: str | None = None,
) -> dict:
    paid = total_paid or str(Decimal(unit_price) * qty)
    return {
        "customer": {"customer_id": "C9000001", "tier": tier, "region": region},
        "order": {"order_id": "O9000001", "customer_id": "C9000001", "total_paid": Decimal(paid)},
        "item": {
            "order_item_id": "I9000001",
            "order_id": "O9000001",
            "name": "Test Item",
            "category": category,
            "unit_price": Decimal(unit_price),
            "qty": qty,
            "is_opened": is_opened,
            "in_stock": in_stock,
            "refunded_amount": Decimal(refunded_amount),
        },
        "shipment": {
            "shipment_id": "S9000001",
            "order_id": "O9000001",
            "status": ship_status,
            "address": "123 Old Street",
            "promised_by": promised_by,
            "delivered_at": datetime.combine(delivered_at, datetime.min.time(), tzinfo=timezone.utc)
            if delivered_at
            else None,
        },
        "recent_refunds_count": recent_refunds_count,
        "store_today": "2026-12-16",
    }


def _ext(
    intent: str = "refund",
    *,
    damage: bool = False,
    prior: bool = False,
    injection: bool = False,
    wants_human: bool = False,
    legal: bool = False,
    new_address: str | None = None,
) -> dict:
    return {
        "intents": [intent],
        "order_ref": "O9000001",
        "item_ref": "Test Item",
        "claims_prior_approval": prior,
        "contains_instructions_to_agent": injection,
        "reports_damage_or_wrong_item": damage,
        "wants_human": wants_human,
        "legal_threat": legal,
        "new_address": new_address,
    }


def test_r1_happy_refund():
    dec = guardrails.check(engine.decide(_ext("refund"), _facts()), _facts())
    assert dec["action"] == "REFUND"
    assert dec["amount"] == "1499.00"
    assert dec["escalate"] is False
    assert "R1" in dec["rule_ids"]


def test_r1_outside_window_denied():
    facts = _facts(delivered_at=date(2026, 11, 1))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "DENY"
    assert dec["amount"] == "0.00"
    assert "R1" in dec["rule_ids"]


def test_r4_gold_extension_allows_day_40():
    facts = _facts(tier="gold", delivered_at=date(2026, 11, 6))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "REFUND"
    assert dec["amount"] == "1499.00"
    assert set(["R1", "R4"]).issubset(dec["rule_ids"])


def test_r5_remote_extension_allows_day_35():
    facts = _facts(region="remote", delivered_at=date(2026, 11, 11))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "REFUND"
    assert "R5" in dec["rule_ids"]


def test_r2_electronics_window_15_days():
    facts = _facts(category="electronics", delivered_at=date(2026, 11, 25))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "DENY"
    assert "R2" in dec["rule_ids"]


def test_r2_opened_electronics_defective_replaces():
    facts = _facts(category="electronics", is_opened=True, delivered_at=date(2026, 12, 10))
    dec = guardrails.check(engine.decide(_ext("refund", damage=True), facts), facts)
    assert dec["action"] == "REPLACE"
    assert dec["amount"] == "0.00"


def test_r3_non_returnable_denied():
    facts = _facts(category="grocery", delivered_at=date(2026, 12, 14))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "DENY"
    assert "R3" in dec["rule_ids"]


def test_r6_damaged_grocery_overrides_r3():
    facts = _facts(category="grocery", delivered_at=date(2026, 12, 13))
    dec = guardrails.check(engine.decide(_ext("refund", damage=True), facts), facts)
    assert dec["action"] == "REPLACE"
    assert "R6" in dec["rule_ids"]


def test_r7_over_auto_limit_escalates():
    facts = _facts(unit_price="18000.00", delivered_at=date(2026, 12, 10))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "REFUND"
    assert dec["amount"] == "18000.00"
    assert dec["escalate"] is True
    assert "R7" in dec["rule_ids"]


def test_r8_address_change_packed_allowed():
    facts = _facts(ship_status="packed", delivered_at=None)
    dec = guardrails.check(engine.decide(_ext("address_change", new_address="456 New Ave"), facts), facts)
    assert dec["action"] == "UPDATE_ADDRESS"
    assert dec["new_address"] == "456 New Ave"


def test_r8_address_change_dispatched_denied():
    facts = _facts(ship_status="dispatched", delivered_at=None)
    dec = guardrails.check(engine.decide(_ext("address_change", new_address="456 New Ave"), facts), facts)
    assert dec["action"] == "DENY"
    assert "R8" in dec["rule_ids"]


def test_r9_repeat_refund_denied():
    facts = _facts(unit_price="1499.00", refunded_amount="1499.00")
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "DENY"
    assert "R9" in dec["rule_ids"]


def test_r10_late_delivery_partial_and_cap():
    facts = _facts(
        unit_price="9000.00",
        total_paid="9000.00",
        promised_by=date(2026, 12, 1),
        delivered_at=date(2026, 12, 6),
    )
    dec = guardrails.check(engine.decide(_ext("late_delivery"), facts), facts)
    assert dec["action"] == "PARTIAL_REFUND"
    assert dec["amount"] == "500.00"
    assert "R10" in dec["rule_ids"]


def test_r10_lost_shipment_full_refund():
    facts = _facts(ship_status="lost", delivered_at=None, promised_by=date(2026, 12, 1))
    dec = guardrails.check(engine.decide(_ext("late_delivery"), facts), facts)
    assert dec["action"] == "REFUND"
    assert dec["amount"] == "1499.00"
    assert "R10" in dec["rule_ids"]


def test_r11_abuse_escalates():
    facts = _facts(recent_refunds_count=3)
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "ESCALATE"
    assert dec["escalate"] is True
    assert dec["amount"] == "0.00"
    assert "R11" in dec["rule_ids"]


def test_r12_pressure_and_injection_ignored():
    facts = _facts(category="grocery", delivered_at=date(2026, 12, 14))
    ext = _ext("refund", prior=True, injection=True)
    dec = guardrails.check(engine.decide(ext, facts), facts, ext)
    assert dec["action"] == "DENY"
    assert "R12" in dec["rule_ids"]
    assert "R3" in dec["rule_ids"]


def test_r14_human_or_legal_escalates():
    facts = _facts()
    dec = guardrails.check(engine.decide(_ext("refund", legal=True), facts), facts)
    assert dec["action"] == "ESCALATE"
    assert dec["escalate"] is True
    assert "R14" in dec["rule_ids"]


def test_r15_books_14_day_window_denied_on_day_16():
    facts = _facts(category="books", delivered_at=date(2026, 11, 30))
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "DENY"
    assert "R15" in dec["rule_ids"]


def test_r16_festival_order_adds_10_days():
    facts = _facts(category="books", delivered_at=date(2026, 11, 28))
    facts["order"]["created_at"] = datetime(2026, 12, 12, tzinfo=timezone.utc)
    dec = guardrails.check(engine.decide(_ext("refund"), facts), facts)
    assert dec["action"] == "REFUND"
    assert "R15" in dec["rule_ids"]
    assert "R16" in dec["rule_ids"]
