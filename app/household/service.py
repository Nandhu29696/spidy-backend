"""Household records for Phase 2 (P2, P3, P4, P5, P6): shared helpers used by
the household API and by the agent tools, so both follow the same rules.

Ported from spidy_personal and adapted to this backend's model layout:
FamilyGroup / FamilyMember / Document live in app.db.models.{family,document},
and the household lookup uses membership (app.db.membership) rather than the
business `get_company`.

Synthetic data only until the Phase 1 gate (ADR 0007).
"""

import re
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.rules import DOC_LABELS, RULES
from app.compliance.service import UAE_TZ, Trace
from app.core.time import as_aware_utc
from app.db.membership import Access, first_household
from app.db.models.document import Document
from app.db.models.family import FamilyGroup, FamilyMember
from app.db.models.household import (
    Budget,
    CalendarEvent,
    Consent,
    Expense,
    MemoryRecord,
    ShoppingList,
    Task,
)
from app.household.visibility import document_members, visible_events, visible_tasks

RELATIONSHIPS = ("self", "spouse", "child", "parent", "domestic_worker", "other")
EXPENSE_CATEGORIES = (
    "groceries", "dining", "transport", "fuel", "utilities", "rent", "school", "health", "shopping",
    "subscriptions", "travel", "household", "other",
)
UNDO_WINDOW = timedelta(hours=24)
EXPORT_WINDOW = timedelta(minutes=15)

# --------------------------------------------------------------------------- guards

_CARD_RE = re.compile(r"(?:\d[ -]?){13,19}")


def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def contains_card_number(text: str | None) -> bool:
    """True when the text holds something shaped like a payment card number
    (13-19 digits passing the Luhn check). SPIDY never stores card numbers."""
    if not text:
        return False
    for match in _CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return True
    return False


def mask_card_numbers(text: str) -> str:
    """Replace anything shaped like a card number with 'card ending NNNN', so the
    full number is never stored, logged or sent to the model."""

    def _mask(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            tail = " " if match.group().endswith((" ", "-")) else ""
            return f"[card ending {digits[-4:]}]{tail}"
        return match.group()

    return _CARD_RE.sub(_mask, text)


def reject_card_numbers(*texts: str | None) -> None:
    if any(contains_card_number(t) for t in texts):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "That looks like a card number. SPIDY never stores card numbers; use a label such as 'Visa ending 1234'.",
        )


def parse_amount(value) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "amount must be a number")
    if amount <= 0 or amount > Decimal("10000000"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "amount must be more than 0")
    return amount


