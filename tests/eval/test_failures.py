from __future__ import annotations

from eval.failures import apply_causes, load_overrides, suggest_cause
from eval.metrics import compare

from .test_metrics import make_scenario, obs


def test_run_error_suggests_llm_failure(scenario_dict):
    r = compare(make_scenario(scenario_dict), None, run_error="RateLimitError")
    assert suggest_cause(r)[0] == "llm_failure"


def test_unauthorised_suggests_guardrail(scenario_dict):
    s = make_scenario(scenario_dict, action="DENY", amount="0.00")
    r = compare(s, obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")]))
    assert suggest_cause(r)[0] == "guardrail"


def test_unexecuted_decision_suggests_guardrail(scenario_dict):
    r = compare(make_scenario(scenario_dict), obs("NO_ACTION", flags=("decision_not_executed:REFUND",)))
    assert suggest_cause(r)[0] == "guardrail"


def test_unexpected_ask_suggests_resolution(scenario_dict):
    r = compare(make_scenario(scenario_dict), obs("ASK", rule_ids=["R13"]))
    assert suggest_cause(r)[0] == "resolution"


def test_wrong_rules_suggest_policy_logic(scenario_dict):
    s = make_scenario(scenario_dict, action="DENY", amount="0.00", rule_ids=["R3"])
    r = compare(s, obs("REPLACE", rule_ids=["R6"]))
    assert suggest_cause(r)[0] == "policy_logic"


def test_label_error_is_never_suggested_and_passes_get_no_cause(scenario_dict):
    r = compare(make_scenario(scenario_dict), obs("REFUND", "1499.00", issued=[("I9000001", "1499.00")]))
    assert suggest_cause(r)[0] is None


def test_manual_override_wins_and_stale_tags_warn(scenario_dict, tmp_path):
    path = tmp_path / "dev_hybrid.yaml"
    path.write_text(
        "S-TEST-001:\n  cause: label_error\n  note: wrong delivery date in label\n"
        "S-TEST-999: extraction\n"
        "S-TEST-002: typo_cause\n",
        encoding="utf-8",
    )
    overrides, problems = load_overrides(path)
    assert set(overrides) == {"S-TEST-001", "S-TEST-999"}
    assert any("typo_cause" in p for p in problems)

    failing = compare(make_scenario(scenario_dict), obs("DENY", rule_ids=["R1"]))
    warnings = apply_causes([failing], overrides)
    assert (failing.cause, failing.cause_source) == ("label_error", "manual")
    assert any("S-TEST-999" in w for w in warnings)


def test_missing_override_file_is_fine(tmp_path):
    assert load_overrides(tmp_path / "none.yaml") == ({}, [])
