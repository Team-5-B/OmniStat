#!/usr/bin/env python3
"""Repeatable additive PostgreSQL migrations for existing or fresh OmniStat DBs.

Default is SAFE DRY RUN. Only --apply executes DDL. Uses an advisory lock,
per-migration transactions and checksums; never runs initialschema.sql.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
# Running "python scripts/migrate_sprint4.py" puts scripts/ on sys.path, not the
# repo root, so make the backend package importable for the database connection.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FILES = (
    "migrations/000_bootstrap_existing_schema.sql",
    "migrations/003_siddartha_sprint2.sql",
    "migrations/004_sales_integrity_indexes.sql",
    "migrations/005_inventory_change_requests.sql",
    "migrations/006_inventory_sales_links.sql",
)


def prepare_sql(text: str) -> str:
    cleaned = re.sub(r"(?im)^\s*(BEGIN|COMMIT)\s*;\s*$", "", text)
    non_comment = re.sub(r"(?m)^\s*--[^\n]*$", "", cleaned)
    if re.search(r"\b(DROP\s+(TABLE|DATABASE|SCHEMA)|TRUNCATE)\b", non_comment, re.IGNORECASE):
        raise ValueError("Destructive migration statement detected; refusing to execute")
    return cleaned


def manifest():
    result = []
    for item in FILES:
        path = ROOT / item
        raw = path.read_bytes()
        result.append((item, hashlib.sha256(raw).hexdigest(), prepare_sql(raw.decode("utf-8"))))
    return result


def migrate(*, apply=False, check=False):
    files = manifest()
    if not apply and not check:
        print("DRY RUN ONLY — no database connection, no changes made")
        for name, checksum, _ in files:
            print(f"  {name}  sha256={checksum[:12]}")
        return 0

    from backend.database import get_connection
    with get_connection() as conn:
        # Session-level lock and explicit transaction blocks for ledger + migration.
        conn.commit()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(hashtext('omnistat_schema_migration_v1'))")
            try:
                if apply:
                    cur.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                        filename TEXT PRIMARY KEY,
                        sha256 CHAR(64) NOT NULL,
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )""")
                else:
                    cur.execute("SELECT to_regclass('public.schema_migrations')")
                    if cur.fetchone()[0] is None:
                        print("FAIL: Migration ledger not found; migrations not applied")
                        return 1
                cur.execute("SELECT filename, sha256 FROM schema_migrations")
                applied = dict(cur.fetchall())
                missing = False
                for name, digest, sql in files:
                    if name in applied:
                        if applied[name] != digest:
                            raise RuntimeError(f"Migration changed after application: {name}")
                        print(f"OK      {name}")
                        continue
                    missing = True
                    print(f"PENDING {name}")
                    if apply:
                        with conn.transaction():
                            cur.execute(sql)
                            cur.execute("INSERT INTO schema_migrations (filename, sha256) VALUES (%s, %s)", (name, digest))
                        print(f"APPLIED {name}")
                if check and missing:
                    return 1
            finally:
                cur.execute("SELECT pg_advisory_unlock(hashtext('omnistat_schema_migration_v1'))")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--apply", action="store_true", help="Apply unapplied migrations to the configured DB")
    flags.add_argument("--check", action="store_true", help="Fail if any migration is missing or has changed")
    options = parser.parse_args()
    if options.apply:
        print("TARGET: database configured via DATABASE_URL or DB_NAME. Back up data and confirm target first.")
    try:
        sys.exit(migrate(apply=options.apply, check=options.check))
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
