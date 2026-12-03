"""Nicholas - Sprint 3 tests: inventory (5.2-5.6), inventory history (6.2), and CSV export (6.1)."""
from datetime import date, datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend import inventory, main
from backend.siddartha_sprint2 import current_member

BUSINESS_ID = "22222222-2222-2222-2222-222222222222"
OWNER = {"user_id": "11111111-1111-1111-1111-111111111111", "business_id": BUSINESS_ID, "role": "owner"}
EMPLOYEE = {"user_id": "33333333-3333-3333-3333-333333333333", "business_id": BUSINESS_ID, "role": "employee"}
FLOUR_ID = "aaaaaaaa-0000-0000-0000-000000000001"
SUGAR_ID = "aaaaaaaa-0000-0000-0000-000000000002"
MISSING_ID = "aaaaaaaa-0000-0000-0000-000000000099"


class FakeInventory:
    """pretends to be the inventory_items and inventory_adjustments tables."""

    def __init__(self):
        # row order matches ITEM_COLUMNS: id, item_name, category, current_stock, reorder_point, unit_price
        self.items = {
            FLOUR_ID: [FLOUR_ID, "Flour", "Baking", 40, 10, 3.5],
            SUGAR_ID: [SUGAR_ID, "Sugar", "Baking", 3, 5, 2.25],
        }
        self.history = []
        self.sales = [(date.today(), "=SUM(A1)", "Drinks", 2, 7.5), (date.today(), "Latte", None, 1, 4)]

    def _name_taken(self, name, skip_id=None):
        return any(r[1].lower() == name.lower() and r[0] != skip_id for r in self.items.values())

    def list_items(self, business_id, search, category, low_stock_only):
        rows = list(self.items.values())
        if search:
            rows = [r for r in rows if search.lower() in r[1].lower()]
        if category:
            rows = [r for r in rows if r[2] == category]
        if low_stock_only:
            rows = [r for r in rows if r[3] <= r[4]]
        return [tuple(r) for r in sorted(rows, key=lambda r: r[1].lower())]

    def create_item(self, business_id, user_id, data):
        if self._name_taken(data.item_name):
            raise psycopg.errors.UniqueViolation("duplicate")
        new_id = f"aaaaaaaa-0000-0000-0000-{len(self.items) + 1:012d}"
        self.items[new_id] = [new_id, data.item_name, data.category, data.current_stock,
                              data.reorder_point, data.unit_price]
        return tuple(self.items[new_id])

    def update_item(self, business_id, user_id, item_id, fields):
        row = self.items.get(item_id)
        if row is None:
            return None
        if "item_name" in fields and self._name_taken(fields["item_name"], item_id):
            raise psycopg.errors.UniqueViolation("duplicate")
        before = row[3]
        for column, value in fields.items():
            row[["id", "item_name", "category", "current_stock", "reorder_point", "unit_price"].index(column)] = value
        if row[3] != before:
            self.history.append((row[1], row[3] - before, row[3], "Edited"))
        return tuple(row)

    def delete_item(self, business_id, item_id):
        return self.items.pop(item_id, None) is not None

    def adjust_stock(self, business_id, user_id, item_id, change, reason):
        row = self.items.get(item_id)
        if row is None:
            return None
        if row[3] + change < 0:
            return "too_low"
        row[3] += change
        self.history.append((row[1], change, row[3], reason))
        return tuple(row)

    def history_rows(self, business_id, limit):
        when = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        return [(when, name, change, after, reason, "Nick") for name, change, after, reason in reversed(self.history)][:limit]

    def sales_rows(self, business_id, start_date):
        return self.sales


@pytest.fixture
def fake(monkeypatch):
    db = FakeInventory()
    monkeypatch.setattr(inventory, "_list_items", db.list_items)
    monkeypatch.setattr(inventory, "_create_item", db.create_item)
    monkeypatch.setattr(inventory, "_update_item", db.update_item)
    monkeypatch.setattr(inventory, "_delete_item", db.delete_item)
    monkeypatch.setattr(inventory, "_adjust_stock", db.adjust_stock)
    monkeypatch.setattr(inventory, "_history", db.history_rows)
    monkeypatch.setattr(inventory, "_sales_rows", db.sales_rows)
    return db


def login_as(member):
    main.app.dependency_overrides[current_member] = lambda: member


@pytest.fixture
def client():
    login_as(OWNER)
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


# Task 5.2: list, search, and filters

def test_list_inventory_returns_items_with_low_stock_flag(client, fake):
    res = client.get("/api/inventory")
    assert res.status_code == 200
    items = res.json()["items"]
    assert [i["item_name"] for i in items] == ["Flour", "Sugar"]
    assert items[0]["low_stock"] is False
    assert items[1]["low_stock"] is True


def test_list_inventory_search_and_low_stock_filter(client, fake):
    assert [i["item_name"] for i in client.get("/api/inventory?search=flo").json()["items"]] == ["Flour"]
    assert [i["item_name"] for i in client.get("/api/inventory?low_stock=true").json()["items"]] == ["Sugar"]


def test_inventory_needs_login(fake):
    res = TestClient(main.app).get("/api/inventory")
    assert res.status_code == 401


