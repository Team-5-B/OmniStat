-- Nicholas - Sprint 3, Task 5.1: inventory categories, reorder points, and a count change log.
-- ADDITIVE migration. Does NOT reset existing tables or data.
-- Run once per database: psql -U postgres -d omnistat -f migrations/005_inventory.sql
BEGIN;

-- New item details. Default reorder point is 5 until the team picks a different default.
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS category VARCHAR(100);
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS reorder_point INTEGER NOT NULL DEFAULT 5;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

-- Stock and reorder points can never go below zero.
ALTER TABLE inventory_items DROP CONSTRAINT IF EXISTS inventory_stock_not_negative;
ALTER TABLE inventory_items ADD CONSTRAINT inventory_stock_not_negative CHECK (current_stock >= 0);
ALTER TABLE inventory_items DROP CONSTRAINT IF EXISTS inventory_reorder_not_negative;
ALTER TABLE inventory_items ADD CONSTRAINT inventory_reorder_not_negative CHECK (reorder_point >= 0);

-- One item name per business (case doesn't matter), and fast lookups by business.
CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_business_name
    ON inventory_items (business_id, LOWER(item_name));

-- Every count change is logged: who changed it, by how much, and the new total (used by 6.2).
CREATE TABLE IF NOT EXISTS inventory_adjustments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id UUID NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    item_id UUID NOT NULL REFERENCES inventory_items(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    change INTEGER NOT NULL CHECK (change <> 0),
    stock_after INTEGER NOT NULL CHECK (stock_after >= 0),
    reason VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_inventory_adjustments_business_time
    ON inventory_adjustments (business_id, created_at DESC);

COMMIT;