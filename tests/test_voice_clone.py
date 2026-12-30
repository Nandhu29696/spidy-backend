"""Owner voice-clone sample: upload gated on consent, encrypted at rest."""

import json
import os

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.voice_sample import VoiceSample
from app.voice.clone import load_audio
from tests.signing_helper import sign_headers
from tests.test_agent import _signup_login_and_register_device


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _put_signed(client, path, key, device_id, token, json_body):
    body = json.dumps(json_body).encode("utf-8")
    headers = sign_headers(key, device_id=device_id, method="PUT", path=path, body=body)
    headers["Authorization"] = f"Bearer {token}"
    headers["Content-Type"] = "application/json"
    return await client.put(path, content=body, headers=headers)


async def _upload_sample(client, key, device_id, token, audio: bytes):
    path = "/api/v1/me/voice/sample"
    headers = sign_headers(key, device_id=device_id, method="POST", path=path, body=audio)
    headers["Authorization"] = f"Bearer {token}"
    headers["Content-Type"] = "application/octet-stream"
    headers["X-Audio-Format"] = "wav"
    headers["X-Audio-Duration-Ms"] = "42000"
    headers["X-Audio-Sample-Rate"] = "16000"
    return await client.post(path, content=audio, headers=headers)


async def test_voice_sample_requires_consent_then_stores_encrypted(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "vc1@example.com")
    audio = b"RIFF" + os.urandom(40_000)

    # Without the voice_clone consent, the upload is refused.
    refused = await _upload_sample(client, key, device_id, token, audio)
    assert refused.status_code == 403, refused.text

    status = (await client.get("/api/v1/me/voice/sample", headers=_auth(token))).json()
    assert status["exists"] is False and status["consented"] is False

    # Grant consent, then upload succeeds.
    granted = await _put_signed(client, "/api/v1/me/consents/voice_clone", key, device_id, token, {"granted": True})
    assert granted.status_code == 200, granted.text
    up = await _upload_sample(client, key, device_id, token, audio)
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["exists"] is True and body["bytes"] == len(audio)
    assert body["duration_ms"] == 42000 and body["sample_rate"] == 16000 and body["format"] == "wav"

    # The stored file is encrypted (not the plaintext) and decrypts back to it.
    sample = await db_session.scalar(select(VoiceSample))
    assert sample is not None
    with open(sample.storage_path, "rb") as fh:
        on_disk = fh.read()
    assert on_disk != audio and len(on_disk) > len(audio)  # version + nonce + GCM tag
    assert load_audio(sample) == audio


async def test_voice_sample_rejects_tiny_and_can_be_deleted(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "vc2@example.com")
    await _put_signed(client, "/api/v1/me/consents/voice_clone", key, device_id, token, {"granted": True})

    tiny = await _upload_sample(client, key, device_id, token, b"tiny")
    assert tiny.status_code == 422  # too short to use

    ok = await _upload_sample(client, key, device_id, token, b"RIFF" + os.urandom(20_000))
    assert ok.status_code == 201

    path = "/api/v1/me/voice/sample"
    headers = sign_headers(key, device_id=device_id, method="DELETE", path=path, body=b"")
    headers["Authorization"] = f"Bearer {token}"
    deleted = await client.request("DELETE", path, headers=headers)
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    after = (await client.get(path, headers=_auth(token))).json()
    assert after["exists"] is False
