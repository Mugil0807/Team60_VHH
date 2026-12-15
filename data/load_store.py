"""Bulk-load the generated CSVs into Postgres with COPY (owner: Person 1).

    python -m data.load_store            # refuses if the store already has customers
    python -m data.load_store --reset    # wipe store data first, then load

Why COPY: it streams the whole file to the server in one command instead of one
INSERT round trip per row, so 200k orders load in seconds.
All tables load in ONE transaction: either everything is loaded or nothing is.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from app.db import database_url

OUT_DIR = Path(__file__).resolve().parent / "out"

# (table, csv file, columns). Parents first, so foreign keys are satisfied.
# refunds omits refund_id on purpose: BIGSERIAL assigns it.
TABLES = [
    ("customers", ["customer_id", "name", "email", "tier", "region", "created_at"]),
    ("orders", ["order_id", "customer_id", "created_at", "total_paid"]),
    ("order_items", ["order_item_id", "order_id", "sku", "name", "category", "unit_price", "qty",
                     "is_opened", "in_stock", "refunded_amount"]),
    ("shipments", ["shipment_id", "order_id", "status", "address", "promised_by", "dispatched_at", "delivered_at"]),
    ("refunds", ["order_item_id", "amount", "status", "rule_ids", "reason", "action", "conversation_id",
                 "idempotency_key", "created_at"]),
]
COUNT_TABLES = [t for t, _ in TABLES] + ["replacements", "escalations", "conversations", "agent_actions"]


def copy_csv(conn: psycopg.Connection, table: str, columns: list[str], path: Path) -> None:
    # Table and column names are fixed constants above, but are still quoted as identifiers.
    stmt = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv, HEADER true)").format(
        sql.Identifier(table), sql.SQL(", ").join(sql.Identifier(c) for c in columns))
    with conn.cursor() as cur, cur.copy(stmt) as copy, path.open("rb") as f:
        while chunk := f.read(1 << 20):  # 1 MiB at a time keeps memory flat
            copy.write(chunk)


def row_counts(conn: psycopg.Connection) -> dict[str, int]:
    return {t: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0]
            for t in COUNT_TABLES}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=OUT_DIR)
    ap.add_argument("--reset", action="store_true", help="TRUNCATE the store tables before loading")
    args = ap.parse_args()

    missing = [t for t, _ in TABLES if not (args.dir / f"{t}.csv").exists()]
    if missing:
        sys.exit(f"missing CSVs for {missing} in {args.dir}; run python -m data.generate_store first")

    with psycopg.connect(database_url()) as conn:  # leaving the block commits; an exception rolls back
        existing = conn.execute("SELECT count(*) FROM customers").fetchone()[0]
        if existing and not args.reset:
            sys.exit(f"customers already has {existing} rows; use --reset to wipe and reload")
        if args.reset:
            # CASCADE also empties every table that references customers (orders, items, refunds, ...)
            conn.execute("TRUNCATE customers RESTART IDENTITY CASCADE")
        for table, columns in TABLES:
            copy_csv(conn, table, columns, args.dir / f"{table}.csv")
            print(f"loaded {table}")

    # ANALYZE refreshes the planner's statistics; without it the first EXPLAINs would be misleading.
    with psycopg.connect(database_url(), autocommit=True) as conn:
        conn.execute("ANALYZE")
        print("\nrow counts:")
        for table, n in row_counts(conn).items():
            print(f"  {table:<14} {n:>9,}")


if __name__ == "__main__":
    main()
