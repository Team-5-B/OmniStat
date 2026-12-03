-- Sprint 4, Task 8.2: link inventory items to sales products.
--
-- Most items are matched automatically by normalized product name at read
-- time, so nothing is stored for them. This table only holds an owner's
-- manual override, for names that are ambiguous or differ between inventory
-- and the POS export. Additive and safe to re-run.
--
-- Sales products have no table of their own; they are identified by
-- (product_name, category) in the business's sales_line_items. The API
-- validates an override against that business's own sales data before
-- saving it.

-- Same index as migration 005; repeated so this file is self-contained.
CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_items_id_business
    ON inventory_items (id, business_id);

CREATE TABLE IF NOT EXISTS inventory_sales_links (
    inventory_item_id UUID PRIMARY KEY,
    business_id       UUID NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    product_name      VARCHAR(255) NOT NULL,
    category          VARCHAR(255) NOT NULL,
    linked_by         UUID NOT NULL REFERENCES users(id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- The link and its item must belong to the same business.
    CONSTRAINT fk_sales_links_item_same_business
        FOREIGN KEY (inventory_item_id, business_id)
        REFERENCES inventory_items (id, business_id) ON DELETE CASCADE,
    CONSTRAINT chk_sales_links_product_not_blank
        CHECK (btrim(product_name) <> ''),
    CONSTRAINT chk_sales_links_category_not_blank
        CHECK (btrim(category) <> '')
);

CREATE INDEX IF NOT EXISTS idx_sales_links_business
    ON inventory_sales_links (business_id);
