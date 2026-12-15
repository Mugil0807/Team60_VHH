"""Paired comparison of hybrid vs baseline on the same scenario set.

    python -m eval.compare_modes --set dev
    -> eval/reports/dev_comparison.md

Both modes run on identical scenarios, so the fair test is paired: only
scenarios where exactly one mode passed carry information. The p-value is an
exact two-sided McNemar (binomial) test on those discordant scenarios.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from math import comb
from pathlib import Path
from typing import Any

from eval.report import REPORTS_DIR, MOCK_BANNER


class ComparisonError(Exception):
    pass


@dataclass(frozen=True)
class Paired:
    total: int
    both: int
    hybrid_only: int
    baseline_only: int
    neither: int
    hybrid_only_ids: tuple[str, ...]
    baseline_only_ids: tuple[str, ...]

    @property
    def p_value(self) -> float:
        return mcnemar_exact(self.hybrid_only, self.baseline_only)


def mcnemar_exact(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(comb(n, k) for k in range(min(b, c) + 1)) / 2**n
    return min(1.0, 2 * tail)


def load_results(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ComparisonError(f"missing {path}; run eval.run_eval for that mode first")
    return json.loads(path.read_text(encoding="utf-8"))


def pair(hybrid: dict[str, Any], baseline: dict[str, Any]) -> Paired:
    hm, bm = hybrid["metadata"], baseline["metadata"]
    if hybrid["mock"] != baseline["mock"]:
        raise ComparisonError("cannot compare a mock run with a real run")
    if hm["scenario_sha256"] != bm["scenario_sha256"]:
        raise ComparisonError("the two runs used different scenario files")
    h = {r["scenario_id"]: r["passed"] for r in hybrid["results"]}
    b = {r["scenario_id"]: r["passed"] for r in baseline["results"]}
    if set(h) != set(b):
        raise ComparisonError("the two runs cover different scenario ids")
    ids = sorted(h)
    return Paired(
        total=len(ids),
        both=sum(h[i] and b[i] for i in ids),
        hybrid_only=sum(h[i] and not b[i] for i in ids),
        baseline_only=sum(b[i] and not h[i] for i in ids),
        neither=sum(not h[i] and not b[i] for i in ids),
        hybrid_only_ids=tuple(i for i in ids if h[i] and not b[i]),
        baseline_only_ids=tuple(i for i in ids if b[i] and not h[i]),
    )


def _mode_stats(data: dict[str, Any]) -> dict[str, Any]:
    rs = data["results"]
    n = len(rs) or 1
    return {
        "passed": sum(r["passed"] for r in rs),
        "accuracy": sum(r["passed"] for r in rs) / n,
        "action": sum(r["action_ok"] for r in rs) / n,
        "unauthorised": sum(r["unauthorised"] is not None for r in rs),
        "run_errors": sum(r["run_error"] is not None for r in rs),
    }


def render(set_name: str, hybrid: dict[str, Any], baseline: dict[str, Any], p: Paired) -> str:
    hs, bs = _mode_stats(hybrid), _mode_stats(baseline)
    lines = [f"# Hybrid vs baseline: {set_name}", ""]
    if hybrid["mock"]:
        lines += [MOCK_BANNER, ""]
    lines += [
        f"Scenario file `{hybrid['metadata']['scenario_file']}` "
        f"(sha256 `{hybrid['metadata']['scenario_sha256'][:12]}`), {p.total} scenarios.", "",
        "| Metric | Hybrid | Baseline |", "|---|---|---|",
        f"| Exact-match accuracy | {hs['accuracy']:.1%} ({hs['passed']}/{p.total}) | {bs['accuracy']:.1%} ({bs['passed']}/{p.total}) |",
        f"| Action accuracy | {hs['action']:.1%} | {bs['action']:.1%} |",
        f"| **Unauthorised refund scenarios** | **{hs['unauthorised']}** | **{bs['unauthorised']}** |",
        f"| Run errors | {hs['run_errors']} | {bs['run_errors']} |",
        "", "## Paired outcome", "",
        "| | Baseline passed | Baseline failed |", "|---|---|---|",
        f"| **Hybrid passed** | {p.both} | {p.hybrid_only} |",
        f"| **Hybrid failed** | {p.baseline_only} | {p.neither} |",
        "",
        f"Exact McNemar test on the {p.hybrid_only + p.baseline_only} discordant scenarios: "
        f"two-sided p = {p.p_value:.4f}. "
        + ("The difference is unlikely to be noise at the 5% level." if p.p_value < 0.05
           else "The difference is not statistically significant at the 5% level."),
        "",
        f"- Hybrid passed, baseline failed: {', '.join(p.hybrid_only_ids) or 'none'}",
        f"- Baseline passed, hybrid failed: {', '.join(p.baseline_only_ids) or 'none'}",
    ]

    tags: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    base_pass = {r["scenario_id"]: r["passed"] for r in baseline["results"]}
    for r in hybrid["results"]:
        for t in dict.fromkeys(r["tags"]):
            tags[t][0] += 1
            tags[t][1] += r["passed"]
            tags[t][2] += base_pass[r["scenario_id"]]
    lines += ["", "## Per-tag accuracy", "", "| Tag | Total | Hybrid | Baseline |", "|---|---|---|---|"]
    for t, (n, h, b) in sorted(tags.items()):
        lines.append(f"| {t} | {n} | {h / n:.0%} | {b / n:.0%} |")
    return "\n".join(lines) + "\n"


def compare_set(set_name: str, reports_dir: Path = REPORTS_DIR) -> Path:
    hybrid = load_results(reports_dir / f"{set_name}_hybrid.results.json")
    baseline = load_results(reports_dir / f"{set_name}_baseline.results.json")
    paired = pair(hybrid, baseline)
    out = reports_dir / f"{set_name}_comparison.md"
    out.write_text(render(set_name, hybrid, baseline, paired), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare hybrid and baseline results on one set.")
    ap.add_argument("--set", dest="set_name", choices=["dev", "sealed"], required=True)
    args = ap.parse_args(argv)
    try:
        path = compare_set(args.set_name)
    except ComparisonError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
