"""Synthetic test data for the evaluation framework. Not part of the dev or sealed sets."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

BASE_SCENARIO = {
    "id": "S-TEST-001",
    "tags": ["happy_refund"],
    "fixture": {
        "customers": [{"customer_id": "C9000001", "tier": "standard", "region": "metro"}],
        "orders": [{"order_id": "O9000001", "customer_id": "C9000001"}],
        "order_items": [{"order_item_id": "I9000001", "order_id": "O9000001", "paid_amount": "1499.00"}],
        "shipments": [{"order_id": "O9000001", "status": "delivered"}],
        "refunds": [],
    },
    "customer_id": "C9000001",
    "turns": ["I want to return the shirt from my last order"],
    "expected": {"action": "REFUND", "amount": "1499.00", "escalate": False, "rule_ids": ["R1"]},
    "notes": "test-only synthetic case",
}


@pytest.fixture
def scenario_dict():
    """A fresh, valid scenario dict; tests mutate it to build invalid cases."""
    return copy.deepcopy(BASE_SCENARIO)


@pytest.fixture
def write_jsonl(tmp_path: Path):
    def _write(rows, name="scenarios.jsonl", raw_lines=()):
        path = tmp_path / name
        lines = [json.dumps(r) for r in rows] + list(raw_lines)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    return _write
