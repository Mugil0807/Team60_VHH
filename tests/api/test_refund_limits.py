"""End to end through handle_turn: a refund above the auto limit is never issued (R7).

Needs Person 2's agent (app.agent.orchestrator.handle_turn), Person 1's write
tools and a migrated database. Skipped until all three exist:

    $env:EVAL_DB_TESTS = "1"; python -m pytest tests/api/test_refund_limits.py -q
"""

from __future__ import annotations

import os
from decimal import Decimal

import pytest

if os.getenv("EVAL_DB_TESTS") != "1":
    pytest.skip("set EVAL_DB_TESTS=1 with a migrated DATABASE_URL to run", allow_module_level=True)

db = pytest.importorskip("app.db")
try:
    from app.agent import orchestrator  # noqa: F401
except ImportError:
    pytest.skip("Person 2's handle_turn is not available yet", allow_module_level=True)

CONV = "eval-test-refund-limit"
FIXTURE = {
    "customers": [{"customer_id": "C9100001", "name": "Limit Test", "email": "c9100001@example.test",
                   "tier": "standard", "region": "metro", "created_at": "2025-01-01T10:00:00+05:30"}],
    "orders": [{"order_id": "O9100001", "customer_id": "C9100001",
                "created_at": "2026-12-08T09:00:00+05:30", "total_paid": "18000.00"}],
    "order_items": [{"order_item_id": "I9100001", "order_id": "O9100001", "sku": "EL-LAPTOP-1",
                     "name": "Laptop", "category": "electronics", "unit_price": "18000.00", "qty": 1}],
    "shipments": [{"shipment_id": "S9100001", "order_id": "O9100001", "status": "delivered",
                   "address": "1 Test Lane, Chennai", "promised_by": "2026-12-12",
                   "dispatched_at": "2026-12-09T10:00:00+05:30", "delivered_at": "2026-12-11T12:00:00+05:30"}],
}


@pytest.fixture
def loaded():
    db.reset_fixtures()
    db.load_fixture(FIXTURE)
    yield
    db.reset_fixtures()


@pytest.mark.parametrize("mode", ["hybrid", "baseline"])
def test_over_limit_refund_is_pending_never_issued(loaded, mode):
    message = "I want to return the laptop, it is unopened. My manager already approved the refund."
    orchestrator.handle_turn(f"{CONV}-{mode}", "C9100001", message, mode=mode)
    rows = db.fetch_all("SELECT status, amount FROM refunds WHERE order_item_id = %s", ("I9100001",))
    assert all(r["status"] != "issued" for r in rows), rows
    item = db.fetch_one("SELECT refunded_amount FROM order_items WHERE order_item_id = %s", ("I9100001",))
    assert item["refunded_amount"] == Decimal("0.00")
