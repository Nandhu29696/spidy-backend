"""Notification feed: derive-on-read, read-state, and per-channel preferences.

Until the background scan worker and SSE stream are built, the feed is derived
when it is read: we look at the household's documents, and every expired or
soon-expiring one becomes (or updates) a notification for the signed-in person.
`dedupe_key` keeps that idempotent, so reading the feed twice does not pile up
duplicates. Marking read and the channel preferences are ordinary stored state.
"""

import uuid
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.rules import DOC_LABELS
from app.compliance.service import uae_today
from app.core.time import utcnow
from app.db.models.family import FamilyGroup, FamilyMember
from app.db.models.notification import (
    CHANNEL_DEFAULTS,
    NOTIFICATION_CHANNELS,
    Notification,
    NotificationPreference,
)
from app.household.service import document_status, list_members_with_docs

# A document this many days or fewer from expiry (or already expired) is worth a
# notification. Beyond this it is not in the feed yet.
_LEAD_DAYS = 60

_SEVERITY = {"expired": "critical", "urgent": "high", "due": "info"}


def notification_out(n: Notification) -> dict:
    return {
        "id": str(n.id),
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "link": n.link,
        "severity": n.severity,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


def _derive_rows(
    household_id: uuid.UUID, user_id: uuid.UUID, member: FamilyMember, doc, today: date,
) -> dict | None:
    days_left = (doc.expiry_date - today).days
    status = document_status(doc.doc_type, days_left)
    if status not in ("expired", "urgent", "due"):
        return None
    if status != "expired" and days_left > _LEAD_DAYS:
        return None
    label = DOC_LABELS.get(doc.doc_type, doc.doc_type)
    if status == "expired":
        kind, title = "document_expired", f"{member.full_name}'s {label} has expired"
        body = f"It expired {abs(days_left)} day{'s' if abs(days_left) != 1 else ''} ago. Time to renew."
    elif status == "urgent":
        kind, title = "document_urgent", f"{member.full_name}'s {label} expires soon"
        body = f"Only {days_left} day{'s' if days_left != 1 else ''} left. Start the renewal now."
    else:
        kind, title = "renewal_due", f"{member.full_name}'s {label} is coming up"
        body = f"Expires in {days_left} days ({doc.expiry_date.isoformat()})."
    return {
        "id": uuid.uuid4(),
        "tenant_id": household_id,
        "user_id": user_id,
        "kind": kind,
        "title": title[:200],
        "body": body[:500],
        "link": f"/documents/{doc.id}",
        "severity": _SEVERITY[status],
        # One notification per document per status bucket: if a "due" doc becomes
        # "expired" that is a new, distinct notification.
        "dedupe_key": f"doc:{doc.id}:{status}",
    }


async def derive(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID) -> None:
    """Add notifications for the person from the household's documents.
    Idempotent on (tenant_id, dedupe_key): a key that already exists is left
    untouched (its read-state is kept); only new keys are inserted. Written
    dialect-neutrally so it runs on both MySQL and the SQLite test harness."""
    today = uae_today()
    rows: list[dict] = []
    for member, docs in await list_members_with_docs(db, household.id):
        for doc in docs:
            row = _derive_rows(household.id, user_id, member, doc, today)
            if row is not None:
                rows.append(row)
    if not rows:
        return
    existing = set((await db.scalars(select(Notification.dedupe_key).where(
        Notification.tenant_id == household.id, Notification.user_id == user_id,
        Notification.dedupe_key.in_([r["dedupe_key"] for r in rows])))).all())
    fresh = [Notification(**r) for r in rows if r["dedupe_key"] not in existing]
    if fresh:
        db.add_all(fresh)
        await db.commit()


async def feed(
    db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID, *, unread_only: bool, limit: int,
) -> dict:
    mine = and_(Notification.tenant_id == household.id, Notification.user_id == user_id)
    query = select(Notification).where(mine)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = (await db.scalars(
        query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit))).all()
    unread = await db.scalar(
        select(func.count()).select_from(Notification).where(mine, Notification.read_at.is_(None)))
    return {"items": [notification_out(n) for n in rows], "unread": int(unread or 0)}


async def mark_read(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID, notification_id: uuid.UUID) -> bool:
    n = await db.scalar(select(Notification).where(
        Notification.id == notification_id, Notification.tenant_id == household.id, Notification.user_id == user_id))
    if n is None:
        return False
    if n.read_at is None:
        n.read_at = utcnow()
        await db.commit()
    return True


async def mark_all_read(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID) -> int:
    rows = (await db.scalars(select(Notification).where(
        Notification.tenant_id == household.id, Notification.user_id == user_id,
        Notification.read_at.is_(None)))).all()
    now = utcnow()
    for n in rows:
        n.read_at = now
    if rows:
        await db.commit()
    return len(rows)


async def preferences(db: AsyncSession, user_id: uuid.UUID) -> dict:
    rows = {p.channel: p.enabled for p in (await db.scalars(
        select(NotificationPreference).where(NotificationPreference.user_id == user_id))).all()}
    return {"channels": {c: rows.get(c, CHANNEL_DEFAULTS[c]) for c in NOTIFICATION_CHANNELS}}


async def set_preference(db: AsyncSession, user_id: uuid.UUID, channel: str, enabled: bool) -> dict:
    existing = await db.scalar(select(NotificationPreference).where(
        NotificationPreference.user_id == user_id, NotificationPreference.channel == channel))
    if existing is None:
        db.add(NotificationPreference(user_id=user_id, channel=channel, enabled=enabled))
    else:
        existing.enabled = enabled
    await db.commit()
    return await preferences(db, user_id)
