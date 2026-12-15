"""Seeded, stratified split of the scenario pool into sealed and dev sets.

    python -m scenarios.split --pool scenarios/pool/pool_v1.jsonl --seed 7 --sealed 60

Every pool scenario is grouped by its first coverage tag; each group is
shuffled with the seed and split in the same proportion (largest remainder),
so both sets keep the coverage mix. Scenarios are renumbered S-SEAL-nnn /
S-DEV-nnn; scenarios/split_manifest.json records the mapping, seed and file
hashes. The script refuses to overwrite an existing sealed file.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from eval.models import COVERAGE_TAGS
from eval.scenarios import REPO_ROOT, SET_PATHS, check_no_leakage, load_scenarios
from eval.sealed_guard import file_sha256

MANIFEST = REPO_ROOT / "scenarios" / "split_manifest.json"


class SplitError(Exception):
    pass


def primary_tag(tags: list[str]) -> str:
    return next(t for t in tags if t in COVERAGE_TAGS)


def allocate(group_sizes: dict[str, int], sealed_total: int) -> dict[str, int]:
    """Largest-remainder allocation of sealed_total across groups, proportional to size."""
    n = sum(group_sizes.values())
    quotas = {g: Fraction(size * sealed_total, n) for g, size in group_sizes.items()}
    alloc = {g: int(q) for g, q in quotas.items()}
    left = sealed_total - sum(alloc.values())
    for g in sorted(quotas, key=lambda g: (-(quotas[g] - alloc[g]), g))[:left]:
        alloc[g] += 1
    return alloc


def split(pool: list[dict], seed: int, sealed_total: int) -> tuple[list[dict], list[dict], dict[str, str]]:
    if not 0 < sealed_total < len(pool):
        raise SplitError(f"cannot take {sealed_total} sealed scenarios from a pool of {len(pool)}")
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in pool:
        groups[primary_tag(row["tags"])].append(row)
    rng = random.Random(seed)
    alloc = allocate({g: len(rows) for g, rows in groups.items()}, sealed_total)

    sealed, dev = [], []
    for g in sorted(groups):
        rows = sorted(groups[g], key=lambda r: r["id"])
        rng.shuffle(rows)
        sealed += rows[: alloc[g]]
        dev += rows[alloc[g]:]

    mapping: dict[str, str] = {}
    out_sealed, out_dev = [], []
    for prefix, rows, out in (("S-SEAL", sealed, out_sealed), ("S-DEV", dev, out_dev)):
        for i, row in enumerate(sorted(rows, key=lambda r: r["id"]), start=1):
            new_id = f"{prefix}-{i:03d}"
            mapping[row["id"]] = new_id
            out.append({**row, "id": new_id})
    return out_sealed, out_dev, mapping


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def run(pool_path: Path, seed: int, sealed_total: int, sealed_path: Path, dev_path: Path,
        manifest_path: Path, extra_rule_ids: tuple[str, ...] = ()) -> dict:
    if sealed_path.exists():
        raise SplitError(f"{sealed_path} already exists; the sealed set is never regenerated")
    loaded = load_scenarios(pool_path, None, extra_rule_ids)
    if not loaded.ok:
        raise SplitError("pool has validation errors:\n" + "\n".join(str(i) for i in loaded.errors))
    raw = [json.loads(line) for line in pool_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    sealed, dev, mapping = split(raw, seed, sealed_total)
    _write_jsonl(sealed_path, sealed)
    _write_jsonl(dev_path, dev)

    leaks = check_no_leakage(load_scenarios(dev_path).scenarios, load_scenarios(sealed_path).scenarios)
    if leaks:
        raise SplitError("leakage between sets:\n" + "\n".join(str(i) for i in leaks))

    manifest = {
        "pool": pool_path.name,
        "pool_sha256": file_sha256(pool_path),
        "seed": seed,
        "sealed": {"file": sealed_path.name, "count": len(sealed), "sha256": file_sha256(sealed_path)},
        "dev": {"file": dev_path.name, "count": len(dev), "sha256": file_sha256(dev_path)},
        "id_map": mapping,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Split the scenario pool into sealed and dev sets.")
    ap.add_argument("--pool", type=Path, default=REPO_ROOT / "scenarios" / "pool" / "pool_v1.jsonl")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--sealed", type=int, default=90, help="number of sealed scenarios (90 keeps >=3 per tag)")
    ap.add_argument("--extra-rule-ids", default="")
    args = ap.parse_args(argv)
    extra = tuple(r.strip() for r in args.extra_rule_ids.split(",") if r.strip())
    try:
        m = run(args.pool, args.seed, args.sealed, SET_PATHS["sealed"], SET_PATHS["dev"], MANIFEST, extra)
    except SplitError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"sealed: {m['sealed']['count']} -> {m['sealed']['file']} (sha256 {m['sealed']['sha256']})")
    print(f"dev:    {m['dev']['count']} -> {m['dev']['file']}")
    print("next: python -m eval.sealed_guard seal scenarios/sealed/sealed_v1.jsonl, then commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
