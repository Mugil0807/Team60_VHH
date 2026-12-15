from __future__ import annotations

import pytest

from eval.scenarios import FIXTURE_COLUMNS, load_scenarios


def errors(scenario_dict, write_jsonl):
    return [i.message for i in load_scenarios(write_jsonl([scenario_dict])).errors]


def test_base_fixture_matches_person1_schema(scenario_dict, write_jsonl):
    assert errors(scenario_dict, write_jsonl) == []


def test_unknown_column_and_table(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["order_items"][0]["paid_amount"] = "1499.00"
    scenario_dict["fixture"]["returns"] = []
    errs = errors(scenario_dict, write_jsonl)
    assert any("not in the schema: ['paid_amount']" in e for e in errs)
    assert any("unknown table 'returns'" in e for e in errs)


def test_missing_required_column(scenario_dict, write_jsonl):
    del scenario_dict["fixture"]["shipments"][0]["promised_by"]
    assert any("missing required columns ['promised_by']" in e for e in errors(scenario_dict, write_jsonl))


def test_enum_values(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["customers"][0]["tier"] = "platinum"
    scenario_dict["fixture"]["order_items"][0]["category"] = "perishable"
    errs = errors(scenario_dict, write_jsonl)
    assert any("customers.tier 'platinum'" in e for e in errs)
    assert any("order_items.category 'perishable'" in e for e in errs)


def test_shipment_id_reserved_range(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["shipments"][0]["shipment_id"] = "S1234567"
    assert any("shipments.shipment_id" in e for e in errors(scenario_dict, write_jsonl))


@pytest.mark.parametrize("status, drop, fragment", [
    ("delivered", "delivered_at", "delivered_at must be set"),
    ("in_transit", "dispatched_at", "needs dispatched_at"),
])
def test_shipment_check_constraints(scenario_dict, write_jsonl, status, drop, fragment):
    sh = scenario_dict["fixture"]["shipments"][0]
    sh["status"] = status
    sh.pop(drop)
    if status != "delivered":
        sh.pop("delivered_at")
        sh["dispatched_at"] = None
    assert any(fragment in e for e in errors(scenario_dict, write_jsonl))


def test_packed_shipment_needs_no_dates(scenario_dict, write_jsonl):
    sh = scenario_dict["fixture"]["shipments"][0]
    sh["status"] = "packed"
    del sh["dispatched_at"], sh["delivered_at"]
    assert errors(scenario_dict, write_jsonl) == []


def test_refunded_amount_must_match_issued_fixture_refunds(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["refunds"] = [{"order_item_id": "I9000001", "amount": "1499.00", "status": "issued"}]
    assert any("does not equal its issued fixture refunds" in e for e in errors(scenario_dict, write_jsonl))
    scenario_dict["fixture"]["order_items"][0]["refunded_amount"] = "1499.00"
    assert errors(scenario_dict, write_jsonl) == []


def test_refund_above_paid(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["order_items"][0]["refunded_amount"] = "2000.00"
    scenario_dict["fixture"]["refunds"] = [{"order_item_id": "I9000001", "amount": "2000.00", "status": "issued"}]
    assert any("exceeds paid" in e for e in errors(scenario_dict, write_jsonl))


def test_refund_action_must_be_refund_or_partial(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["refunds"] = [
        {"order_item_id": "I9000001", "amount": "1499.00", "status": "issued", "action": "DENY"}
    ]
    scenario_dict["fixture"]["order_items"][0]["refunded_amount"] = "1499.00"
    assert any("refunds.action 'DENY'" in e for e in errors(scenario_dict, write_jsonl))


def test_allowed_columns_match_app_db():
    db = pytest.importorskip("app.db", reason="app.db needs psycopg; install requirements.txt")
    assert {t: set(c["allowed"]) for t, c in FIXTURE_COLUMNS.items()} == db._ALLOWED_COLUMNS
