// Nicholas - Sprint 2 leftovers: edit name and email, change password, and remove employees.
// Uses PATCH /api/account and POST /api/account/password (Task 4.4) and DELETE /api/business/team/{user_id}.

// account.html already uses the name "token", so this reads it under a different name.
function accountHeaders() {
    return {
        "Authorization": "Bearer " + localStorage.getItem("token"),
        "Content-Type": "application/json"
    };
}

function setFormMessage(id, text, isError) {
    const message = document.getElementById(id);
    message.textContent = text;
    message.className = isError ? "form-message form-error" : "form-message form-success";
}

// The backend sends errors as a string, or as a list for bad fields.
async function readError(response, fallback) {
    const data = await response.json().catch(() => ({}));
    if (typeof data.detail === "string") {
        return data.detail;
    }
    if (Array.isArray(data.detail) && data.detail.length > 0) {
        return data.detail[0].msg.replace("Value error, ", "");
    }
    return fallback;
}

// Sprint 2 leftover, fill the form with the current name and email
async function fillAccountForm() {
    const response = await fetch("/api/auth/me", { headers: accountHeaders() });
    if (!response.ok) {
        return;
    }
    const me = await response.json();
    document.getElementById("editName").value = me.name;
    document.getElementById("editEmail").value = me.email;
}

// Sprint 2 leftover, save name and email
document.getElementById("accountForm").addEventListener("submit", async event => {
    event.preventDefault();
    const name = document.getElementById("editName").value.trim();
    const email = document.getElementById("editEmail").value.trim();

    if (!name || !email) {
        setFormMessage("accountFormMessage", "Name and email can't be blank.", true);
        return;
    }

    setFormMessage("accountFormMessage", "Saving...", false);
    const response = await fetch("/api/account", {
        method: "PATCH",
        headers: accountHeaders(),
        body: JSON.stringify({ name, email })
    });

    if (!response.ok) {
        setFormMessage("accountFormMessage", await readError(response, "Unable to save changes."), true);
        return;
    }

    const updated = await response.json();
    // update everywhere the name and email show on the page
    document.getElementById("accountName").textContent = updated.name;
    document.getElementById("accountEmail").textContent = updated.email;
    document.getElementById("userName").textContent = updated.name;
    setFormMessage("accountFormMessage", "Account updated!", false);
});

// Sprint 2 leftover, change password
document.getElementById("passwordForm").addEventListener("submit", async event => {
    event.preventDefault();
    const currentPassword = document.getElementById("currentPassword").value;
    const newPassword = document.getElementById("newPassword").value;
    const confirmPassword = document.getElementById("confirmPassword").value;

    if (newPassword !== confirmPassword) {
        setFormMessage("passwordMessage", "New passwords don't match.", true);
        return;
    }

    setFormMessage("passwordMessage", "Saving...", false);
    const response = await fetch("/api/account/password", {
        method: "POST",
        headers: accountHeaders(),
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
    });

    if (!response.ok) {
        setFormMessage("passwordMessage", await readError(response, "Unable to change password."), true);
        return;
    }

    document.getElementById("passwordForm").reset();
    setFormMessage("passwordMessage", "Password changed!", false);
});

// Sprint 2 leftover, remove an employee from the business (their account stays, they just lose access)
async function removeMember(userId, name, row) {
    if (!confirm("Remove " + name + " from your business?")) {
        return;
    }

    const response = await fetch("/api/business/team/" + encodeURIComponent(userId), {
        method: "DELETE",
        headers: accountHeaders()
    });

    if (!response.ok) {
        document.getElementById("teamMessage").textContent =
            await readError(response, "Unable to remove " + name + ".");
        return;
    }

    row.remove();
    document.getElementById("teamMessage").textContent = name + " was removed.";
}

fillAccountForm();
