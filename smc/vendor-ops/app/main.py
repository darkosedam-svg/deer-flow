from __future__ import annotations

import datetime as dt
import hmac
import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

from app.db import get_session, init_db
from app.models import Notification, OpsItem, OpsStatus
from app.webhooks import process_event, verify_signature
from app.worker import process_outbox, reconcile

app = FastAPI(title="vendor-ops")

ADMIN_TOKEN_ENV = "OPS_ADMIN_TOKEN"


def require_admin(authorization: str = Header(default="")) -> None:
    """Bearer auth for /ops/*. Fails CLOSED: with no token configured the
    endpoints are unavailable, never open."""
    token = os.environ.get(ADMIN_TOKEN_ENV, "")
    if not token:
        raise HTTPException(status_code=503, detail=f"{ADMIN_TOKEN_ENV} not configured")
    expected = f"Bearer {token}"
    if not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="invalid admin token")


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.post("/webhooks/lemonsqueezy")
async def lemonsqueezy_webhook(request: Request, x_signature: str = Header(default="")) -> dict:
    raw = await request.body()
    if not verify_signature(raw, x_signature):
        raise HTTPException(status_code=401, detail="invalid signature")
    session = get_session()
    try:
        result = process_event(session, raw)
    finally:
        session.close()
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "bad payload"))
    return result


@app.get("/ops/queue", dependencies=[Depends(require_admin)])
def ops_queue(status: str = "pending") -> list[dict]:
    session = get_session()
    try:
        items = (
            session.query(OpsItem)
            .filter(OpsItem.status == OpsStatus(status))
            .order_by(OpsItem.created_at)
            .all()
        )
        return [
            {
                "id": i.id,
                "action": i.action.value,
                "tv_username": i.tv_username,
                "tier": i.tier.value,
                "reason": i.reason,
                "created_at": i.created_at.isoformat(),
            }
            for i in items
        ]
    finally:
        session.close()


@app.post("/ops/queue/{item_id}/done", dependencies=[Depends(require_admin)])
def ops_done(item_id: int) -> dict:
    """Mark a grant/revoke as performed in the TradingView 'Manage access' UI."""
    session = get_session()
    try:
        item = session.get(OpsItem, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="no such item")
        item.status = OpsStatus.done
        item.done_at = dt.datetime.now(dt.UTC)
        session.commit()
        return {"ok": True}
    finally:
        session.close()


class ReconcileBody(BaseModel):
    usernames: list[str]  # pasted from TradingView's "Manage access" list


@app.post("/ops/reconcile", dependencies=[Depends(require_admin)])
def ops_reconcile(body: ReconcileBody) -> dict:
    """Nightly (or on-demand) drift check: active entitlements vs the actual
    TradingView access list. Drift becomes ops-queue items."""
    session = get_session()
    try:
        report = reconcile(session, body.usernames)
        return {
            "missing_access": report.missing_access,
            "stale_access": report.stale_access,
            "ops_items_created": report.ops_items_created,
        }
    finally:
        session.close()


@app.post("/ops/outbox/process", dependencies=[Depends(require_admin)])
def ops_outbox_process() -> dict:
    """Cron target: send pending notifications via configured transports."""
    session = get_session()
    try:
        result = process_outbox(session)
        return {
            "sent": result.sent,
            "failed": result.failed,
            "skipped_no_transport": result.skipped_no_transport,
        }
    finally:
        session.close()


@app.get("/ops/outbox", dependencies=[Depends(require_admin)])
def ops_outbox(status: str = "pending") -> list[dict]:
    session = get_session()
    try:
        rows = (
            session.query(Notification)
            .filter(Notification.status == status)
            .order_by(Notification.created_at)
            .all()
        )
        return [
            {
                "id": n.id,
                "kind": n.kind.value,
                "recipient": n.recipient,
                "subject": n.subject,
                "attempts": n.attempts,
                "last_error": n.last_error,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ]
    finally:
        session.close()
