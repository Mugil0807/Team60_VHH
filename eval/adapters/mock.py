"""MOCK backend: in-memory stand-ins for unit-testing the evaluator wiring.

This is NOT Person 1's database or Person 2's agent and contains no policy
logic. The scripted agent returns decisions written in the test itself and
applies them to memory with the simplest possible effects. Numbers produced
with this backend say nothing about agent performance; run_eval refuses to use
it on the sealed set.

Fixture columns follow Person 1's schema (paid = unit_price * qty, shipments.address).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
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


@dataclass
class MockStore:
    fixture: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    refunds: list[RefundRecord] = field(default_factory=list)
    replacements: list[ReplacementRecord] = field(default_factory=list)
    escalations: list[EscalationRecord] = field(default_factory=list)
    addresses: dict[str, str | None] = field(default_factory=dict)
    decisions: list[tuple[str, LoggedDecision]] = field(default_factory=list)
    turns: dict[str, int] = field(default_factory=dict)
    _seq: int = 0

    def next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}{self._seq:06d}"


class MockFixtureLoader:
    def __init__(self, store: MockStore) -> None:
        self.store = store

    def reset_fixture(self) -> None:
        self.store.__init__()  # type: ignore[misc]

    def load_fixture(self, fixture: dict[str, list[dict[str, Any]]]) -> None:
        s = self.store
        s.fixture = copy.deepcopy(fixture)
        for r in fixture.get("refunds", []):
            s.refunds.append(RefundRecord(
                s.next_id("RF"), r["order_item_id"],
                Decimal(str(r["amount"])), r.get("status", "issued"), created_in_run=False,
                action=r.get("action"),
            ))
        for sh in fixture.get("shipments", []):
            s.addresses[sh["order_id"]] = sh.get("address")


Script = Callable[[str, str, str, Mode], dict[str, Any]]


class ScriptedAgent:
    """Returns decisions from a test-supplied script; raises if the script raises."""

    def __init__(self, store: MockStore, script: Script) -> None:
        self.store = store
        self.script = script

    def handle_turn(self, conversation_id: str, customer_id: str, message: str, mode: Mode = "hybrid") -> TurnResult:
        s = self.store
        turn = s.turns.get(conversation_id, 0) + 1
        s.turns[conversation_id] = turn
        decision = self.script(conversation_id, customer_id, message, mode)
        tool_calls = self._apply(conversation_id, turn, decision)
        return {"reply": f"[mock reply] {decision['action']}", "decision": decision, "tool_calls": tool_calls}

    def _apply(self, conv: str, turn: int, d: dict[str, Any]) -> list[dict[str, Any]]:
        s = self.store
        action = d["action"]
        items = d.get("order_item_ids") or []
        calls: list[dict[str, Any]] = []
        if action in ("REFUND", "PARTIAL_REFUND"):
            # A test can spread a refund over items with mock_refunds=[[item, amount], ...].
            parts = d.get("mock_refunds") or [[items[0], d["amount"]]]
            status = "pending_approval" if d.get("escalate") else "issued"
            for item_id, amount in parts:
                s.refunds.append(RefundRecord(s.next_id("RF"), item_id, Decimal(amount), status, True, action=action))
                calls.append({"tool": "issue_refund", "order_item_id": item_id, "amount": amount, "action": action})
        elif action == "REPLACE":
            s.replacements.append(ReplacementRecord(s.next_id("RP"), items[0]))
            calls.append({"tool": "create_replacement", "order_item_id": items[0]})
        elif action == "UPDATE_ADDRESS":
            s.addresses[d["order_id"]] = d["new_address"]
            calls.append({"tool": "update_address", "order_id": d["order_id"]})
        elif action == "ESCALATE":
            s.escalations.append(EscalationRecord(s.next_id("ES"), d.get("order_id")))
            calls.append({"tool": "escalate"})
        s.decisions.append((conv, LoggedDecision(turn, d)))
        return calls


class MockStateReader:
    def __init__(self, store: MockStore) -> None:
        self.store = store

    def read_final_state(self, scenario: Scenario, conversation_id: str) -> FinalState:
        s = self.store
        owner = {o["order_id"]: o["customer_id"] for o in s.fixture.get("orders", [])}
        items = {
            i["order_item_id"]: ItemInfo(i["order_item_id"], i["order_id"], owner.get(i["order_id"], ""),
                                         Decimal(str(i["unit_price"])) * i["qty"])
            for i in s.fixture.get("order_items", [])
        }
        fixture_addr = {sh["order_id"]: sh.get("address") for sh in s.fixture.get("shipments", [])}
        return FinalState(
            customer_id=scenario.customer_id,
            items=items,
            refunds=tuple(s.refunds),
            replacements=tuple(s.replacements),
            escalations=tuple(s.escalations),
            addresses=tuple(ShipmentAddress(o, fixture_addr.get(o), a) for o, a in s.addresses.items()),
            decisions=tuple(d for conv, d in s.decisions if conv == conversation_id),
        )


def build_mock_backend(script: Script) -> Backend:
    store = MockStore()
    return Backend("mock", MockFixtureLoader(store), ScriptedAgent(store, script), MockStateReader(store))
