"""Row-Level Security context (SPIDY Personal parity; ADR 0009).

On PostgreSQL this applies transaction-local `app.user_id`/`app.tenant_id`
settings that RLS policies read. **On MySQL/MariaDB (this repo) it is a no-op**
(the `dialect.name != "postgresql"` guards return early): the repository
filters (`access_for`, `.where(tenant_id == hid)` on every query) are the
primary isolation layer, exactly as they are on SQLite in the source's tests.

Kept as calls so ported code reads unchanged; they simply do nothing here.
"""

import uuid
from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.db import session as db_session
from app.db.membership import first_household_id

_SET = text(
    "SELECT set_config('app.user_id', :user_id, true), set_config('app.tenant_id', :tenant_id, true), "
    "set_config('app.worker', :worker, true), set_config('app.auth', :auth, true)"
)
_KEYS = ("app.user_id", "app.tenant_id", "app.worker", "app.auth")


def _values(info: dict) -> dict:
    return {"user_id": info.get("app.user_id", ""), "tenant_id": info.get("app.tenant_id", ""),
            "worker": info.get("app.worker", ""), "auth": info.get("app.auth", "")}


@event.listens_for(Session, "after_begin")
def _apply_on_begin(session: Session, _transaction, connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    if any(key in session.info for key in _KEYS):
        connection.execute(_SET, _values(session.info))


async def set_context(
    db: AsyncSession, user_id: uuid.UUID | None, tenant_id: uuid.UUID | None = None, *, worker: bool = False,
    auth: bool = False,
) -> None:
    """Scope this session to one user and, if given, one household. No-op on MySQL."""
    db.info["app.user_id"] = str(user_id) if user_id else ""
    db.info["app.tenant_id"] = str(tenant_id) if tenant_id else ""
    db.info["app.worker"] = "on" if worker else ""
    db.info["app.auth"] = "on" if auth else ""
    await _apply(db)


async def _apply(db: AsyncSession) -> None:
    if db.get_bind().dialect.name == "postgresql" and db.in_transaction():
        await db.execute(_SET, _values(db.info))


@asynccontextmanager
async def identity_lookup(db: AsyncSession):
    """A session for one identity-table lookup. This repo has a single session
    factory (no separate sign-in role), so it reuses the request session under
    `auth_scope`."""
    factory = getattr(db_session, "get_auth_session_factory", lambda: None)()
    if factory is None:
        async with auth_scope(db):
            yield db
        return
    async with factory() as session:
        await set_context(session, None, auth=True)
        yield session


@asynccontextmanager
async def auth_scope(db: AsyncSession):
    """Adds the auth flag for one lookup, then puts the previous scope back."""
    saved = {key: db.info.get(key) for key in _KEYS}
    db.info["app.auth"] = "on"
    await _apply(db)
    try:
        yield db
    finally:
        for key, value in saved.items():
            if value is None:
                db.info.pop(key, None)
            else:
                db.info[key] = value
        await _apply(db)


async def set_user_context(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    """Set the user, then the user's first household as the tenant. Returns the tenant id."""
    await set_context(db, user_id)
    tenant_id = await first_household_id(db, user_id)
    await set_context(db, user_id, tenant_id)
    return tenant_id


def copy_context(source: AsyncSession, target: AsyncSession) -> None:
    """Give a second session (e.g. an SSE poll) the same scope."""
    for key in _KEYS:
        if key in source.info:
            target.info[key] = source.info[key]
