"""Personal parity Phase 2b: the household records API
(/api/v1/households/{id}/... and /api/v1/me/...).

Runs on the in-memory SQLite harness. We create a FamilyGroup household and an
owner Membership for the signed-up user directly (the personal seed that makes
one through the agent is a later slice), then drive the signed CRUD endpoints.
"""

import json
import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.family import FamilyGroup
from app.db.models.membership import Membership, role_id
from app.db.models.user import User
from tests.signing_helper import sign_headers
from tests.test_agent import _post_signed, _signup_login_and_register_device


async def _patch_signed(client, path, private_key, device_id, access_token, json_body):
    body = json.dumps(json_body).encode("utf-8")
    headers = sign_headers(private_key, device_id=device_id, method="PATCH", path=path, body=body)
    headers["Authorization"] = f"Bearer {access_token}"
    headers["Content-Type"] = "application/json"
    return await client.patch(path, content=body, headers=headers)


async def _household_for(db: AsyncSession, email: str) -> FamilyGroup:
    user = await db.scalar(select(User).where(User.email == email))
    household = FamilyGroup(owner_user_id=user.id, name="Test household", emirate="Dubai", synthetic=True)
    db.add(household)
    await db.flush()
    db.add(Membership(tenant_id=household.id, user_id=user.id, role_id=role_id("owner"), status="active"))
    await db.commit()
    return household


async def _setup(client: AsyncClient, db: AsyncSession, email: str):
    token, key, device_id = await _signup_login_and_register_device(client, email)
    household = await _household_for(db, email)
    return token, key, device_id, str(household.id)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_households_lists_the_owner_household(client: AsyncClient, db_session: AsyncSession) -> None:
    token, _, _, hid = await _setup(client, db_session, "hh1@example.com")
    body = (await client.get("/api/v1/households", headers=_auth(token))).json()
    assert len(body) == 1
    assert body[0]["id"] == hid and body[0]["role"] == "owner" and body[0]["primary"] is True
    # The owner role carries the full permission set (seeded on table create).
    assert "members.manage" in body[0]["permissions"] and "finance.write" in body[0]["permissions"]


