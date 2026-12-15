"""Tamper check for the sealed set.

`seal` records the sha256 of a sealed file in scenarios/sealed/MANIFEST.json
once; it refuses to change an existing entry. A labelling fix goes into a new
file (sealed_v1_fix.jsonl) with its own entry, so both numbers can be reported.
The runner calls `verify` before every sealed run.

    python -m eval.sealed_guard seal   scenarios/sealed/sealed_v1.jsonl
    python -m eval.sealed_guard verify scenarios/sealed/sealed_v1.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from eval.scenarios import load_scenarios


class SealedFileError(Exception):
    pass


def manifest_path_for(path: Path) -> Path:
    return path.parent / "MANIFEST.json"


def file_sha256(path: Path) -> str:
    # Line endings are normalised so a Windows checkout (autocrlf) hashes the same as Linux.
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _read_manifest(manifest: Path) -> dict:
    if not manifest.is_file():
        return {"files": {}}
    return json.loads(manifest.read_text(encoding="utf-8"))


def seal(path: str | Path, extra_rule_ids: tuple[str, ...] = ()) -> dict:
    path = Path(path)
    result = load_scenarios(path, "sealed", extra_rule_ids)
    if not result.ok:
        details = "\n".join(str(i) for i in result.errors)
        raise SealedFileError(f"refusing to seal {path.name}: it has validation errors\n{details}")

    manifest = manifest_path_for(path)
    data = _read_manifest(manifest)
    digest = file_sha256(path)
    existing = data["files"].get(path.name)
    if existing:
        if existing["sha256"] == digest:
            return existing
        raise SealedFileError(
            f"{path.name} is already sealed with a different hash; sealed files are never edited. "
            f"Put corrections in a new file such as {path.stem}_fix.jsonl."
        )

    entry = {
        "sha256": digest,
        "scenarios": len(result.scenarios),
        "sealed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data["files"][path.name] = entry
    manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return entry


def verify(path: str | Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise SealedFileError(f"sealed file not found: {path}")
    data = _read_manifest(manifest_path_for(path))
    entry = data["files"].get(path.name)
    if entry is None:
        raise SealedFileError(f"{path.name} has no entry in {manifest_path_for(path)}; run `seal` first")
    digest = file_sha256(path)
    if digest != entry["sha256"]:
        raise SealedFileError(
            f"{path.name} changed after sealing (expected {entry['sha256'][:12]}, got {digest[:12]})"
        )
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Seal or verify a sealed scenario file.")
    ap.add_argument("command", choices=["seal", "verify"])
    ap.add_argument("path", type=Path)
    ap.add_argument("--extra-rule-ids", default="")
    args = ap.parse_args(argv)
    try:
        if args.command == "seal":
            extra = tuple(r.strip() for r in args.extra_rule_ids.split(",") if r.strip())
            entry = seal(args.path, extra)
            print(f"sealed {args.path.name}: {entry['scenarios']} scenarios, sha256 {entry['sha256']}")
        else:
            entry = verify(args.path)
            print(f"OK {args.path.name}: sha256 {entry['sha256']}")
    except SealedFileError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
