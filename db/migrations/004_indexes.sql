-- 004_indexes: indexes justified by EXPLAIN (ANALYZE, BUFFERS); see db/explain/before_*.txt vs after_*.txt
-- Only indexes a real read-tool query uses. Already covered, nothing added: orders PK, shipments UNIQUE(order_id).

-- find_orders: WHERE customer_id = %s ORDER BY created_at DESC LIMIT 10 -> range scan, no sort
CREATE INDEX IF NOT EXISTS idx_orders_customer_created ON orders (customer_id, created_at DESC);

-- get_order items + R11 join: Postgres does not index FK columns automatically
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items (order_id);

-- get_refunds (R9 check on every refund request) + R11 join
CREATE INDEX IF NOT EXISTS idx_refunds_order_item ON refunds (order_item_id);

ANALYZE orders;
ANALYZE order_items;
ANALYZE refunds;
