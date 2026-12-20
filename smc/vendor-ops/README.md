# vendor-ops

Payment → entitlement → access stack (Plan B M6). FastAPI service that turns
Lemon Squeezy webhooks into an entitlements table and a **manual ops queue**
for TradingView invite-only access grants/revokes (no public API exists —
the queue is the design, not a stopgap).

## Implemented

- `POST /webhooks/lemonsqueezy` — HMAC-SHA256 verified (raw body,
  `X-Signature`), idempotent by event id, maps products → tiers
  (founding→lifetime Pro, Core, Pro), creates grant/revoke ops items.
- `GET /ops/queue` / `POST /ops/queue/{id}/done` — the manual work list.
- **Admin auth** on all `/ops/*` endpoints: `Authorization: Bearer
  $OPS_ADMIN_TOKEN`, failing CLOSED (503) when unset.
- **Notification outbox** (`notifications` table, written transactionally
  with the webhook): welcome email on grant (states the 12-hour SLA) and
  grant/revoke notices to a Discord ops channel. Sent by
  `POST /ops/outbox/process` or `python -m app.worker` with retry
  accounting (5 attempts → failed). Transports: SMTP (`SMTP_HOST/PORT/
  USER/PASSWORD/FROM`) and Discord webhook (`DISCORD_WEBHOOK_URL`);
  unconfigured transports leave rows pending, never lost. Decision: no
  Celery/Redis at this scale — the worker tier is one cron line.
- **Reconciliation**: `POST /ops/reconcile` with the pasted TradingView
  "Manage access" username list → drift report (missing_access /
  stale_access) and ops-queue items with `reconciliation:*` reasons.
- Founding (lifetime) entitlements are immune to subscription churn events.
- Missing `tv_username` surfaces visibly in the queue instead of dropping.

## Deploy notes

```cron
# nightly outbox + a reminder that reconcile needs the pasted TV list
*/15 * * * *  curl -s -X POST -H "Authorization: Bearer $OPS_ADMIN_TOKEN" https://HOST/ops/outbox/process
```

## Remaining before the M6 gate

- **The live €1 test** (manual, yours): buy → webhook → entitlement → queue
  item → welcome email → cancel → revoke item → refund.
- Alembic migrations once the schema freezes (still SQLite-dev/Postgres-prod
  via `DATABASE_URL`).
- Automatic Discord ROLE assignment needs members' Discord IDs (not collected
  at checkout) — post-launch; the ops-channel notice covers visibility.

## Run

```bash
uv sync --extra dev
uv run pytest
LEMONSQUEEZY_SIGNING_SECRET=... uv run uvicorn app.main:app
```

Set `DATABASE_URL` for Postgres in production; SQLite is the dev default.
**Checkout requirement:** `tv_username` must be a required custom field on
every Lemon Squeezy product — activation friction otherwise (Plan B risk
register).