# Task 5.3: add and edit

def test_owner_adds_item(client, fake):
    res = client.post("/api/inventory", json={"item_name": "  Eggs ", "category": "Dairy", "current_stock": 12})
    assert res.status_code == 201
    body = res.json()
    assert body["item_name"] == "Eggs"
    assert body["reorder_point"] == 5


def test_add_item_rejects_blank_name_and_negative_stock(client, fake):
    assert client.post("/api/inventory", json={"item_name": "   "}).status_code == 422
    assert client.post("/api/inventory", json={"item_name": "Eggs", "current_stock": -1}).status_code == 422


def test_add_duplicate_name_returns_409(client, fake):
    res = client.post("/api/inventory", json={"item_name": "flour"})
    assert res.status_code == 409


def test_owner_edits_item_and_stock_change_is_logged(client, fake):
    res = client.patch(f"/api/inventory/{SUGAR_ID}", json={"current_stock": 20, "reorder_point": 8})
    assert res.status_code == 200
    assert res.json()["current_stock"] == 20
    assert res.json()["low_stock"] is False
    assert fake.history == [("Sugar", 17, 20, "Edited")]


def test_edit_with_no_fields_returns_422(client, fake):
    assert client.patch(f"/api/inventory/{SUGAR_ID}", json={}).status_code == 422


def test_edit_unknown_item_returns_404(client, fake):
    assert client.patch(f"/api/inventory/{MISSING_ID}", json={"category": "X"}).status_code == 404


# Task 5.4: delete

def test_owner_deletes_item(client, fake):
    assert client.delete(f"/api/inventory/{FLOUR_ID}").status_code == 204
    assert client.delete(f"/api/inventory/{FLOUR_ID}").status_code == 404


# Task 5.5: adjust counts

def test_adjust_lowers_stock_and_logs_it(client, fake):
    res = client.post(f"/api/inventory/{FLOUR_ID}/adjust", json={"change": -15, "reason": "Used today"})
    assert res.status_code == 200
    assert res.json()["current_stock"] == 25
    assert fake.history == [("Flour", -15, 25, "Used today")]


def test_adjust_cannot_go_below_zero(client, fake):
    res = client.post(f"/api/inventory/{SUGAR_ID}/adjust", json={"change": -4})
    assert res.status_code == 400
    assert fake.items[SUGAR_ID][3] == 3


def test_adjust_by_zero_is_rejected(client, fake):
    assert client.post(f"/api/inventory/{SUGAR_ID}/adjust", json={"change": 0}).status_code == 422


def test_adjust_unknown_item_returns_404(client, fake):
    assert client.post(f"/api/inventory/{MISSING_ID}/adjust", json={"change": 1}).status_code == 404


# Owner vs employee

def test_employee_can_view_and_adjust(client, fake):
    login_as(EMPLOYEE)
    assert client.get("/api/inventory").status_code == 200
    assert client.post(f"/api/inventory/{SUGAR_ID}/adjust", json={"change": 4}).status_code == 200


def test_employee_cannot_add_edit_or_delete(client, fake):
    login_as(EMPLOYEE)
    assert client.post("/api/inventory", json={"item_name": "Eggs"}).status_code == 403
    assert client.patch(f"/api/inventory/{SUGAR_ID}", json={"current_stock": 99}).status_code == 403
    assert client.delete(f"/api/inventory/{SUGAR_ID}").status_code == 403
    assert len(fake.items) == 2


# Task 5.6: low stock alerts

def test_alerts_list_items_at_or_below_reorder_point(client, fake):
    body = client.get("/api/inventory/alerts").json()
    assert body["count"] == 1
    assert body["items"][0]["item_name"] == "Sugar"


# Task 6.2: history

def test_history_returns_newest_first(client, fake):
    client.post(f"/api/inventory/{FLOUR_ID}/adjust", json={"change": -5, "reason": "Used"})
    client.post(f"/api/inventory/{SUGAR_ID}/adjust", json={"change": 10, "reason": "Delivery"})
    history = client.get("/api/inventory/history").json()["history"]
    assert [h["item_name"] for h in history] == ["Sugar", "Flour"]
    assert history[0]["change"] == 10
    assert history[0]["changed_by"] == "Nick"


# Task 6.1: CSV export

def test_export_inventory_csv(client, fake):
    res = client.get("/api/reports/export?report=inventory")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "omnistat_inventory_" in res.headers["content-disposition"]
    lines = res.text.strip().splitlines()
    assert lines[0] == "Item,Category,Current Stock,Reorder Point,Unit Price,Low Stock"
    assert lines[2] == "Sugar,Baking,3,5,2.25,Yes"


def test_export_sales_csv_blocks_formulas(client, fake):
    res = client.get("/api/reports/export?report=sales&days=7")
    assert res.status_code == 200
    lines = res.text.strip().splitlines()
    assert lines[0] == "Date,Product,Category,Quantity,Revenue"
    assert "'=SUM(A1)" in lines[1]
    assert lines[2].endswith("Latte,,1,4.00")


def test_export_rejects_unknown_report(client, fake):
    assert client.get("/api/reports/export?report=payroll").status_code == 422