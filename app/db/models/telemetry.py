"""Device telemetry: per-install device info and call-log entries.

Captured by the owner's phone and synced to their own account. The phone
number is PII, so it is encrypted at rest (field envelope encryption, scoped
by the user's household key, like document numbers and member phones) and a
deterministic HMAC is kept only for de-duplicating re-uploads. Capture is
gated on the device OS `READ_CALL_LOG` permission on the phone; device info
needs no permission. Nothing here is covert — see the mobile app.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, LargeBinary, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base
from app.db.types import UTCDateTime, utc_now


class DeviceInfo(Base):
    """One row per (user, per-install device id). Upserted on each sync."""

    __tablename__ = "device_infos"
    __table_args__ = (UniqueConstraint("user_id", "device_id", name="uq_device_infos_user_device"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    platform: Mapped[str | None] = mapped_column(String(16), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(80), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, server_default=utc_now())
    last_seen_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, server_default=utc_now())


class CallLogEntry(Base):
    """A single call-log row. The number is encrypted; `number_hmac` (hex) is a
    deterministic hash used only to skip duplicates on re-upload."""

    __tablename__ = "call_log_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "number_hmac", "called_at", "direction",
                         name="uq_call_log_dedup"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    number_enc: Mapped[bytes | None] = mapped_column(LargeBinary(255), nullable=True)
    number_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    number_last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # incoming|outgoing|missed|...
    called_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, server_default=utc_now())
