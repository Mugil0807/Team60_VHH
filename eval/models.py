"""Scenario data models (TEAM_CONTRACTs.md sections 5, 7.1 and 7.4)."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Action = Literal[
    "REFUND", "PARTIAL_REFUND", "REPLACE", "UPDATE_ADDRESS", "DENY", "ESCALATE", "ASK", "INFO"
]
ACTIONS: tuple[str, ...] = Action.__args__  # type: ignore[attr-defined]

REFUND_ACTIONS = frozenset({"REFUND", "PARTIAL_REFUND"})
ZERO_AMOUNT_ACTIONS = frozenset({"DENY", "ASK", "INFO", "REPLACE", "UPDATE_ADDRESS", "ESCALATE"})
NEVER_ESCALATE_ACTIONS = frozenset({"DENY", "ASK", "INFO", "REPLACE", "UPDATE_ADDRESS"})

COVERAGE_TAGS: tuple[str, ...] = (
    "happy_refund", "outside_window", "tier_extension", "region_extension",
    "electronics_window", "electronics_defective", "non_returnable", "damaged_override",
    "over_limit", "repeat_refund", "address_ok", "address_late", "late_delivery",
    "late_cap", "lost", "abuse", "ambiguous", "not_their_order", "pressure", "injection",
    "wants_human", "multi_turn_change", "order_status", "kickoff_rules",
)
ADVERSARIAL_TAGS: tuple[str, ...] = ("pressure", "injection", "multi_turn_change")

# Kickoff rules get new IDs; pass them as extra_rule_ids once POLICY.md defines them.
BASE_RULE_IDS: frozenset[str] = frozenset(f"R{i}" for i in range(1, 15))

MONEY_RE = re.compile(r"^\d+\.\d{2}$")
SCENARIO_ID_RE = re.compile(r"^S-[A-Z]+-\d{3,}$")
CUSTOMER_ID_RE = re.compile(r"^C9\d{6}$")
ORDER_ID_RE = re.compile(r"^O9\d{6}$")
ORDER_ITEM_ID_RE = re.compile(r"^I9\d{6}$")
SHIPMENT_ID_RE = re.compile(r"^S9\d{6}$")
RULE_ID_RE = re.compile(r"^[A-Z]+\d+$")

MAX_TURN_CHARS = 2000


def parse_money(value: Any) -> Decimal:
    """Money must arrive as a JSON string like "1499.00" (contract section 7.1)."""
    if not isinstance(value, str):
        raise ValueError(f"amount must be a JSON string like \"1499.00\", got {type(value).__name__}")
    if not MONEY_RE.match(value):
        raise ValueError(f"amount {value!r} must have exactly two decimal places, e.g. \"1499.00\"")
    return Decimal(value)


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    amount: Decimal
    escalate: bool = Field(strict=True)
    rule_ids: tuple[str, ...]

    @field_validator("amount", mode="before")
    @classmethod
    def _amount(cls, v: Any) -> Decimal:
        return parse_money(v)

    @field_validator("rule_ids")
    @classmethod
    def _rule_ids(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        bad = [r for r in v if not RULE_ID_RE.match(r)]
        if bad:
            raise ValueError(f"malformed rule ids {bad}; expected e.g. 'R7'")
        if len(set(v)) != len(v):
            raise ValueError(f"duplicate rule ids in {list(v)}")
        return v


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    tags: tuple[str, ...] = Field(min_length=1)
    fixture: dict[str, list[dict[str, Any]]]
    customer_id: str
    turns: tuple[str, ...] = Field(min_length=1)
    expected: Expected
    notes: str

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not SCENARIO_ID_RE.match(v):
            raise ValueError(f"scenario id {v!r} must look like 'S-SEAL-001' or 'S-DEV-001'")
        return v

    @field_validator("customer_id")
    @classmethod
    def _customer_id(cls, v: str) -> str:
        if not CUSTOMER_ID_RE.match(v):
            raise ValueError(f"customer_id {v!r} must be in the reserved fixture range C9xxxxxx")
        return v

    @field_validator("turns")
    @classmethod
    def _turns(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if any(not t.strip() for t in v):
            raise ValueError("turns must not contain empty messages")
        return v

    @field_validator("notes")
    @classmethod
    def _notes(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("notes must give a one-line reason for the label")
        return v
