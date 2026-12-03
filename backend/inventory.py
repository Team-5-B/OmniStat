"""Nicholas - Sprint 3: inventory endpoints (5.2 to 5.6), inventory history (6.2), and CSV export (6.1).

Requires migrations/005_inventory.sql.
Every query is scoped to the signed-in user's business, so one business can never see another's items.
Each endpoint calls a small database function (the ones starting with _) so the tests can swap them out.
"""
import csv
import io
from datetime import date, timedelta

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator

from backend.database import get_connection
from backend.siddartha_sprint2 import current_member, current_owner

router = APIRouter(tags=["Sprint 3 - Inventory and Reports"])

ITEM_COLUMNS = "id, item_name, category, current_stock, reorder_point, unit_price"


# Request shapes 

def _clean_text(value, field_name):
    if value is None:
        return value
    value = value.strip()
    if not value:
        raise ValueError(f"{field_name} cannot be blank")
    return value


class ItemCreate(BaseModel):
    item_name: str = Field(min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=100)
    current_stock: int = Field(default=0, ge=0)
    reorder_point: int = Field(default=5, ge=0)
    unit_price: float = Field(default=0, ge=0)

    @field_validator("item_name")
    @classmethod
    def clean_name(cls, value):
        return _clean_text(value, "Item name")

    @field_validator("category")
    @classmethod
    def clean_category(cls, value):
        return _clean_text(value, "Category") if value is not None and value.strip() else None


class ItemUpdate(BaseModel):
    # Everything optional, so the edit form can send only what changed.
    item_name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=100)
    current_stock: int | None = Field(default=None, ge=0)
    reorder_point: int | None = Field(default=None, ge=0)
    unit_price: float | None = Field(default=None, ge=0)

    @field_validator("item_name")
    @classmethod
    def clean_name(cls, value):
        return _clean_text(value, "Item name")


class StockAdjust(BaseModel):
    change: int = Field(description="Positive to add stock, negative to remove it")
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("change")
    @classmethod
    def not_zero(cls, value):
        if value == 0:
            raise ValueError("Change cannot be 0")
        return value


def _item_json(row):
    item_id, name, category, stock, reorder_point, price = row
    return {
        "id": str(item_id),
        "item_name": name,
        "category": category,
        "current_stock": stock,
        "reorder_point": reorder_point,
        "unit_price": float(price or 0),
        "low_stock": stock <= reorder_point,
    }


# Database functions 

