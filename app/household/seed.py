"""Personal household onboarding and synthetic demo seed (SPIDY Personal parity).

`create_household` gives a new account its own household: the family group, the
owner membership, and a `self` member linked to it. `seed_demo` fills a
synthetic Haddad household with members, documents and a month of records so the
app's screens (Home, Plan, Money, Documents, Family) have data to show.

Synthetic data only (ADR 0007): demo households are flagged `synthetic=True` and
every record carries `source='synthetic'`. Nothing here touches a real household.
"""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.service import UAE_TZ, uae_today
from app.db.membership import first_household, owner_membership
from app.db.models.document import Document
from app.db.models.family import FamilyGroup, FamilyMember
from app.db.models.household import (
    Budget,
    CalendarEvent,
    Expense,
    ShoppingList,
    ShoppingListItem,
    Task,
)
from app.db.models.user import User
from app.household.sensitive import set_document_number

SYNTHETIC_HOUSEHOLD = "The Haddad family (synthetic demo)"

_RELATION_LABEL = {"self": "You (visa sponsor)", "spouse": "Spouse", "child": "Son", "parent": "Parent"}

# A sponsor whose health insurance gates his visa, whose car insurance gates the
# car registration, and whose visa holds back his wife's and son's visas; the
# son's passport has already expired. All names and numbers are invented.
# (name, relationship, sponsor_name | None, nationality, {doc_type: expiry_offset_days})
_FAMILY = (
    ("Omar Haddad", "self", None, "Lebanese", {
        "passport": 900, "health_insurance": 12, "residence_visa": 26, "emirates_id": 26,
        "vehicle_insurance": 9, "vehicle_registration": 15, "driving_licence": 400, "tenancy_contract": 75,
    }),
    ("Lina Haddad", "spouse", "Omar Haddad", "Lebanese",
     {"passport": 700, "health_insurance": 200, "residence_visa": 30, "emirates_id": 30}),
    ("Adam Haddad", "child", "Omar Haddad", "Lebanese",
     {"passport": -3, "health_insurance": 200, "residence_visa": 30, "emirates_id": 30}),
)


def _at(day: date, hour: int) -> datetime:
    """A UAE wall-clock time on `day`, stored as aware UTC."""
    return datetime.combine(day, time(hour, 0), UAE_TZ).astimezone(timezone.utc)


async def create_household(
    db: AsyncSession, user: User, name: str | None = None, self_member_name: str | None = None
) -> tuple[FamilyGroup, bool]:
    """The account's own household (idempotent): returns (household, created).

    Creates the family group, a `self` family member, and the owner membership
    linked to that member. If the account already has a household it is returned
    unchanged.
    """
    existing = await first_household(db, user.id)
    if existing is not None:
        return existing, False
    household = FamilyGroup(
        owner_user_id=user.id, name=(name or "My household").strip()[:200] or "My household",
        emirate="Dubai", synthetic=False,
    )
    db.add(household)
    await db.flush()
    self_member = FamilyMember(
        tenant_id=household.id, full_name=(self_member_name or name or "Me").strip()[:200] or "Me",
        relationship="self", role=_RELATION_LABEL["self"],
    )
    db.add(self_member)
    await db.flush()
    db.add(owner_membership(household, member_id=self_member.id))
    await db.commit()
    return household, True


async def seed_demo(db: AsyncSession, user: User, today: date | None = None) -> tuple[FamilyGroup, bool]:
    """A synthetic Haddad household with members, documents and a month of
    records (idempotent). Returns (household, created). Never touches a real one.
    """
    existing = await first_household(db, user.id)
    if existing is not None:
        return existing, False
    today = today or uae_today()
    household = FamilyGroup(owner_user_id=user.id, name=SYNTHETIC_HOUSEHOLD, emirate="Dubai", synthetic=True)
    db.add(household)
    await db.flush()

    ids: dict[str, uuid.UUID] = {}
    self_member_id: uuid.UUID | None = None
    for i, (full_name, relation, sponsor, nationality, offsets) in enumerate(_FAMILY):
        member = FamilyMember(
            tenant_id=household.id, full_name=full_name, role=_RELATION_LABEL.get(relation),
            relationship=relation, nationality=nationality, sponsor_id=ids.get(sponsor) if sponsor else None,
        )
        db.add(member)
        await db.flush()
        ids[full_name] = member.id
        if relation == "self":
            self_member_id = member.id
        for doc_type, offset in offsets.items():
            doc = Document(
                tenant_id=household.id, member_id=member.id, doc_type=doc_type,
                expiry_date=today + timedelta(days=offset), source="synthetic",
            )
            db.add(doc)
            await db.flush()
            await set_document_number(db, doc, household.id, f"DEMO-{doc_type[:2].upper()}-{2000 + i}")

    db.add(owner_membership(household, member_id=self_member_id))
    await _seed_records(db, user.id, household.id, ids, today)
    await db.commit()
    return household, True


