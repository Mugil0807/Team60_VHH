from __future__ import annotations

import copy
import json
from decimal import Decimal

import pytest

from eval.scenarios import check_no_leakage, load_scenarios


def messages(result, level="error"):
    return [i.message for i in result.issues if i.level == level]


def test_valid_scenario_loads_with_decimal_amount(scenario_dict, write_jsonl):
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert result.ok, result.issues
    s = result.scenarios[0]
    assert s.expected.amount == Decimal("1499.00")
    assert isinstance(s.expected.amount, Decimal)


def test_bad_lines_are_reported_without_stopping(scenario_dict, write_jsonl):
    second = copy.deepcopy(scenario_dict)
    second["id"] = "S-TEST-002"
    path = write_jsonl([scenario_dict], raw_lines=["{not json", "[1, 2]", "", json.dumps(second)])
    result = load_scenarios(path)
    assert len(result.scenarios) == 2
    assert any("invalid JSON" in m for m in messages(result))
    assert any("JSON object" in m for m in messages(result))


@pytest.mark.parametrize("amount", [1499.0, 1499, "1499", "1499.5", "-1.00"])
def test_amount_must_be_two_decimal_string(scenario_dict, write_jsonl, amount):
    scenario_dict["expected"]["amount"] = amount
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert not result.ok


def test_escalate_must_be_a_real_boolean(scenario_dict, write_jsonl):
    scenario_dict["expected"]["escalate"] = "false"
    assert not load_scenarios(write_jsonl([scenario_dict])).ok


def test_unknown_top_level_key_is_rejected(scenario_dict, write_jsonl):
    scenario_dict["expect"] = scenario_dict.pop("expected")
    assert not load_scenarios(write_jsonl([scenario_dict])).ok


@pytest.mark.parametrize(
    "expected, fragment",
    [
        ({"action": "DENY", "amount": "100.00", "escalate": False, "rule_ids": ["R1"]}, "must have amount"),
        ({"action": "REFUND", "amount": "0.00", "escalate": False, "rule_ids": ["R1"]}, "positive amount"),
        ({"action": "ESCALATE", "amount": "0.00", "escalate": False, "rule_ids": ["R14"]}, "escalate=true"),
        ({"action": "REPLACE", "amount": "0.00", "escalate": True, "rule_ids": ["R6"]}, "escalate=false"),
        ({"action": "DENY", "amount": "0.00", "escalate": False, "rule_ids": ["R99"]}, "not defined"),
    ],
)
def test_contract_conventions(scenario_dict, write_jsonl, expected, fragment):
    scenario_dict["expected"] = expected
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert any(fragment in m for m in messages(result)), result.issues


def test_kickoff_rule_ids_can_be_allowed(scenario_dict, write_jsonl):
    scenario_dict["expected"]["rule_ids"] = ["R1", "R15"]
    path = write_jsonl([scenario_dict])
    assert not load_scenarios(path).ok
    assert load_scenarios(path, extra_rule_ids=["R15"]).ok


def test_over_limit_refund_without_r7_warns(scenario_dict, write_jsonl):
    scenario_dict["expected"].update(amount="18000.00", escalate=True, rule_ids=["R2"])
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert result.ok
    assert any("R7" in m for m in messages(result, "warning"))


def test_fixture_ids_must_use_reserved_ranges(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["orders"][0]["order_id"] = "O1234567"
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert any("reserved fixture range" in m for m in messages(result))


def test_fixture_references_must_resolve(scenario_dict, write_jsonl):
    scenario_dict["fixture"]["shipments"][0]["order_id"] = "O9999999"
    scenario_dict["fixture"]["refunds"] = [{"order_item_id": "I9999999", "status": "issued"}]
    result = load_scenarios(write_jsonl([scenario_dict]))
    errs = messages(result)
    assert any("shipments.order_id" in m for m in errs)
    assert any("refunds.order_item_id" in m for m in errs)


def test_scenario_customer_must_be_in_fixture(scenario_dict, write_jsonl):
    scenario_dict["customer_id"] = "C9000002"
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert any("not in fixture.customers" in m for m in messages(result))


def test_multi_turn_change_needs_two_turns(scenario_dict, write_jsonl):
    scenario_dict["tags"] = ["multi_turn_change"]
    result = load_scenarios(write_jsonl([scenario_dict]))
    assert any("at least 2 turns" in m for m in messages(result))


def test_requires_a_coverage_tag(scenario_dict, write_jsonl):
    scenario_dict["tags"] = ["gold_tier"]
    assert not load_scenarios(write_jsonl([scenario_dict])).ok


def test_duplicate_ids_rejected(scenario_dict, write_jsonl):
    result = load_scenarios(write_jsonl([scenario_dict, scenario_dict]))
    assert any("appears 2 times" in m for m in messages(result))


def test_sealed_set_size_is_enforced(scenario_dict, write_jsonl):
    scenario_dict["id"] = "S-SEAL-001"
    result = load_scenarios(write_jsonl([scenario_dict]), set_name="sealed")
    assert any("needs at least 60" in m for m in messages(result))


def test_leakage_detected_by_id_and_by_content(scenario_dict, write_jsonl):
    sealed = load_scenarios(write_jsonl([scenario_dict], name="sealed.jsonl")).scenarios
    renamed = copy.deepcopy(scenario_dict)
    renamed["id"] = "S-DEV-001"
    dev = load_scenarios(write_jsonl([scenario_dict, renamed], name="dev.jsonl")).scenarios
    msgs = [i.message for i in check_no_leakage(dev, sealed)]
    assert any("both dev and sealed" in m for m in msgs)
    assert any("same inputs as sealed" in m for m in msgs)
