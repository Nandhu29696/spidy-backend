import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utc_now

if TYPE_CHECKING:
    from app.db.models.user import User


class Reminder(Base):
    """A user reminder (§14: V1 = "a reminder with a date", no Important Days
    intelligence yet; §35.2: reminders table).

    KNOWN GAP: `title` is stored in plaintext. §10.4 requires AES-256-GCM
    envelope encryption for persistent sensitive data (`title_enc` in the
    canonical schema) — not implemented here; see backend/README.md. This
    table intentionally has no other content fields until that's in place.
    """

    __tablename__ = "reminders"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    recurrence: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")  # active | done | deleted
    created_via: Mapped[str] = mapped_column(String(32), nullable=False, default="agent")
    # Personal (ADR 0008): a reminder with an alarm mirrors a Task in Plan; the
    # task is the item, this row holds only the alarm and follows the task.
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=utc_now())

    user: Mapped["User"] = relationship(back_populates="reminders")
