"""Transactional comparison on generated history; index changes always roll back."""

from app.store import ROOT, connect

queries = {
    "recent orders": "SELECT id FROM orders WHERE customer_id=-4321 ORDER BY placed DESC,id DESC LIMIT 3",
    "order primary key": "SELECT * FROM orders WHERE id=-95000",
    "shipment by order": "SELECT * FROM shipments WHERE order_id=-95000",
    "items by order": "SELECT * FROM order_items WHERE order_id=-95000",
}


def main():
    output = []
    with connect() as db, db.transaction(force_rollback=True):
        for table in ("orders", "shipments", "order_items"):
            db.execute(f"ANALYZE {table}")
        size = db.execute("SELECT count(*) AS n FROM orders WHERE id<0").fetchone()["n"]
        if size != 200000:
            raise ValueError("Generate the full history before capturing plans")
        output.append(f"Generated order rows: {size}\n")
        db.execute("DROP INDEX IF EXISTS recent_orders,items_by_order")
        for stage in ("Before secondary indexes", "After secondary indexes"):
            if stage.startswith("After"):
                db.execute((ROOT / "db/indexes.sql").read_text())
            for name, query in queries.items():
                output.extend([stage + " / " + name, query])
                output.extend(
                    r["QUERY PLAN"]
                    for r in db.execute("EXPLAIN (ANALYZE, BUFFERS) " + query)
                )
                output.append("")
    print("\n".join(output))


if __name__ == "__main__":
    main()
