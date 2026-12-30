"""Household roles and memberships (SPIDY Personal parity; ADR 0022/0023/0024).

Ported from spidy_personal. Four fixed roles with id derived from the code, so
migration, `create_all` (tests) and the code agree without a lookup. The
`after_create` listeners seed the fixed rows on `create_all`; the Alembic
migration seeds them too (events do not fire for `op.create_table`).

Datetime columns use this repo's MySQL-safe `UTCDateTime`/`utc_now()`.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, Uuid, event
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime, utc_now

_ROLE_NAMESPACE = uuid.UUID("5b1f0c1e-7d43-4c55-9a51-2f6a3c0d0e11")


def role_id(code: str) -> uuid.UUID:
    return uuid.uuid5(_ROLE_NAMESPACE, code)


# code -> description (§10.7)
ROLES = {
    "owner": "The sponsor or main account holder: everything in the household",
    "adult": "An invited adult with an account: their own records, shared lists and calendar",
    "viewer": "A limited account: assigned lists and chores only",
    "platform_admin": "SPIDY operations staff: no household content by default",
}
OWNER = role_id("owner")
STATUSES = ("invited", "active", "removed")


def permission_id(code: str) -> uuid.UUID:
    return uuid.uuid5(_ROLE_NAMESPACE, "permission:" + code)


# code -> description. The route checks are in app/household/access.py (ADR 0023).
PERMISSIONS = {
    "household.all_records": "Read and change every record in the household, whoever created it",
    "members.read": "See the family members and their details",
    "members.manage": "Add and change family members",
    "documents.read_all": "See every member's documents",
    "documents.read_own": "See the documents of the member this account is",
    "documents.manage": "Change and delete documents",
    "tasks.read": "See shared tasks and one's own",
    "tasks.write": "Add tasks; change and delete one's own",
    "tasks.assigned": "See and tick the chores assigned to the member this account is",
    "shopping.read": "See shared shopping lists and one's own",
    "shopping.write": "Add lists and items, and tick items, on lists one can see",
    "shopping.tick": "Tick items on lists one can see",
    "calendar.read": "See the shared calendar and one's own events",
    "calendar.write": "Add events; delete one's own",
    "finance.read": "See shared spending and one's own",
    "finance.write": "Record spending and set one's own budgets; delete one's own",
    "memory.own": "Keep and manage one's own memories",
    "notifications.read": "Read one's own notifications",
    "actions.approve": "Approve L3 actions on household records, and every L4 action",
    "household.export": "Export the household's data",
    "household.invite": "Invite another account into the household",
    "roles.manage": "Change members' roles",
}
# §10.7. The owner holds everything; adult and viewer hold what their row allows.
GRANTS = {
    "owner": frozenset(PERMISSIONS),
    "adult": frozenset({
        "documents.read_own", "tasks.read", "tasks.write", "shopping.read", "shopping.write", "calendar.read",
        "calendar.write", "finance.read", "finance.write", "memory.own", "notifications.read",
    }),
    "viewer": frozenset({"tasks.assigned", "shopping.read", "shopping.tick", "notifications.read"}),
    "platform_admin": frozenset(),
}


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("code", name="uq_roles__code"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)


@event.listens_for(Role.__table__, "after_create")
def _seed_roles(table, connection, **_kw) -> None:
    connection.execute(table.insert(), [{"id": role_id(c), "code": c, "description": d} for c, d in ROLES.items()])


class Permission(Base):
    __tablename__ = "permissions"
    __table_args__ = (UniqueConstraint("code", name="uq_permissions__code"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)


@event.listens_for(Permission.__table__, "after_create")
def _seed_permissions(table, connection, **_kw) -> None:
    connection.execute(table.insert(), [{"id": permission_id(c), "code": c, "description": d}
                                        for c, d in PERMISSIONS.items()])


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)


@event.listens_for(RolePermission.__table__, "after_create")
def _seed_grants(table, connection, **_kw) -> None:
    connection.execute(table.insert(), [{"role_id": role_id(r), "permission_id": permission_id(p)}
                                        for r, codes in GRANTS.items() for p in sorted(codes)])


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_memberships__tenant_id_user_id"),
        Index("ix_memberships__user_id", "user_id"),
        CheckConstraint("status IN ('invited', 'active', 'removed')", name="ck_memberships__status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("roles.id"), nullable=False)
    # The person record this account is, when there is one (the owner's own "self" member).
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("family_members.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=utc_now())
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


# Roles an owner may invite (ADR 0024): one owner per household, staff never invited.
INVITABLE = ("adult", "viewer")
INVITATION_STATUSES = ("pending", "accepted", "revoked")


class Invitation(Base):
    """An offer of a membership, created only by an owner-approved L4 action
    (ADR 0024). No token is stored: the link is an HMAC of the ids."""

    __tablename__ = "invitations"
    __table_args__ = (
        Index("ix_invitations__tenant_id", "tenant_id"),
        CheckConstraint("status IN ('pending', 'accepted', 'revoked')", name="ck_invitations__status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("family_groups.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("roles.id"), nullable=False)
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("family_members.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=utc_now())
