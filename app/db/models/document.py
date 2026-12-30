"""Personal document vault (P4): a family member's documents with DC2 fields
(ADR 0010). Ported from spidy_personal; MySQL types from app.db.types.

The number is stored only as AES-256-GCM ciphertext under the household's
data key, a keyed hash for exact lookup, and the last 4 characters.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import Date, ForeignKey, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base
from app.db.types import UTCDateTime, utc_now


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # The household, kept on the row itself so RLS needs no join (ADR 0019).
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("family_members.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False)  # passport | residence_visa | emirates_id
    number_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    number_hmac: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True, index=True)
    number_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, server_default=utc_now())
    # Phase 2 (P4): edits are recorded; deletion is an approved L3 action in the app, and soft.
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
