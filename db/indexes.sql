CREATE INDEX IF NOT EXISTS recent_orders ON orders(customer_id,placed DESC,id DESC);
CREATE INDEX IF NOT EXISTS items_by_order ON order_items(order_id);
