// Nicholas - Task 5.10: dashboard Inventory Items card and low stock alert.
// Uses GET /api/inventory and GET /api/inventory/alerts from backend/inventory.py.

// Task 5.10: helpers
// Turns any text into safe html so an item name can't inject markup.
function inventoryText(value) {
    const span = document.createElement("span");
    span.textContent = value;
    return span.innerHTML;
}

function inventoryMessage(text) {
    document.getElementById("inv-summary-status").textContent = text;
}

// Task 5.10: load the card
async function loadInventorySummary() {
    const token = localStorage.getItem("token");
    if (!token) {
        return;
    }
    const headers = { "Authorization": "Bearer " + token };

    try {
        // both requests run at the same time
        const [itemsResponse, alertsResponse] = await Promise.all([
            fetch("/api/inventory", { headers }),
            fetch("/api/inventory/alerts", { headers }),
        ]);
        if (!itemsResponse.ok || !alertsResponse.ok) {
            throw new Error("Inventory request failed");
        }
        const { items } = await itemsResponse.json();
        const alerts = await alertsResponse.json();

        document.getElementById("inv-summary-count").textContent = items.length;
        document.getElementById("inv-summary-low").textContent = alerts.count;
        renderLowStock(alerts.items, items.length);
    } catch (error) {
        console.error(error);
        document.getElementById("inv-summary-count").textContent = "—";
        document.getElementById("inv-summary-low").textContent = "—";
        inventoryMessage("Couldn't load inventory right now. Try refreshing the page.");
    }
}

// Task 5.10: low stock alert list
function renderLowStock(lowItems, totalItems) {
    const list = document.getElementById("inv-summary-list");
    const card = document.getElementById("inventory-summary");
    list.innerHTML = "";

    if (totalItems === 0) {
        card.classList.remove("inv-has-alerts");
        inventoryMessage("No inventory items yet. Add your first item on the Inventory page.");
        return;
    }
    if (lowItems.length === 0) {
        card.classList.remove("inv-has-alerts");
        inventoryMessage("Everything is stocked above its reorder point.");
        return;
    }

    card.classList.add("inv-has-alerts");
    inventoryMessage(lowItems.length === 1 ? "1 item needs restocking:" : lowItems.length + " items need restocking:");
    // show the first 5 so the card stays small; the Inventory page has the full list
    for (const item of lowItems.slice(0, 5)) {
        const row = document.createElement("li");
        row.innerHTML =
            "<span>" + inventoryText(item.item_name) + "</span>" +
            "<strong>" + item.current_stock + " left</strong>" +
            "<small>reorder at " + item.reorder_point + "</small>";
        list.appendChild(row);
    }
}

loadInventorySummary();