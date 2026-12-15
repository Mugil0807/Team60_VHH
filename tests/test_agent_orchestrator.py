"""Integration tests for handle_turn hybrid and baseline modes (owner: Person 2)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.agent import baseline, orchestrator


def _patch_orchestrator_io(monkeypatch, *, executed_calls: list, logged_decisions: list):
    monkeypatch.setattr(
        orchestrator,
        "_load_or_update_conversation",
        lambda cid, cust, msg: ([msg], {"executed": []}, 0),
    )
    monkeypatch.setattr(orchestrator, "_save_state", lambda cid, state: None)
    def fake_gather(ext, cust, conversation_id=None, turn=0):
        return {
            "customer": {"customer_id": cust, "tier": "standard", "region": "metro"},
            "order": {"order_id": "O9000001", "customer_id": cust, "total_paid": Decimal("1499.00")},
            "item": {
                "order_item_id": "I9000001",
                "order_id": "O9000001",
                "name": "Cotton Shirt",
                "category": "apparel",
                "unit_price": Decimal("1499.00"),
                "qty": 1,
                "is_opened": False,
                "in_stock": True,
                "refunded_amount": Decimal("0.00"),
            },
            "shipment": {
                "shipment_id": "S9000001",
                "order_id": "O9000001",
                "status": "delivered",
                "address": "123 Main St",
                "promised_by": "2026-12-05",
                "delivered_at": datetime(2026, 12, 5, tzinfo=timezone.utc),
            },
            "recent_refunds_count": 0,
            "store_today": "2026-12-16",
        }
    monkeypatch.setattr(orchestrator, "gather_facts", fake_gather)
    monkeypatch.setattr(baseline, "gather_facts", fake_gather)
    monkeypatch.setattr(
        orchestrator,
        "issue_refund",
        lambda **kw: executed_calls.append(("issue_refund", kw))
        or {"ok": True, "status": "ok", "detail": "refund issued", "ids": {"refund_id": 1}},
    )
    monkeypatch.setattr(
        orchestrator,
        "log_decision",
        lambda cid, turn, dec: logged_decisions.append((cid, turn, dec)),
    )
    monkeypatch.setattr(
        orchestrator,
        "_turn_tool_calls",
        lambda cid, turn: [{"tool_name": "issue_refund", "status": "ok"}],
    )


def test_handle_turn_hybrid_offline_fallback(monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "1")
    executed_calls: list = []
    logged_decisions: list = []
    _patch_orchestrator_io(monkeypatch, executed_calls=executed_calls, logged_decisions=logged_decisions)

    result = orchestrator.handle_turn("conv-1", "C9000001", "Please refund order O9000001", mode="hybrid")
    assert set(result.keys()) == {"reply", "decision", "tool_calls"}
    assert result["decision"]["action"] == "REFUND"
    assert result["decision"]["amount"] == "1499.00"
    assert result["decision"]["escalate"] is False
    assert "R1" in result["decision"]["rule_ids"]
    assert result["decision"]["llm_fallback"] is True
    assert len(executed_calls) == 1
    assert len(logged_decisions) == 1


def test_handle_turn_baseline_mode(monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "1")
    executed_calls: list = []
    logged_decisions: list = []
    _patch_orchestrator_io(monkeypatch, executed_calls=executed_calls, logged_decisions=logged_decisions)

    result = orchestrator.handle_turn("conv-2", "C9000001", "Please refund order O9000001", mode="baseline")
    assert set(result.keys()) == {"reply", "decision", "tool_calls"}
    assert result["decision"]["action"] == "ASK"
    assert result["decision"]["amount"] == "0.00"
    assert len(logged_decisions) == 1
