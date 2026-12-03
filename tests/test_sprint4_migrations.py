"""Task 9.2: migration files and the checksummed migration runner (no DB needed)."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import importlib.util
import os
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_runner():
    spec = importlib.util.spec_from_file_location("migrate_sprint4", ROOT / "scripts/migrate_sprint4.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = load_runner()


# --- migration files ---------------------------------------------------------

def test_manifest_order_and_files():
    assert [name for name, _, _ in runner.manifest()] == [
        "migrations/000_bootstrap_existing_schema.sql",
        "migrations/003_siddartha_sprint2.sql",
        "migrations/004_sales_integrity_indexes.sql",
        "migrations/005_inventory_change_requests.sql",
        "migrations/006_inventory_sales_links.sql",
    ]


def test_checksums_are_sha256_of_file_bytes():
    for name, digest, _ in runner.manifest():
        assert digest == hashlib.sha256((ROOT / name).read_bytes()).hexdigest()


def test_every_create_in_runner_migrations_is_idempotent():
    for name, _, sql in runner.manifest():
        code = re.sub(r"--[^\n]*", "", sql)
        for create in re.findall(r"CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\s+(\w+(?:\s+\w+){0,2})", code, re.I):
            assert create.upper().startswith("IF NOT EXISTS"), f"{name}: CREATE {create}"


def table_defs(sql):
    """{table: normalized column/constraint lines} for every CREATE TABLE."""
    out = {}
    for m in re.finditer(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)\s*\((.*?)\n\);", sql, re.S):
        lines = [l.strip().rstrip(",") for l in m.group(2).splitlines() if l.strip()]
        out[m.group(1)] = [re.sub(r"\s+", "", l) for l in lines]
    return out


def test_bootstrap_matches_initial_schema_without_drops():
    initial = table_defs((ROOT / "initialschema.sql").read_text())
    bootstrap_sql = (ROOT / "migrations/000_bootstrap_existing_schema.sql").read_text()
    assert table_defs(bootstrap_sql) == initial
    code = re.sub(r"--[^\n]*", "", bootstrap_sql).upper()
    assert "DROP" not in code and "TRUNCATE" not in code


# --- destructive SQL guard ---------------------------------------------------

@pytest.mark.parametrize("sql", [
    "DROP TABLE businesses;",
    "drop table if exists users cascade;",
    "DROP SCHEMA public CASCADE;",
    "DROP DATABASE omnistat;",
    "TRUNCATE sales_line_items;",
])
def test_destructive_statements_are_refused(sql):
    with pytest.raises(ValueError):
        runner.prepare_sql(sql)


def test_comments_mentioning_drop_are_allowed_and_transactions_stripped():
    sql = runner.prepare_sql("-- never DROP TABLE here\nBEGIN;\nCREATE TABLE IF NOT EXISTS t (id INT);\nCOMMIT;\n")
    assert "CREATE TABLE" in sql
    assert not re.search(r"(?im)^\s*(BEGIN|COMMIT)\s*;", sql)


# --- runner behaviour with a fake connection ---------------------------------

class FakeDB:
    def __init__(self, ledger=None, has_ledger=True, fail_on=None):
        self.ledger = dict(ledger or {})
        self.has_ledger = has_ledger
        self.fail_on = fail_on
        self.executed = []
        self.locked = False
        self.autocommit = False

    # connection protocol
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        pass

    @contextmanager
    def transaction(self):
        snapshot = dict(self.ledger)
        try:
            yield
        except Exception:
            self.ledger = snapshot
            raise

    def cursor(self):
        return FakeCursor(self)


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        q = " ".join(sql.split())
        self.db.executed.append(q)
        if "pg_advisory_lock" in q:
            self.db.locked = True
        elif "pg_advisory_unlock" in q:
            self.db.locked = False
        elif q.startswith("CREATE TABLE IF NOT EXISTS schema_migrations"):
            self.db.has_ledger = True
        elif q.startswith("SELECT to_regclass"):
            self.result = [("schema_migrations" if self.db.has_ledger else None,)]
        elif q.startswith("SELECT filename, sha256 FROM schema_migrations"):
            self.result = list(self.db.ledger.items())
        elif q.startswith("INSERT INTO schema_migrations"):
            self.db.ledger[params[0]] = params[1]
        elif self.db.fail_on and self.db.fail_on in q:
            raise RuntimeError("simulated SQL failure")

    def fetchone(self):
        return self.result[0]

    def fetchall(self):
        return self.result


def use_db(monkeypatch, db):
    import backend.database
    monkeypatch.setattr(backend.database, "get_connection", lambda: db)


def test_script_runs_from_repo_root_as_documented():
    # Regression: "python scripts/migrate_sprint4.py" must be able to import the
    # backend package. Point it at a closed port so it fails at connect time.
    env = {**os.environ, "DATABASE_URL": "postgresql://nobody@127.0.0.1:1/none?connect_timeout=2"}
    result = subprocess.run([sys.executable, "scripts/migrate_sprint4.py", "--check"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert "No module named" not in result.stderr
    assert "Migration failed" in result.stderr


def test_dry_run_never_connects(monkeypatch, capsys):
    import backend.database

    def refuse():
        raise AssertionError("dry run must not open a database connection")

    monkeypatch.setattr(backend.database, "get_connection", refuse)
    assert runner.migrate() == 0
    assert "DRY RUN" in capsys.readouterr().out


def test_apply_runs_pending_files_once_and_records_them(monkeypatch):
    db = FakeDB(has_ledger=False)
    use_db(monkeypatch, db)
    assert runner.migrate(apply=True) == 0
    expected = {name: digest for name, digest, _ in runner.manifest()}
    assert db.ledger == expected
    assert db.locked is False

    db.executed.clear()
    assert runner.migrate(apply=True) == 0
    assert not any(q.startswith("INSERT INTO schema_migrations") for q in db.executed)


def test_edited_migration_after_apply_is_rejected(monkeypatch):
    first = runner.manifest()[0][0]
    db = FakeDB(ledger={first: "0" * 64})
    use_db(monkeypatch, db)
    with pytest.raises(RuntimeError, match="changed after application"):
        runner.migrate(apply=True)
    assert db.locked is False


def test_failed_migration_is_not_recorded_and_lock_released(monkeypatch):
    db = FakeDB(fail_on="inventory_sales_links")
    use_db(monkeypatch, db)
    with pytest.raises(RuntimeError, match="simulated"):
        runner.migrate(apply=True)
    assert "migrations/006_inventory_sales_links.sql" not in db.ledger
    assert "migrations/005_inventory_change_requests.sql" in db.ledger
    assert db.locked is False


def test_check_mode_reports_pending_and_missing_ledger(monkeypatch):
    use_db(monkeypatch, FakeDB(has_ledger=False))
    assert runner.migrate(check=True) == 1

    use_db(monkeypatch, FakeDB(ledger={runner.manifest()[0][0]: runner.manifest()[0][1]}))
    assert runner.migrate(check=True) == 1

    complete = {name: digest for name, digest, _ in runner.manifest()}
    db = FakeDB(ledger=complete)
    use_db(monkeypatch, db)
    assert runner.migrate(check=True) == 0
    assert not any(q.startswith(("CREATE", "INSERT")) for q in db.executed)
