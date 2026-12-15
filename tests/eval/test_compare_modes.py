from __future__ import annotations

import copy

import pytest

from eval.adapters.mock import build_mock_backend
from eval.compare_modes import ComparisonError, compare_set, mcnemar_exact, pair
from eval.report import write_outputs
from eval.run_eval import evaluate

from .test_runner_mock import decision, script_from


def test_mcnemar_exact_values():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(10, 2) == pytest.approx(0.03857, abs=1e-4)
    assert mcnemar_exact(3, 3) == 1.0
    assert mcnemar_exact(5, 0) == pytest.approx(0.0625)


@pytest.fixture
def two_mode_reports(scenario_dict, write_jsonl, tmp_path):
    rows = []
    for i in (1, 2):
        d = copy.deepcopy(scenario_dict)
        d["id"], d["turns"] = f"S-DEV-00{i}", [f"msg {i}"]
        rows.append(d)
    path = write_jsonl(rows, name="dev_v1.jsonl")
    good = decision("REFUND", "1499.00", rule_ids=["R1"])
    hybrid = build_mock_backend(script_from({"msg 1": good, "msg 2": good}))
    baseline = build_mock_backend(script_from({"msg 1": good, "msg 2": decision("DENY", rule_ids=["R1"])}))
    reports = tmp_path / "reports"
    for mode, backend in (("hybrid", hybrid), ("baseline", baseline)):
        write_outputs(evaluate(backend, "dev", mode, path), reports, tmp_path / "predictions")
    return reports / "mock"


def test_compare_writes_paired_report(two_mode_reports):
    out = compare_set("dev", two_mode_reports)
    md = out.read_text(encoding="utf-8")
    assert "MOCK BACKEND" in md
    assert "| **Hybrid passed** | 1 | 1 |" in md
    assert "Hybrid passed, baseline failed: S-DEV-002" in md
    assert "not statistically significant" in md


def test_pair_refuses_mismatched_runs():
    meta = {"scenario_sha256": "a", "scenario_file": "x"}
    h = {"mock": False, "metadata": meta, "results": [{"scenario_id": "S-DEV-001", "passed": True}]}
    with pytest.raises(ComparisonError, match="mock"):
        pair(h, {**h, "mock": True})
    with pytest.raises(ComparisonError, match="different scenario files"):
        pair(h, {**h, "metadata": {**meta, "scenario_sha256": "b"}})
    with pytest.raises(ComparisonError, match="different scenario ids"):
        pair(h, {**h, "results": [{"scenario_id": "S-DEV-002", "passed": True}]})


def test_missing_results_file(tmp_path):
    with pytest.raises(ComparisonError, match="run eval.run_eval"):
        compare_set("dev", tmp_path)
