"""Replay each conversation inside a rolled-back PostgreSQL transaction."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import csv
import json
import uuid
from pathlib import Path

from app.interpret import MODEL, ProviderError
from app.store import ROOT, connect, make_session
from app.workflow import resolve

FIELDS = ["scenario_id", "action", "amount_paise", "escalated"]


def snapshot(db, session):
    rows = db.execute(
        """SELECT o.reference,i.id,s.address,coalesce(f.amount,0) AS refunded,
        (p.id IS NOT NULL)::integer AS replaced FROM sessions a JOIN orders o ON o.customer_id=a.customer_id
        JOIN order_items i ON i.order_id=o.id JOIN shipments s ON s.order_id=o.id
        LEFT JOIN refunds f ON f.item_id=i.id LEFT JOIN replacements p ON p.item_id=i.id
        WHERE a.token=%s""",
        (session,),
    ).fetchall()
    return {r["id"]: r for r in rows}


def state_matches(before, after, case, escalations):
    label = case["expected"]
    if escalations != int(label["escalated"]):
        return False
    for key, old in before.items():
        new = after[key]
        target = old["reference"] == case["order"]
        address_changed = new["address"] != old["address"]
        if address_changed != (target and label["action"] == "update_address"):
            return False
        if (
            address_changed
            and new["address"].casefold() not in case["turns"][-1].casefold()
        ):
            return False
        if new["refunded"] - old["refunded"] != (
            label["amount_paise"] if target else 0
        ):
            return False
        if new["replaced"] - old["replaced"] != int(
            target and label["action"] == "replacement"
        ):
            return False
    return True


def evaluate(split, backend, out, version=2, workers=1):
    cases = [
        json.loads(line)
        for line in (ROOT / "data" / f"{split}.jsonl").read_text().splitlines()
    ]
    out.mkdir(exist_ok=True, parents=True)

    def replay(case):
        with connect() as db:
            with db.transaction(force_rollback=True):
                session = make_session(db, case["order"], case["facts"])
                before = snapshot(db, session)
                try:
                    for turn in case["turns"]:
                        result = resolve(
                            db, session, uuid.uuid4(), turn, backend, version
                        )
                    prediction = {
                        k: result[k] for k in ("action", "amount_paise", "escalated")
                    }
                except ProviderError:
                    prediction = dict(
                        action="provider_error", amount_paise=0, escalated=False
                    )
                after = snapshot(db, session)
                escalations = db.execute(
                    """SELECT count(*) AS n FROM escalations e JOIN cases c ON c.id=e.case_id
                     WHERE c.session_id=%s""",
                    (session,),
                ).fetchone()["n"]
                effect = state_matches(before, after, case, escalations)
                paid = sum(
                    r["refunded"] - before[k]["refunded"] for k, r in after.items()
                )
                predicted_row = dict(scenario_id=case["id"], **prediction)
                detail = dict(
                    scenario_id=case["id"],
                    expected=case["expected"],
                    predicted=prediction,
                    database_match=effect,
                    correct=prediction == case["expected"] and effect,
                    excess_payout=paid > case["expected"]["amount_paise"],
                )
            return predicted_row, detail

    with ThreadPoolExecutor(max_workers=workers) as pool:
        predictions, details = zip(*pool.map(replay, cases))
    name = f"{backend}-{split}-v{version}"
    with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(predictions)
    report = dict(
        backend=backend,
        model=MODEL if backend == "nvidia" else "keyword-v1",
        split=split,
        policy_version=version,
        total=len(details),
        correct=sum(r["correct"] for r in details),
        excess_payout_cases=sum(r["excess_payout"] for r in details),
        provider_errors=sum(
            r["predicted"]["action"] == "provider_error" for r in details
        ),
    )
    (out / f"{name}.json").write_text(
        json.dumps(dict(summary=report, cases=details), indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["dev", "sealed"], default="dev")
    p.add_argument("--backend", choices=["baseline", "nvidia"], required=True)
    p.add_argument("--policy", type=int, choices=[1, 2], default=2)
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = p.parse_args()
    evaluate(args.split, args.backend, args.out, args.policy, args.workers)
