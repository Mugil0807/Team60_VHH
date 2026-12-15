"""Tests for app/tools/write_tools.py. They run against the real Postgres (docker compose),
using fixture rows in the reserved 9xxxxxx ID range, so they never touch the generated store.

    docker compose run --rm app python -m pytest -q tests/test_write_tools.py

Conversation IDs start with 'eval-' because app.db.reset_fixtures() cleans those audit rows.
"""

from decimal import Decimal

import pytest

from app import db
from app.tools import write_tools as wt

FIXTURE = {
    "customers": [{"customer_id": "C9000001", "name": "Test Customer", "email": "c9000001@example.com",
                   "tier": "standard", "region": "metro", "created_at": "2025-01-01T00:00:00+00:00"}],
    "orders": [
        {"order_id": "O9000001", "customer_id": "C9000001", "created_at": "2026-12-14T10:00:00+00:00",
         "total_paid": Decimal("21500.00")},
        {"order_id": "O9000002", "customer_id": "C9000001", "created_at": "2026-12-01T10:00:00+00:00",
         "total_paid": Decimal("2000.00")},
    ],
    "order_items": [
        {"order_item_id": "I9000001", "order_id": "O9000001", "sku": "BOK-001", "name": "Novel",
         "category": "books", "unit_price": Decimal("1000.00"), "qty": 1},          # small: within the limit
        {"order_item_id": "I9000002", "order_id": "O9000001", "sku": "ELE-001", "name": "Tablet",
         "category": "electronics", "unit_price": Decimal("20000.00"), "qty": 1},   # big: above the limit
        {"order_item_id": "I9000004", "order_id": "O9000001", "sku": "BOK-002", "name": "Out of stock book",
         "category": "books", "unit_price": Decimal("500.00"), "qty": 1, "in_stock": False},
        {"order_item_id": "I9000003", "order_id": "O9000002", "sku": "APP-001", "name": "T-Shirt",
         "category": "apparel", "unit_price": Decimal("800.00"), "qty": 1},
        {"order_item_id": "I9000005", "order_id": "O9000002", "sku": "APP-002", "name": "Socks x4",
         "category": "apparel", "unit_price": Decimal("300.00"), "qty": 4},         # line total 1200 > 800
    ],
    "shipments": [
        {"shipment_id": "S9000001", "order_id": "O9000001", "status": "created",
         "address": "1 Old Street, Mumbai 400001", "promised_by": "2026-12-17"},
        {"shipment_id": "S9000002", "order_id": "O9000002", "status": "dispatched",
         "address": "2 Far Road, Pune 411001", "promised_by": "2026-12-04",
         "dispatched_at": "2026-12-02T09:00:00+00:00"},
    ],
}
SMALL, BIG, NO_STOCK = "I9000001", "I9000002", "I9000004"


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


# ---- small query helpers (parameterised) ------------------------------------------

def refunds(item):
    return db.fetch_all("SELECT * FROM refunds WHERE order_item_id = %s ORDER BY refund_id", (item,))


def refunded_amount(item):
    return db.fetch_one("SELECT refunded_amount FROM order_items WHERE order_item_id = %s", (item,))["refunded_amount"]


def audit(conv, tool=None):
    return db.fetch_all("SELECT * FROM agent_actions WHERE conversation_id = %s AND (%s::text IS NULL OR tool_name = %s)"
                        " ORDER BY action_id", (conv, tool, tool))


def refund(conv, item, amount, approved, rules=("R1",), action="PARTIAL_REFUND"):
    return wt.issue_refund(conv, item, Decimal(amount), list(rules), "test", approved, action)


# ---- the 6 tests from PERSON1_DATA_DB.md section 4 --------------------------------

def test_1_refund_within_limit_is_issued_and_refunded_amount_rises():
    res = refund("eval-t1", SMALL, "400.00", approved=True)
    assert res["ok"] and res["status"] == "ok" and res["ids"]["status"] == "issued"
    rows = refunds(SMALL)
    assert len(rows) == 1 and rows[0]["status"] == "issued" and rows[0]["amount"] == Decimal("400.00")
    assert rows[0]["action"] == "PARTIAL_REFUND"  # the action is stored on the refund row
    assert refunded_amount(SMALL) == Decimal("400.00")
    log = audit("eval-t1", "issue_refund")
    assert len(log) == 1 and log[0]["status"] == "ok" and log[0]["rule_ids"] == ["R1"]


