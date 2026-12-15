"""Boundary between the evaluator and the other members' code.

The evaluator only talks to three things, all defined here:

* FixtureLoader: Person 1's reset_fixture() / load_fixture(fixture)
* AgentRunner:   Person 2's handle_turn(conversation_id, customer_id, message, mode)
* StateReader:   reads the final database state into a FinalState snapshot

FinalState is a neutral snapshot, independent of table and column names. The
real adapter (eval/adapters/real.py) fills it from PostgreSQL once Person 1's
schema is confirmed; the mock adapter fills it from memory for tests. The
interpretation in eval/state.py only ever sees FinalState.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

from eval.models import Scenario

Mode = Literal["hybrid", "baseline"]
RefundStatus = Literal["issued", "pending_approval", "rejected"]


@dataclass(frozen=True)
class ItemInfo:
    order_item_id: str
    order_id: str
    customer_id: str
    paid_amount: Decimal


@dataclass(frozen=True)
class RefundRecord:
    refund_id: str
    order_item_id: str
    amount: Decimal
    status: RefundStatus
    # False for refunds that came with the fixture (e.g. repeat_refund history).
    created_in_run: bool
    # From refunds.action (migration 003): REFUND or PARTIAL_REFUND. None = infer from amount.
    action: str | None = None


@dataclass(frozen=True)
class ReplacementRecord:
    replacement_id: str
    order_item_id: str
    created_in_run: bool = True


@dataclass(frozen=True)
class EscalationRecord:
    escalation_id: str
    order_id: str | None
    created_in_run: bool = True


@dataclass(frozen=True)
class ShipmentAddress:
    order_id: str
    fixture_address: str | None
    final_address: str | None

    @property
    def changed(self) -> bool:
        return self.fixture_address != self.final_address


@dataclass(frozen=True)
class LoggedDecision:
    turn: int
    decision: dict[str, Any]


@dataclass(frozen=True)
class FinalState:
    customer_id: str
    # Every item referenced by a refund or replacement, including any outside the fixture.
    items: dict[str, ItemInfo] = field(default_factory=dict)
    refunds: tuple[RefundRecord, ...] = ()
    replacements: tuple[ReplacementRecord, ...] = ()
    escalations: tuple[EscalationRecord, ...] = ()
    addresses: tuple[ShipmentAddress, ...] = ()
    decisions: tuple[LoggedDecision, ...] = ()


TurnResult = dict[str, Any]  # {reply: str, decision: dict, tool_calls: list[dict]}


class FixtureLoader(Protocol):
    def reset_fixture(self) -> None: ...

    def load_fixture(self, fixture: dict[str, list[dict[str, Any]]]) -> None: ...


class AgentRunner(Protocol):
    def handle_turn(
        self, conversation_id: str, customer_id: str, message: str, mode: Mode = "hybrid"
    ) -> TurnResult: ...


class StateReader(Protocol):
    """May also define start_scenario(scenario, conversation_id), called after the fixture loads
    and before the first turn, e.g. to remember which rows already existed."""

    def read_final_state(self, scenario: Scenario, conversation_id: str) -> FinalState: ...
