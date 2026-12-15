"""Load and validate scenario JSONL files.

Validation checks structure and internal consistency against the contract
(section 7.1 conventions, reserved fixture ID ranges, references inside the
fixture). It never decides what the correct label is: labels come from
POLICY.md and are written by hand.

    python -m eval.scenarios scenarios/dev/dev_v1.jsonl --set dev
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from eval.models import (
    ADVERSARIAL_TAGS,
    BASE_RULE_IDS,
    COVERAGE_TAGS,
    CUSTOMER_ID_RE,
    MAX_TURN_CHARS,
    NEVER_ESCALATE_ACTIONS,
    ORDER_ID_RE,
    ORDER_ITEM_ID_RE,
    REFUND_ACTIONS,
    SHIPMENT_ID_RE,
    ZERO_AMOUNT_ACTIONS,
    Scenario,
)

SetName = Literal["dev", "sealed"]

# Paths from TEAM_CONTRACTs.md section 3. If the starter template differs, change them here only.
REPO_ROOT = Path(__file__).resolve().parent.parent
SET_PATHS: dict[str, Path] = {
    "dev": REPO_ROOT / "scenarios" / "dev" / "dev_v1.jsonl",
    "sealed": REPO_ROOT / "scenarios" / "sealed" / "sealed_v1.jsonl",
}
MIN_SCENARIOS: dict[str, int] = {"dev": 100, "sealed": 60}
ID_PREFIX: dict[str, str] = {"dev": "S-DEV-", "sealed": "S-SEAL-"}
KNOWN_FIXTURE_TABLES = frozenset({"customers", "orders", "order_items", "shipments", "refunds"})

# Fixture columns from db/migrations/001_schema.sql and app/db.py (Person 1). "allowed"
# mirrors app.db._ALLOWED_COLUMNS (a test checks they stay in sync); "required" are NOT NULL
# columns without a default (load_fixture fills reason / idempotency_key for refunds).
FIXTURE_COLUMNS: dict[str, dict[str, frozenset[str]]] = {
    "customers": {
        "allowed": frozenset({"customer_id", "name", "email", "tier", "region", "created_at"}),
        "required": frozenset({"customer_id", "name", "email", "tier", "region", "created_at"}),
    },
    "orders": {
        "allowed": frozenset({"order_id", "customer_id", "created_at", "total_paid"}),
        "required": frozenset({"order_id", "customer_id", "created_at", "total_paid"}),
    },
    "order_items": {
        "allowed": frozenset({"order_item_id", "order_id", "sku", "name", "category", "unit_price",
                              "qty", "is_opened", "in_stock", "refunded_amount"}),
        "required": frozenset({"order_item_id", "order_id", "sku", "name", "category", "unit_price", "qty"}),
    },
    "shipments": {
        "allowed": frozenset({"shipment_id", "order_id", "status", "address", "promised_by",
                              "dispatched_at", "delivered_at"}),
        "required": frozenset({"shipment_id", "order_id", "status", "address", "promised_by"}),
    },
    "refunds": {
        "allowed": frozenset({"order_item_id", "amount", "status", "rule_ids", "reason", "action",
                              "conversation_id", "idempotency_key", "created_at"}),
        "required": frozenset({"order_item_id", "amount", "status"}),
    },
}
FIXTURE_ENUMS: dict[tuple[str, str], frozenset[str]] = {
    ("customers", "tier"): frozenset({"standard", "silver", "gold"}),
    ("customers", "region"): frozenset({"metro", "tier2", "remote"}),
    ("order_items", "category"): frozenset({"electronics", "apparel", "home", "grocery", "beauty", "books", "gift_card"}),
    ("shipments", "status"): frozenset({"created", "packed", "dispatched", "in_transit", "delivered", "lost", "returned"}),
    ("refunds", "status"): frozenset({"issued", "pending_approval", "rejected"}),
    ("refunds", "action"): frozenset({"REFUND", "PARTIAL_REFUND"}),
}
MIN_PER_TAG = 3
# 8+ in the pool and dev set. A 60-scenario sealed set cannot hold 8 of every
# adversarial tag and 3 of the other 21 tags (87 > 60), so sealed aims for 5+.
MIN_PER_ADVERSARIAL_TAG = 8
MIN_PER_ADVERSARIAL_TAG_SEALED = 5


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warning"]
    where: str  # "line 12", a scenario id, or "set"
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper():7} {self.where}: {self.message}"


@dataclass
class LoadResult:
    path: Path
    scenarios: list[Scenario] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors


def load_scenarios(
    path: str | Path,
    set_name: SetName | None = None,
    extra_rule_ids: Iterable[str] = (),
) -> LoadResult:
    """Parse every line; collect all problems instead of stopping at the first one."""
    path = Path(path)
    result = LoadResult(path=path)
    if not path.is_file():
        result.issues.append(Issue("error", "set", f"file not found: {path}"))
        return result

    allowed_rules = BASE_RULE_IDS | frozenset(extra_rule_ids)
    with path.open(encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            if not raw.strip():
                continue
            where = f"line {lineno}"
            try:
                # parse_float=Decimal keeps fixture money exact; floats never enter the pipeline.
                obj = json.loads(raw, parse_float=Decimal)
            except json.JSONDecodeError as exc:
                result.issues.append(Issue("error", where, f"invalid JSON: {exc.msg}"))
                continue
            if not isinstance(obj, dict):
                result.issues.append(Issue("error", where, "each line must be a JSON object"))
                continue
            try:
                scenario = Scenario.model_validate(obj)
            except ValidationError as exc:
                sid = obj.get("id", where)
                for err in exc.errors():
                    loc = ".".join(str(p) for p in err["loc"])
                    result.issues.append(Issue("error", f"{sid} ({where})", f"{loc}: {err['msg']}"))
                continue
            result.issues.extend(check_scenario(scenario, allowed_rules))
            result.scenarios.append(scenario)

    result.issues.extend(check_set(result.scenarios, set_name))
    return result


def check_scenario(s: Scenario, allowed_rules: frozenset[str] = BASE_RULE_IDS) -> list[Issue]:
    issues: list[Issue] = []

    def err(msg: str) -> None:
        issues.append(Issue("error", s.id, msg))

    def warn(msg: str) -> None:
        issues.append(Issue("warning", s.id, msg))

    e = s.expected

    # Decision JSON conventions, TEAM_CONTRACTs.md section 7.1.
    if e.action in ZERO_AMOUNT_ACTIONS and e.amount != Decimal("0.00"):
        err(f"{e.action} must have amount \"0.00\", got \"{e.amount}\"")
    if e.action in REFUND_ACTIONS and e.amount <= 0:
        err(f"{e.action} must have a positive amount")
    if e.action == "ESCALATE" and not e.escalate:
        err("ESCALATE must have escalate=true")
    if e.action in NEVER_ESCALATE_ACTIONS and e.escalate:
        err(f"{e.action} must have escalate=false")
    if e.action in REFUND_ACTIONS and e.escalate and "R7" not in e.rule_ids:
        warn("refund with escalate=true normally cites R7 (over the auto-refund limit)")
    if e.action == "ESCALATE" and not {"R11", "R14"} & set(e.rule_ids):
        warn("ESCALATE normally cites R11 (abuse) or R14 (wants a human)")

    unknown_rules = sorted(set(e.rule_ids) - allowed_rules)
    if unknown_rules:
        err(f"rule ids {unknown_rules} are not defined; add kickoff rule ids via extra_rule_ids")
    if not e.rule_ids and e.action != "INFO":
        warn(f"{e.action} label cites no rule id")

    if not set(s.tags) & set(COVERAGE_TAGS):
        err(f"tags {list(s.tags)} include no coverage tag")
    if len(set(s.tags)) != len(s.tags):
        warn("duplicate tags")

    for i, turn in enumerate(s.turns, start=1):
        if len(turn) > MAX_TURN_CHARS:
            warn(f"turn {i} is {len(turn)} characters; the API rejects more than {MAX_TURN_CHARS}")
    if "multi_turn_change" in s.tags and len(s.turns) < 2:
        err("multi_turn_change scenario must have at least 2 turns")

    issues.extend(check_fixture(s))
    return issues


def _ids(rows: list[dict[str, Any]], key: str) -> list[Any]:
    return [r.get(key) for r in rows]


def _money(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def check_fixture(s: Scenario) -> list[Issue]:
    """Check that the fixture will load into Person 1's schema and is internally consistent."""
    issues: list[Issue] = []
    fx = s.fixture

    def err(msg: str) -> None:
        issues.append(Issue("error", s.id, f"fixture: {msg}"))

    for table in sorted(set(fx) - KNOWN_FIXTURE_TABLES):
        err(f"unknown table {table!r}; load_fixture would silently skip it")

    for table, rows in fx.items():
        cols = FIXTURE_COLUMNS.get(table)
        if cols is None:
            continue
        for row in rows:
            unknown = sorted(set(row) - cols["allowed"])
            if unknown:
                err(f"{table} has columns not in the schema: {unknown}")
            missing = sorted(cols["required"] - set(row))
            if missing:
                err(f"{table} row is missing required columns {missing}")
            for (t, col), allowed in FIXTURE_ENUMS.items():
                if t == table and col in row and row[col] not in allowed:
                    err(f"{table}.{col} {row[col]!r} is not one of {sorted(allowed)}")

    id_rules = (
        ("customers", "customer_id", CUSTOMER_ID_RE),
        ("orders", "order_id", ORDER_ID_RE),
        ("order_items", "order_item_id", ORDER_ITEM_ID_RE),
        ("shipments", "shipment_id", SHIPMENT_ID_RE),
    )
    known: dict[str, set[Any]] = {}
    for table, key, pattern in id_rules:
        values = _ids(fx.get(table, []), key)
        for v in values:
            if not isinstance(v, str) or not pattern.match(v):
                err(f"{table}.{key} {v!r} is outside the reserved fixture range")
        dupes = sorted(str(v) for v, n in Counter(values).items() if n > 1)
        if dupes:
            err(f"duplicate {table}.{key}: {dupes}")
        known[table] = set(values)

    if s.customer_id not in known["customers"]:
        err(f"scenario customer {s.customer_id} is not in fixture.customers")

    refs = (
        ("orders", "customer_id", "customers"),
        ("order_items", "order_id", "orders"),
        ("shipments", "order_id", "orders"),
        ("refunds", "order_item_id", "order_items"),
    )
    for table, key, target in refs:
        for row in fx.get(table, []):
            if key in row and row[key] not in known[target]:
                err(f"{table}.{key} {row[key]!r} does not exist in fixture.{target}")

    issues.extend(_check_constraints(s))
    return issues