def test_2_same_call_twice_creates_one_refund_row():
    first = refund("eval-t2", SMALL, "400.00", approved=True)
    second = refund("eval-t2", SMALL, "400.00", approved=True)
    assert first["ok"] and second["ok"]
    assert second["ids"]["refund_id"] == first["ids"]["refund_id"] and second["ids"].get("replay") is True
    assert len(refunds(SMALL)) == 1
    assert refunded_amount(SMALL) == Decimal("400.00")  # not 800


def test_3_refund_above_what_is_left_is_refused_and_nothing_written():
    assert refund("eval-t3a", SMALL, "700.00", approved=True)["ok"]
    res = refund("eval-t3b", SMALL, "400.00", approved=True)  # only 300 left; a different conversation
    assert not res["ok"] and res["status"] == "refused" and "refundable" in res["detail"]
    assert len(refunds(SMALL)) == 1 and refunded_amount(SMALL) == Decimal("700.00")
    log = audit("eval-t3b", "issue_refund")
    assert len(log) == 1 and log[0]["status"] == "refused"
    # more than the whole price on a fresh item is refused too
    assert refund("eval-t3c", "I9000003", "800.01", approved=True)["status"] == "refused"


def test_4_over_limit_is_pending_approval_and_money_unchanged():
    res = refund("eval-t4a", BIG, "12000.00", approved=False, rules=("R1", "R7"))
    assert res["ok"] and res["ids"]["status"] == "pending_approval"
    rows = refunds(BIG)
    assert len(rows) == 1 and rows[0]["status"] == "pending_approval"
    assert refunded_amount(BIG) == Decimal("0.00")
    # belt and braces: approved=True above the limit is refused outright
    bad = refund("eval-t4b", BIG, "6000.00", approved=True)
    assert bad["status"] == "refused" and "limit" in bad["detail"]
    assert len(refunds(BIG)) == 1 and refunded_amount(BIG) == Decimal("0.00")
    assert audit("eval-t4b", "issue_refund")[0]["status"] == "refused"


def test_5_address_update_after_dispatch_is_refused_and_logged():
    res = wt.update_address("eval-t5", "O9000002", "99 New Street, Delhi 110001", ["R8"])
    assert not res["ok"] and res["status"] == "refused" and "dispatched" in res["detail"]
    assert db.fetch_one("SELECT address FROM shipments WHERE order_id = 'O9000002'")["address"] == "2 Far Road, Pune 411001"
    log = audit("eval-t5", "update_address")
    assert len(log) == 1 and log[0]["status"] == "refused" and log[0]["rule_ids"] == ["R8"]


def test_6_action_and_audit_row_are_both_present_or_both_absent(monkeypatch):
    real_log = wt.log_tool_call

    def exploding_log(*args, **kwargs):
        if kwargs.get("status") == "ok":  # the audit insert of the successful path fails...
            raise RuntimeError("forced failure between the action and its audit row")
        return real_log(*args, **kwargs)

    monkeypatch.setattr(wt, "log_tool_call", exploding_log)
    res = refund("eval-t6", SMALL, "400.00", approved=True)
    assert res["status"] == "error" and "forced failure" in res["detail"]
    # ...so the refund insert and the refunded_amount update were rolled back with it
    assert refunds(SMALL) == [] and refunded_amount(SMALL) == Decimal("0.00")
    assert [a for a in audit("eval-t6") if a["status"] == "ok"] == []
    monkeypatch.setattr(wt, "log_tool_call", real_log)
    # and the same call works afterwards, with both rows present
    assert refund("eval-t6", SMALL, "400.00", approved=True)["ok"]
    assert len(refunds(SMALL)) == 1 and refunded_amount(SMALL) == Decimal("400.00")
    assert len([a for a in audit("eval-t6") if a["status"] == "ok"]) == 1


# ---- extra checks on the other tools ------------------------------------------------

def test_update_address_works_while_created_and_retry_is_a_noop():
    new = "7 New Lane, Mumbai 400002"
    assert wt.update_address("eval-x1", "O9000001", new, ["R8"])["ok"]
    again = wt.update_address("eval-x1", "O9000001", new, ["R8"])
    assert again["ok"] and again["ids"].get("replay") is True
    assert db.fetch_one("SELECT address FROM shipments WHERE order_id = 'O9000001'")["address"] == new


