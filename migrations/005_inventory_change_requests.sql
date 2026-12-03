-- Sprint 4, Task 7.1: inventory change-request table.
--
-- Stores employee-requested stock changes so an owner can review them.
-- This migration only creates the table; the request/approval API is a
-- separate task. Additive and safe to re-run: no existing table or row is
-- modified or removed.

-- inventory_items.id is already the primary key, so this index can never
-- fail on existing data. It lets child tables reference (id, business_id),
-- which guarantees a request always belongs to the same business as its item.
CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_items_id_business
    ON inventory_items (id, business_id);

CREATE TABLE IF NOT EXISTS inventory_change_requests (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_id       UUID NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    inventory_item_id UUID NOT NULL,
    quantity_change   INTEGER NOT NULL,
    reason            TEXT,
    requested_by      UUID NOT NULL REFERENCES users(id),
    status            VARCHAR(16) NOT NULL DEFAULT 'pending',
    reviewed_by       UUID REFERENCES users(id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at       TIMESTAMPTZ,

    CONSTRAINT fk_change_requests_item_same_business
        FOREIGN KEY (inventory_item_id, business_id)
        REFERENCES inventory_items (id, business_id) ON DELETE CASCADE,
    CONSTRAINT chk_change_requests_nonzero_change
        CHECK (quantity_change <> 0),
    CONSTRAINT chk_change_requests_reason_length
        CHECK (reason IS NULL OR char_length(reason) <= 500),
    CONSTRAINT chk_change_requests_status
        CHECK (status IN ('pending', 'approved', 'rejected')),
    -- A pending request has no reviewer; a reviewed one must record who and when.
    CONSTRAINT chk_change_requests_review_consistency
        CHECK (
            (status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL)
            OR (status IN ('approved', 'rejected')
                AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)
        ),
    CONSTRAINT chk_change_requests_review_after_create
        CHECK (reviewed_at IS NULL OR reviewed_at >= created_at)
);

-- Owner review queue: oldest pending requests first, per business.
CREATE INDEX IF NOT EXISTS idx_change_requests_pending
    ON inventory_change_requests (business_id, created_at)
    WHERE status = 'pending';

-- Request history for a single inventory item.
CREATE INDEX IF NOT EXISTS idx_change_requests_item
    ON inventory_change_requests (inventory_item_id, created_at DESC);

-- "My requests" view for the employee who submitted them.
CREATE INDEX IF NOT EXISTS idx_change_requests_requester
    ON inventory_change_requests (business_id, requested_by, created_at DESC);