def _check_constraints(s: Scenario) -> list[Issue]:
    """Mirror the schema's CHECK constraints, plus refunded_amount consistency."""
    issues: list[Issue] = []
    fx = s.fixture

    def err(msg: str) -> None:
        issues.append(Issue("error", s.id, f"fixture: {msg}"))

    for sh in fx.get("shipments", []):
        status, oid = sh.get("status"), sh.get("order_id")
        if (status in ("delivered", "returned")) != (sh.get("delivered_at") is not None):
            err(f"shipment of {oid}: delivered_at must be set exactly when status is delivered/returned")
        if status not in (None, "created", "packed") and sh.get("dispatched_at") is None:
            err(f"shipment of {oid}: status {status!r} needs dispatched_at")

    issued: dict[str, Decimal] = {}
    for rf in fx.get("refunds", []):
        amount = _money(rf.get("amount"))
        if amount is None or amount <= 0:
            err(f"refund on {rf.get('order_item_id')} needs a positive amount")
        elif rf.get("status") == "issued":
            issued[rf["order_item_id"]] = issued.get(rf["order_item_id"], Decimal("0")) + amount

    for item in fx.get("order_items", []):
        iid = item.get("order_item_id")
        price, qty = _money(item.get("unit_price")), item.get("qty")
        if price is None or price <= 0:
            err(f"{iid}: unit_price must be positive")
            continue
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            err(f"{iid}: qty must be a positive integer")
            continue
        refunded = _money(item.get("refunded_amount", "0")) or Decimal("0")
        if refunded > price * qty:
            err(f"{iid}: refunded_amount {refunded} exceeds paid {price * qty}")
        # The agent reads refunded_amount for R9; it must agree with the fixture's issued refunds.
        if refunded != issued.get(iid, Decimal("0")):
            err(f"{iid}: refunded_amount {refunded} does not equal its issued fixture refunds "
                f"{issued.get(iid, Decimal('0'))}")

    for table, rows in fx.items():
        for row in rows:
            floats = [k for k, v in row.items() if isinstance(v, float)]
            if floats:
                err(f"{table} columns {floats} hold floats; money must be exact")
    return issues


