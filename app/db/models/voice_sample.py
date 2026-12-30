"""The owner's voice sample for cloning (ADR 0041).

One row per user: the reference recording the AI's replies will be spoken in.
The audio itself is NOT in the database — it is AES-256-GCM encrypted under a
per-user voice data key (VOICE_DEK) and written to a file under the configured
voice-sample directory; this row holds the metadata and the wrapped key. The
upload is gated on the `voice_clone` consent (the audio leaves the phone only
after the person agrees), see app/voice/clone.py.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, LargeBinary, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base
from app.db.types import UTCDateTime, utc_now


class VoiceSample(Base):
    __tablename__ = "voice_samples"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    format: Mapped[str] = mapped_column(String(8), nullable=False)  # wav | m4a | ...
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # plaintext size
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_path: Mapped[str] = mapped_column(String(300), nullable=False)
    dek_wrapped: Mapped[bytes] = mapped_column(LargeBinary(255), nullable=False)
    dek_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, server_default=utc_now())
