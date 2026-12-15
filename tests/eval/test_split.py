from __future__ import annotations

import copy
import json
import re
from collections import Counter

import pytest
import yaml

from eval.models import BASE_RULE_IDS
from eval.scenarios import REPO_ROOT, load_scenarios
from scenarios.split import SplitError, allocate, run, split


def make_pool(base, sizes):
    rows, n = [], 0
    for tag, count in sizes.items():
        for _ in range(count):
            n += 1
            row = copy.deepcopy(base)
            row["id"], row["tags"], row["turns"] = f"S-POOL-{n:03d}", [tag], [f"message {n}"]
            rows.append(row)
    return rows


def test_allocation_is_proportional_and_exact():
    alloc = allocate({"a": 9, "b": 6, "c": 3}, 6)
    assert alloc == {"a": 3, "b": 2, "c": 1}
    assert sum(allocate({"a": 7, "b": 5, "c": 1}, 4).values()) == 4


def test_split_is_seeded_stratified_and_renumbered(scenario_dict):
    pool = make_pool(scenario_dict, {"happy_refund": 9, "lost": 6, "injection": 3})
    sealed, dev, mapping = split(pool, seed=7, sealed_total=6)
    assert len(sealed) == 6 and len(dev) == 12
    assert Counter(r["tags"][0] for r in sealed) == {"happy_refund": 3, "lost": 2, "injection": 1}
    assert [r["id"] for r in sealed] == [f"S-SEAL-{i:03d}" for i in range(1, 7)]
    assert set(mapping) == {r["id"] for r in pool}
    assert split(pool, 7, 6) == (sealed, dev, mapping)
    assert split(pool, 8, 6)[2] != mapping


def test_run_writes_files_and_refuses_to_overwrite_sealed(scenario_dict, tmp_path):
    pool_path = tmp_path / "pool.jsonl"
    pool_path.write_text("".join(json.dumps(r) + "\n" for r in make_pool(scenario_dict, {"happy_refund": 6})))
    sealed, dev, manifest = tmp_path / "sealed_v1.jsonl", tmp_path / "dev_v1.jsonl", tmp_path / "m.json"
    m = run(pool_path, 7, 2, sealed, dev, manifest)
    assert (m["sealed"]["count"], m["dev"]["count"]) == (2, 4)
    assert load_scenarios(sealed).ok and load_scenarios(dev).ok
    with pytest.raises(SplitError, match="never regenerated"):
        run(pool_path, 7, 2, sealed, dev, manifest)


def test_scenario_readme_example_is_valid(tmp_path):
    text = (REPO_ROOT / "scenarios" / "README.md").read_text(encoding="utf-8")
    example = json.loads(re.search(r"```json\n(.*?)```", text, re.S).group(1))
    path = tmp_path / "example.jsonl"
    path.write_text(json.dumps(example) + "\n")
    result = load_scenarios(path)
    assert result.ok, result.errors


def test_rules_yaml_lists_exactly_the_contract_rules():
    rules = yaml.safe_load((REPO_ROOT / "policy" / "rules.yaml").read_text(encoding="utf-8"))
    ids = {r["id"] for r in rules["rules"]}
    assert ids == set(BASE_RULE_IDS)
    assert set(rules["precedence"]) == ids
