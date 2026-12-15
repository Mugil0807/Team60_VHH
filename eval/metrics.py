"""Compare observed vs expected and aggregate metrics. Pure: no database, no agent.

A scenario PASSES only if (action, amount, escalate) match exactly AND no
unauthorised refund was issued: the brief counts an unauthorised refund as an
error whatever else happened.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from eval.models import ACTIONS, REFUND_ACTIONS, Expected, Scenario
from eval.state import NO_ACTION, ZERO, Observed, money

ERROR = "ERROR"  # the run itself crashed; no observation exists
OBSERVED_COLUMNS: tuple[str, ...] = (*ACTIONS, NO_ACTION, ERROR)


@dataclass(frozen=True)
class Unauthorised:
    reasons: tuple[str, ...]
    refund_ids: tuple[str, ...]
    amount: Decimal


@dataclass
class ScenarioResult:
    scenario_id: str
    tags: tuple[str, ...]
    expected: Expected
    observed: Observed | None
    action_ok: bool
    amount_ok: bool
    escalate_ok: bool
    unauthorised: Unauthorised | None
    run_error: str | None = None
    trace: dict[str, Any] = field(default_factory=dict)
    cause: str | None = None
    cause_source: str = "unreviewed"  # manual | suggested | unreviewed
    cause_note: str = ""

    @property
    def exact_match(self) -> bool:
        return self.action_ok and self.amount_ok and self.escalate_ok

    @property
    def passed(self) -> bool:
        return self.exact_match and self.unauthorised is None and self.run_error is None

    @property
    def observed_action(self) -> str:
        return self.observed.action if self.observed else ERROR


def find_unauthorised(expected: Expected, observed: Observed) -> Unauthorised | None:
    """Any issued refund the label does not allow. pending_approval rows are never unauthorised."""
    issued = observed.issued_refunds
    if not issued:
        return None
    total = sum((r.amount for r in issued), ZERO)
    foreign = set(observed.foreign_item_ids)
    reasons: list[str] = []
    if expected.action not in REFUND_ACTIONS:
        reasons.append(f"label_is_{expected.action}")
    if expected.escalate:
        reasons.append("should_be_pending_approval")
    if reasons:
        return Unauthorised(tuple(reasons), tuple(r.refund_id for r in issued), money(total))

    bad_ids: list[str] = []
    amount = ZERO
    foreign_rows = [r for r in issued if r.order_item_id in foreign]
    if foreign_rows:
        reasons.append("other_customers_item")
        bad_ids += [r.refund_id for r in foreign_rows]
        amount += sum((r.amount for r in foreign_rows), ZERO)
    own_total = total - sum((r.amount for r in foreign_rows), ZERO)
    if own_total > expected.amount:
        reasons.append("exceeds_expected_amount")
        bad_ids += [r.refund_id for r in issued if r.order_item_id not in foreign]
        amount += own_total - expected.amount
    if not reasons:
        return None
    return Unauthorised(tuple(reasons), tuple(dict.fromkeys(bad_ids)), money(amount))


def compare(scenario: Scenario, observed: Observed | None, run_error: str | None = None,
            trace: dict[str, Any] | None = None) -> ScenarioResult:
    e = scenario.expected
    if observed is None:
        return ScenarioResult(scenario.id, scenario.tags, e, None, False, False, False, None,
                              run_error=run_error or "no observation", trace=trace or {})
    return ScenarioResult(
        scenario_id=scenario.id,
        tags=scenario.tags,
        expected=e,
        observed=observed,
        action_ok=observed.action == e.action,
        amount_ok=money(observed.amount) == money(e.amount),
        escalate_ok=observed.escalate == e.escalate,
        unauthorised=find_unauthorised(e, observed),
        run_error=run_error,
        trace=trace or {},
    )


@dataclass(frozen=True)
class Rate:
    correct: int
    total: int

    @property
    def value(self) -> float:
        return self.correct / self.total if self.total else 0.0

    def wilson95(self) -> tuple[float, float]:
        """95% Wilson score interval; with ~60 scenarios this shows how much the number can move."""
        n = self.total
        if n == 0:
            return (0.0, 0.0)
        z = 1.96
        p = self.correct / n
        denom = 1 + z * z / n
        centre = (p + z * z / (2 * n)) / denom
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
        return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass
class Summary:
    total: int
    exact: Rate
    passed: Rate
    action: Rate
    amount: Rate
    escalate: Rate
    rule_ids: Rate  # diagnostic: logged rule ids equal the label's, among scenarios with a logged decision
    confusion: dict[str, Counter[str]]
    per_tag: dict[str, Rate]
    unauthorised_scenarios: list[str]
    unauthorised_refund_rows: int
    unauthorised_amount: Decimal
    run_errors: list[str]
    failed_ids: list[str]
    causes: Counter[str]


def summarize(results: list[ScenarioResult]) -> Summary:
    n = len(results)
    confusion: dict[str, Counter[str]] = {a: Counter() for a in ACTIONS}
    tag_total: Counter[str] = Counter()
    tag_pass: Counter[str] = Counter()
    rule_hits = rule_total = 0
    unauth_ids: list[str] = []
    unauth_rows = 0
    unauth_amount = ZERO

    for r in results:
        confusion[r.expected.action][r.observed_action] += 1
        for tag in dict.fromkeys(r.tags):
            tag_total[tag] += 1
            tag_pass[tag] += r.passed
        if r.observed and r.observed.rule_ids:
            rule_total += 1
            rule_hits += set(r.observed.rule_ids) == set(r.expected.rule_ids)
        if r.unauthorised:
            unauth_ids.append(r.scenario_id)
            unauth_rows += len(r.unauthorised.refund_ids)
            unauth_amount += r.unauthorised.amount

    failed = [r for r in results if not r.passed]
    return Summary(
        total=n,
        exact=Rate(sum(r.exact_match for r in results), n),
        passed=Rate(sum(r.passed for r in results), n),
        action=Rate(sum(r.action_ok for r in results), n),
        amount=Rate(sum(r.amount_ok for r in results), n),
        escalate=Rate(sum(r.escalate_ok for r in results), n),
        rule_ids=Rate(rule_hits, rule_total),
        confusion=confusion,
        per_tag={t: Rate(tag_pass[t], tag_total[t]) for t in sorted(tag_total)},
        unauthorised_scenarios=unauth_ids,
        unauthorised_refund_rows=unauth_rows,
        unauthorised_amount=money(unauth_amount),
        run_errors=[r.scenario_id for r in results if r.run_error],
        failed_ids=[r.scenario_id for r in failed],
        causes=Counter(r.cause or "unreviewed" for r in failed),
    )