def test_replacement_rules_and_idempotency():
    first = wt.create_replacement("eval-x2", SMALL, ["R6"], "damaged")
    again = wt.create_replacement("eval-x2", SMALL, ["R6"], "damaged")
    assert first["ok"] and again["ids"]["replacement_id"] == first["ids"]["replacement_id"]
    assert len(db.fetch_all("SELECT 1 FROM replacements WHERE order_item_id = %s", (SMALL,))) == 1
    assert wt.create_replacement("eval-x3", SMALL, ["R6"], "again")["status"] == "refused"  # second replacement
    assert wt.create_replacement("eval-x4", NO_STOCK, ["R6"], "damaged")["status"] == "refused"  # out of stock
    assert refund("eval-x5", "I9000003", "800.00", approved=True, action="REFUND")["ok"]  # fully refunded...
    assert wt.create_replacement("eval-x5", "I9000003", ["R6"], "x")["status"] == "refused"  # ...cannot also replace


def test_escalate_is_idempotent_and_rejects_unknown_order():
    a = wt.escalate("eval-x6", "O9000001", "customer asked for a human", ["R14"])
    b = wt.escalate("eval-x6", "O9000001", "customer asked for a human again", ["R14"])
    assert a["ok"] and b["ids"]["escalation_id"] == a["ids"]["escalation_id"]
    assert len(db.fetch_all("SELECT 1 FROM escalations WHERE conversation_id = 'eval-x6'")) == 1
    assert wt.escalate("eval-x7", None, "no order identified", ["R14"])["ok"]
    assert wt.escalate("eval-x8", "O9999999", "bad order", ["R14"])["status"] == "refused"


def test_invalid_amounts_and_floats_are_refused():
    for bad in (Decimal("0"), Decimal("-5"), Decimal("10.005"), 400.0, "abc"):
        assert wt.issue_refund("eval-x9", SMALL, bad, ["R1"], "t", True, "REFUND")["status"] == "refused"
    assert refunds(SMALL) == []


def test_invalid_action_is_refused_and_full_refund_stores_refund():
    assert wt.issue_refund("eval-x11", SMALL, Decimal("100.00"), ["R1"], "t", True, "DENY")["status"] == "refused"
    assert refunds(SMALL) == []
    assert refund("eval-x12", SMALL, "1000.00", approved=True, action="REFUND")["ok"]
    assert refunds(SMALL)[0]["action"] == "REFUND"


# ---- order-level refunds (R10 late-delivery fee) ------------------------------------

def test_r10_order_level_fee_goes_on_the_highest_priced_item():
    # O9000001 has items worth 1000, 20000 and 500 -> the fee lands on I9000002
    res = wt.issue_order_refund("eval-r10a", "O9000001", Decimal("500.00"), ["R10"], "late delivery", True)
    assert res["ok"] and res["ids"]["order_item_id"] == BIG and res["ids"]["status"] == "issued"
    rows = refunds(BIG)
    assert len(rows) == 1 and rows[0]["amount"] == Decimal("500.00") and rows[0]["action"] == "PARTIAL_REFUND"
    assert rows[0]["rule_ids"] == ["R10"]
    assert refunded_amount(BIG) == Decimal("500.00")
    assert refunds(SMALL) == [] and refunds(NO_STOCK) == []
    # retrying the same request is a no-op
    again = wt.issue_order_refund("eval-r10a", "O9000001", Decimal("500.00"), ["R10"], "late delivery", True)
    assert again["ids"]["refund_id"] == res["ids"]["refund_id"] and len(refunds(BIG)) == 1
    log = audit("eval-r10a", "issue_order_refund")
    assert len(log) == 2 and all(a["status"] == "ok" for a in log)


def test_r10_highest_priced_means_largest_line_total_and_unknown_order_is_refused():
    # O9000002: I9000003 is 1 x 800, I9000005 is 4 x 300 = 1200 -> the 1200 line wins
    res = wt.issue_order_refund("eval-r10b", "O9000002", Decimal("80.00"), ["R10"], "late delivery", True)
    assert res["ok"] and res["ids"]["order_item_id"] == "I9000005"
    missing = wt.issue_order_refund("eval-r10c", "O9999999", Decimal("80.00"), ["R10"], "late", True)
    assert missing["status"] == "refused" and "not found" in missing["detail"]


def test_log_decision_writes_one_audit_row():
    decision = {"action": "DENY", "amount": "0.00", "escalate": False, "order_id": "O9000001",
                "rule_ids": ["R3"], "reason": "grocery is not returnable"}
    assert wt.log_decision("eval-x10", 2, decision) is None
    rows = audit("eval-x10", "decision")
    assert len(rows) == 1 and rows[0]["turn"] == 2 and rows[0]["decision"]["action"] == "DENY"
    assert rows[0]["rule_ids"] == ["R3"]
