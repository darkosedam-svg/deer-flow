"""M6 completion tests: admin auth, notification outbox + worker, reconciliation."""

from app.db import get_session
from app.models import Notification, NotificationKind, NotificationStatus
from app.worker import MAX_ATTEMPTS, process_outbox
from tests.test_webhook import ADMIN, make_event, post  # fixture via conftest-style import
from tests.test_webhook import client as client  # noqa: F401  (reuse fixture)


class FakeTransport:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.sent: list[str] = []

    def send(self, notification) -> None:
        if self.fail:
            raise RuntimeError("boom")
        self.sent.append(notification.recipient)


# ─────────────────────────── Admin auth ───────────────────────────

def test_ops_requires_token(client):  # noqa: F811
    assert client.get("/ops/queue", headers={"Authorization": ""}).status_code == 401
    assert client.get("/ops/queue", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/ops/queue").status_code == 200  # fixture default header


def test_ops_fails_closed_without_configured_token(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPS_ADMIN_TOKEN")
    resp = client.get("/ops/queue", headers={"Authorization": f"Bearer {ADMIN}"})
    assert resp.status_code == 503


def test_webhook_needs_no_admin_token(client):  # noqa: F811
    resp = post(client, make_event("order_created", "evt-1"))
    assert resp.status_code == 200


# ──────────────────────── Outbox enqueue + worker ────────────────────────

def test_grant_enqueues_welcome_email_and_discord_notice(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1"))
    outbox = client.get("/ops/outbox").json()
    kinds = sorted(n["kind"] for n in outbox)
    assert kinds == ["discord_notify", "welcome_email"]
    welcome = next(n for n in outbox if n["kind"] == "welcome_email")
    assert welcome["recipient"] == "buyer@example.com"
    assert "12 hours" in welcome["subject"]  # the published SLA, not "instant"


def test_revoke_enqueues_discord_notice(client):  # noqa: F811
    post(client, make_event("subscription_created", "evt-1", variant="Core Monthly"))
    post(client, make_event("subscription_cancelled", "evt-2", variant="Core Monthly"))
    outbox = client.get("/ops/outbox").json()
    discord_bodies = [n["subject"] for n in outbox if n["kind"] == "discord_notify"]
    assert "grant" in discord_bodies and "revoke" in discord_bodies


def test_process_outbox_sends_and_marks(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1"))
    email_t, discord_t = FakeTransport(), FakeTransport()
    session = get_session()
    try:
        result = process_outbox(
            session,
            {
                NotificationKind.welcome_email: email_t,
                NotificationKind.discord_notify: discord_t,
            },
        )
    finally:
        session.close()
    assert result.sent == 2 and result.failed == 0
    assert email_t.sent == ["buyer@example.com"]
    assert client.get("/ops/outbox").json() == []  # nothing pending
    assert len(client.get("/ops/outbox", params={"status": "sent"}).json()) == 2


def test_outbox_failure_retries_then_marks_failed(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1"))
    bad = {
        NotificationKind.welcome_email: FakeTransport(fail=True),
        NotificationKind.discord_notify: FakeTransport(fail=True),
    }
    session = get_session()
    try:
        for _ in range(MAX_ATTEMPTS):
            process_outbox(session, bad)
        rows = session.query(Notification).all()
        assert all(n.status == NotificationStatus.failed for n in rows)
        assert all(n.attempts == MAX_ATTEMPTS for n in rows)
        assert all("boom" in (n.last_error or "") for n in rows)
    finally:
        session.close()


def test_outbox_without_transport_stays_pending(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1"))
    session = get_session()
    try:
        result = process_outbox(session, {})
    finally:
        session.close()
    assert result.skipped_no_transport == 2
    assert len(client.get("/ops/outbox").json()) == 2  # still pending, 0 attempts burned


# ─────────────────────────── Reconciliation ───────────────────────────

def test_reconcile_detects_both_drift_directions(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1", tv="alice"))
    post(client, make_event("order_created", "evt-2", email="b@x.com", tv="bob"))
    # TradingView list: alice present, bob MISSING, charlie STALE.
    resp = client.post("/ops/reconcile", json={"usernames": ["Alice", "charlie"]})
    body = resp.json()
    assert body["missing_access"] == ["bob"]
    assert body["stale_access"] == ["charlie"]
    assert body["ops_items_created"] == 2
    queue = client.get("/ops/queue").json()
    reasons = {(i["action"], i["tv_username"]): i["reason"] for i in queue}
    assert reasons[("grant", "bob")] == "reconciliation:missing_access"
    assert reasons[("revoke", "charlie")] == "reconciliation:stale_access"


def test_reconcile_clean_list_creates_nothing(client):  # noqa: F811
    post(client, make_event("order_created", "evt-1", tv="alice"))
    before = len(client.get("/ops/queue").json())
    body = client.post("/ops/reconcile", json={"usernames": ["alice"]}).json()
    assert body == {"missing_access": [], "stale_access": [], "ops_items_created": 0}
    assert len(client.get("/ops/queue").json()) == before
