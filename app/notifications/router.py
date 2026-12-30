"""Notifications API: the feed, read-state, and per-channel preferences.

Reads need a bearer token; writes also need the device-signed headers (§10.6).
The SSE stream, the background scan worker and push/email delivery are a later
slice — see app/notifications/service.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models.device import Device
from app.db.models.family import FamilyGroup
from app.db.models.notification import NOTIFICATION_CHANNELS
from app.db.models.user import User
from app.db.session import get_db
from app.household.access import need
from app.notifications import service as ns
from app.security.signing import verify_device_signature

router = APIRouter(tags=["notifications"])
H = "/households/{household_id}"


def _same_owner(device: Device, user: User) -> None:
    if device.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not belong to the authenticated account")


class PreferenceIn(BaseModel):
    channel: str
    enabled: bool


@router.get(H + "/notifications")
async def list_notifications(
    unread_only: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    household: FamilyGroup = Depends(need("notifications.read")),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    """The person's notifications for this household. Derived on read from the
    household's documents (no background worker yet), then returned newest first
    with the unread count."""
    await ns.derive(db, household, user.id)
    return await ns.feed(db, household, user.id, unread_only=unread_only, limit=limit)


@router.post(H + "/notifications/read-all")
async def read_all_notifications(
    household: FamilyGroup = Depends(need("notifications.read")), user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature), db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    marked = await ns.mark_all_read(db, household, user.id)
    return {"marked": marked}


@router.post(H + "/notifications/{notification_id}/read")
async def read_notification(
    notification_id: uuid.UUID,
    household: FamilyGroup = Depends(need("notifications.read")), user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature), db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    if not await ns.mark_read(db, household, user.id, notification_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such notification")
    return {"ok": True}


@router.get("/me/notification-preferences")
async def my_notification_preferences(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    return await ns.preferences(db, user.id)


@router.patch("/me/notification-preferences")
async def set_notification_preference(
    payload: PreferenceIn, user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature), db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    if payload.channel not in NOTIFICATION_CHANNELS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown channel")
    return await ns.set_preference(db, user.id, payload.channel, payload.enabled)
