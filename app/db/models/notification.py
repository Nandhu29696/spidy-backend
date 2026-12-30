"""In-app notifications (ported from spidy_personal, adapted to MySQL).

A `Notification` is one item in a person's feed for a household. `dedupe_key`
is unique per household so one due document produces one notification however
many times the feed is derived (§16.9). `NotificationPreference` is one row per
user and channel; a missing row means the channel's built-in default.

This slice is the feed + read-state + per-channel preferences. The SSE stream,
the background scan worker, and push/email delivery are a later slice; here the
feed is derived on demand when it is read.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base
from app.db.types import UTCDateTime, utc_now

NOTIFICATION_KINDS = ("renewal_due", "document_expired", "document_urgent")
NOTIFICATION_CHANNELS = ("in_app", "push", "digest")
# Channel defaults when a user has no preference row. in_app on; push/digest
# off until their delivery is built.
CHANNEL_DEFAULTS = {"in_app": True, "push": False, "digest": False}


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_notifications__tenant_dedupe"),
        Index("ix_notifications__user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # info | high | critical
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, server_default=utc_now())


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(16), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