async def test_member_add_list_and_edit(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id, hid = await _setup(client, db_session, "hh2@example.com")
    add = await _post_signed(client, f"/api/v1/households/{hid}/members", key, device_id, token,
                             {"full_name": "Omar Haddad", "relationship": "self", "phone": "+971 50 123 4567"})
    assert add.status_code == 201, add.text
    member = add.json()
    assert member["full_name"] == "Omar Haddad" and member["phone"] == "+971 50 123 4567"

    listed = (await client.get(f"/api/v1/households/{hid}/members", headers=_auth(token))).json()
    assert [m["full_name"] for m in listed] == ["Omar Haddad"]

    body = await _post_signed(client, f"/api/v1/households/{hid}/members", key, device_id, token,
                              {"full_name": "Lina Haddad", "relationship": "spouse"})
    assert body.status_code == 201


async def test_phone_is_encrypted_at_rest(client: AsyncClient, db_session: AsyncSession) -> None:
    from app.db.models.family import FamilyMember

    token, key, device_id, hid = await _setup(client, db_session, "hh3@example.com")
    await _post_signed(client, f"/api/v1/households/{hid}/members", key, device_id, token,
                       {"full_name": "Omar", "relationship": "self", "phone": "+971501112222"})
    member = await db_session.scalar(select(FamilyMember).where(FamilyMember.tenant_id == uuid.UUID(hid)))
    assert member.phone_enc is not None
    assert b"+971501112222" not in member.phone_enc  # stored as ciphertext (ADR 0010)


async def test_task_create_list_and_tick(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id, hid = await _setup(client, db_session, "hh4@example.com")
    created = await _post_signed(client, f"/api/v1/households/{hid}/tasks", key, device_id, token,
                                 {"title": "Renew Salik", "kind": "bill", "amount": 100})
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["title"] == "Renew Salik" and task["amount"] == 100.0 and task["status"] == "open"

    listed = (await client.get(f"/api/v1/households/{hid}/tasks", headers=_auth(token))).json()
    assert len(listed) == 1
    done = await _patch_signed(client, f"/api/v1/households/{hid}/tasks/{task['id']}", key, device_id, token,
                               {"status": "done"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "done"
    # Ticked tasks drop out of the default open list.
    still_open = (await client.get(f"/api/v1/households/{hid}/tasks", headers=_auth(token))).json()
    assert still_open == []


async def test_expense_and_finance_summary(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id, hid = await _setup(client, db_session, "hh5@example.com")
    r = await _post_signed(client, f"/api/v1/households/{hid}/expenses", key, device_id, token,
                           {"amount": 412.50, "category": "groceries", "merchant": "Supermarket"})
    assert r.status_code == 201, r.text
    summary = (await client.get(f"/api/v1/households/{hid}/finance/summary", headers=_auth(token))).json()
    assert summary["currency"] == "AED" and summary["total"] == 412.5
    assert any(c["category"] == "groceries" for c in summary["by_category"])


async def test_card_numbers_are_refused(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id, hid = await _setup(client, db_session, "hh6@example.com")
    r = await _post_signed(client, f"/api/v1/households/{hid}/tasks", key, device_id, token,
                           {"title": "Pay 4111 1111 1111 1111 now", "kind": "bill"})
    assert r.status_code == 422  # SPIDY never stores card numbers


async def test_writes_require_a_signed_request(client: AsyncClient, db_session: AsyncSession) -> None:
    token, _, _, hid = await _setup(client, db_session, "hh7@example.com")
    # No signed headers -> 401 from the device-signature dependency.
    r = await client.post(f"/api/v1/households/{hid}/members", headers=_auth(token),
                          json={"full_name": "Omar", "relationship": "self"})
    assert r.status_code == 401


async def test_create_household_onboards_the_account(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "hh8@example.com")
    created = await _post_signed(client, "/api/v1/households", key, device_id, token,
                                 {"name": "Haddad home", "self_member_name": "Omar Haddad"})
    assert created.status_code == 201, created.text
    assert created.json()["created"] is True and created.json()["synthetic"] is False
    hid = created.json()["id"]

    listed = (await client.get("/api/v1/households", headers=_auth(token))).json()
    assert len(listed) == 1 and listed[0]["id"] == hid and listed[0]["role"] == "owner"

    members = (await client.get(f"/api/v1/households/{hid}/members", headers=_auth(token))).json()
    assert [m["full_name"] for m in members] == ["Omar Haddad"]
    assert members[0]["relationship"] == "self"

    # Idempotent: a second call returns the same household, created=False.
    again = await _post_signed(client, "/api/v1/households", key, device_id, token, {"name": "Second"})
    assert again.status_code == 201 and again.json()["created"] is False and again.json()["id"] == hid


async def test_demo_seed_populates_every_screen(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "hh9@example.com")
    seeded = await _post_signed(client, "/api/v1/households/demo/seed", key, device_id, token, {})
    assert seeded.status_code == 201, seeded.text
    assert seeded.json()["created"] is True and seeded.json()["synthetic"] is True
    hid = seeded.json()["id"]

    members = (await client.get(f"/api/v1/households/{hid}/members", headers=_auth(token))).json()
    assert {m["full_name"] for m in members} == {"Omar Haddad", "Lina Haddad", "Adam Haddad"}

    docs = (await client.get(f"/api/v1/households/{hid}/documents", headers=_auth(token))).json()
    assert any(d["doc_type"] == "passport" for d in docs)
    # One document (Adam's passport) is already expired in the demo.
    assert any(d["status"] == "expired" for d in docs)

    tasks = (await client.get(f"/api/v1/households/{hid}/tasks", headers=_auth(token))).json()
    assert any(t["title"] == "Pay DEWA bill" for t in tasks)

    summary = (await client.get(f"/api/v1/households/{hid}/finance/summary", headers=_auth(token))).json()
    assert summary["currency"] == "AED" and summary["total"] > 0

    # Idempotent: a second seed does not create a second household.
    again = await _post_signed(client, "/api/v1/households/demo/seed", key, device_id, token, {})
    assert again.json()["created"] is False and again.json()["id"] == hid


async def test_ai_usage_starts_empty_then_counts_a_turn(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    from app.providers import usage as usage_meter

    token, key, device_id, hid = await _setup(client, db_session, "hh_usage@example.com")

    # A brand-new household has no metered AI use yet.
    empty = (await client.get(f"/api/v1/households/{hid}/usage", headers=_auth(token))).json()
    assert empty["ai_actions"] == 0 and empty["tokens_in"] == 0 and empty["tokens_out"] == 0
    assert empty["cost_usd"] == "0.0000"
    assert "renews_on" in empty["period"]

    # Record one agent turn (two model rounds share the same run id = one action).
    run_id = uuid.uuid4()
    owner_id = (await db_session.scalar(select(FamilyGroup.owner_user_id).where(FamilyGroup.id == uuid.UUID(hid))))
    for tin, tout in ((1000, 200), (500, 100)):
        usage_meter.record_turn(
            db_session, user_id=owner_id, tenant_id=uuid.UUID(hid), execution_id=run_id,
            usage={"model": "gemini-3.5-flash-lite", "prompt_tokens": tin, "output_tokens": tout},
            latency_ms=42,
        )
    await db_session.commit()

    after = (await client.get(f"/api/v1/households/{hid}/usage", headers=_auth(token))).json()
    assert after["ai_actions"] == 1  # one distinct execution_id
    assert after["agent_turns"] == 1
    assert after["tokens_in"] == 1500 and after["tokens_out"] == 300
    assert float(after["cost_usd"]) > 0  # flash-lite price is known


def test_cost_usd_known_and_unknown_models() -> None:
    from decimal import Decimal

    from app.providers.usage import cost_usd

    cost, known = cost_usd("gemini-3.5-flash-lite", 1_000_000, 1_000_000)
    assert known and cost == Decimal("0.500000")  # 0.10 in + 0.40 out
    unknown_cost, unknown = cost_usd("some-future-model", 1000, 1000)
    assert unknown is False and unknown_cost == Decimal(0)


async def test_notifications_feed_and_read_state(client: AsyncClient, db_session: AsyncSession) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "hh_notif@example.com")
    seeded = await _post_signed(client, "/api/v1/households/demo/seed", key, device_id, token, {})
    hid = seeded.json()["id"]

    # The feed is derived from the household's documents: the demo's expired
    # passport produces at least one notification.
    feed = (await client.get(f"/api/v1/households/{hid}/notifications", headers=_auth(token))).json()
    assert feed["unread"] >= 1 and len(feed["items"]) >= 1
    assert any(n["kind"] == "document_expired" and n["severity"] == "critical" for n in feed["items"])
    assert all(n["read"] is False for n in feed["items"])

    # Deriving again is idempotent: the count does not grow.
    again = (await client.get(f"/api/v1/households/{hid}/notifications", headers=_auth(token))).json()
    assert len(again["items"]) == len(feed["items"])

    # Mark one read, then all read.
    one = feed["items"][0]["id"]
    r = await _post_signed(client, f"/api/v1/households/{hid}/notifications/{one}/read", key, device_id, token, {})
    assert r.status_code == 200 and r.json()["ok"] is True
    allr = await _post_signed(client, f"/api/v1/households/{hid}/notifications/read-all", key, device_id, token, {})
    assert allr.status_code == 200
    after = (await client.get(f"/api/v1/households/{hid}/notifications", headers=_auth(token))).json()
    assert after["unread"] == 0


async def test_notification_preferences_default_and_update(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, key, device_id = await _signup_login_and_register_device(client, "hh_prefs@example.com")

    prefs = (await client.get("/api/v1/me/notification-preferences", headers=_auth(token))).json()
    assert prefs["channels"]["in_app"] is True  # default on
    assert prefs["channels"]["push"] is False  # default off until delivery is built

    updated = await _patch_signed(client, "/api/v1/me/notification-preferences", key, device_id, token,
                                  {"channel": "push", "enabled": True})
    assert updated.status_code == 200 and updated.json()["channels"]["push"] is True

    bad = await _patch_signed(client, "/api/v1/me/notification-preferences", key, device_id, token,
                              {"channel": "carrier_pigeon", "enabled": True})
    assert bad.status_code == 404
