"""Owner voice-clone sample: upload, status, delete (ADR 0041).

The app records the owner reading a short passage and uploads the raw audio as
the request body (device-signed; the signature already covers the body bytes).
The upload is refused unless the `voice_clone` consent is granted — the audio
leaves the phone only after the person agrees. At rest the audio is AES-256-GCM
encrypted under a per-user voice data key (VOICE_DEK) and stored as a file; the
database keeps only metadata and the wrapped key.

This is the capture + storage half. Hosting a TTS model that turns this sample
into spoken replies (on the VPS) is a later slice; nothing here loads a model.
"""

import os
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.core.config import get_settings
from app.db.models.device import Device
from app.db.models.user import User
from app.db.models.voice_sample import VoiceSample
from app.db.session import get_db
from app.household.service import consent_state
from app.security.fieldcrypt import VOICE_DEK, key_provider, key_ring
from app.security.signing import verify_device_signature

router = APIRouter(prefix="/me/voice", tags=["voice"])

_VERSION = b"\x01"
_ALLOWED_FORMATS = {"wav", "m4a", "aac", "mp3", "ogg"}
_MIN_BYTES = 8_000  # anything smaller isn't a usable sample


def _same_owner(device: Device, user: User) -> None:
    if device.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not belong to the authenticated account")


def _aad(user_id: uuid.UUID) -> bytes:
    return user_id.bytes + b"|voice-sample"


def _path_for(user_id: uuid.UUID) -> Path:
    base = Path(get_settings().voice_sample_dir)
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{user_id}.bin"


def _status(sample: VoiceSample | None) -> dict:
    if sample is None:
        return {"exists": False}
    return {
        "exists": True,
        "format": sample.format,
        "duration_ms": sample.duration_ms,
        "bytes": sample.byte_size,
        "sample_rate": sample.sample_rate,
        "created_at": sample.created_at.isoformat() if sample.created_at else None,
    }


async def _consented(db: AsyncSession, user_id: uuid.UUID) -> bool:
    row = await consent_state(db, user_id, "voice_clone")
    return bool(row and row.granted)


def store_audio(user_id: uuid.UUID, audio: bytes) -> tuple[bytes, str, str]:
    """Encrypt the audio under a fresh per-user voice DEK and write it. Returns
    (wrapped_dek, key_version, storage_path)."""
    dek = os.urandom(32)
    provider = key_provider()
    wrapped = provider.wrap(dek, user_id, VOICE_DEK)
    nonce = os.urandom(12)
    blob = _VERSION + nonce + AESGCM(dek).encrypt(nonce, audio, _aad(user_id))
    path = _path_for(user_id)
    path.write_bytes(blob)
    return wrapped, provider.key_version, str(path)


def load_audio(sample: VoiceSample) -> bytes:
    """Decrypt and return the stored sample (for the TTS host, a later slice)."""
    blob = Path(sample.storage_path).read_bytes()
    dek, _ = key_ring().unwrap(sample.dek_wrapped, sample.user_id, sample.dek_key_version, VOICE_DEK)
    return AESGCM(dek).decrypt(blob[1:13], blob[13:], _aad(sample.user_id))


@router.get("/sample")
async def voice_sample_status(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    sample = await db.get(VoiceSample, user.id)
    return {**_status(sample), "consented": await _consented(db, user.id)}


@router.post("/sample", status_code=status.HTTP_201_CREATED)
async def upload_voice_sample(
    request: Request,
    user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    if not await _consented(db, user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Recording your voice for cloning needs your consent (grant 'voice_clone' first).")

    fmt = (request.headers.get("x-audio-format") or "wav").lower()
    if fmt not in _ALLOWED_FORMATS:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"Unsupported audio format '{fmt}'")
    audio = await request.body()
    settings = get_settings()
    if len(audio) < _MIN_BYTES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The recording is too short to use.")
    if len(audio) > settings.voice_sample_max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "The recording is too large.")

    def _int_header(name: str) -> int | None:
        raw = request.headers.get(name)
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None

    wrapped, key_version, path = store_audio(user.id, audio)
    sample = await db.get(VoiceSample, user.id)
    if sample is None:
        sample = VoiceSample(user_id=user.id)
        db.add(sample)
    sample.format = fmt
    sample.byte_size = len(audio)
    sample.duration_ms = _int_header("x-audio-duration-ms") or 0
    sample.sample_rate = _int_header("x-audio-sample-rate")
    sample.storage_path = path
    sample.dek_wrapped = wrapped
    sample.dek_key_version = key_version
    await db.commit()
    await db.refresh(sample)
    return _status(sample)


@router.delete("/sample", status_code=status.HTTP_200_OK)
async def delete_voice_sample(
    user: User = Depends(get_current_user),
    device: Device = Depends(verify_device_signature),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _same_owner(device, user)
    sample = await db.get(VoiceSample, user.id)
    if sample is not None:
        try:
            Path(sample.storage_path).unlink(missing_ok=True)
        except OSError:
            pass
        await db.delete(sample)
        await db.commit()
    return {"deleted": True}
