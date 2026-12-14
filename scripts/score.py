"""Score committed prediction triples without PostgreSQL or a provider key."""

import argparse
import csv
import json
from pathlib import Path


def score(labels_path, predictions_path):
    cases = [
        json.loads(row) for row in labels_path.read_text(encoding="utf-8").splitlines()
    ]
    with predictions_path.open(encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp))
    lookup = {r["scenario_id"]: r for r in rows}
    if len(rows) != len(lookup) or set(lookup) != {c["id"] for c in cases}:
        raise ValueError("Predictions must cover each scenario exactly once")
    matched = 0
    for case in cases:
        r = lookup[case["id"]]
        if r["escalated"].lower() not in ("true", "false"):
            raise ValueError("Invalid escalation value")
        triple = dict(
            action=r["action"],
            amount_paise=int(r["amount_paise"]),
            escalated=r["escalated"].lower() == "true",
        )
        matched += triple == case["expected"]
    return {"exact_matches": matched, "total": len(rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("labels", type=Path)
    parser.add_argument("predictions", type=Path)
    args = parser.parse_args()
    print(json.dumps(score(args.labels, args.predictions)))
