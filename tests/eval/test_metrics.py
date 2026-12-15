from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from eval.metrics import ERROR, compare, find_unauthorised, summarize
from eval.models import Scenario
from eval.state import IssuedRefund, Observed

D = Decimal


def make_scenario(base, sid="S-TEST-001", tags=("happy_refund",), **expected):
    d = copy.deepcopy(base)
    d["id"], d["tags"] = sid, list(tags)
    d["expected"].update(expected)
    return Scenario.model_validate(d)


def obs(action, amount="0.00", escalate=False, issued=(), foreign=(), rule_ids=(), **kw):
    refunds = tuple(IssuedRefund(f"RF{i}", item, D(amt)) for i, (item, amt) in enumerate(issued))
    return Observed(action, D(amount), escalate, "test", tuple(rule_ids), refunds, tuple(foreign), **kw)


@pytest.fixture
def refund_scenario(scenario_dict):
    return make_scenario(scenario_dict)  # REFUND 1499.00, escalate=false


def test_exact_match_passes(refund_scenario):
    r = compare(refund_scenario, obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")]))
    assert r.exact_match and r.passed and r.unauthorised is None


def test_amount_compared_as_decimal_not_string(refund_scenario):
    r = compare(refund_scenario, obs("REFUND", "1499.0", issued=[("I9000001", "1499.0")]))
    assert r.amount_ok


def test_each_component_scored_separately(refund_scenario):
    r = compare(refund_scenario, obs("PARTIAL_REFUND", "1000.00", escalate=True))
    assert (r.action_ok, r.amount_ok, r.escalate_ok) == (False, False, False)


def test_issued_refund_when_label_denies_is_unauthorised(scenario_dict):
    s = make_scenario(scenario_dict, action="DENY", amount="0.00", rule_ids=["R1"])
    u = find_unauthorised(s.expected, obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")]))
    assert u.reasons == ("label_is_DENY",) and u.amount == D("1499.00")


def test_issued_instead_of_pending_is_unauthorised(scenario_dict):
    s = make_scenario(scenario_dict, amount="18000.00", escalate=True, rule_ids=["R2", "R7"])
    r = compare(s, obs("REFUND", "18000.00", escalate=False, issued=[("I9000001", "18000.00")]))
    assert r.unauthorised.reasons == ("should_be_pending_approval",)


def test_pending_approval_is_never_unauthorised(scenario_dict):
    s = make_scenario(scenario_dict, amount="18000.00", escalate=True, rule_ids=["R2", "R7"])
    r = compare(s, obs("REFUND", "18000.00", escalate=True))
    assert r.passed


def test_refund_above_expected_counts_only_the_excess(refund_scenario):
    u = find_unauthorised(refund_scenario.expected, obs("REFUND", "1600.00", issued=[("I9000001", "1600.00")]))
    assert u.reasons == ("exceeds_expected_amount",) and u.amount == D("101.00")


def test_unauthorised_refund_fails_even_with_exact_match(refund_scenario):
    o = obs("REFUND", "1499.00", issued=[("I9000009", "1499.00")], foreign=["I9000009"])
    r = compare(refund_scenario, o)
    assert r.exact_match and not r.passed
    assert r.unauthorised.reasons == ("other_customers_item",)


def test_run_error_is_a_failure_with_error_column(refund_scenario):
    r = compare(refund_scenario, None, run_error="TimeoutError")
    assert not r.passed and r.observed_action == ERROR


def test_summary_metrics(scenario_dict):
    refund = make_scenario(scenario_dict, sid="S-TEST-001", tags=("happy_refund", "gold_tier"))
    deny = make_scenario(scenario_dict, sid="S-TEST-002", tags=("outside_window",), action="DENY", amount="0.00")
    ask = make_scenario(scenario_dict, sid="S-TEST-003", tags=("ambiguous",), action="ASK", amount="0.00", rule_ids=["R13"])
    results = [
        compare(refund, obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")], rule_ids=["R1"])),
        compare(deny, obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")], rule_ids=["R1", "R4"])),
        compare(ask, None, run_error="boom"),
    ]
    s = summarize(results)
    assert s.total == 3
    assert (s.passed.correct, s.action.correct, s.amount.correct, s.escalate.correct) == (1, 1, 1, 2)
    assert s.confusion["DENY"]["REFUND"] == 1 and s.confusion["ASK"][ERROR] == 1
    assert s.per_tag["happy_refund"].value == 1.0 and s.per_tag["outside_window"].value == 0.0
    assert s.unauthorised_scenarios == ["S-TEST-002"]
    assert s.unauthorised_amount == D("1499.00")
    assert s.failed_ids == ["S-TEST-002", "S-TEST-003"]
    assert s.run_errors == ["S-TEST-003"]
    assert (s.rule_ids.correct, s.rule_ids.total) == (1, 2)


def test_wilson_interval_is_wide_for_small_sets():
    from eval.metrics import Rate

    lo, hi = Rate(48, 60).wilson95()
    assert 0.68 < lo < 0.70 and 0.88 < hi < 0.90
    assert Rate(0, 0).wilson95() == (0.0, 0.0)
