"""Device telemetry sync: per-install device info and call-log entries.

The owner's phone pushes these device-signed; the phone number is PII and is
encrypted at rest (scoped by the user's household key). De-duplication uses a
deterministic HMAC (hex), never the plaintext. Capture on the phone is gated
by the OS `READ_CALL_LOG` permission; this endpoint only stores what arrives.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.core.time import utcnow
from app.db.models.device import Device
from app.db.models.telemetry import CallLogEntry, DeviceInfo
from app.db.models.user import User
from app.db.session import get_db
from app.household.service import household_for
from app.security import fieldcrypt
from app.security.signing import verify_device_signature

router = APIRouter(prefix="/me/telemetry", tags=["telemetry"])

_FIELD = "telemetry.call_number"
_DIRECTIONS = {"incoming", "outgoing", "missed", "voicemail", "rejected", "blocked", "unknown"}


def _same_owner(device: Device, user: User) -> None:
    if device.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not belong to the authenticated account")


class DeviceInfoIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    platform: str | None = Field(default=None, max_length=16)
    manufacturer: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    os_version: str | None = Field(default=None, max_length=40)
    app_version: str | None = Field(default=None, max_length=40)


class CallEntryIn(BaseModel):
    number: str | None = Field(default=None, max_length=40)
    direction: str = Field(default="unknown", max_length=16)
    called_at_ms: int = Field(ge=0)
    duration_s: int = Field(default=0, ge=0)
    contact_name: str | None = Field(default=None, max_length=200)


class CallLogBatchIn(BaseModel):
    device_id: str | None = Field(default=None, max_length=128)
    entries: list[CallEntryIn] = Field(default_factory=list, max_length=2000)


@router.post("/device")
async def upsert_device(
    body: DeviceInfoIn,
    user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    row = await db.scalar(
        select(DeviceInfo).where(DeviceInfo.user_id == user.id, DeviceInfo.device_id == body.device_id))
    now = utcnow()
    if row is None:
        row = DeviceInfo(user_id=user.id, device_id=body.device_id, first_seen_at=now)
        db.add(row)
    row.platform = body.platform
    row.manufacturer = body.manufacturer
    row.model = body.model
    row.os_version = body.os_version
    row.app_version = body.app_version
    row.last_seen_at = now
    await db.commit()
    return {"ok": True, "device_id": body.device_id}


@router.post("/call-log")
async def sync_call_log(
    body: CallLogBatchIn,
    user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    household = await household_for(db, user.id)
    if household is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No household yet — finish setup first.")
    scope = household.id

    stored = 0
    for e in body.entries:
        number = (e.number or "").strip() or None
        direction = e.direction if e.direction in _DIRECTIONS else "unknown"
        called_at = datetime.fromtimestamp(e.called_at_ms / 1000, tz=timezone.utc)
        enc = await fieldcrypt.seal(db, scope, _FIELD, number)
        entry = CallLogEntry(
            user_id=user.id,
            device_id=body.device_id,
            number_enc=enc,
            number_hmac=fieldcrypt.lookup_hash(scope, number).hex() if number else None,
            number_last4=fieldcrypt.last4(number) if number else None,
            contact_name=(e.contact_name or None),
            direction=direction,
            called_at=called_at,
            duration_s=e.duration_s,
        )
        try:
            async with db.begin_nested():
                db.add(entry)
            stored += 1
        except IntegrityError:
            # Already synced (unique dedup key) — ignore this duplicate.
            pass
    await db.commit()
    return {"received": len(body.entries), "stored": stored}


@router.get("/call-log")
async def list_call_log(
    limit: int = 100,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    limit = max(1, min(limit, 500))
    household = await household_for(db, user.id)
    rows = (await db.scalars(
        select(CallLogEntry).where(CallLogEntry.user_id == user.id)
        .order_by(CallLogEntry.called_at.desc()).limit(limit))).all()
    items = []
    for r in rows:
        number = None
        if household is not None and r.number_enc is not None:
            number = await fieldcrypt.unseal(db, household.id, _FIELD, r.number_enc)
        items.append({
            "id": str(r.id),
            "number": number,
            "number_last4": r.number_last4,
            "contact_name": r.contact_name,
            "direction": r.direction,
            "called_at": r.called_at.isoformat() if r.called_at else None,
            "duration_s": r.duration_s,
        })
    return {"items": items, "count": len(items)}


@router.get("/devices")
async def list_devices(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rows = (await db.scalars(
        select(DeviceInfo).where(DeviceInfo.user_id == user.id)
        .order_by(DeviceInfo.last_seen_at.desc()))).all()
    return {"items": [{
        "device_id": r.device_id,
        "platform": r.platform,
        "manufacturer": r.manufacturer,
        "model": r.model,
        "os_version": r.os_version,
        "app_version": r.app_version,
        "first_seen_at": r.first_seen_at.isoformat() if r.first_seen_at else None,
        "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
    } for r in rows]}