def money(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def month_bounds(period: str) -> tuple[date, date]:
    """'2026-12' -> (2026-12-01, 2027-01-01)."""
    try:
        year, month = (int(p) for p in period.split("-"))
        start = date(year, month, 1)
    except (ValueError, TypeError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "month must be YYYY-MM")
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start, end


def previous_period(period: str) -> str:
    start, _ = month_bounds(period)
    prev = start - timedelta(days=1)
    return f"{prev.year:04d}-{prev.month:02d}"


def uae_now() -> datetime:
    return datetime.now(UAE_TZ)


def log(db: AsyncSession, user_id: uuid.UUID, agent: str, kind: str, title: str, detail: dict | None = None) -> None:
    """Every household write is logged in the activity trace (L1: 'Logged')."""
    Trace(db, user_id).add(agent, kind, title, detail or {})


# --------------------------------------------------------------------------- lookups


async def household_for(db: AsyncSession, user_id: uuid.UUID) -> FamilyGroup | None:
    """The user's primary household. Membership first (ADR 0022/0028); falls
    back to a household this user owns, for flows that run before membership."""
    found = await first_household(db, user_id)
    if found is not None:
        return found
    return await db.scalar(
        select(FamilyGroup).where(FamilyGroup.owner_user_id == user_id).order_by(FamilyGroup.created_at)
    )


async def list_members_with_docs(db: AsyncSession, household_id: uuid.UUID) -> list[tuple[FamilyMember, list[Document]]]:
    """Each family member with their live (not deleted) documents, name order."""
    people = list((await db.scalars(
        select(FamilyMember).where(FamilyMember.tenant_id == household_id).order_by(FamilyMember.full_name)
    )).all())
    if not people:
        return []
    docs = (await db.scalars(
        select(Document).where(Document.member_id.in_([p.id for p in people]), Document.deleted_at.is_(None))
    )).all()
    by_member: dict[uuid.UUID, list[Document]] = {p.id: [] for p in people}
    for doc in docs:
        by_member[doc.member_id].append(doc)
    return [(p, by_member[p.id]) for p in people]


async def members(db: AsyncSession, household_id: uuid.UUID) -> list[FamilyMember]:
    return list((await db.scalars(
        select(FamilyMember).where(FamilyMember.tenant_id == household_id).order_by(FamilyMember.full_name)
    )).all())


async def member_in(db: AsyncSession, household_id: uuid.UUID, member_id: uuid.UUID | None) -> FamilyMember | None:
    if member_id is None:
        return None
    member = await db.get(FamilyMember, member_id)
    if member is None or member.tenant_id != household_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Family member not found")
    return member


async def consent_state(db: AsyncSession, user_id: uuid.UUID, purpose: str) -> Consent | None:
    """The latest consent row for a purpose, or None if never asked."""
    return await db.scalar(
        select(Consent).where(Consent.user_id == user_id, Consent.purpose == purpose)
        .order_by(Consent.created_at.desc(), Consent.id.desc()).limit(1)
    )


async def memory_consent(db: AsyncSession, user_id: uuid.UUID) -> Consent | None:
    row = await consent_state(db, user_id, "memory_long_term")
    return row if row is not None and row.granted else None


async def active_memories(db: AsyncSession, household_id: uuid.UUID, user_id: uuid.UUID, limit: int = 50) -> list[MemoryRecord]:
    return list((await db.scalars(
        select(MemoryRecord).where(
            MemoryRecord.tenant_id == household_id,
            MemoryRecord.owner_user_id == user_id,
            MemoryRecord.deleted_at.is_(None),
        ).order_by(MemoryRecord.created_at.desc()).limit(limit)
    )).all())


async def default_shopping_list(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID) -> ShoppingList:
    found = await db.scalar(
        select(ShoppingList).where(ShoppingList.tenant_id == household.id, ShoppingList.deleted_at.is_(None))
        .order_by(ShoppingList.created_at).limit(1)
    )
    if found is None:
        found = ShoppingList(tenant_id=household.id, owner_user_id=user_id, name="Family groceries", visibility="household")
        db.add(found)
        await db.flush()
    return found


# --------------------------------------------------------------------------- documents (P4)


def document_status(doc_type: str, days_left: int) -> str:
    rule = RULES.get(doc_type)
    if days_left < 0:
        return "expired"
    if rule and days_left <= rule.urgent_days:
        return "urgent"
    if rule and days_left <= rule.lead_days:
        return "due"
    return "ok"


def document_out(doc: Document, member: FamilyMember, today: date) -> dict:
    days_left = (doc.expiry_date - today).days
    return {
        "id": str(doc.id),
        "member_id": str(member.id),
        "member": member.full_name,
        "doc_type": doc.doc_type,
        "label": DOC_LABELS.get(doc.doc_type, doc.doc_type),
        # Lists show the last 4 characters only (DC2); the full number is shown on the detail view.
        "number_last4": doc.number_last4,
        "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
        "expiry_date": doc.expiry_date.isoformat(),
        "days_left": days_left,
        "status": document_status(doc.doc_type, days_left),
        "source": doc.source,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
    }


# --------------------------------------------------------------------------- finance (P5)


def _monthly_equivalent(task: Task) -> Decimal:
    amount = task.amount or Decimal("0")
    factor = {"monthly": Decimal(1), "yearly": Decimal(1) / Decimal(12), "weekly": Decimal(52) / Decimal(12),
              "daily": Decimal(365) / Decimal(12)}.get(task.recurrence, Decimal(1))
    return (amount * factor).quantize(Decimal("0.01"))


async def finance_summary(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID, period: str) -> dict:
    """Monthly summary (workflow 5): totals by category, change against last
    month, largest items, budgets and subscriptions. Aggregates only."""
    start, end = month_bounds(period)
    prev_start, prev_end = month_bounds(previous_period(period))
    # A private expense never appears in another member's summary.
    visible = or_(Expense.visibility == "household", Expense.owner_user_id == user_id)

    async def totals(a: date, b: date) -> dict[str, Decimal]:
        rows = (await db.execute(
            select(Expense.category, func.sum(Expense.amount)).where(
                Expense.tenant_id == household.id, Expense.deleted_at.is_(None), visible,
                Expense.spent_on >= a, Expense.spent_on < b,
            ).group_by(Expense.category)
        )).all()
        return {cat: Decimal(str(total)) for cat, total in rows}

    now, before = await totals(start, end), await totals(prev_start, prev_end)
    total, prev_total = sum(now.values(), Decimal(0)), sum(before.values(), Decimal(0))
    largest = (await db.scalars(
        select(Expense).where(
            Expense.tenant_id == household.id, Expense.deleted_at.is_(None), visible,
            Expense.spent_on >= start, Expense.spent_on < end,
        ).order_by(Expense.amount.desc()).limit(3)
    )).all()
    budgets = (await db.scalars(
        select(Budget).where(Budget.tenant_id == household.id, Budget.owner_user_id == user_id, Budget.period == period)
        .order_by(Budget.category)
    )).all()
    subs = (await db.scalars(
        select(Task).where(
            Task.tenant_id == household.id, Task.deleted_at.is_(None), Task.kind == "subscription",
            Task.status == "open",
        )
    )).all()

    def change(cat_now: Decimal, cat_before: Decimal) -> float | None:
        return None if not cat_before else round(float((cat_now - cat_before) / cat_before * 100), 1)

    categories = sorted(set(now) | set(before), key=lambda c: -(now.get(c) or 0))
    return {
        "period": period,
        "currency": "AED",
        "total": money(total),
        "previous_total": money(prev_total),
        "change_pct": change(total, prev_total),
        "by_category": [
            {"category": c, "total": money(now.get(c, Decimal(0))), "previous": money(before.get(c, Decimal(0))),
             "change_pct": change(now.get(c, Decimal(0)), before.get(c, Decimal(0)))}
            for c in categories
        ],
        "largest": [
            {"id": str(e.id), "amount": money(e.amount), "category": e.category, "merchant": e.merchant,
             "spent_on": e.spent_on.isoformat()} for e in largest
        ],
        "budgets": [
            {"id": str(b.id), "category": b.category, "limit": money(b.limit_amount),
             "spent": money(now.get(b.category, Decimal(0))),
             "remaining": money(b.limit_amount - now.get(b.category, Decimal(0))),
             "used_pct": round(float(now.get(b.category, Decimal(0)) / b.limit_amount * 100), 1),
             "status": ("over" if now.get(b.category, Decimal(0)) > b.limit_amount
                        else "near" if now.get(b.category, Decimal(0)) >= b.limit_amount * Decimal("0.8") else "ok")}
            for b in budgets
        ],
        "subscriptions": {
            "count": len(subs),
            "monthly_total": money(sum((_monthly_equivalent(t) for t in subs), Decimal(0))),
        },
    }


# --------------------------------------------------------------------------- calendar (P3, P6)


def _at(value: datetime | date) -> str:
    """Dates as they are; times in UAE time, with the offset."""
    if isinstance(value, datetime):
        return as_aware_utc(value).astimezone(UAE_TZ).isoformat()
    return value.isoformat()


async def calendar_view(db: AsyncSession, household: FamilyGroup, user_id: uuid.UUID, start: date, end: date,
                        access: Access | None = None) -> list[dict]:
    """The family calendar: SPIDY events, dated tasks, birthdays and document
    expiry dates between start and end (inclusive), in time order. With an
    `access` that is not the owner's, only shared and own events and tasks,
    and only the expiry dates of documents it may read (ADR 0023)."""
    start_dt = as_aware_utc(datetime.combine(start, time.min, UAE_TZ))
    end_dt = as_aware_utc(datetime.combine(end + timedelta(days=1), time.min, UAE_TZ))
    people = {m.id: m for m in await members(db, household.id)}
    items: list[dict] = []

    events = (await db.scalars(
        select(CalendarEvent).where(
            CalendarEvent.tenant_id == household.id, CalendarEvent.deleted_at.is_(None),
            CalendarEvent.starts_at >= start_dt, CalendarEvent.starts_at < end_dt,
            *([visible_events(access)] if access is not None else []),
        )
    )).all()
    for e in events:
        names = [people[uuid.UUID(m)].full_name for m in e.member_ids if uuid.UUID(m) in people]
        items.append({"type": "event", "id": str(e.id), "title": e.title, "at": _at(e.starts_at),
                      "ends_at": _at(e.ends_at) if e.ends_at else None, "location": e.location,
                      "members": names, "visibility": e.visibility})

    tasks = (await db.scalars(
        select(Task).where(
            Task.tenant_id == household.id, Task.deleted_at.is_(None), Task.status == "open",
            Task.due_at.is_not(None), Task.due_at >= start_dt, Task.due_at < end_dt,
            *([visible_tasks(access)] if access is not None else []),
        )
    )).all()
    for t in tasks:
        who = people.get(t.assignee_member_id)
        items.append({"type": t.kind if t.kind in ("bill", "subscription", "birthday", "school", "chore") else "task",
                      "id": str(t.id), "title": t.title, "at": _at(t.due_at),
                      "members": [who.full_name] if who else [], "visibility": t.visibility,
                      "amount": money(t.amount)})

    for m in people.values():
        if m.birth_date is None:
            continue
        for year in {start.year, end.year}:
            try:
                day = m.birth_date.replace(year=year)
            except ValueError:  # 29 Feb
                day = date(year, 3, 1)
            if start <= day <= end:
                items.append({"type": "birthday", "id": f"birthday:{m.id}:{year}", "title": f"{m.full_name}'s birthday",
                              "at": day.isoformat(), "members": [m.full_name], "age": year - m.birth_date.year,
                              "visibility": "household"})

    whose = document_members(access) if access is not None else True
    for member, docs in await list_members_with_docs(db, household.id):
        if whose is not True and member.id != whose:
            continue
        for d in docs:
            if start <= d.expiry_date <= end:
                items.append({"type": "renewal", "id": str(d.id),
                              "title": f"{member.full_name}'s {DOC_LABELS.get(d.doc_type, d.doc_type)} expires",
                              "at": d.expiry_date.isoformat(), "members": [member.full_name], "doc_type": d.doc_type,
                              "visibility": "household"})
    items.sort(key=lambda i: i["at"][:10] + ("T" + i["at"][11:] if len(i["at"]) > 10 else "T00"))
    return items
