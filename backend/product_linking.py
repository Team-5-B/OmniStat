"""Sprint 4, Task 8.2: link inventory items to products in sales data.

Matching rules
--------------
* Names are compared after normalization: Unicode NFKC, trimmed, internal
  whitespace collapsed and case-folded. There is no fuzzy or partial matching.
* An item is linked automatically only when exactly one sales product has the
  same normalized name.
* If the same name appears under several categories the match is ambiguous and
  the item stays unlinked until an owner picks one.
* An owner can save a manual override (table inventory_sales_links). The
  override always wins. If that product later disappears from the sales data,
  the link is reported as stale; it never quietly falls back to another
  product.

Every query is scoped to the caller's business, taken from the
database-verified membership (current_owner), never from request input.

Requires migration 006_inventory_sales_links.sql.
"""
import re
import unicodedata
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.database import get_connection
from backend.siddartha_sprint2 import current_owner

UNCATEGORIZED = "Uncategorized"


# ---------------------------------------------------------------------------
# Pure matching logic (no database access; unit-tested directly)
# ---------------------------------------------------------------------------

def normalize_name(value: str | None) -> str:
    """Canonical form used for every name and category comparison."""
    text = unicodedata.normalize("NFKC", value or "").strip()
    return re.sub(r"\s+", " ", text).casefold()


def candidate_products(rows) -> list[dict]:
    """Distinct (product_name, category) pairs from sales rows.

    Products whose names differ only by case or spacing within the same
    category are treated as one product. The first spelling seen is kept.
    Blank categories are grouped under "Uncategorized".
    """
    found: dict[tuple[str, str], dict] = {}
    for name, category in rows:
        name = (name or "").strip()
        category = (category or "").strip() or UNCATEGORIZED
        if not name:
            continue
        key = (normalize_name(name), normalize_name(category))
        found.setdefault(key, {"product_name": name, "category": category})
    return sorted(
        found.values(),
        key=lambda p: (normalize_name(p["product_name"]), normalize_name(p["category"])),
    )


def find_product(candidates: list[dict], product_name: str, category: str) -> dict | None:
    """Return the single candidate matching a category-qualified name, if any."""
    wanted = (normalize_name(product_name), normalize_name(category))
    matches = [
        p for p in candidates
        if (normalize_name(p["product_name"]), normalize_name(p["category"])) == wanted
    ]
    return matches[0] if len(matches) == 1 else None


def resolve_link(item_name: str, candidates: list[dict], manual: dict | None = None) -> dict:
    """Decide which sales product an inventory item corresponds to.

    Returns a dict whose "status" is one of:
      linked            -> method is "manual" or "exact_name"
      stale_manual_link -> the saved override no longer matches sales data
      ambiguous         -> several categories share the name; see "candidates"
      unlinked          -> no sales product has this name
    """
    if manual:
        product = find_product(candidates, manual["product_name"], manual["category"])
        if product:
            return {"status": "linked", "method": "manual", **product}
        return {
            "status": "stale_manual_link",
            "method": "manual",
            "product_name": manual["product_name"],
            "category": manual["category"],
        }

    target = normalize_name(item_name)
    matches = [p for p in candidates if normalize_name(p["product_name"]) == target]
    if len(matches) == 1:
        return {"status": "linked", "method": "exact_name", **matches[0]}
    if matches:
        return {"status": "ambiguous", "method": None, "candidates": matches}
    return {"status": "unlinked", "method": None}


# ---------------------------------------------------------------------------
# Owner API
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/product-links", tags=["Inventory product links"])

PRODUCTS_SQL = """
    SELECT product_name,
           COALESCE(NULLIF(btrim(category), ''), 'Uncategorized') AS category
    FROM sales_line_items
    WHERE business_id = %s
    GROUP BY product_name, COALESCE(NULLIF(btrim(category), ''), 'Uncategorized')
    ORDER BY product_name, category
"""


class ManualLinkRequest(BaseModel):
    product_name: str = Field(min_length=1, max_length=255)
    category: str = Field(min_length=1, max_length=255)

    @field_validator("product_name", "category")
    @classmethod
    def strip_and_require(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


def read_candidates(cur, business_id: str) -> list[dict]:
    cur.execute(PRODUCTS_SQL, (business_id,))
    return candidate_products(cur.fetchall())


def require_item(cur, item_id: UUID, business_id: str, *, lock: bool = False) -> str:
    """Return the item's name, or 404 if it does not belong to this business."""
    cur.execute(
        "SELECT item_name FROM inventory_items WHERE id = %s AND business_id = %s"
        + (" FOR UPDATE" if lock else ""),
        (item_id, business_id),
    )
    row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    return row[0]


@router.get("")
def list_product_links(owner: dict = Depends(current_owner)):
    """Every inventory item in the business with its resolved sales product."""
    business_id = owner["business_id"]
    with get_connection() as conn:
        with conn.cursor() as cur:
            candidates = read_candidates(cur, business_id)
            cur.execute(
                """SELECT i.id, i.item_name, l.product_name, l.category
                   FROM inventory_items AS i
                   LEFT JOIN inventory_sales_links AS l
                     ON l.inventory_item_id = i.id AND l.business_id = i.business_id
                   WHERE i.business_id = %s
                   ORDER BY lower(i.item_name)""",
                (business_id,),
            )
            rows = cur.fetchall()

    items = []
    for item_id, item_name, linked_product, linked_category in rows:
        manual = (
            {"product_name": linked_product, "category": linked_category}
            if linked_product else None
        )
        items.append({
            "item_id": item_id,
            "item_name": item_name,
            "link": resolve_link(item_name, candidates, manual),
        })
    return {"items": items, "products": candidates}


@router.put("/{item_id}")
def set_manual_link(item_id: UUID, data: ManualLinkRequest, owner: dict = Depends(current_owner)):
    """Save or replace the manual override for one inventory item."""
    business_id = owner["business_id"]
    with get_connection() as conn:
        with conn.cursor() as cur:
            require_item(cur, item_id, business_id, lock=True)
            product = find_product(read_candidates(cur, business_id), data.product_name, data.category)
            if product is None:
                raise HTTPException(
                    status_code=422,
                    detail="Choose a product and category that exist in this business's sales data",
                )
            cur.execute(
                """INSERT INTO inventory_sales_links
                       (inventory_item_id, business_id, product_name, category, linked_by)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (inventory_item_id) DO UPDATE
                   SET product_name = EXCLUDED.product_name,
                       category     = EXCLUDED.category,
                       linked_by    = EXCLUDED.linked_by,
                       updated_at   = CURRENT_TIMESTAMP
                   WHERE inventory_sales_links.business_id = EXCLUDED.business_id""",
                (item_id, business_id, product["product_name"], product["category"], owner["user_id"]),
            )
    return {"item_id": item_id, "link": {"status": "linked", "method": "manual", **product}}


@router.delete("/{item_id}", status_code=204)
def clear_manual_link(item_id: UUID, owner: dict = Depends(current_owner)):
    """Remove the override so the item goes back to automatic matching."""
    business_id = owner["business_id"]
    with get_connection() as conn:
        with conn.cursor() as cur:
            require_item(cur, item_id, business_id)
            cur.execute(
                "DELETE FROM inventory_sales_links WHERE inventory_item_id = %s AND business_id = %s",
                (item_id, business_id),
            )
