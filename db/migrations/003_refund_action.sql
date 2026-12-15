-- 003_refund_action.sql: refunds record which decision action produced them (team request).
-- REFUND = the whole item price, PARTIAL_REFUND = part of it (for example the R10 late-delivery fee).

BEGIN;

-- DEFAULT 'REFUND' lets the ALTER succeed on a table that already has rows; the backfill below
-- then corrects the partial ones.
ALTER TABLE refunds
    ADD COLUMN action TEXT NOT NULL DEFAULT 'REFUND'
    CONSTRAINT refunds_action_check CHECK (action IN ('REFUND', 'PARTIAL_REFUND'));

-- Backfill the generated history: REFUND when the amount equals what was paid for the item
-- (unit_price * qty), otherwise PARTIAL_REFUND.
UPDATE refunds r
   SET action = CASE WHEN r.amount = i.unit_price * i.qty THEN 'REFUND' ELSE 'PARTIAL_REFUND' END
  FROM order_items i
 WHERE i.order_item_id = r.order_item_id;

COMMIT;
