"""PostgresStateReader and the real fixture loader, with the database replaced by a fake."""

from __future__ import annotations

import sys
import types
from decimal import Decimal

import pytest

from eval.adapters.real import NotIntegratedError, PostgresStateReader, RealFixtureLoader
from eval.models import Scenario
from eval.state import interpret

CONV = "eval-dev-hybrid-S-TEST-001"


class FakeDB:
    def __init__(self, rows_by_table):
        self.rows = rows_by_table
        self.calls = []

    def __call__(self, sql, params):
        self.calls.append((sql, params))
        if "MAX(refund_id)" in sql:
            return [{"refunds": 10, "replacements": 0, "escalations": 0, "agent_actions": 100}]
        for table in ("refunds", "replacements", "escalations", "agent_actions", "order_items", "shipments"):
            if f"FROM {table}" in sql:
                return self.rows.get(table, [])
        raise AssertionError(sql)


@pytest.fixture
def scenario(scenario_dict):
    return Scenario.model_validate(scenario_dict)


def test_reads_refund_and_decision_into_observation(scenario):
    db = FakeDB({
        "refunds": [{"refund_id": 11, "order_item_id": "I9000001", "amount": Decimal("1499.00"),
                     "status": "issued", "action": "REFUND"}],
        "agent_actions": [{"turn": 1, "decision": {"action": "REFUND", "rule_ids": ["R1"]}}],
        "order_items": [{"order_item_id": "I9000001", "order_id": "O9000001", "customer_id": "C9000001",
                         "paid_amount": Decimal("1499.00")}],
        "shipments": [{"order_id": "O9000001", "address": "12 Test Street, Chennai"}],
    })
    reader = PostgresStateReader(fetch_all=db)
    reader.start_scenario(scenario, CONV)
    obs = interpret(reader.read_final_state(scenario, CONV))
    assert (obs.action, obs.amount, obs.escalate, obs.rule_ids) == ("REFUND", Decimal("1499.00"), False, ("R1",))
    assert obs.flags == ()


def test_queries_are_parameterised_and_use_the_marks(scenario):
    db = FakeDB({})
    reader = PostgresStateReader(fetch_all=db)
    reader.start_scenario(scenario, CONV)
    reader.read_final_state(scenario, CONV)
    by_table = {sql.split("FROM ")[1].split()[0]: params for sql, params in db.calls[1:]}
    assert by_table["refunds"] == (CONV, 10)
    assert by_table["agent_actions"] == (CONV, 100)
    for sql, _ in db.calls:
        assert CONV not in sql and "I9000001" not in sql


def test_changed_address_is_detected(scenario):
    db = FakeDB({"shipments": [{"order_id": "O9000001", "address": "7 New Road, Madurai"}]})
    reader = PostgresStateReader(fetch_all=db)
    reader.start_scenario(scenario, CONV)
    assert interpret(reader.read_final_state(scenario, CONV)).action == "UPDATE_ADDRESS"


def test_read_without_start_is_an_error(scenario):
    with pytest.raises(RuntimeError, match="start_scenario"):
        PostgresStateReader(fetch_all=FakeDB({})).read_final_state(scenario, CONV)


def test_fixture_loader_accepts_reset_fixtures_plural(monkeypatch):
    calls = []
    mod = types.ModuleType("fake_p1_db")
    mod.reset_fixtures = lambda: calls.append("reset")
    mod.load_fixture = lambda fx: calls.append(("load", fx))
    monkeypatch.setitem(sys.modules, "fake_p1_db", mod)
    monkeypatch.setenv("EVAL_FIXTURE_MODULE", "fake_p1_db")
    loader = RealFixtureLoader()
    loader.reset_fixture()
    loader.load_fixture({"customers": []})
    assert calls == ["reset", ("load", {"customers": []})]


def test_missing_function_is_not_integrated(monkeypatch):
    monkeypatch.setitem(sys.modules, "empty_mod", types.ModuleType("empty_mod"))
    monkeypatch.setenv("EVAL_FIXTURE_MODULE", "empty_mod")
    with pytest.raises(NotIntegratedError, match="reset_fixture"):
        RealFixtureLoader()
