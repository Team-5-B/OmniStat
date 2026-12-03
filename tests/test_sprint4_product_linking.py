"""Task 8.2: inventory-to-sales-product matching and manual mapping."""
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import product_linking
from backend.product_linking import candidate_products, find_product, normalize_name, resolve_link

ROOT = Path(__file__).resolve().parents[1]

BIZ = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
OTHER_BIZ = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
OWNER = "44444444-4444-4444-4444-444444444444"
ITEM = UUID("11111111-1111-1111-1111-111111111111")
OTHER_ITEM = UUID("99999999-9999-9999-9999-999999999999")


# --- normalization -----------------------------------------------------------

def test_normalization_handles_case_spacing_and_unicode_width():
    assert normalize_name("  ＭＡＮＧＯ   Rice ") == "mango rice"
    assert normalize_name("Thai\tTea") == normalize_name("thai tea")
    assert normalize_name("STRASSE") == normalize_name("straße")
    assert normalize_name(None) == ""


def test_candidates_dedupe_and_default_category():
    products = candidate_products([
        ("Thai Tea", "Drinks"), ("thai  tea", "drinks"), ("Fries", None), ("  ", "Drinks"), ("Fries", "  "),
    ])
    assert products == [
        {"product_name": "Fries", "category": "Uncategorized"},
        {"product_name": "Thai Tea", "category": "Drinks"},
    ]


# --- automatic matching ------------------------------------------------------

def test_unique_normalized_name_links_automatically():
    products = candidate_products([("Thai Tea", "Drinks"), ("Tea", "Beverages")])
    link = resolve_link("  THAI tea ", products)
    assert link == {"status": "linked", "method": "exact_name", "product_name": "Thai Tea", "category": "Drinks"}


def test_no_fuzzy_or_partial_matching():
    products = candidate_products([("Thai Tea", "Drinks")])
    assert resolve_link("Tea", products)["status"] == "unlinked"
    assert resolve_link("Thai Teas", products)["status"] == "unlinked"


def test_missing_product_is_unlinked():
    assert resolve_link("Mango Rice", []) == {"status": "unlinked", "method": None}


def test_same_name_in_two_categories_is_ambiguous():
    products = candidate_products([("Tea", "Beverages"), ("Tea", "Desserts")])
    link = resolve_link("tea", products)
    assert link["status"] == "ambiguous"
    assert {c["category"] for c in link["candidates"]} == {"Beverages", "Desserts"}


# --- manual override ---------------------------------------------------------

def test_manual_override_resolves_ambiguity():
    products = candidate_products([("Tea", "Beverages"), ("Tea", "Desserts")])
    link = resolve_link("Tea", products, {"product_name": "tea", "category": "DESSERTS"})
    assert link == {"status": "linked", "method": "manual", "product_name": "Tea", "category": "Desserts"}


def test_manual_override_beats_exact_name_match():
    products = candidate_products([("Tea", "Drinks"), ("Masala Chai", "Drinks")])
    link = resolve_link("Tea", products, {"product_name": "Masala Chai", "category": "Drinks"})
    assert link["product_name"] == "Masala Chai" and link["method"] == "manual"


def test_stale_override_never_falls_back_to_another_product():
    products = candidate_products([("Tea", "Drinks")])
    link = resolve_link("Tea", products, {"product_name": "Old Tea", "category": "Drinks"})
    assert link["status"] == "stale_manual_link"
    assert link["product_name"] == "Old Tea"


def test_find_product_requires_category_match():
    products = candidate_products([("Tea", "Drinks")])
    assert find_product(products, "TEA", " drinks ") == {"product_name": "Tea", "category": "Drinks"}
    assert find_product(products, "Tea", "Desserts") is None


# --- API with an in-memory database double -----------------------------------

class FakeCursor:
    """Answers the handful of queries product_linking issues, per business."""

    def __init__(self, db):
        self.db = db
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        q = " ".join(sql.lower().split())
        self.db["log"].append((q, params))
        if q.startswith("select product_name,") and "from sales_line_items" in q:
            self.result = [(n, c) for b, n, c in self.db["sales"] if b == params[0]]
        elif q.startswith("select item_name from inventory_items"):
            item_id, business_id = params
            self.result = [(name,) for (iid, b), name in self.db["items"].items()
                           if iid == item_id and b == business_id]
        elif q.startswith("select i.id, i.item_name, l.product_name, l.category"):
            rows = []
            for (iid, b), name in self.db["items"].items():
                if b == params[0]:
                    link = self.db["links"].get(iid)
                    rows.append((iid, name, *(link[1:] if link and link[0] == b else (None, None))))
            self.result = rows
        elif q.startswith("insert into inventory_sales_links"):
            item_id, business_id, product, category, user_id = params
            self.db["links"][item_id] = (business_id, product, category)
        elif q.startswith("delete from inventory_sales_links"):
            item_id, business_id = params
            if self.db["links"].get(item_id, (None,))[0] == business_id:
                del self.db["links"][item_id]
        else:
            raise AssertionError(f"unexpected SQL: {q}")

    def fetchone(self):
        return self.result[0] if self.result else None

    def fetchall(self):
        return self.result


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor(self.db)


