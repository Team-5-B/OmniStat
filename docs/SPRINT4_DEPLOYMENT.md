# OmniStat Sprint 4: change-request schema, product linking and deployment

**Owner:** Siddartha Reddy Pagilla
**Tasks:** 7.1, 8.2, 9.1, 9.2
**Branch:** `feat/sprint4-schema-product-linking-deployment` (from `main` at `e6e9817`)

This branch covers only the four tasks above. The employee adjustment
workflow, the approval endpoints, supplier lead times and pack sizes, reorder
suggestions and all inventory UI changes belong to teammates and are **not**
included (see [Integration notes](#integration-notes)).

## Files

| Task | Files |
| --- | --- |
| 7.1 | `migrations/005_inventory_change_requests.sql`, `tests/test_sprint4_change_requests_schema.py` |
| 8.2 | `migrations/006_inventory_sales_links.sql`, `backend/product_linking.py`, one router line in `backend/main.py`, `tests/test_sprint4_product_linking.py` |
| 9.1 | `Dockerfile`, `.dockerignore`, `.env.example`, `deploy/production_check.py`, `compose.sprint4.yml`, `tests/test_sprint4_deployment.py` |
| 9.2 | `migrations/000_bootstrap_existing_schema.sql`, `scripts/migrate_sprint4.py`, `tests/test_sprint4_migrations.py`, `tests/test_sprint4_postgres_integration.py`, this document |

## Task 7.1: `inventory_change_requests`

Database infrastructure only. The API that creates and reviews requests is a separate task.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | `gen_random_uuid()` |
| `business_id` | UUID | FK `businesses`, cascade on delete |
| `inventory_item_id` | UUID | composite FK `(inventory_item_id, business_id)` to `inventory_items (id, business_id)`, cascade on delete |
| `quantity_change` | INTEGER | signed change requested; must not be 0 |
| `reason` | TEXT | optional, at most 500 characters |
| `requested_by` | UUID | FK `users` |
| `status` | VARCHAR(16) | `pending` (default), `approved` or `rejected` |
| `reviewed_by` | UUID | FK `users`; required once reviewed, empty while pending |
| `created_at` | TIMESTAMPTZ | default now |
| `reviewed_at` | TIMESTAMPTZ | required once reviewed; must not be earlier than `created_at` |

The composite foreign key means a request can never point at another
business's item. Indexes: a partial index on pending requests for the owner
queue, plus one per item and one per requester.

## Task 8.2: linking inventory items to sales products

`backend/product_linking.py`:

- **Normalization:** Unicode NFKC, trimmed, internal whitespace collapsed, case-folded.
- **Automatic match:** linked only when exactly one sales product (from this
  business's `sales_line_items`) has the same normalized name. No fuzzy or
  partial matching.
- **Ambiguous:** the same name under several categories stays unlinked and lists the candidates.
- **Missing:** no product with that name gives `unlinked`.
- **Manual override:** stored in `inventory_sales_links` (one row per item) and always wins.
  It must name a product and category that exist in the business's own sales data.
  If that product later disappears, the link is reported as `stale_manual_link`
  and never falls back to a different product.

Owner-only API (business taken from the verified membership, never from the request):

| Method | Path | Result |
| --- | --- | --- |
| GET | `/api/product-links` | every item with its resolved link, plus the business's distinct sales products |
| PUT | `/api/product-links/{item_id}` | body `{"product_name", "category"}`; 404 if the item is not in this business, 422 if the product is not in its sales data |
| DELETE | `/api/product-links/{item_id}` | removes the override (item returns to automatic matching) |

The routes use their own `/api/product-links` prefix so they cannot collide
with `/api/inventory/{id}` routes added by the inventory tasks.

## Task 9.1: hosting configuration

- **Dockerfile:** `python:3.13-slim`, non-root user, `HEALTHCHECK` on the existing `/health` route.
  On start it runs `deploy/production_check.py`, then uvicorn on `$PORT`.
- **Startup check:** the container exits if `JWT_SECRET_KEY` is missing, shorter
  than 32 characters or still the placeholder, or if `DATABASE_URL` is not a
  PostgreSQL URL with a host.
- **compose.sprint4.yml:** local-only PostgreSQL 17 + API, published on 127.0.0.1 only.

Environment variables (`.env.example`):

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | yes (hosted) | managed PostgreSQL URL; keep `sslmode=require` |
| `JWT_SECRET_KEY` | yes | random, 32+ characters |
| `PORT` | no | listen port, default 8000; most hosts inject it |
| `FORWARDED_ALLOW_IPS` | no | proxy IPs trusted for `X-Forwarded-*`; set to the host's load balancer |
| `DB_NAME` | no | local fallback database when `DATABASE_URL` is unset |
| `LOCAL_PG_PASSWORD` | compose only | password for the local test database |

Health checks: `/health` (process up) and `/health/database` (PostgreSQL reachable, 503 otherwise).

## Task 9.2: migrations and deployment procedure

`scripts/migrate_sprint4.py` applies, in order: `000` (non-destructive
equivalent of `initialschema.sql`), `003`, `004`, `005`, `006`.

- Dry run by default; nothing connects to a database without `--apply` or `--check`.
- Refuses any file containing `DROP TABLE/SCHEMA/DATABASE` or `TRUNCATE`.
- Records each file and its SHA-256 in `schema_migrations`; a file edited after
  it was applied stops the run.
- Holds a PostgreSQL advisory lock so two deploys cannot migrate at once.
- Each file runs in its own transaction; a failure leaves earlier files applied and nothing half-done.
- Every statement is `IF NOT EXISTS`, so an existing database that already has
  003/004 (applied by hand) is brought under the ledger without changes.

**Never run `initialschema.sql` against a database with data. It drops every table.**

### Deploy steps

1. Provision managed PostgreSQL 13+ (for `gen_random_uuid()`); copy its private, TLS URL.
2. Back up the database (provider snapshot or `pg_dump`).
3. Set `DATABASE_URL`, `JWT_SECRET_KEY` (and `FORWARDED_ALLOW_IPS`) in the host's secret settings, not in the repo.
4. From a release shell or one-off job with those variables:
   ```bash
   python scripts/migrate_sprint4.py            # dry run: lists files and checksums
   python scripts/migrate_sprint4.py --apply    # applies pending migrations
   python scripts/migrate_sprint4.py --check    # must print OK for every file, exit 0
   ```
5. Deploy the container. Confirm `/health` and `/health/database` both return 200.

### Rollback

The migrations only add tables and indexes, so the previous application
version keeps working with the new schema. No down-migration is needed to roll
back the app. Removing the two new tables would delete request and link data
and should only be done deliberately from a backup plan.

### Local verification

```bash
python -m pip install -r requirements.txt
python -m pytest -q
# Optional, against a disposable database:
OMNISTAT_TEST_DATABASE_URL=postgresql://localhost/omnistat_test \
    python -m pytest -q tests/test_sprint4_postgres_integration.py
```

## Integration notes

- **7.2–7.4 (Nicholas, Junior):** the request/approval API should write to
  `inventory_change_requests` using the column names above. Moving a request
  out of `pending` must set `reviewed_by` and `reviewed_at` in the same update
  (enforced by a CHECK constraint).
- **8.1 (Junior):** supplier lead time and pack size are not added here. Linking
  does not need them, so 8.2 is not blocked. Reorder planning (8.3) will need 8.1 and 8.2 together.
- **8.3 / 8.6 (Nicholas):** call `resolve_link()` / `GET /api/product-links` to
  find the sales product for an item; only `status == "linked"` should be used for forecasting.
- **Inventory CRUD:** `inventory.html` on `main` calls `/api/inventory`, but no
  backend route serves it yet. That is not part of these tasks.
- **inventory.html:** contains a duplicated `<script>` opener (around line 110). Left for the page owner to fix; not changed here.
- **HTTPS/CORS (teammate task):** not modified. The container only enables
  uvicorn proxy headers so the app sees the original scheme behind the host's TLS proxy.

## Not done (needs access or approval)

- No hosting account was provisioned and nothing has been deployed.
- No migration has been run on a shared or production database.
- The Docker image has not been built on this machine (Docker daemon not running).
- Team-wide testing (9.5) is not claimed.