def _list_items(business_id, search, category, low_stock_only):
    sql = f"SELECT {ITEM_COLUMNS} FROM inventory_items WHERE business_id = %s"
    params = [business_id]
    if search:
        sql += " AND item_name ILIKE %s"
        params.append(f"%{search}%")
    if category:
        sql += " AND category = %s"
        params.append(category)
    if low_stock_only:
        sql += " AND current_stock <= reorder_point"
    sql += " ORDER BY LOWER(item_name)"
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def _create_item(business_id, user_id, data):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""INSERT INTO inventory_items
                       (business_id, item_name, category, current_stock, reorder_point, unit_price)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   RETURNING {ITEM_COLUMNS}""",
                (business_id, data.item_name, data.category, data.current_stock,
                 data.reorder_point, data.unit_price),
            )
            row = cur.fetchone()
            # Starting stock goes in the history log too.
            if data.current_stock > 0:
                cur.execute(
                    """INSERT INTO inventory_adjustments
                           (business_id, item_id, user_id, change, stock_after, reason)
                       VALUES (%s, %s, %s, %s, %s, 'Item added')""",
                    (business_id, row[0], user_id, data.current_stock, data.current_stock),
                )
            return row


def _update_item(business_id, user_id, item_id, fields):
    with get_connection() as conn:
        with conn.cursor() as cur:
            # FOR UPDATE locks the row so two edits at once can't log the wrong change.
            cur.execute(
                "SELECT current_stock FROM inventory_items WHERE id = %s AND business_id = %s FOR UPDATE",
                (item_id, business_id),
            )
            before = cur.fetchone()
            if before is None:
                return None
            sets = ", ".join(f"{column} = %s" for column in fields)
            cur.execute(
                f"""UPDATE inventory_items SET {sets}, updated_at = CURRENT_TIMESTAMP
                   WHERE id = %s AND business_id = %s
                   RETURNING {ITEM_COLUMNS}""",
                (*fields.values(), item_id, business_id),
            )
            row = cur.fetchone()
            # A stock change made from the edit form is logged like any other adjustment.
            change = row[3] - before[0]
            if change != 0:
                cur.execute(
                    """INSERT INTO inventory_adjustments
                           (business_id, item_id, user_id, change, stock_after, reason)
                       VALUES (%s, %s, %s, %s, %s, 'Edited')""",
                    (business_id, item_id, user_id, change, row[3]),
                )
            return row


def _delete_item(business_id, item_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM inventory_items WHERE id = %s AND business_id = %s RETURNING id",
                (item_id, business_id),
            )
            return cur.fetchone() is not None


def _adjust_stock(business_id, user_id, item_id, change, reason):
    """Returns the updated row, None if the item doesn't exist, or "too_low" if stock would go negative."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            # The math happens in one UPDATE, so two people adjusting at once can't overwrite each other.
            cur.execute(
                f"""UPDATE inventory_items
                   SET current_stock = current_stock + %s, updated_at = CURRENT_TIMESTAMP
                   WHERE id = %s AND business_id = %s AND current_stock + %s >= 0
                   RETURNING {ITEM_COLUMNS}""",
                (change, item_id, business_id, change),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "SELECT 1 FROM inventory_items WHERE id = %s AND business_id = %s",
                    (item_id, business_id),
                )
                return "too_low" if cur.fetchone() else None
            cur.execute(
                """INSERT INTO inventory_adjustments
                       (business_id, item_id, user_id, change, stock_after, reason)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (business_id, item_id, user_id, change, row[3], reason),
            )
            return row


def _history(business_id, limit):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT a.created_at, i.item_name, a.change, a.stock_after, a.reason, u.name
                   FROM inventory_adjustments AS a
                   JOIN inventory_items AS i ON i.id = a.item_id
                   LEFT JOIN users AS u ON u.id = a.user_id
                   WHERE a.business_id = %s
                   ORDER BY a.created_at DESC
                   LIMIT %s""",
                (business_id, limit),
            )
            return cur.fetchall()


