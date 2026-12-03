"""Tasks 7.1, 8.2, 9.2 against a real PostgreSQL server.

Skipped unless OMNISTAT_TEST_DATABASE_URL points at a disposable database.
Each run works inside its own randomly named schema and removes only that
schema afterwards; nothing in public or any other schema is touched.

    OMNISTAT_TEST_DATABASE_URL=postgresql://localhost/omnistat_test \
        python -m pytest -q tests/test_sprint4_postgres_integration.py
"""
from pathlib import Path
import importlib.util
import os
import uuid

import pytest

DB_URL = os.getenv("OMNISTAT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="set OMNISTAT_TEST_DATABASE_URL to run PostgreSQL tests")

ROOT = Path(__file__).resolve().parents[1]


def load_runner():
    spec = importlib.util.spec_from_file_location("migrate_sprint4", ROOT / "scripts/migrate_sprint4.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cur():
    import psycopg

    schema = f"sprint4_it_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        with conn.cursor() as c:
            c.execute(f"CREATE SCHEMA {schema}")
            c.execute(f"SET search_path TO {schema}")
            try:
                yield c
            finally:
                c.execute("SET search_path TO public")
                c.execute(f"DROP SCHEMA {schema} CASCADE")  # only the schema this test created


def run_migrations(c, files=None):
    for name, _, sql in load_runner().manifest():
        if files is None or name in files:
            c.execute(sql)


def seed(c):
    ids = {k: str(uuid.uuid4()) for k in ("biz_a", "biz_b", "owner", "employee", "item_a", "item_b", "upload")}
    c.execute("INSERT INTO businesses (id, name) VALUES (%s, 'A'), (%s, 'B')", (ids["biz_a"], ids["biz_b"]))
    c.execute("INSERT INTO users (id, name, email, password_hash) VALUES (%s, 'O', 'o@x.test', 'h'), (%s, 'E', 'e@x.test', 'h')",
              (ids["owner"], ids["employee"]))
    c.execute("INSERT INTO inventory_items (id, business_id, item_name, current_stock) VALUES (%s, %s, 'Tea', 10), (%s, %s, 'Rival', 5)",
              (ids["item_a"], ids["biz_a"], ids["item_b"], ids["biz_b"]))
    return ids


def insert_request(c, ids, **overrides):
    row = {"business_id": ids["biz_a"], "inventory_item_id": ids["item_a"], "quantity_change": -2,
           "requested_by": ids["employee"], "status": "pending", "reviewed_by": None, "reviewed_at": None}
    row.update(overrides)
    c.execute(
        """INSERT INTO inventory_change_requests
           (business_id, inventory_item_id, quantity_change, requested_by, status, reviewed_by, reviewed_at)
           VALUES (%(business_id)s, %(inventory_item_id)s, %(quantity_change)s, %(requested_by)s,
                   %(status)s, %(reviewed_by)s, %(reviewed_at)s) RETURNING id""", row)
    return c.fetchone()[0]


def test_migrations_apply_cleanly_twice(cur):
    run_migrations(cur)
    run_migrations(cur)  # every statement is IF NOT EXISTS
    cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() "
                "AND table_name IN ('inventory_change_requests', 'inventory_sales_links')")
    assert cur.fetchone()[0] == 2


def test_existing_data_is_preserved(cur):
    run_migrations(cur, {"migrations/000_bootstrap_existing_schema.sql",
                         "migrations/003_siddartha_sprint2.sql",
                         "migrations/004_sales_integrity_indexes.sql"})
    ids = seed(cur)
    cur.execute("SELECT id, business_id, item_name, current_stock, unit_price, created_at FROM inventory_items ORDER BY item_name")
    before = cur.fetchall()
    run_migrations(cur)
    cur.execute("SELECT id, business_id, item_name, current_stock, unit_price, created_at FROM inventory_items ORDER BY item_name")
    assert cur.fetchall() == before
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name = 'inventory_items' ORDER BY ordinal_position")
    assert [r[0] for r in cur.fetchall()] == ["id", "business_id", "item_name", "current_stock", "unit_price", "created_at"]
    assert ids


def test_change_request_lifecycle_constraints(cur):
    import psycopg

    run_migrations(cur)
    ids = seed(cur)
    request_id = insert_request(cur, ids)
    cur.execute("UPDATE inventory_change_requests SET status='approved', reviewed_by=%s, reviewed_at=now() WHERE id=%s",
                (ids["owner"], request_id))

    bad_rows = [
        {"quantity_change": 0},                                      # no-op change
        {"status": "done"},                                          # unknown status
        {"status": "approved"},                                      # reviewed without reviewer
        {"reviewed_by": "owner"},                                    # reviewer on a pending request
        {"business_id": ids["biz_b"]},                               # item belongs to another business
        {"requested_by": str(uuid.uuid4())},                         # unknown user
    ]
    for bad in bad_rows:
        bad = {k: ids.get(v, v) if isinstance(v, str) else v for k, v in bad.items()}
        with pytest.raises(psycopg.errors.IntegrityError):
            with cur.connection.transaction():
                insert_request(cur, ids, **bad)


def test_change_requests_follow_item_deletion(cur):
    run_migrations(cur)
    ids = seed(cur)
    insert_request(cur, ids)
    cur.execute("DELETE FROM inventory_items WHERE id = %s", (ids["item_a"],))
    cur.execute("SELECT count(*) FROM inventory_change_requests")
    assert cur.fetchone()[0] == 0


def test_pending_queue_index_exists(cur):
    run_migrations(cur)
    cur.execute("SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND indexname = 'idx_change_requests_pending'")
    assert "WHERE" in cur.fetchone()[0]


def test_sales_link_is_business_scoped(cur):
    import psycopg

    run_migrations(cur)
    ids = seed(cur)
    cur.execute("INSERT INTO inventory_sales_links (inventory_item_id, business_id, product_name, category, linked_by) "
                "VALUES (%s, %s, 'Tea', 'Drinks', %s)", (ids["item_a"], ids["biz_a"], ids["owner"]))
    for item, biz, product in [(ids["item_b"], ids["biz_a"], "Tea"),   # other business's item
                               (ids["item_a"], ids["biz_a"], "Tea"),   # second link for same item
                               (ids["item_b"], ids["biz_b"], "  ")]:   # blank product
        with pytest.raises(psycopg.errors.IntegrityError):
            with cur.connection.transaction():
                cur.execute("INSERT INTO inventory_sales_links (inventory_item_id, business_id, product_name, category, linked_by) "
                            "VALUES (%s, %s, %s, 'Drinks', %s)", (item, biz, product, ids["owner"]))
