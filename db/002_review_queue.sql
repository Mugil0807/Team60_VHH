ALTER TABLE escalations ADD COLUMN IF NOT EXISTS review_status text NOT NULL DEFAULT 'open'
 CHECK (review_status IN ('open','closed'));
