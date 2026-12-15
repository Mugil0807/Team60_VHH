"""Actual integration interfaces: Person 1's fixtures/database and Person 2's agent.

Imports are lazy so the evaluator, its tests and the mock backend work before
the other modules exist. Until then every entry point raises
NotIntegratedError; nothing here fabricates results.

Module paths come from TEAM_CONTRACTs.md section 3 and can be overridden with
EVAL_FIXTURE_MODULE / EVAL_AGENT_MODULE if the final layout differs.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable
from typing import Any

from eval.adapters import Backend
from eval.interfaces import FinalState, Mode, TurnResult
from eval.models import Scenario


class NotIntegratedError(RuntimeError):
    pass


def _resolve(module_env: str, default_module: str, attr: str, owner: str) -> Callable[..., Any]:
    module_name = os.getenv(module_env, default_module)
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise NotIntegratedError(
            f"{module_name}.{attr} is not available yet ({owner}). "
            f"Set {module_env} if it lives elsewhere. Import error: {exc}"
        ) from exc
    fn = getattr(module, attr, None)
    if not callable(fn):
        raise NotIntegratedError(f"{module_name} has no callable {attr} ({owner})")
    return fn


class RealFixtureLoader:
    """Person 1: reset_fixture() and load_fixture(fixture)."""

    def __init__(self) -> None:
        self._reset = _resolve("EVAL_FIXTURE_MODULE", "app.db", "reset_fixture", "Person 1")
        self._load = _resolve("EVAL_FIXTURE_MODULE", "app.db", "load_fixture", "Person 1")

    def reset_fixture(self) -> None:
        self._reset()

    def load_fixture(self, fixture: dict[str, list[dict[str, Any]]]) -> None:
        self._load(fixture)


class RealAgent:
    """Person 2: handle_turn(conversation_id, customer_id, message, mode)."""

    def __init__(self) -> None:
        self._handle_turn = _resolve("EVAL_AGENT_MODULE", "app.agent.orchestrator", "handle_turn", "Person 2")

    def handle_turn(self, conversation_id: str, customer_id: str, message: str, mode: Mode = "hybrid") -> TurnResult:
        return self._handle_turn(conversation_id, customer_id, message, mode=mode)


class PostgresStateReader:
    """Reads the final database state into a FinalState snapshot.

    Not implemented until Person 1 confirms the schema: table and column names
    for refunds (with status and a way to tell run-created rows from fixture
    rows), replacements, escalations, the shipment address, order_items paid
    amount, and where log_decision stores per-turn decisions. All queries will
    be parameterised and go through app.db's connection helper.
    """

    def read_final_state(self, scenario: Scenario, conversation_id: str) -> FinalState:
        raise NotIntegratedError(
            "PostgresStateReader is waiting for Person 1's confirmed schema; "
            "see the class docstring for the fields it needs"
        )


def build_real_backend() -> Backend:
    return Backend("real", RealFixtureLoader(), RealAgent(), PostgresStateReader())
