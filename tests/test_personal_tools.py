"""Personal-parity household read tools (app/tools/household.py).

Unit-level: the handlers are called directly with a seeded household and a
ToolContext, on the in-memory SQLite harness. Covers that each read returns the
family's own records, and that one household never sees another's (the tenant
guard that stands in for PostgreSQL row-level security on MySQL).
"""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.service import uae_today
from app.db.models.family import FamilyGroup
from app.db.models.household import (
    CalendarEvent,
    Consent,
    Expense,
    MemoryRecord,
    ShoppingList,
    ShoppingListItem,
    Task,
)
from app.db.models.membership import Membership, role_id
from app.db.models.user import User
from app.tools.base import ToolContext
from app.tools.household import (
    PERSONAL_CALENDAR_ADD_TOOL,
    PERSONAL_CALENDAR_LIST_TOOL,
    PERSONAL_EXPENSE_ADD_TOOL,
    PERSONAL_FINANCE_SUMMARY_TOOL,
    PERSONAL_MEMORY_SAVE_TOOL,
    PERSONAL_SHOPPING_LIST_TOOL,
    PERSONAL_TASK_COMPLETE_TOOL,
    PERSONAL_TASK_CREATE_TOOL,
    PERSONAL_TASK_LIST_TOOL,
)
from tests.test_agent import _signup_login_and_register_device


async def _make_household(client: AsyncClient, db: AsyncSession, email: str) -> tuple[uuid.UUID, FamilyGroup]:
    await _signup_login_and_register_device(client, email)
    user = await db.scalar(select(User).where(User.email == email))
    household = FamilyGroup(owner_user_id=user.id, name="Test household", emirate="Dubai", synthetic=True)
    db.add(household)
    await db.flush()
    db.add(Membership(tenant_id=household.id, user_id=user.id, role_id=role_id("owner"), status="active"))
    await db.commit()
    return user.id, household


def _ctx(user_id: uuid.UUID) -> ToolContext:
    return ToolContext(user_id=user_id, device_id=uuid.uuid4())


