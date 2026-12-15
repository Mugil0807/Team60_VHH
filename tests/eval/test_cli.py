from __future__ import annotations

import pytest

from eval import scenarios
from eval.adapters.mock import build_mock_backend
from eval.run_eval import RunRefused, evaluate

from .test_runner_mock import script_from


def test_validator_cli_exit_codes(scenario_dict, write_jsonl, capsys):
    good = write_jsonl([scenario_dict], name="good.jsonl")
    assert scenarios.main([str(good)]) == 0
    assert scenarios.main([str(good), "--set", "dev", "--strict"]) == 1  # coverage warnings become errors
    scenario_dict["expected"]["amount"] = 5
    bad = write_jsonl([scenario_dict], name="bad.jsonl")
    assert scenarios.main([str(bad)]) == 1
    assert "1 errors" in capsys.readouterr().out


def test_evaluate_refuses_invalid_file(scenario_dict, write_jsonl):
    scenario_dict["expected"]["action"] = "REFUNDED"
    with pytest.raises(RunRefused, match="validation errors"):
        evaluate(build_mock_backend(script_from({})), "dev", "hybrid", write_jsonl([scenario_dict]))


def test_only_filter_rejects_unknown_ids(scenario_dict, write_jsonl):
    with pytest.raises(RunRefused, match="unknown scenario ids"):
        evaluate(build_mock_backend(script_from({})), "dev", "hybrid", write_jsonl([scenario_dict]),
                 only=("S-TEST-999",))
