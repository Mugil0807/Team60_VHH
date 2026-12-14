"""Populate a deterministic 50k-customer snapshot. Negative IDs isolate generated history."""

import argparse
from app.store import connect, migrate


def seed(db, seed_value=60):
    db.execute("SELECT pg_advisory_xact_lock(601215)")
    migrate(db)
    if db.execute("SELECT id FROM orders WHERE id=-200000").fetchone():
        return
    db.execute("""INSERT INTO customers(id,tier,region)
        SELECT -i, CASE WHEN i%7=0 THEN 'gold' ELSE 'standard' END,
        CASE WHEN i%5=0 THEN 'remote' ELSE 'metro' END FROM generate_series(1,50000) i""")
    db.execute(
        """INSERT INTO orders(id,customer_id,reference,placed)
        SELECT -i, -(((i::bigint*32771+%s)%%50000)+1),1000000+i,
        date '2026-12-14'-(i%%365) FROM generate_series(1,200000) i""",
        (seed_value,),
    )
    db.execute("""INSERT INTO order_items(id,order_id,name,category,qty,paid)
        SELECT -(i*2+j),-i,(ARRAY['blue shirt','headphones','groceries'])[1+(i+j)%3],
        (ARRAY['apparel','electronics','perishable'])[1+(i+j)%3],1+i%3,
        10000+(i*31+j)%650000 FROM generate_series(1,200000) i
        CROSS JOIN generate_series(0,1) j WHERE j=0 OR i%4=0""")
    db.execute("""INSERT INTO shipments SELECT id,
        CASE WHEN reference%9=0 THEN 'pending' WHEN reference%7=0 THEN 'shipped' ELSE 'delivered' END,
        CASE WHEN reference%9<>0 AND reference%7<>0 AND reference%101<>0 THEN placed+1 END,
        placed+2,'Synthetic delivery address' FROM orders WHERE id<0""")
    db.execute(
        "INSERT INTO refunds(item_id,amount,units) SELECT id,paid,qty FROM order_items WHERE id<0 AND id%83=0"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--schema-only", action="store_true")
    args = parser.parse_args()
    with connect() as db:
        migrate(db) if args.schema_only else seed(db)
