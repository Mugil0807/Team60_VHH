import os
import uuid
from datetime import date, timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 15)  # Synthetic store snapshot, independent of host time.


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=6
    )


def migrate(db):
    for name in ("schema.sql", "002_review_queue.sql", "indexes.sql"):
        db.execute((ROOT / "db" / name).read_text(encoding="utf-8"))


def make_session(db, reference, facts):
    customer = db.execute(
        "INSERT INTO customers(tier,region) VALUES (%s,%s) RETURNING id",
        (facts.get("tier", "standard"), facts.get("region", "metro")),
    ).fetchone()["id"]
    for i in range(2 if facts.get("ambiguous") else 1):
        order = db.execute(
            "INSERT INTO orders(customer_id,reference,placed) VALUES (%s,%s,%s) RETURNING id",
            (customer, reference + i, TODAY - timedelta(days=40 + i)),
        ).fetchone()["id"]
        category = facts.get("category", "apparel")
        item = db.execute(
            "INSERT INTO order_items(order_id,name,category,qty,paid) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (
                order,
                {
                    "apparel": "blue shirt",
                    "electronics": "headphones",
                    "perishable": "groceries",
                }[category],
                category,
                facts.get("qty", 1),
                facts.get("paid", 79900),
            ),
        ).fetchone()["id"]
        state = facts.get("state", "delivered")
        delivered = (
            TODAY - timedelta(days=facts.get("age", 2))
            if state == "delivered" and not facts.get("missing")
            else None
        )
        db.execute(
            "INSERT INTO shipments VALUES (%s,%s,%s,%s,%s)",
            (
                order,
                state,
                delivered,
                TODAY - timedelta(days=facts.get("late", 0)),
                "10 Demo Lane",
            ),
        )
        if facts.get("prior"):
            db.execute(
                "INSERT INTO refunds(item_id,amount,units) VALUES (%s,%s,%s)",
                (item, facts["paid"], facts.get("qty", 1)),
            )
    token = uuid.uuid4()
    db.execute(
        "INSERT INTO sessions(token,customer_id) VALUES (%s,%s)", (token, customer)
    )
    return token
