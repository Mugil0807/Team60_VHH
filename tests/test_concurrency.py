"""Concurrency test for the refund write path (PERSON1_DATA_DB.md section 6).

Two conversations ask for the FULL refund of the same item at the same moment. Only one fits.
issue_refund locks the item row (SELECT ... FOR UPDATE), so the second request waits, then sees the
updated refunded_amount and is refused. Exactly one refund is issued.

    docker compose run --rm app python -m pytest -q tests/test_concurrency.py
"""

import threading
from decimal import Decimal

import pytest

from app import db
from app.tools import write_tools as wt

ITEM = "I9100001"
PRICE = Decimal("1000.00")  # within REFUND_AUTO_LIMIT, so approved=True is allowed
CONVS = ("eval-c1", "eval-c2")

FIXTURE = {
    "customers": [{"customer_id": "C9100001", "name": "Race Customer", "email": "c9100001@example.com",
                   "tier": "standard", "region": "metro", "created_at": "2025-01-01T00:00:00+00:00"}],
    "orders": [{"order_id": "O9100001", "customer_id": "C9100001", "created_at": "2026-12-10T10:00:00+00:00",
                "total_paid": PRICE}],
    "order_items": [{"order_item_id": ITEM, "order_id": "O9100001", "sku": "BOK-900", "name": "Race book",
                     "category": "books", "unit_price": PRICE, "qty": 1}],
    "shipments": [{"shipment_id": "S9100001", "order_id": "O9100001", "status": "delivered",
                   "address": "3 Race Lane, Mumbai 400001", "promised_by": "2026-12-14",
                   "dispatched_at": "2026-12-11T09:00:00+00:00", "delivered_at": "2026-12-13T09:00:00+00:00"}],
}


@pytest.fixture(autouse=True)
def store(monkeypatch):
    monkeypatch.setenv("REFUND_AUTO_LIMIT", "5000")
    db.reset_fixtures()
    db.load_fixture(FIXTURE)
    yield
    db.reset_fixtures()


@pytest.fixture(scope="module", autouse=True)
def close_pool_at_end():
    yield
    db.close_pool()


def test_two_simultaneous_full_refunds_issue_exactly_one():
    barrier = threading.Barrier(len(CONVS))
    results: dict[str, dict] = {}

    def worker(conv: str) -> None:
        barrier.wait(timeout=10)  # both threads release together
        results[conv] = wt.issue_refund(conv, ITEM, PRICE, ["R1"], "race test", True, "REFUND")

    threads = [threading.Thread(target=worker, args=(c,)) for c in CONVS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == 2, "a worker thread did not finish"

    statuses = sorted(r["status"] for r in results.values())
    assert statuses == ["ok", "refused"], results  # one wins, the other is cleanly refused (not 'error')

    rows = db.fetch_all("SELECT * FROM refunds WHERE order_item_id = %s", (ITEM,))
    assert len(rows) == 1 and rows[0]["status"] == "issued" and rows[0]["amount"] == PRICE

    item = db.fetch_one("SELECT refunded_amount FROM order_items WHERE order_item_id = %s", (ITEM,))
    assert item["refunded_amount"] == PRICE

    # both attempts are audited: the winner as ok, the loser as refused
    for conv in CONVS:
        log = db.fetch_all("SELECT status FROM agent_actions WHERE conversation_id = %s AND tool_name = 'issue_refund'",
                           (conv,))
        assert len(log) == 1, f"{conv} should have exactly one audit row"
        assert log[0]["status"] == results[conv]["status"]
