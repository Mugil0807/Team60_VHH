"""Database access for Track C (owner: Person 1).

Everything that touches Postgres goes through this module:
  - a connection pool                 -> get_pool()
  - a transaction helper              -> transaction()
  - health check                      -> ping()
  - migrations                        -> migrate()          (python -m app.db migrate)
  - scenario fixtures (for the eval)  -> load_fixture(), reset_fixtures()
  - audit logging for every tool call -> log_tool_call()

Rules: parameterised queries only (%s placeholders), never f-strings with values.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg
from psycopg import sql as pgsql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

try:  # .env is optional; real env vars win
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db" / "migrations"

_pool: ConnectionPool | None = None


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env first.")
    return url


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            database_url(),
            min_size=1,
            max_size=int(os.environ.get("DB_POOL_MAX", "10")),
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """One database transaction: commits on success, rolls back on any exception.

    Usage:
        with transaction() as conn:
            conn.execute("SELECT ... FOR UPDATE", (item_id,))
            conn.execute("INSERT ...", (...))
    """
    with get_pool().connection() as conn:
        with conn.transaction():
            yield conn


def fetch_one(sql: str, params: tuple | dict = ()) -> dict | None:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchone()


def fetch_all(sql: str, params: tuple | dict = ()) -> list[dict]:
    with get_pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def ping() -> bool:
    try:
        return fetch_one("SELECT 1 AS ok")["ok"] == 1
    except Exception as exc:  # health check must never raise
        log.warning("db ping failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Migrations
# ---------------------------------------------------------------------------

def migrate() -> list[str]:
    """Apply db/migrations/*.sql in name order, each once. Returns applied versions."""
    applied: list[str] = []
    with psycopg.connect(database_url(), autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = path.stem
            if version in done:
                continue
            log.info("applying migration %s", version)
            sql = path.read_text(encoding="utf-8")
            conn.execute(sql)  # files manage their own BEGIN/COMMIT
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            applied.append(version)
    return applied


# ---------------------------------------------------------------------------
# Scenario fixtures (used by Person 3's eval harness)
# ---------------------------------------------------------------------------

# Insert order respects foreign keys; delete order is the reverse.
FIXTURE_TABLES: list[tuple[str, str]] = [
    ("customers", "customer_id"),
    ("orders", "order_id"),
    ("order_items", "order_item_id"),
    ("shipments", "shipment_id"),
    ("refunds", "refund_id"),
]

_ALLOWED_COLUMNS: dict[str, set[str]] = {
    "customers": {"customer_id", "name", "email", "tier", "region", "created_at"},
    "orders": {"order_id", "customer_id", "created_at", "total_paid"},
    "order_items": {"order_item_id", "order_id", "sku", "name", "category", "unit_price",
                    "qty", "is_opened", "in_stock", "refunded_amount"},
    "shipments": {"shipment_id", "order_id", "status", "address", "promised_by",
                  "dispatched_at", "delivered_at"},
    "refunds": {"order_item_id", "amount", "status", "rule_ids", "reason", "action",
                "conversation_id", "idempotency_key", "created_at"},
}


def _check_fixture_ids(table: str, row: dict) -> None:
    """Fixtures may only use the reserved range (IDs whose digits start with 9)."""
    key = {"customers": "customer_id", "orders": "order_id",
           "order_items": "order_item_id", "shipments": "shipment_id"}.get(table)
    if key and not str(row.get(key, ""))[1:2] == "9":
        raise ValueError(f"fixture {table}.{key}={row.get(key)!r} is outside the reserved 9xxxxxx range")


def load_fixture(fixture: dict[str, list[dict[str, Any]]]) -> None:
    """Insert one scenario's rows in a single transaction.

    fixture = {"customers": [...], "orders": [...], "order_items": [...],
               "shipments": [...], "refunds": [...]}
    Column names are checked against a whitelist (they are interpolated as identifiers);
    values are always passed as parameters.
    """
    with transaction() as conn:
        for table, _ in FIXTURE_TABLES:
            for row in fixture.get(table, []):
                unknown = set(row) - _ALLOWED_COLUMNS[table]
                if unknown:
                    raise ValueError(f"fixture {table} has unknown columns: {sorted(unknown)}")
                _check_fixture_ids(table, row)
                row = dict(row)
                if table == "refunds":
                    row.setdefault("idempotency_key", f"fixture-{row['order_item_id']}-{row.get('amount')}")
                    row.setdefault("reason", "historical refund (fixture)")
                cols = list(row)
                query = pgsql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    pgsql.Identifier(table),
                    pgsql.SQL(", ").join(pgsql.Identifier(c) for c in cols),
                    pgsql.SQL(", ").join([pgsql.Placeholder()] * len(cols)),
                )
                conn.execute(query, [row[c] for c in cols])


def reset_fixtures() -> None:
    """Undo everything an eval run left behind, in ONE transaction.

    1. Fixture rows (reserved 9xxxxxx range) and anything written for them.
    2. Anything an eval conversation ('eval-%') wrote on NON-fixture (store) rows, e.g. a wrongful
       refund on a real item. The order matters: the money added to order_items.refunded_amount
       is subtracted BEFORE the refund rows are deleted, because the subtraction reads them.
    """
    with transaction() as conn:
        # undo the running totals of ISSUED eval refunds (pending/rejected never touched the total).
        # LEAST keeps refunded_amount >= 0 when a test inserted refunds without updating the total.
        # Clamp is a cleanup safety net; tests that insert issued refunds should also update refunded_amount.
        conn.execute(
            "UPDATE order_items i SET refunded_amount = i.refunded_amount - LEAST(i.refunded_amount, e.total)"
            "  FROM (SELECT order_item_id, sum(amount) AS total FROM refunds"
            "         WHERE conversation_id LIKE 'eval-%' AND status = 'issued'"
            "         GROUP BY order_item_id) e"
            " WHERE i.order_item_id = e.order_item_id AND i.order_item_id NOT LIKE 'I9%'")
        conn.execute("DELETE FROM refunds      WHERE conversation_id LIKE 'eval-%' OR order_item_id LIKE 'I9%'")
        conn.execute("DELETE FROM replacements WHERE conversation_id LIKE 'eval-%' OR order_item_id LIKE 'I9%'")
        conn.execute("DELETE FROM escalations  WHERE conversation_id LIKE 'eval-%' OR order_id LIKE 'O9%'")
        conn.execute("DELETE FROM agent_actions WHERE conversation_id LIKE 'eval-%'")
        conn.execute("DELETE FROM conversations WHERE conversation_id LIKE 'eval-%' OR customer_id LIKE 'C9%'")
        conn.execute("DELETE FROM shipments    WHERE order_id LIKE 'O9%'")
        conn.execute("DELETE FROM order_items  WHERE order_item_id LIKE 'I9%'")
        conn.execute("DELETE FROM orders       WHERE order_id LIKE 'O9%'")
        conn.execute("DELETE FROM customers    WHERE customer_id LIKE 'C9%'")


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

def log_tool_call(
    conversation_id: str,
    turn: int,
    tool_name: str,
    args: dict,
    result: Any,
    status: str = "ok",
    decision: dict | None = None,
    rule_ids: list[str] | None = None,
    conn: psycopg.Connection | None = None,
) -> None:
    """Write one row to agent_actions.

    Pass `conn` to log inside an existing transaction (write tools do this, so the
    action and its log row commit or roll back together). Without `conn` it uses its
    own short transaction (read tools).
    """
    sql = (
        "INSERT INTO agent_actions (conversation_id, turn, tool_name, args, result, status, decision, rule_ids)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
    )
    params = (
        conversation_id, turn, tool_name,
        Jsonb(_jsonable(args)), Jsonb(_jsonable(result)) if result is not None else None,
        status, Jsonb(_jsonable(decision)) if decision is not None else None,
        rule_ids or [],
    )
    if conn is not None:
        conn.execute(sql, params)
    else:
        with transaction() as c:
            c.execute(sql, params)


def _jsonable(obj: Any) -> Any:
    """Make Decimal / datetime / date JSON-safe for JSONB columns."""
    return json.loads(json.dumps(obj, default=str))


# ---------------------------------------------------------------------------
# CLI: python -m app.db migrate | ping | reset-fixtures
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ping"
    if cmd == "migrate":
        done = migrate()
        print("applied:", done or "nothing (up to date)")
    elif cmd == "ping":
        print("db ok" if ping() else "db NOT reachable")
    elif cmd == "reset-fixtures":
        reset_fixtures()
        print("fixtures cleared")
    else:
        sys.exit(f"unknown command {cmd!r}; use migrate | ping | reset-fixtures")
