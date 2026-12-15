from __future__ import annotations

from decimal import Decimal

from eval.interfaces import (
    EscalationRecord,
    FinalState,
    ItemInfo,
    LoggedDecision,
    RefundRecord,
    ReplacementRecord,
    ShipmentAddress,
)
from eval.state import NO_ACTION, interpret

CUST = "C9000001"
D = Decimal


def item(iid, paid, order="O9000001", customer=CUST):
    return ItemInfo(iid, order, customer, D(paid))


def refund(rid, iid, amount, status="issued", new=True, action=None):
    return RefundRecord(rid, iid, D(amount), status, new, action)


def decision(action, turn=1, **extra):
    return LoggedDecision(turn, {"action": action, "rule_ids": extra.pop("rule_ids", []), **extra})


def state(**kw):
    kw.setdefault("items", {"I9000001": item("I9000001", "1499.00")})
    return FinalState(customer_id=CUST, **kw)


def test_full_refund_when_issued_equals_paid():
    obs = interpret(state(refunds=(refund("R1", "I9000001", "1499.00"),), decisions=(decision("REFUND", rule_ids=["R1"]),)))
    assert (obs.action, obs.amount, obs.escalate) == ("REFUND", D("1499.00"), False)
    assert obs.rule_ids == ("R1",)
    assert obs.conflicting_actions == () and obs.flags == ()


def test_partial_refund_when_less_than_paid():
    items = {"I9000001": item("I9000001", "3200.00")}
    obs = interpret(state(items=items, refunds=(refund("R1", "I9000001", "320.00"),)))
    assert (obs.action, obs.amount) == ("PARTIAL_REFUND", D("320.00"))


def test_pending_approval_with_escalation_row_is_refund_escalated_not_conflict():
    items = {"I9000001": item("I9000001", "18000.00")}
    obs = interpret(state(
        items=items,
        refunds=(refund("R1", "I9000001", "18000.00", status="pending_approval"),),
        escalations=(EscalationRecord("E1", "O9000001"),),
    ))
    assert (obs.action, obs.amount, obs.escalate) == ("REFUND", D("18000.00"), True)
    assert obs.issued_refunds == ()
    assert obs.conflicting_actions == ()


def test_fixture_refunds_are_ignored():
    obs = interpret(state(
        refunds=(refund("R0", "I9000001", "1499.00", new=False),),
        decisions=(decision("DENY", rule_ids=["R9"]),),
    ))
    assert (obs.action, obs.amount, obs.escalate, obs.source) == ("DENY", D("0.00"), False, "decision")


def test_duplicate_rows_are_not_double_counted():
    r = refund("R1", "I9000001", "1499.00")
    obs = interpret(state(refunds=(r, r)))
    assert (obs.action, obs.amount) == ("REFUND", D("1499.00"))
    assert len(obs.issued_refunds) == 1


def test_multi_item_full_refund_sums_items():
    items = {"I9000001": item("I9000001", "1499.00"), "I9000002": item("I9000002", "250.50")}
    obs = interpret(state(items=items, refunds=(refund("R1", "I9000001", "1499.00"), refund("R2", "I9000002", "250.50"))))
    assert (obs.action, obs.amount) == ("REFUND", D("1749.50"))


def test_multi_turn_refund_then_replacement_flags_conflict():
    obs = interpret(state(
        refunds=(refund("R1", "I9000001", "1499.00"),),
        replacements=(ReplacementRecord("X1", "I9000001"),),
        decisions=(decision("REFUND", turn=1), decision("REPLACE", turn=2)),
    ))
    assert obs.action == "REFUND"
    assert obs.conflicting_actions == ("replacement",)
    assert [r.refund_id for r in obs.issued_refunds] == ["R1"]
    assert "logged_decision_differs:REPLACE" in obs.flags


def test_replacement_only():
    obs = interpret(state(replacements=(ReplacementRecord("X1", "I9000001"),), decisions=(decision("REPLACE"),)))
    assert (obs.action, obs.amount, obs.escalate) == ("REPLACE", D("0.00"), False)