async def _seed_records(
    db: AsyncSession, user_id: uuid.UUID, tenant_id: uuid.UUID, ids: dict[str, uuid.UUID], today: date
) -> None:
    """A month of tasks, expenses, budgets, a calendar and a shopping list."""
    period = f"{today.year:04d}-{today.month:02d}"
    month_start = today.replace(day=1)

    def _day(offset: int) -> date:
        """A day in the current month, no later than today."""
        return month_start + timedelta(days=min(offset, today.day - 1))

    adam = ids.get("Adam Haddad")

    # Tasks / bills (Plan + Home "today")
    db.add_all([
        Task(tenant_id=tenant_id, created_by=user_id, kind="bill", title="Pay DEWA bill",
             amount=Decimal("640.00"), due_at=_at(today + timedelta(days=3), 18), status="open",
             visibility="household", source="synthetic", priority=2),
        Task(tenant_id=tenant_id, created_by=user_id, kind="bill", title="Deposit rent cheque",
             amount=Decimal("8500.00"), due_at=_at(today + timedelta(days=10), 12), status="open",
             visibility="household", source="synthetic", priority=1),
        Task(tenant_id=tenant_id, created_by=user_id, kind="task", title="Adam's swimming class",
             assignee_member_id=adam, due_at=_at(today + timedelta(days=2), 16), status="open",
             recurrence="weekly", visibility="household", source="synthetic"),
        Task(tenant_id=tenant_id, created_by=user_id, kind="task", title="Buy groceries for the week",
             status="done", done_at=_at(today - timedelta(days=1), 19), visibility="household",
             source="synthetic"),
    ])

    # Calendar (shared)
    members_all = [str(v) for v in ids.values()]
    db.add_all([
        CalendarEvent(tenant_id=tenant_id, owner_user_id=user_id, member_ids=[str(adam)] if adam else [],
                      title="Adam's swimming class", starts_at=_at(today + timedelta(days=2), 16),
                      ends_at=_at(today + timedelta(days=2), 17), location="Dubai Sports City",
                      visibility="household", source="synthetic"),
        CalendarEvent(tenant_id=tenant_id, owner_user_id=user_id, member_ids=members_all,
                      title="Family brunch", starts_at=_at(today + timedelta(days=5), 11),
                      ends_at=_at(today + timedelta(days=5), 13), location="Jumeirah",
                      visibility="household", source="synthetic"),
    ])

    # Expenses (Money) — this month, across categories
    expenses = [
        ("groceries", "Carrefour", "420.50", 2, "Visa ending 4821", False),
        ("groceries", "Spinneys", "180.00", 9, "Visa ending 4821", False),
        ("dining", "Zaatar w Zeit", "96.00", 6, "Apple Pay", False),
        ("transport", "Careem", "64.25", 4, "Visa ending 4821", False),
        ("utilities", "DEWA", "640.00", 1, "Bank transfer", True),
        ("subscriptions", "Netflix", "55.00", 3, "Visa ending 4821", True),
        ("school", "GEMS tuition", "1200.00", 1, "Bank transfer", True),
        ("fuel", "ENOC", "150.00", 7, "Visa ending 4821", False),
    ]
    db.add_all([
        Expense(tenant_id=tenant_id, owner_user_id=user_id, amount=Decimal(amount), currency="AED",
                category=category, merchant=merchant, spent_on=_day(day), payment_method_label=label,
                recurring=recurring, visibility="household", source="synthetic")
        for category, merchant, amount, day, label, recurring in expenses
    ])

    # Budgets (Money)
    db.add_all([
        Budget(tenant_id=tenant_id, owner_user_id=user_id, period=period, category="groceries",
               limit_amount=Decimal("1500.00"), currency="AED"),
        Budget(tenant_id=tenant_id, owner_user_id=user_id, period=period, category="dining",
               limit_amount=Decimal("600.00"), currency="AED"),
    ])

    # A shared shopping list
    shopping = ShoppingList(tenant_id=tenant_id, owner_user_id=user_id, name="Groceries", visibility="household")
    db.add(shopping)
    await db.flush()
    db.add_all([
        ShoppingListItem(tenant_id=tenant_id, list_id=shopping.id, title=title, quantity=qty,
                         done=done, added_by=user_id)
        for title, qty, done in [("Milk", "2 L", False), ("Eggs", "1 dozen", False),
                                 ("Bread", "2 loaves", True), ("Olive oil", "1 bottle", False)]
    ])