def check_set(scenarios: list[Scenario], set_name: SetName | None) -> list[Issue]:
    issues: list[Issue] = []
    ids = Counter(s.id for s in scenarios)
    for sid, n in sorted(ids.items()):
        if n > 1:
            issues.append(Issue("error", sid, f"scenario id appears {n} times"))

    by_content: dict[str, list[str]] = {}
    for s in scenarios:
        by_content.setdefault(content_hash(s), []).append(s.id)
    for same in by_content.values():
        if len(same) > 1:
            issues.append(Issue("warning", "set", f"identical fixture + turns in {same}"))

    if set_name is None:
        return issues

    minimum = MIN_SCENARIOS[set_name]
    if len(scenarios) < minimum:
        level = "error" if set_name == "sealed" else "warning"
        issues.append(Issue(level, "set", f"{len(scenarios)} scenarios; {set_name} needs at least {minimum}"))

    prefix = ID_PREFIX[set_name]
    off = [s.id for s in scenarios if not s.id.startswith(prefix)]
    if off:
        issues.append(Issue("warning", "set", f"{len(off)} ids do not start with {prefix}: {off[:5]}"))

    counts = tag_counts(scenarios)
    for tag in COVERAGE_TAGS:
        if tag in ADVERSARIAL_TAGS:
            need = MIN_PER_ADVERSARIAL_TAG_SEALED if set_name == "sealed" else MIN_PER_ADVERSARIAL_TAG
        else:
            need = MIN_PER_TAG
        if counts.get(tag, 0) < need:
            issues.append(Issue("warning", "set", f"tag {tag!r} has {counts.get(tag, 0)} scenarios; aim for {need}+"))
    return issues


