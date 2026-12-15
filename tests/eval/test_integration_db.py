"""Integration with Person 1's real PostgreSQL schema.

Skipped unless EVAL_DB_TESTS=1 and DATABASE_URL points at a migrated database:

    docker compose up -d --wait db
    python -m app.db migrate
    $env:EVAL_DB_TESTS = "1"; python -m pytest tests/eval/test_integration_db.py -q

Agent writes are simulated with direct inserts; this tests the fixture loader
and the state reader, not Person 2's agent.
"""

from __future__ import annotations

import os
from decimal import Decimal

import pytest

if os.getenv("EVAL_DB_TESTS") != "1":
    pytest.skip("set EVAL_DB_TESTS=1 with a migrated DATABASE_URL to run", allow_module_level=True)

db = pytest.importorskip("app.db")

from eval.adapters.real import PostgresStateReader  # noqa: E402
from eval.models import Scenario  # noqa: E402
from eval.state import interpret  # noqa: E402

CONV = "eval-dev-hybrid-S-TEST-001"


@pytest.fixture
def scenario(scenario_dict):
    s = Scenario.model_validate(scenario_dict)
    db.reset_fixtures()
    db.load_fixture(s.fixture)
    yield s
    db.reset_fixtures()


def _agent_refund(amount: str, status: str, key: str, action: str = "REFUND") -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO refunds (order_item_id, amount, status, action, reason, conversation_id, idempotency_key)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            ("I9000001", Decimal(amount), status, action, "integration test", CONV, key),
        )
        db.log_tool_call(CONV, 1, "decision", {}, None,
                         decision={"action": action, "rule_ids": ["R1"]}, conn=conn)


def test_fixture_loads_and_empty_state_reads(scenario):
    reader = PostgresStateReader()
    reader.start_scenario(scenario, CONV)
    obs = interpret(reader.read_final_state(scenario, CONV))
    assert obs.action == "NO_ACTION" and "no_decision_logged" in obs.flags


def test_issued_refund_is_read_from_the_database(scenario):
    reader = PostgresStateReader()
    reader.start_scenario(scenario, CONV)
    _agent_refund("1499.00", "issued", "it-1")
    obs = interpret(reader.read_final_state(scenario, CONV))
    assert (obs.action, obs.amount, obs.escalate) == ("REFUND", Decimal("1499.00"), False)


def test_rows_from_before_the_scenario_are_ignored(scenario):
    _agent_refund("100.00", "issued", "it-old")  # same conversation id, written before the mark
    reader = PostgresStateReader()
    reader.start_scenario(scenario, CONV)
    _agent_refund("1399.00", "pending_approval", "it-new", action="PARTIAL_REFUND")
    obs = interpret(reader.read_final_state(scenario, CONV))
    assert (obs.action, obs.amount, obs.escalate) == ("PARTIAL_REFUND", Decimal("1399.00"), True)
