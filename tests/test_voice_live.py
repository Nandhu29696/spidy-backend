"""Live voice (Gemini Live) HTTP surface: status gating and the one-time ticket.

Runs on the in-memory SQLite harness. We do not reach Google here; these tests
cover the eligibility checks and that the device-signed ticket is a valid,
short-lived JWT. The WebSocket relay itself is exercised separately with a
scripted upstream.
"""

import uuid

import jwt
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.household import Consent
from app.db.models.user import User
from app.voice import live as livemod
from tests.test_agent import _post_signed, _signup_login_and_register_device


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _grant_voice_consent(db: AsyncSession, email: str) -> None:
    user = await db.scalar(select(User).where(User.email == email))
    db.add(Consent(user_id=user.id, purpose=livemod.VOICE_PURPOSE, granted=True))
    await db.commit()


async def test_live_status_off_when_server_off(client: AsyncClient, monkeypatch) -> None:
    """When live voice is not turned on on the server, status says so."""
    monkeypatch.setattr(livemod, "_server_on", lambda: False)
    token, _, _ = await _signup_login_and_register_device(client, "live_off@example.com")
    body = (await client.get("/api/v1/me/voice/live", headers=_auth(token))).json()
    assert body["available"] is False
    assert body["reason"] == "live_voice_off"
    assert body["model"] is None
    assert body["max_seconds"] == 420


async def test_live_status_needs_voice_consent(client: AsyncClient, monkeypatch) -> None:
    """Server on + AI allowed (dev harness) but the person's own Live-voice consent is off."""
    monkeypatch.setattr(livemod, "_server_on", lambda: True)
    token, _, _ = await _signup_login_and_register_device(client, "live_noconsent@example.com")
    body = (await client.get("/api/v1/me/voice/live", headers=_auth(token))).json()
    assert body["available"] is False
    assert body["reason"] == "voice_consent_off"
    assert body["model"] == get_settings().live_model  # "gemini-3.8-live"


async def test_live_ticket_refused_when_off(client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(livemod, "_server_on", lambda: False)
    token, key, device_id = await _signup_login_and_register_device(client, "ticket_off@example.com")
    resp = await _post_signed(client, "/api/v1/me/voice/live/ticket", key, device_id, token, {})
    assert resp.status_code == 404
    assert "not turned on" in resp.json()["detail"].lower()


async def test_live_ticket_issues_when_on_and_consented(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr(livemod, "_server_on", lambda: True)
    email = "ticket_ok@example.com"
    token, key, device_id = await _signup_login_and_register_device(client, email)
    await _grant_voice_consent(db_session, email)

    status_body = (await client.get("/api/v1/me/voice/live", headers=_auth(token))).json()
    assert status_body["available"] is True and status_body["reason"] is None

    resp = await _post_signed(client, "/api/v1/me/voice/live/ticket", key, device_id, token, {})
    assert resp.status_code == 200
    body = resp.json()
    assert body["protocol"] == "spidy.live"
    assert body["path"] == "/api/v1/me/voice/live/socket"
    assert body["expires_in"] == 60 and body["max_seconds"] == 420

    s = get_settings()
    claims = jwt.decode(body["ticket"], s.jwt_secret, algorithms=[s.jwt_algorithm])
    assert claims["type"] == "live_voice"
    user = await db_session.scalar(select(User).where(User.email == email))
    assert claims["sub"] == str(user.id)
    assert claims["device_id"] == device_id
    assert uuid.UUID(claims["jti"])  # a nonce, so the socket can one-time it
    assert claims["exp"] - claims["iat"] == 60
