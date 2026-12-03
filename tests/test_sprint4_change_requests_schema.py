"""Task 7.1: static checks on the inventory_change_requests migration.

These run without a database. tests/test_sprint4_postgres_integration.py
exercises the same constraints against a real PostgreSQL server.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "migrations/005_inventory_change_requests.sql").read_text()


def code_only(sql: str) -> str:
    """SQL with -- comments removed, whitespace collapsed."""
    return " ".join(re.sub(r"--[^\n]*", "", sql).split())


CODE = code_only(SQL)


def table_body() -> str:
    match = re.search(r"CREATE TABLE IF NOT EXISTS inventory_change_requests \((.*)\);", CODE)
    assert match, "inventory_change_requests must be created with IF NOT EXISTS"
    return match.group(1).split(");", 1)[0]


def test_required_columns_and_types():
    body = table_body()
    for column in (
        "id UUID PRIMARY KEY",
        "business_id UUID NOT NULL REFERENCES businesses(id)",
        "inventory_item_id UUID NOT NULL",
        "quantity_change INTEGER NOT NULL",
        "requested_by UUID NOT NULL REFERENCES users(id)",
        "status VARCHAR(16) NOT NULL DEFAULT 'pending'",
        "reviewed_by UUID REFERENCES users(id)",
        "created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP",
        "reviewed_at TIMESTAMPTZ",
    ):
        assert column in body, column


def test_item_reference_is_business_scoped():
    assert "FOREIGN KEY (inventory_item_id, business_id) REFERENCES inventory_items (id, business_id)" in CODE
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_items_id_business ON inventory_items (id, business_id)" in CODE


def test_status_and_review_constraints():
    assert "CHECK (quantity_change <> 0)" in CODE
    assert "CHECK (status IN ('pending', 'approved', 'rejected'))" in CODE
    assert "status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL" in CODE
    assert "reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL" in CODE
    assert "CHECK (reviewed_at IS NULL OR reviewed_at >= created_at)" in CODE


def test_indexes_for_review_queue_and_history():
    assert re.search(
        r"CREATE INDEX IF NOT EXISTS idx_change_requests_pending ON inventory_change_requests "
        r"\(business_id, created_at\) WHERE status = 'pending'", CODE)
    assert "idx_change_requests_item ON inventory_change_requests (inventory_item_id, created_at DESC)" in CODE
    assert "idx_change_requests_requester" in CODE


def test_migration_is_additive_only():
    # Every statement creates something new; nothing alters, updates or removes.
    statements = [s.strip() for s in CODE.split(";") if s.strip()]
    assert statements
    for statement in statements:
        assert re.match(r"CREATE (UNIQUE )?(TABLE|INDEX) IF NOT EXISTS ", statement), statement[:60]
    assert "DROP " not in CODE.upper() and "TRUNCATE" not in CODE.upper()


def test_scope_is_schema_only():
    # Workflow, supplier fields and audit tables belong to other Sprint 4 tasks.
    for other_task in ("lead_time_days", "pack_size", "deleted_at", "inventory_adjustments"):
        assert other_task not in CODE
