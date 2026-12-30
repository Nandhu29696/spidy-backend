"""Personal household: the family group and its people (SPIDY Personal parity).

Ported from spidy_personal's `compliance.py` (FamilyGroup, FamilyMember) into
this repo's MySQL backend. A household's **tenant id is its own id**
(`family_groups.id`); a user reaches it through an active membership
(`app/db/membership.py`). These are the personal counterparts to the business
`companies`/`employees` tables, which stay as they are.
"""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, ForeignKey, LargeBinary, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utc_now


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FamilyGroup(Base):
    """A household. Its id is the tenant id every household-scoped row carries."""

    __tablename__ = "family_groups"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    emirate: Mapped[str] = mapped_column(String(32), nullable=False, default="Dubai")
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, server_default=utc_now())
    # Wrapped per-household data-encryption key (field encryption); optional.
    dek_wrapped: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    dek_key_version: Mapped[str | None] = mapped_column(String(32), nullable=True)


class FamilyMember(Base):
    """A person in the household (an account may be linked to one via membership)."""

    __tablename__ = "family_members"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    nationality: Mapped[str | None] = mapped_column(String(100), nullable=True)
    relationship: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sponsor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("family_members.id", ondelete="SET NULL"), nullable=True
    )
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    is_emergency_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, server_default=utc_now())
