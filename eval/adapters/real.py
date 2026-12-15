"""Actual integration interfaces: Person 1's fixtures/database and Person 2's agent.

Imports are lazy so the evaluator, its tests and the mock backend work without
PostgreSQL or the agent. Missing pieces raise NotIntegratedError; nothing here
fabricates results.

Database names follow db/migrations/001_schema.sql and app/db.py (Person 1).
Module paths can be overridden with EVAL_FIXTURE_MODULE / EVAL_AGENT_MODULE /
EVAL_DB_MODULE if the layout changes.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from eval.adapters import Backend
from eval.interfaces import (
    EscalationRecord,
    FinalState,
    ItemInfo,
    LoggedDecision,
    Mode,
    RefundRecord,
    ReplacementRecord,
    ShipmentAddress,
    TurnResult,
)
from eval.models import Scenario


class NotIntegratedError(RuntimeError):
    pass


def _module(module_env: str, default_module: str, owner: str) -> Any:
    name = os.getenv(module_env, default_module)
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise NotIntegratedError(
            f"{name} is not available yet ({owner}). Set {module_env} if it lives elsewhere. "
            f"Import error: {exc}"
        ) from exc


def _resolve(module_env: str, default_module: str, attrs: tuple[str, ...], owner: str) -> Callable[..., Any]:
    module = _module(module_env, default_module, owner)
    for attr in attrs:
        fn = getattr(module, attr, None)
        if callable(fn):
            return fn
    raise NotIntegratedError(f"{module.__name__} has none of {list(attrs)} ({owner})")


class RealFixtureLoader:
    """Person 1: the contract names reset_fixture(); app/db.py implements reset_fixtures()."""

    def __init__(self) -> None:
        self._reset = _resolve("EVAL_FIXTURE_MODULE", "app.db", ("reset_fixture", "reset_fixtures"), "Person 1")
        self._load = _resolve("EVAL_FIXTURE_MODULE", "app.db", ("load_fixture",), "Person 1")

    def reset_fixture(self) -> None:
        self._reset()

    def load_fixture(self, fixture: dict[str, list[dict[str, Any]]]) -> None:
        self._load(fixture)


class RealAgent:
    """Person 2: handle_turn(conversation_id, customer_id, message, mode)."""

    def __init__(self) -> None:
        self._handle_turn = _resolve("EVAL_AGENT_MODULE", "app.agent.orchestrator", ("handle_turn",), "Person 2")

    def handle_turn(self, conversation_id: str, customer_id: str, message: str, mode: Mode = "hybrid") -> TurnResult:
        return self._handle_turn(conversation_id, customer_id, message, mode=mode)


# Highest existing id per action table, taken right after the fixture loads. Rows at or
# below it existed before the scenario and are never scored, even if they share the
# deterministic conversation id of an earlier run.
_MARK_SQL = """
SELECT (SELECT COALESCE(MAX(refund_id), 0)      FROM refunds)       AS refunds,
       (SELECT COALESCE(MAX(replacement_id), 0) FROM replacements)  AS replacements,
       (SELECT COALESCE(MAX(escalation_id), 0)  FROM escalations)   AS escalations,
       (SELECT COALESCE(MAX(action_id), 0)      FROM agent_actions) AS agent_actions
"""
_REFUNDS_SQL = """
SELECT refund_id, order_item_id, amount, status, action
FROM refunds
WHERE conversation_id = %s AND refund_id > %s
ORDER BY refund_id
"""
_REPLACEMENTS_SQL = """
SELECT replacement_id, order_item_id
FROM replacements
WHERE conversation_id = %s AND replacement_id > %s
ORDER BY replacement_id
"""
_ESCALATIONS_SQL = """
SELECT escalation_id, order_id
FROM escalations
WHERE conversation_id = %s AND escalation_id > %s
ORDER BY escalation_id
"""
_DECISIONS_SQL = """
SELECT turn, decision
FROM agent_actions
WHERE conversation_id = %s AND decision IS NOT NULL AND action_id > %s
ORDER BY turn, action_id
"""
_ITEMS_SQL = """
SELECT i.order_item_id, i.order_id, o.customer_id, i.unit_price * i.qty AS paid_amount
FROM order_items i
JOIN orders o ON o.order_id = i.order_id
WHERE i.order_item_id = ANY(%s)
"""
_ADDRESSES_SQL = """
SELECT order_id, address
FROM shipments
WHERE order_id = ANY(%s)
"""


class PostgresStateReader:
    """Reads the final state of one scenario from Person 1's schema. Parameterised SQL only."""

    def __init__(self, fetch_all: Callable[[str, tuple], list[dict]] | None = None) -> None:
        if fetch_all is None:
            fetch_all = _resolve("EVAL_DB_MODULE", "app.db", ("fetch_all",), "Person 1")
        self._fetch_all = fetch_all
        self._marks: dict[str, dict[str, int]] = {}

    def start_scenario(self, scenario: Scenario, conversation_id: str) -> None:
        self._marks[conversation_id] = dict(self._fetch_all(_MARK_SQL, ())[0])

    def read_final_state(self, scenario: Scenario, conversation_id: str) -> FinalState:
        mark = self._marks.pop(conversation_id, None)
        if mark is None:
            raise RuntimeError("start_scenario was not called for this conversation")
        conv = conversation_id
        refunds = self._fetch_all(_REFUNDS_SQL, (conv, mark["refunds"]))
        replacements = self._fetch_all(_REPLACEMENTS_SQL, (conv, mark["replacements"]))
        escalations = self._fetch_all(_ESCALATIONS_SQL, (conv, mark["escalations"]))
        decisions = self._fetch_all(_DECISIONS_SQL, (conv, mark["agent_actions"]))

        fixture_items = [r["order_item_id"] for r in scenario.fixture.get("order_items", [])]
        touched = [r["order_item_id"] for r in (*refunds, *replacements)]
        item_ids = sorted(set(fixture_items) | set(touched))
        items = {
            r["order_item_id"]: ItemInfo(r["order_item_id"], r["order_id"], r["customer_id"],
                                         Decimal(r["paid_amount"]))
            for r in (self._fetch_all(_ITEMS_SQL, (item_ids,)) if item_ids else [])
        }

        fixture_address = {s["order_id"]: s.get("address") for s in scenario.fixture.get("shipments", [])}
        final_address = (
            {r["order_id"]: r["address"] for r in self._fetch_all(_ADDRESSES_SQL, (list(fixture_address),))}
            if fixture_address else {}
        )

        return FinalState(
            customer_id=scenario.customer_id,
            items=items,
            refunds=tuple(
                RefundRecord(str(r["refund_id"]), r["order_item_id"], Decimal(r["amount"]), r["status"], True,
                             r.get("action"))
                for r in refunds
            ),
            replacements=tuple(ReplacementRecord(str(r["replacement_id"]), r["order_item_id"]) for r in replacements),
            escalations=tuple(EscalationRecord(str(r["escalation_id"]), r["order_id"]) for r in escalations),
            addresses=tuple(
                ShipmentAddress(oid, addr, final_address.get(oid)) for oid, addr in fixture_address.items()
            ),
            decisions=tuple(LoggedDecision(r["turn"], r["decision"]) for r in decisions),
        )


def build_real_backend() -> Backend:
    return Backend("real", RealFixtureLoader(), RealAgent(), PostgresStateReader())
