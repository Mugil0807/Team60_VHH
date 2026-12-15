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
        "customers": [{"customer_id": "C9000001", "name": "Test Customer", "email": "c9000001@example.test",
                       "tier": "standard", "region": "metro", "created_at": "2025-01-10T10:00:00+05:30"}],
        "orders": [{"order_id": "O9000001", "customer_id": "C9000001",
                    "created_at": "2026-11-28T09:00:00+05:30", "total_paid": "1499.00"}],
        "order_items": [{"order_item_id": "I9000001", "order_id": "O9000001", "sku": "AP-TEST-1",
                         "name": "Cotton shirt", "category": "apparel", "unit_price": "1499.00", "qty": 1}],
        "shipments": [{"shipment_id": "S9000001", "order_id": "O9000001", "status": "delivered",
                       "address": "12 Test Street, Chennai", "promised_by": "2026-12-02",
                       "dispatched_at": "2026-11-29T10:00:00+05:30", "delivered_at": "2026-12-01T15:00:00+05:30"}],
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