def _sales_rows(business_id, start_date):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT business_date, product_name, category, quantity, revenue
                   FROM sales_line_items
                   WHERE business_id = %s AND business_date >= %s
                   ORDER BY business_date, product_name""",
                (business_id, start_date),
            )
            return cur.fetchall()


# Endpoints 

"""Nicholas - Task 5.2: list inventory with search and filters"""
@router.get("/api/inventory")
def list_inventory(
    search: str | None = Query(default=None, max_length=100),
    category: str | None = Query(default=None, max_length=100),
    low_stock: bool = False,
    member: dict = Depends(current_member),
):
    rows = _list_items(member["business_id"], search, category, low_stock)
    return {"items": [_item_json(row) for row in rows]}


"""Nicholas - Task 5.3: add an item (owner only)"""
@router.post("/api/inventory", status_code=201)
def create_inventory_item(data: ItemCreate, owner: dict = Depends(current_owner)):
    try:
        row = _create_item(owner["business_id"], owner["user_id"], data)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="An item with that name already exists")
    return _item_json(row)


"""Nicholas - Task 5.3: edit an item (owner only)"""
@router.patch("/api/inventory/{item_id}")
def update_inventory_item(item_id: str, data: ItemUpdate, owner: dict = Depends(current_owner)):
    fields = data.model_dump(exclude_unset=True)
    if "category" in fields:
        fields["category"] = (fields["category"] or "").strip() or None
    if not fields:
        raise HTTPException(status_code=422, detail="Send at least one field to change")
    try:
        row = _update_item(owner["business_id"], owner["user_id"], item_id, fields)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="An item with that name already exists")
    except psycopg.errors.InvalidTextRepresentation:
        row = None  # the id wasn't a valid UUID, so it can't be an item
    if row is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return _item_json(row)


"""Nicholas - Task 5.4: delete an item (owner only)"""
@router.delete("/api/inventory/{item_id}", status_code=204)
def delete_inventory_item(item_id: str, owner: dict = Depends(current_owner)):
    try:
        deleted = _delete_item(owner["business_id"], item_id)
    except psycopg.errors.InvalidTextRepresentation:
        deleted = False
    if not deleted:
        raise HTTPException(status_code=404, detail="Item not found")
    return Response(status_code=204)


"""Nicholas - Task 5.5: raise or lower an item's count and log it"""
# Any team member can adjust for now. Sprint 4 (US7) makes employee changes wait for owner approval.
@router.post("/api/inventory/{item_id}/adjust")
def adjust_inventory(item_id: str, data: StockAdjust, member: dict = Depends(current_member)):
    try:
        result = _adjust_stock(member["business_id"], member["user_id"], item_id, data.change, data.reason)
    except psycopg.errors.InvalidTextRepresentation:
        result = None
    if result is None:
        raise HTTPException(status_code=404, detail="Item not found")
    if result == "too_low":
        raise HTTPException(status_code=400, detail="Not enough stock to remove that many")
    return _item_json(result)


"""Nicholas - Task 5.6: items at or below their reorder point"""
@router.get("/api/inventory/alerts")
def inventory_alerts(member: dict = Depends(current_member)):
    rows = _list_items(member["business_id"], None, None, True)
    items = [_item_json(row) for row in rows]
    return {"count": len(items), "items": items}


"""Nicholas - Task 6.2: inventory change history, newest first"""
@router.get("/api/inventory/history")
def inventory_history(limit: int = Query(default=50, ge=1, le=500), member: dict = Depends(current_member)):
    rows = _history(member["business_id"], limit)
    return {"history": [
        {
            "changed_at": changed_at.isoformat(),
            "item_name": item_name,
            "change": change,
            "stock_after": stock_after,
            "reason": reason,
            "changed_by": changed_by,
        }
        for changed_at, item_name, change, stock_after, reason, changed_by in rows
    ]}


def _safe_cell(value):
    # Stops a product named like "=SUM(...)" from running as a formula when the CSV opens in Excel.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _csv_response(header, rows, filename):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_safe_cell(value) for value in row])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


"""Nicholas - Task 6.1: download sales or inventory as a CSV file"""
@router.get("/api/reports/export")
def export_report(
    report: str = Query(pattern="^(sales|inventory)$"),
    days: int = Query(default=30, ge=1, le=366),
    member: dict = Depends(current_member),
):
    today = date.today().isoformat()
    if report == "inventory":
        rows = _list_items(member["business_id"], None, None, False)
        return _csv_response(
            ["Item", "Category", "Current Stock", "Reorder Point", "Unit Price", "Low Stock"],
            [[r[1], r[2] or "", r[3], r[4], f"{float(r[5] or 0):.2f}", "Yes" if r[3] <= r[4] else "No"] for r in rows],
            f"omnistat_inventory_{today}.csv",
        )
    start = date.today() - timedelta(days=days - 1)
    rows = _sales_rows(member["business_id"], start)
    return _csv_response(
        ["Date", "Product", "Category", "Quantity", "Revenue"],
        [[r[0].isoformat(), r[1], r[2] or "", r[3], f"{float(r[4]):.2f}"] for r in rows],
        f"omnistat_sales_last_{days}_days_{today}.csv",
    )