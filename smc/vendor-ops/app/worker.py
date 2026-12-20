"""Side-effect worker: notification outbox + reconciliation.

Design decision (supersedes Plan B's Celery+Redis sketch): at <=200 customers
the worker tier is a cron job calling POST /ops/outbox/process (or
`python -m app.worker`). Same at-least-once semantics, two fewer services.

Transports are pluggable so tests run hermetically:
- SMTPEmailTransport: welcome emails (SMTP_* env vars).
- DiscordWebhookTransport: posts grant/revoke notices to a private ops
  channel (DISCORD_WEBHOOK_URL). True automatic ROLE assignment needs the
  member's Discord user id, which checkout doesn't collect — post-launch;
  the welcome email carries the invite link meanwhile.
"""

from __future__ import annotations

import datetime as dt
import os
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Entitlement,
    EntitlementStatus,
    Notification,
    NotificationKind,
    NotificationStatus,
    OpsAction,
    OpsItem,
)

MAX_ATTEMPTS = 5


class Transport(Protocol):  # pragma: no cover - interface
    def send(self, notification: Notification) -> None: ...


class SMTPEmailTransport:
    def __init__(self) -> None:
        self.host = os.environ["SMTP_HOST"]
        self.port = int(os.environ.get("SMTP_PORT", "587"))
        self.user = os.environ.get("SMTP_USER", "")
        self.password = os.environ.get("SMTP_PASSWORD", "")
        self.sender = os.environ["SMTP_FROM"]

    def send(self, notification: Notification) -> None:
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = notification.recipient
        msg["Subject"] = notification.subject
        msg.set_content(notification.body)
        with smtplib.SMTP(self.host, self.port) as smtp:
            smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(msg)


class DiscordWebhookTransport:
    def __init__(self) -> None:
        self.url = os.environ["DISCORD_WEBHOOK_URL"]

    def send(self, notification: Notification) -> None:
        resp = httpx.post(self.url, json={"content": notification.body}, timeout=15)
        resp.raise_for_status()


def default_transports() -> dict[NotificationKind, Transport]:
    out: dict[NotificationKind, Transport] = {}
    if os.environ.get("SMTP_HOST"):
        out[NotificationKind.welcome_email] = SMTPEmailTransport()
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        out[NotificationKind.discord_notify] = DiscordWebhookTransport()
    return out


@dataclass
class OutboxResult:
    sent: int
    failed: int
    skipped_no_transport: int


def process_outbox(
    session: Session, transports: dict[NotificationKind, Transport] | None = None
) -> OutboxResult:
    transports = default_transports() if transports is None else transports
    pending = (
        session.execute(
            select(Notification).where(
                Notification.status == NotificationStatus.pending,
                Notification.attempts < MAX_ATTEMPTS,
            )
        )
        .scalars()
        .all()
    )
    sent = failed = skipped = 0
    for n in pending:
        transport = transports.get(n.kind)
        if transport is None:
            skipped += 1  # stays pending until the transport is configured
            continue
        n.attempts += 1
        try:
            transport.send(n)
            n.status = NotificationStatus.sent
            n.sent_at = dt.datetime.now(dt.UTC)
            sent += 1
        except Exception as exc:  # noqa: BLE001 - outbox must record, not crash
            n.last_error = str(exc)[:500]
            if n.attempts >= MAX_ATTEMPTS:
                n.status = NotificationStatus.failed
            failed += 1
    session.commit()
    return OutboxResult(sent=sent, failed=failed, skipped_no_transport=skipped)


@dataclass
class DriftReport:
    missing_access: list[str]   # active entitlement, NOT in the TradingView list
    stale_access: list[str]     # in the TradingView list, NO active entitlement
    ops_items_created: int


def reconcile(session: Session, tv_access_list: list[str]) -> DriftReport:
    """Compare active entitlements against the TradingView 'Manage access'
    list (pasted by the operator — there is no API). Drift lands in the same
    ops queue as ordinary grants/revokes so it cannot be missed."""
    snapshot = {u.strip().lower() for u in tv_access_list if u.strip()}
    active = (
        session.execute(
            select(Entitlement).where(Entitlement.status == EntitlementStatus.active)
        )
        .scalars()
        .all()
    )
    active_by_name = {e.tv_username.strip().lower(): e for e in active}

    missing = sorted(set(active_by_name) - snapshot)
    stale = sorted(snapshot - set(active_by_name))

    created = 0
    for name in missing:
        ent = active_by_name[name]
        session.add(
            OpsItem(
                action=OpsAction.grant, tv_username=ent.tv_username,
                tier=ent.tier, reason="reconciliation:missing_access",
            )
        )
        created += 1
    for name in stale:
        from app.models import Tier

        session.add(
            OpsItem(
                action=OpsAction.revoke, tv_username=name,
                tier=Tier.pro, reason="reconciliation:stale_access",
            )
        )
        created += 1
    session.commit()
    return DriftReport(missing_access=missing, stale_access=stale, ops_items_created=created)


if __name__ == "__main__":  # pragma: no cover - cron entry point
    from app.db import get_session, init_db

    init_db()
    s = get_session()
    try:
        print(process_outbox(s))
    finally:
        s.close()