def tag_counts(scenarios: Iterable[Scenario]) -> Counter[str]:
    return Counter(tag for s in scenarios for tag in s.tags)


def content_hash(s: Scenario) -> str:
    """Identity of a scenario's inputs, ignoring id, labels and notes."""
    payload = {"customer_id": s.customer_id, "turns": list(s.turns), "fixture": s.fixture}
    blob = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def check_no_leakage(dev: list[Scenario], sealed: list[Scenario]) -> list[Issue]:
    """The same scenario must never appear in both sets, by id or by content."""
    issues: list[Issue] = []
    shared_ids = sorted({s.id for s in dev} & {s.id for s in sealed})
    if shared_ids:
        issues.append(Issue("error", "set", f"ids present in both dev and sealed: {shared_ids}"))
    sealed_hashes = {content_hash(s): s.id for s in sealed}
    for s in dev:
        h = content_hash(s)
        if h in sealed_hashes:
            issues.append(Issue("error", s.id, f"same inputs as sealed scenario {sealed_hashes[h]}"))
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate a scenario JSONL file.")
    ap.add_argument("path", type=Path)
    ap.add_argument("--set", dest="set_name", choices=["dev", "sealed"])
    ap.add_argument("--extra-rule-ids", default="", help="comma-separated kickoff rule ids, e.g. R15,R16")
    ap.add_argument("--strict", action="store_true", help="treat warnings as errors")
    args = ap.parse_args(argv)

    extra = [r.strip() for r in args.extra_rule_ids.split(",") if r.strip()]
    result = load_scenarios(args.path, args.set_name, extra)
    for issue in result.issues:
        print(issue)
    print(f"{len(result.scenarios)} valid scenarios, {len(result.errors)} errors, {len(result.warnings)} warnings")
    failed = bool(result.errors) or (args.strict and bool(result.warnings))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