def make_client(monkeypatch, *, business=BIZ, role="owner"):
    db = {
        "log": [],
        "items": {(ITEM, BIZ): "Tea", (OTHER_ITEM, OTHER_BIZ): "Secret Item"},
        "sales": [(BIZ, "Tea", "Beverages"), (BIZ, "Tea", "Desserts"), (OTHER_BIZ, "Rival Latte", "Drinks")],
        "links": {},
    }
    monkeypatch.setattr(product_linking, "get_connection", lambda: FakeConnection(db))
    app = FastAPI()
    app.include_router(product_linking.router)
    member = {"user_id": OWNER, "business_id": business, "role": role}
    app.dependency_overrides[product_linking.current_owner] = lambda: member
    return TestClient(app), db


def test_list_reports_ambiguity_then_manual_link(monkeypatch):
    client, db = make_client(monkeypatch)
    body = client.get("/api/product-links").json()
    assert [i["link"]["status"] for i in body["items"]] == ["ambiguous"]
    assert all(p["product_name"] != "Rival Latte" for p in body["products"])

    saved = client.put(f"/api/product-links/{ITEM}", json={"product_name": " tea ", "category": "desserts"})
    assert saved.status_code == 200
    assert db["links"][ITEM] == (BIZ, "Tea", "Desserts")

    link = client.get("/api/product-links").json()["items"][0]["link"]
    assert link == {"status": "linked", "method": "manual", "product_name": "Tea", "category": "Desserts"}


def test_override_must_exist_in_this_business_sales(monkeypatch):
    client, db = make_client(monkeypatch)
    missing = client.put(f"/api/product-links/{ITEM}", json={"product_name": "Coffee", "category": "Drinks"})
    other_business_product = client.put(
        f"/api/product-links/{ITEM}", json={"product_name": "Rival Latte", "category": "Drinks"})
    assert missing.status_code == 422
    assert other_business_product.status_code == 422
    assert db["links"] == {}


def test_cannot_link_or_unlink_another_business_item(monkeypatch):
    client, db = make_client(monkeypatch)
    put = client.put(f"/api/product-links/{OTHER_ITEM}", json={"product_name": "Tea", "category": "Beverages"})
    delete = client.delete(f"/api/product-links/{OTHER_ITEM}")
    assert put.status_code == 404 and delete.status_code == 404
    assert db["links"] == {}


def test_every_query_is_scoped_to_callers_business(monkeypatch):
    client, db = make_client(monkeypatch)
    client.get("/api/product-links")
    client.put(f"/api/product-links/{ITEM}", json={"product_name": "Tea", "category": "Beverages"})
    client.delete(f"/api/product-links/{ITEM}")
    for sql, params in db["log"]:
        assert "business_id" in sql, sql
        assert BIZ in params and OTHER_BIZ not in params, (sql, params)


def test_delete_restores_automatic_matching(monkeypatch):
    client, db = make_client(monkeypatch)
    client.put(f"/api/product-links/{ITEM}", json={"product_name": "Tea", "category": "Beverages"})
    assert client.delete(f"/api/product-links/{ITEM}").status_code == 204
    assert ITEM not in db["links"]
    assert client.get("/api/product-links").json()["items"][0]["link"]["status"] == "ambiguous"


def test_blank_and_malformed_input_rejected(monkeypatch):
    client, _ = make_client(monkeypatch)
    assert client.put(f"/api/product-links/{ITEM}", json={"product_name": "   ", "category": "Drinks"}).status_code == 422
    assert client.put(f"/api/product-links/{ITEM}", json={"product_name": "Tea"}).status_code == 422
    assert client.put("/api/product-links/not-a-uuid", json={"product_name": "Tea", "category": "Drinks"}).status_code == 422


def test_routes_require_owner_dependency():
    for route in product_linking.router.routes:
        deps = [d.call for d in route.dependant.dependencies]
        assert product_linking.current_owner in deps, route.path


def test_links_migration_is_business_scoped_and_additive():
    sql = " ".join((ROOT / "migrations/006_inventory_sales_links.sql").read_text().split())
    assert "CREATE TABLE IF NOT EXISTS inventory_sales_links" in sql
    assert "FOREIGN KEY (inventory_item_id, business_id) REFERENCES inventory_items (id, business_id)" in sql
    assert "inventory_item_id UUID PRIMARY KEY" in sql
    assert "CHECK (btrim(product_name) <> '')" in sql
    assert "DROP " not in sql.upper() and "TRUNCATE" not in sql.upper()