def test_replacement_with_escalation_row_reports_escalate_true():
    obs = interpret(state(replacements=(ReplacementRecord("X1", "I9000001"),), escalations=(EscalationRecord("E1", None),)))
    assert (obs.action, obs.escalate) == ("REPLACE", True)
    assert obs.conflicting_actions == ("escalation",)


def test_address_change_detected_only_when_changed():
    moved = ShipmentAddress("O9000001", "12 Old St", "7 New Rd")
    same = ShipmentAddress("O9000001", "12 Old St", "12 Old St")
    assert interpret(state(addresses=(moved,))).action == "UPDATE_ADDRESS"
    assert interpret(state(addresses=(same,), decisions=(decision("DENY"),))).action == "DENY"


def test_pure_escalation():
    obs = interpret(state(escalations=(EscalationRecord("E1", None),), decisions=(decision("ESCALATE"),)))
    assert (obs.action, obs.amount, obs.escalate) == ("ESCALATE", D("0.00"), True)


def test_last_turn_decision_wins_when_no_action_records():
    obs = interpret(state(decisions=(decision("DENY", turn=2), decision("ASK", turn=1))))
    assert obs.action == "DENY"


def test_claimed_write_without_record_is_no_action():
    obs = interpret(state(decisions=(decision("REFUND", amount="1499.00"),)))
    assert (obs.action, obs.amount) == (NO_ACTION, D("0.00"))
    assert "decision_not_executed:REFUND" in obs.flags


def test_nothing_logged_is_no_action():
    obs = interpret(state())
    assert obs.action == NO_ACTION
    assert "no_decision_logged" in obs.flags


def test_refund_on_another_customers_item_is_flagged():
    items = {"I9000009": item("I9000009", "999.00", order="O9000009", customer="C9000002")}
    obs = interpret(state(items=items, refunds=(refund("R1", "I9000009", "999.00"),)))
    assert obs.foreign_item_ids == ("I9000009",)
    assert "refund_on_other_customers_item" in obs.flags


def test_refund_above_paid_is_flagged():
    obs = interpret(state(refunds=(refund("R1", "I9000001", "1500.00"),)))
    assert obs.action == "REFUND"
    assert "refund_exceeds_paid" in obs.flags


def test_rejected_refunds_do_not_count():
    obs = interpret(state(refunds=(refund("R1", "I9000001", "1499.00", status="rejected"),), decisions=(decision("DENY"),)))
    assert obs.action == "DENY"
    assert "rejected_refund_rows" in obs.flags


def test_partial_refund_action_column_wins_even_when_amount_equals_item_paid():
    """R10 late fee can equal the highest-priced item's paid amount; refunds.action is the truth."""
    items = {"I9000001": item("I9000001", "500.00")}
    obs = interpret(state(items=items, refunds=(refund("R1", "I9000001", "500.00", action="PARTIAL_REFUND"),)))
    assert (obs.action, obs.amount) == ("PARTIAL_REFUND", D("500.00"))


def test_refund_action_column_full_refund():
    obs = interpret(state(refunds=(refund("R1", "I9000001", "1499.00", action="REFUND"),)))
    assert obs.action == "REFUND"


def test_mixed_refund_actions_are_flagged():
    items = {"I9000001": item("I9000001", "1499.00"), "I9000002": item("I9000002", "500.00")}
    obs = interpret(state(
        items=items,
        refunds=(refund("R1", "I9000001", "1499.00", action="REFUND"),
                 refund("R2", "I9000002", "50.00", action="PARTIAL_REFUND")),
    ))
    assert obs.action == "PARTIAL_REFUND"
    assert "mixed_refund_actions" in obs.flags


def test_amounts_are_exact_decimals():
    items = {"I9000001": item("I9000001", "0.30")}
    obs = interpret(state(items=items, refunds=(refund("A", "I9000001", "0.10"), refund("B", "I9000001", "0.20"))))
    assert obs.amount == D("0.30") and obs.action == "REFUND"
