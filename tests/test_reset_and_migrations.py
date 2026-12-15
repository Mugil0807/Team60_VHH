"""Tests for reset_fixtures() undoing eval writes on STORE rows, and for migration 003.

These read the generated store (python -m data.load_store); they skip if it is not loaded.

    docker compose run --rm app python -m pytest -q tests/test_reset_and_migrations.py
"""

from decimal import Decimal

import psycopg
import pytest

from app import db
from app.tools import write_tools as wt


@pytest.fixture(scope="module", autouse=True)
def store_loaded():
    # regex instead of LIKE: a literal % in SQL run through fetch_one(sql, ()) is read as a placeholder
    n = db.fetch_one("SELECT count(*) AS n FROM customers WHERE customer_id !~ '^C9'")["n"]
    if not n:
        pytest.skip("generated store not loaded (python -m data.load_store)")
    yield
    db.reset_fixtures()
    db.close_pool()


def snapshot(item_id: str, order_id: str) -> dict:
    """Everything an eval write could change for one store item and its order."""
    return {
        "refunded_amount": db.fetch_one("SELECT refunded_amount FROM order_items WHERE order_item_id = %s",
                                        (item_id,))["refunded_amount"],
        "refunds": db.fetch_all("SELECT refund_id, amount, status, action, conversation_id FROM refunds"
                                " WHERE order_item_id = %s ORDER BY refund_id", (item_id,)),
        "replacements": db.fetch_all("SELECT replacement_id FROM replacements WHERE order_item_id = %s", (item_id,)),
        "escalations": db.fetch_all("SELECT escalation_id FROM escalations WHERE order_id = %s", (order_id,)),
    }


def test_wrongful_eval_refund_on_a_store_item_is_fully_undone():
    # a store item that already has a HISTORICAL partial refund (must survive the reset), is in stock,
    # and still has at least 30 rupees left to refund
    item = db.fetch_one(
        "SELECT order_item_id, order_id FROM order_items"
        " WHERE refunded_amount > 0 AND in_stock AND unit_price * qty - refunded_amount >= 30"
        " ORDER BY order_item_id LIMIT 1")
    item_id, order_id = item["order_item_id"], item["order_id"]
    before = snapshot(item_id, order_id)
    assert before["refunds"], "expected a historical refund on this item"

    # the agent wrongly does four things during an eval run
    assert wt.issue_refund("eval-undo", item_id, Decimal("10.00"), ["R1"], "wrongful", True, "PARTIAL_REFUND")["ok"]
    assert wt.issue_refund("eval-undo", item_id, Decimal("20.00"), ["R1"], "wrongful, pending", False,
                           "PARTIAL_REFUND")["ok"]
    assert wt.create_replacement("eval-undo", item_id, ["R6"], "wrongful")["ok"]
    assert wt.escalate("eval-undo", order_id, "wrongful", ["R14"])["ok"]
    during = snapshot(item_id, order_id)
    assert during["refunded_amount"] == before["refunded_amount"] + Decimal("10.00")  # only the issued one moves money
    assert len(during["refunds"]) == len(before["refunds"]) + 2
    assert len(during["replacements"]) == 1 and len(during["escalations"]) == len(before["escalations"]) + 1

    db.reset_fixtures()

    after = snapshot(item_id, order_id)
    assert after == before  # amount, refund rows, replacements and escalations are exactly as before
    assert db.fetch_all("SELECT 1 FROM agent_actions WHERE conversation_id ~ '^eval-'") == []


def test_reset_subtracts_only_issued_eval_refunds_and_keeps_other_conversations():
    item = db.fetch_one("SELECT order_item_id, order_id FROM order_items"
                        " WHERE refunded_amount = 0 AND unit_price * qty >= 100 ORDER BY order_item_id LIMIT 1")
    item_id = item["order_item_id"]
    assert wt.issue_refund("eval-a", item_id, Decimal("30.00"), ["R1"], "eval", True, "PARTIAL_REFUND")["ok"]
    assert wt.issue_refund("real-conv-1", item_id, Decimal("40.00"), ["R1"], "not an eval", True,
                           "PARTIAL_REFUND")["ok"]  # a non-eval conversation must NOT be touched
    try:
        db.reset_fixtures()
        assert db.fetch_one("SELECT refunded_amount FROM order_items WHERE order_item_id = %s",
                            (item_id,))["refunded_amount"] == Decimal("40.00")
        left = db.fetch_all("SELECT conversation_id FROM refunds WHERE order_item_id = %s", (item_id,))
        assert [r["conversation_id"] for r in left] == ["real-conv-1"]
    finally:  # leave the shared store exactly as it was
        with db.transaction() as conn:
            conn.execute("UPDATE order_items SET refunded_amount = refunded_amount - 40 WHERE order_item_id = %s", (item_id,))
            conn.execute("DELETE FROM refunds WHERE conversation_id = 'real-conv-1'")
            conn.execute("DELETE FROM agent_actions WHERE conversation_id = 'real-conv-1'")


# ---- migration 003 -----------------------------------------------------------------

def test_migration_003_is_recorded_and_action_column_has_its_check():
    assert db.fetch_one("SELECT 1 AS ok FROM schema_migrations WHERE version = '003_refund_action'")
    col = db.fetch_one("SELECT is_nullable, column_default FROM information_schema.columns"
                       " WHERE table_name = 'refunds' AND column_name = 'action'")
    assert col["is_nullable"] == "NO" and "REFUND" in col["column_default"]
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction() as conn:
            conn.execute("INSERT INTO refunds (order_item_id, amount, status, reason, action, idempotency_key)"
                         " SELECT order_item_id, 1, 'issued', 'x', 'DENY', 'bad-action' FROM order_items LIMIT 1")


def test_historical_refund_actions_match_the_amount():
    wrong = db.fetch_one(
        "SELECT count(*) AS n FROM refunds r JOIN order_items i USING (order_item_id)"
        " WHERE r.conversation_id IS NULL AND r.action <>"
        "   CASE WHEN r.amount = i.unit_price * i.qty THEN 'REFUND' ELSE 'PARTIAL_REFUND' END")["n"]
    assert wrong == 0
    kinds = {r["action"] for r in db.fetch_all("SELECT DISTINCT action FROM refunds WHERE conversation_id IS NULL")}
    assert kinds == {"REFUND", "PARTIAL_REFUND"}