async def test_task_list_returns_open_tasks(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_tasks@example.com")
    db_session.add(Task(tenant_id=hh.id, created_by=user_id, title="Renew the tenancy", kind="task", status="open"))
    db_session.add(Task(tenant_id=hh.id, created_by=user_id, title="Old done thing", kind="task", status="done"))
    await db_session.commit()

    result = await PERSONAL_TASK_LIST_TOOL.handler({}, _ctx(user_id), db_session)

    assert result.ok
    titles = [t["title"] for t in result.data["tasks"]]
    assert "Renew the tenancy" in titles
    assert "Old done thing" not in titles  # default status is "open"


async def test_shopping_list_returns_items(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_shop@example.com")
    sl = ShoppingList(tenant_id=hh.id, owner_user_id=user_id, name="Family groceries", visibility="household")
    db_session.add(sl)
    await db_session.flush()
    db_session.add(ShoppingListItem(tenant_id=hh.id, list_id=sl.id, title="Milk", quantity="2L", added_by=user_id))
    await db_session.commit()

    result = await PERSONAL_SHOPPING_LIST_TOOL.handler({}, _ctx(user_id), db_session)

    assert result.ok
    assert [i["title"] for i in result.data["items"]] == ["Milk"]


async def test_calendar_list_returns_upcoming_events(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_cal@example.com")
    db_session.add(CalendarEvent(
        tenant_id=hh.id, owner_user_id=user_id, member_ids=[], title="Dentist",
        starts_at=datetime.now(timezone.utc) + timedelta(days=2), visibility="household",
    ))
    await db_session.commit()

    result = await PERSONAL_CALENDAR_LIST_TOOL.handler({"days": 7}, _ctx(user_id), db_session)

    assert result.ok
    assert any("Dentist" in str(e) for e in result.data["events"])


async def test_finance_summary_totals_this_month(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_money@example.com")
    db_session.add(Expense(
        tenant_id=hh.id, owner_user_id=user_id, amount=Decimal("125.50"), category="groceries",
        merchant="Carrefour", spent_on=uae_today(), visibility="household",
    ))
    await db_session.commit()

    result = await PERSONAL_FINANCE_SUMMARY_TOOL.handler({}, _ctx(user_id), db_session)

    assert result.ok
    assert result.data["total"] == 125.5
    assert result.data["currency"] == "AED"


async def test_tools_are_tenant_scoped(client: AsyncClient, db_session: AsyncSession) -> None:
    """One household never sees another's records."""
    a_user, a_hh = await _make_household(client, db_session, "tools_a@example.com")
    b_user, b_hh = await _make_household(client, db_session, "tools_b@example.com")
    db_session.add(Task(tenant_id=a_hh.id, created_by=a_user, title="A's private task", kind="task", status="open"))
    db_session.add(Task(tenant_id=b_hh.id, created_by=b_user, title="B's private task", kind="task", status="open"))
    await db_session.commit()

    a_result = await PERSONAL_TASK_LIST_TOOL.handler({}, _ctx(a_user), db_session)
    a_titles = [t["title"] for t in a_result.data["tasks"]]
    assert "A's private task" in a_titles
    assert "B's private task" not in a_titles


async def test_tool_without_household_is_graceful(client: AsyncClient, db_session: AsyncSession) -> None:
    await _signup_login_and_register_device(client, "tools_none@example.com")
    user = await db_session.scalar(select(User).where(User.email == "tools_none@example.com"))

    result = await PERSONAL_TASK_LIST_TOOL.handler({}, _ctx(user.id), db_session)

    assert not result.ok
    assert result.data["error"] == "no_household"


# --------------------------------------------------------------------------- writes


async def test_task_create_adds_a_private_task(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_tc@example.com")

    result = await PERSONAL_TASK_CREATE_TOOL.handler(
        {"title": "  Pay the   DEWA bill ", "kind": "bill", "amount": 320}, _ctx(user_id), db_session
    )

    assert result.ok
    row = await db_session.scalar(select(Task).where(Task.id == uuid.UUID(result.data["id"])))
    assert row.title == "Pay the DEWA bill"  # whitespace collapsed
    assert row.kind == "bill" and row.visibility == "private" and row.source == "agent"
    assert row.created_by == user_id and row.assignee_member_id is None
    assert float(row.amount) == 320.0


async def test_task_create_refuses_a_card_number(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, _ = await _make_household(client, db_session, "tools_card@example.com")

    result = await PERSONAL_TASK_CREATE_TOOL.handler(
        {"title": "card 4111 1111 1111 1111"}, _ctx(user_id), db_session
    )

    assert not result.ok and result.data["error"] == "card_number"
    assert (await db_session.scalar(select(Task))) is None


async def test_task_complete_marks_own_task_done_by_title(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_done@example.com")
    task = Task(tenant_id=hh.id, created_by=user_id, title="Book the dentist", kind="task", status="open")
    db_session.add(task)
    await db_session.commit()

    result = await PERSONAL_TASK_COMPLETE_TOOL.handler({"title": "dentist"}, _ctx(user_id), db_session)

    assert result.ok and result.data["status"] == "done"
    await db_session.refresh(task)
    assert task.status == "done" and task.done_at is not None


async def test_task_complete_is_ambiguous_when_several_match(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_amb@example.com")
    db_session.add(Task(tenant_id=hh.id, created_by=user_id, title="Call the school office", kind="task", status="open"))
    db_session.add(Task(tenant_id=hh.id, created_by=user_id, title="School run reminder", kind="task", status="open"))
    await db_session.commit()

    result = await PERSONAL_TASK_COMPLETE_TOOL.handler({"title": "school"}, _ctx(user_id), db_session)

    assert not result.ok and result.data["error"] == "ambiguous"
    assert len(result.data["candidates"]) == 2


async def test_calendar_add_creates_a_private_event(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_ca@example.com")

    result = await PERSONAL_CALENDAR_ADD_TOOL.handler(
        {"title": "Parents evening", "starts_at": "2027-01-15T18:00:00"}, _ctx(user_id), db_session
    )

    assert result.ok
    row = await db_session.scalar(select(CalendarEvent).where(CalendarEvent.id == uuid.UUID(result.data["id"])))
    assert row.title == "Parents evening" and row.visibility == "private" and row.member_ids == []


async def test_calendar_add_rejects_end_before_start(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, _ = await _make_household(client, db_session, "tools_cae@example.com")

    result = await PERSONAL_CALENDAR_ADD_TOOL.handler(
        {"title": "Bad", "starts_at": "2027-01-15T18:00:00", "ends_at": "2027-01-15T17:00:00"},
        _ctx(user_id), db_session,
    )

    assert not result.ok and result.data["error"] == "bad_end"


async def test_expense_add_logs_a_private_spend(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_ea@example.com")

    result = await PERSONAL_EXPENSE_ADD_TOOL.handler(
        {"amount": 59.9, "category": "groceries", "merchant": "Spinneys"}, _ctx(user_id), db_session
    )

    assert result.ok
    row = await db_session.scalar(select(Expense).where(Expense.id == uuid.UUID(result.data["id"])))
    assert float(row.amount) == 59.9 and row.category == "groceries"
    assert row.visibility == "private" and row.spent_on == uae_today()


async def test_expense_add_rejects_a_future_date(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, _ = await _make_household(client, db_session, "tools_ef@example.com")
    future = (uae_today() + timedelta(days=5)).isoformat()

    result = await PERSONAL_EXPENSE_ADD_TOOL.handler(
        {"amount": 10, "category": "other", "spent_on": future}, _ctx(user_id), db_session
    )

    assert not result.ok and result.data["error"] == "future_date"


async def test_memory_save_needs_consent(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, _ = await _make_household(client, db_session, "tools_mem_off@example.com")

    result = await PERSONAL_MEMORY_SAVE_TOOL.handler({"content": "We are vegetarian"}, _ctx(user_id), db_session)

    assert not result.ok and result.data["error"] == "memory_off"
    assert (await db_session.scalar(select(MemoryRecord))) is None


async def test_memory_save_stores_when_consented(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, hh = await _make_household(client, db_session, "tools_mem_on@example.com")
    db_session.add(Consent(user_id=user_id, purpose="memory_long_term", granted=True))
    await db_session.commit()

    result = await PERSONAL_MEMORY_SAVE_TOOL.handler(
        {"content": "We prefer morning reminders", "kind": "preference"}, _ctx(user_id), db_session
    )

    assert result.ok
    row = await db_session.scalar(select(MemoryRecord).where(MemoryRecord.id == uuid.UUID(result.data["id"])))
    assert row.content == "We prefer morning reminders" and row.kind == "preference"
    assert row.visibility == "private" and row.source == "user_stated"


async def test_memory_save_refuses_sensitive(client: AsyncClient, db_session: AsyncSession) -> None:
    user_id, _ = await _make_household(client, db_session, "tools_mem_s@example.com")
    db_session.add(Consent(user_id=user_id, purpose="memory_long_term", granted=True))
    await db_session.commit()

    result = await PERSONAL_MEMORY_SAVE_TOOL.handler(
        {"content": "my passport number is A12345678"}, _ctx(user_id), db_session
    )

    assert not result.ok and result.data["error"] == "sensitive"
    assert (await db_session.scalar(select(MemoryRecord))) is None


async def test_write_tool_without_household_is_graceful(client: AsyncClient, db_session: AsyncSession) -> None:
    await _signup_login_and_register_device(client, "tools_wnone@example.com")
    user = await db_session.scalar(select(User).where(User.email == "tools_wnone@example.com"))

    result = await PERSONAL_TASK_CREATE_TOOL.handler({"title": "x"}, _ctx(user.id), db_session)

    assert not result.ok and result.data["error"] == "no_household"
