"""Personal-parity household read tools (Level 0).

These let SPIDY answer questions about the family's own records in chat and in
the live call — the tasks/plan, the shopping list, the calendar and the month's
spending. All are reads (risk level 0): they run at once and change nothing.

Each handler resolves the caller's household from the user id and scopes every
query to it (`tenant_id`), so one family never sees another's data — the same
app-level tenant guard the records API uses (there is no PostgreSQL row-level
security on MySQL).

The write tools below are all Level 1: each creates or completes a *private*
record owned by the caller (no member assignment, no household-wide
visibility), so they are reversible own-writes that run at once — the same
level the records API treats a private task or expense as. Anything that
touches another member or the whole household (assigning a chore, a shared
expense, deleting, forgetting all memory) stays in the app behind its tap and
is deliberately not exposed as a tool here.
"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.service import UAE_TZ, uae_today
from app.core.time import utcnow
from app.db.models.household import (
    TASK_KINDS,
    CalendarEvent,
    Expense,
    MemoryRecord,
    ShoppingListItem,
    Task,
)
from app.household.memory_filter import MESSAGES, refused_kind
from app.household.service import EXPENSE_CATEGORIES
from app.household import service as hs
from app.tools.base import SimpleToolSpec, ToolContext, ToolResult

_NO_HOUSEHOLD = ToolResult(
    ok=False,
    data={"error": "no_household", "say": "There's no household set up yet. Open SPIDY to create one or load the demo family."},
    spoken_hint="There's no household set up on this account yet.",
)


async def _task_list(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    status = str(args.get("status") or "open")
    if status not in {"open", "done", "cancelled"}:
        status = "open"
    rows = (await db.scalars(
        select(Task).where(
            Task.tenant_id == household.id, Task.deleted_at.is_(None), Task.status == status,
        ).order_by(Task.priority.desc(), Task.due_at, Task.created_at).limit(50)
    )).all()
    tasks = [
        {
            "id": str(t.id),
            "title": t.title,
            "kind": t.kind,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "amount": float(t.amount) if t.amount is not None else None,
        }
        for t in rows
    ]
    hint = "Nothing on the list." if not tasks else f"{len(tasks)} {status} item(s); first: {tasks[0]['title']}."
    return ToolResult(ok=True, data={"status": status, "count": len(tasks), "tasks": tasks}, spoken_hint=hint)


async def _shopping_list(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    sl = await hs.default_shopping_list(db, household, context.user_id)
    rows = (await db.scalars(
        select(ShoppingListItem).where(
            ShoppingListItem.list_id == sl.id, ShoppingListItem.deleted_at.is_(None),
        ).order_by(ShoppingListItem.done, ShoppingListItem.created_at)
    )).all()
    items = [{"title": i.title, "quantity": i.quantity, "done": i.done} for i in rows]
    pending = [i for i in items if not i["done"]]
    hint = "The shopping list is empty." if not items else f"{len(pending)} thing(s) still to buy."
    return ToolResult(ok=True, data={"list": sl.name, "count": len(items), "items": items}, spoken_hint=hint)


async def _calendar_list(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    try:
        days = int(args.get("days") or 7)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 31))
    today = uae_today()
    items = await hs.calendar_view(db, household, context.user_id, today, today + timedelta(days=days))
    hint = (f"Nothing in the next {days} day(s)." if not items
            else f"{len(items)} thing(s) in the next {days} day(s).")
    return ToolResult(ok=True, data={"days": days, "count": len(items), "events": items}, spoken_hint=hint)


async def _finance_summary(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    month = args.get("month")
    if not (isinstance(month, str) and len(month) == 7 and month[4] == "-" and month[:4].isdigit()):
        month = uae_today().strftime("%Y-%m")
    summary = await hs.finance_summary(db, household, context.user_id, month)
    total = summary.get("total")
    hint = f"This month's spending is {total} {summary.get('currency', 'AED')} so far." if total is not None else \
        "No spending recorded this month."
    return ToolResult(ok=True, data=summary, spoken_hint=hint)


PERSONAL_TASK_LIST_TOOL = SimpleToolSpec(
    tool_id="task_list",
    description="List the family's current tasks, bills and reminders (the Plan). Optional `status`: open, done or cancelled (default open).",
    input_schema={
        "type": "object",
        "properties": {"status": {"type": "string", "enum": ["open", "done", "cancelled"]}},
    },
    risk_level=0,
    handler=_task_list,
    agent="planner",
)

PERSONAL_SHOPPING_LIST_TOOL = SimpleToolSpec(
    tool_id="shopping_list",
    description="Show the family's shopping list and what is still to buy.",
    input_schema={"type": "object", "properties": {}},
    risk_level=0,
    handler=_shopping_list,
    agent="planner",
)

PERSONAL_CALENDAR_LIST_TOOL = SimpleToolSpec(
    tool_id="calendar_list",
    description="List the family's upcoming calendar: events, dated tasks, birthdays and document expiry dates. Optional `days` ahead (1-31, default 7).",
    input_schema={
        "type": "object",
        "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 31}},
    },
    risk_level=0,
    handler=_calendar_list,
    agent="planner",
)

PERSONAL_FINANCE_SUMMARY_TOOL = SimpleToolSpec(
    tool_id="finance_summary",
    description="Summarise the family's spending for a month (totals by category, change vs last month, largest items, budgets). Optional `month` as YYYY-MM (default this month).",
    input_schema={
        "type": "object",
        "properties": {"month": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}$"}},
    },
    risk_level=0,
    handler=_finance_summary,
    agent="money",
)

PERSONAL_READ_TOOLS = (
    PERSONAL_TASK_LIST_TOOL,
    PERSONAL_SHOPPING_LIST_TOOL,
    PERSONAL_CALENDAR_LIST_TOOL,
    PERSONAL_FINANCE_SUMMARY_TOOL,
)


# ---------------------------------------------------------------- writes (Level 1)


def _parse_dt(value) -> datetime | None:
    """Parse an ISO datetime from the model; a naive value is read as UAE local
    time (the household's timezone), matching the records API."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UAE_TZ)


async def _task_create(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    title = " ".join(str(args.get("title") or "").split())
    if not title:
        return ToolResult(ok=False, data={"error": "title_required"}, spoken_hint="I need a title for the task.")
    notes = args.get("notes")
    try:
        hs.reject_card_numbers(title, notes)
    except Exception:
        return ToolResult(ok=False, data={"error": "card_number"},
                          spoken_hint="I won't save a card number. Tell me the task without it.")
    kind = str(args.get("kind") or "task")
    if kind not in TASK_KINDS:
        kind = "task"
    amount = None
    if args.get("amount") is not None:
        try:
            amount = hs.parse_amount(args.get("amount"))
            if amount <= 0:
                return ToolResult(ok=False, data={"error": "bad_amount"}, spoken_hint="The amount must be more than zero.")
        except Exception:
            return ToolResult(ok=False, data={"error": "bad_amount"}, spoken_hint="I didn't understand that amount.")
    priority = args.get("priority")
    priority = priority if isinstance(priority, int) and 0 <= priority <= 2 else 0
    task = Task(
        tenant_id=household.id, created_by=context.user_id, kind=kind, title=title,
        notes=notes, due_at=_parse_dt(args.get("due_at")), amount=amount,
        priority=priority, visibility="private", source="agent",
    )
    db.add(task)
    await db.flush()
    hs.log(db, context.user_id, "doer", "saved", f"Added the {kind} '{title}' (from SPIDY)",
           {"task_id": str(task.id), "level": 1, "undo_collection": "tasks", "undo_id": str(task.id)})
    await db.commit()
    return ToolResult(
        ok=True,
        data={"id": str(task.id), "title": title, "kind": kind,
              "due_at": task.due_at.isoformat() if task.due_at else None},
        spoken_hint=f"Added '{title}' to the plan.",
    )


async def _task_complete(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    base = select(Task).where(
        Task.tenant_id == household.id, Task.created_by == context.user_id,
        Task.deleted_at.is_(None), Task.status == "open",
    )
    task_id = args.get("task_id")
    task = None
    if isinstance(task_id, str) and task_id.strip():
        try:
            import uuid as _uuid
            task = await db.scalar(base.where(Task.id == _uuid.UUID(task_id.strip())))
        except (ValueError, TypeError):
            task = None
    else:
        title = " ".join(str(args.get("title") or "").split())
        if not title:
            return ToolResult(ok=False, data={"error": "need_task"},
                              spoken_hint="Which task should I mark done?")
        matches = (await db.scalars(base.where(Task.title.ilike(f"%{title}%")).limit(5))).all()
        if not matches:
            return ToolResult(ok=False, data={"error": "no_match", "title": title},
                              spoken_hint=f"I couldn't find an open task matching '{title}'.")
        if len(matches) > 1:
            return ToolResult(
                ok=False,
                data={"error": "ambiguous", "candidates": [{"id": str(t.id), "title": t.title} for t in matches]},
                spoken_hint="There's more than one task like that — which one?",
            )
        task = matches[0]
    if task is None:
        return ToolResult(ok=False, data={"error": "not_found"}, spoken_hint="I couldn't find that task.")
    task.status = "done"
    task.done_at = utcnow()
    task.updated_at = utcnow()
    hs.log(db, context.user_id, "doer", "updated", f"Marked '{task.title}' done (from SPIDY)",
           {"task_id": str(task.id), "level": 1})
    await db.commit()
    return ToolResult(ok=True, data={"id": str(task.id), "title": task.title, "status": "done"},
                      spoken_hint=f"Marked '{task.title}' done.")


async def _calendar_add(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    title = " ".join(str(args.get("title") or "").split())
    if not title:
        return ToolResult(ok=False, data={"error": "title_required"}, spoken_hint="What should I call the event?")
    starts = _parse_dt(args.get("starts_at"))
    if starts is None:
        return ToolResult(ok=False, data={"error": "starts_required"},
                          spoken_hint="When does it start? Give me a date and time.")
    ends = _parse_dt(args.get("ends_at"))
    if ends is not None and ends <= starts:
        return ToolResult(ok=False, data={"error": "bad_end"}, spoken_hint="The end time has to be after the start.")
    event = CalendarEvent(
        tenant_id=household.id, owner_user_id=context.user_id, title=title,
        starts_at=starts, ends_at=ends, location=args.get("location"),
        member_ids=[], visibility="private", source="agent",
    )
    db.add(event)
    await db.flush()
    hs.log(db, context.user_id, "doer", "saved", f"Added '{title}' to the calendar (from SPIDY)",
           {"event_id": str(event.id), "level": 1, "undo_collection": "events", "undo_id": str(event.id)})
    await db.commit()
    return ToolResult(ok=True, data={"id": str(event.id), "title": title, "starts_at": starts.isoformat()},
                      spoken_hint=f"Added '{title}' to your calendar.")


async def _expense_add(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    merchant = args.get("merchant")
    pay_label = args.get("payment_method_label")
    try:
        hs.reject_card_numbers(merchant, pay_label)
    except Exception:
        return ToolResult(ok=False, data={"error": "card_number"},
                          spoken_hint="I won't record a card number. Just the merchant name is fine.")
    try:
        amount = hs.parse_amount(args.get("amount"))
        if amount <= 0:
            return ToolResult(ok=False, data={"error": "bad_amount"}, spoken_hint="The amount must be more than zero.")
    except Exception:
        return ToolResult(ok=False, data={"error": "bad_amount"}, spoken_hint="How much was it? I need an amount.")
    category = str(args.get("category") or "other")
    if category not in EXPENSE_CATEGORIES:
        category = "other"
    spent_on = uae_today()
    raw_date = args.get("spent_on")
    if isinstance(raw_date, str) and raw_date.strip():
        try:
            spent_on = datetime.fromisoformat(raw_date.strip()).date()
        except ValueError:
            spent_on = uae_today()
    if spent_on > uae_today():
        return ToolResult(ok=False, data={"error": "future_date"}, spoken_hint="That date is in the future.")
    expense = Expense(
        tenant_id=household.id, owner_user_id=context.user_id, amount=amount, category=category,
        merchant=merchant, spent_on=spent_on, payment_method_label=pay_label,
        recurring=bool(args.get("recurring")), visibility="private", source="agent",
    )
    db.add(expense)
    await db.flush()
    hs.log(db, context.user_id, "money", "saved", f"Recorded AED {expense.amount} for {category} (from SPIDY)",
           {"expense_id": str(expense.id), "level": 1, "undo_collection": "expenses", "undo_id": str(expense.id)})
    await db.commit()
    return ToolResult(
        ok=True,
        data={"id": str(expense.id), "amount": float(expense.amount), "category": category,
              "spent_on": spent_on.isoformat()},
        spoken_hint=f"Recorded AED {expense.amount} for {category}.",
    )


async def _memory_save(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    household = await hs.household_for(db, context.user_id)
    if household is None:
        return _NO_HOUSEHOLD
    consent = await hs.memory_consent(db, context.user_id)
    if consent is None:
        return ToolResult(
            ok=False, data={"error": "memory_off"},
            spoken_hint="Long-term memory is off. Turn it on in More, Privacy, and I'll remember this.",
        )
    content = " ".join(str(args.get("content") or "").split())
    if not content:
        return ToolResult(ok=False, data={"error": "content_required"}, spoken_hint="What should I remember?")
    refused = refused_kind(content)
    if refused:
        return ToolResult(ok=False, data={"error": "sensitive", "kind": refused},
                          spoken_hint=MESSAGES[refused])
    kind = str(args.get("kind") or "fact")
    if kind not in {"preference", "fact", "routine"}:
        kind = "fact"
    record = MemoryRecord(
        tenant_id=household.id, owner_user_id=context.user_id, kind=kind, content=content,
        subject_member_id=None, visibility="private", source="user_stated", consent_id=consent.id,
    )
    db.add(record)
    await db.flush()
    hs.log(db, context.user_id, "memory", "saved", "Saved a memory (from SPIDY)",
           {"memory_id": str(record.id), "level": 1, "undo_collection": "memories", "undo_id": str(record.id)})
    await db.commit()
    return ToolResult(ok=True, data={"id": str(record.id), "kind": kind}, spoken_hint="I'll remember that.")


PERSONAL_TASK_CREATE_TOOL = SimpleToolSpec(
    tool_id="task_create",
    description=(
        "Add a private task, reminder or bill to the owner's own plan. Use for 'remind me to…', "
        "'add a task…', 'I have a bill…'. `title` is required. Optional `kind` "
        "(task, note, chore, bill, subscription, birthday, routine, school), `due_at` (ISO 8601), "
        "`amount` (AED, bills only), `notes`, `priority` (0-2). Creates a private item owned by the "
        "caller; it never assigns work to another family member."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "kind": {"type": "string", "enum": list(TASK_KINDS)},
            "due_at": {"type": "string", "description": "ISO 8601 date-time"},
            "amount": {"type": "number"},
            "notes": {"type": "string"},
            "priority": {"type": "integer", "minimum": 0, "maximum": 2},
        },
        "required": ["title"],
    },
    risk_level=1,
    handler=_task_create,
    agent="doer",
)

PERSONAL_TASK_COMPLETE_TOOL = SimpleToolSpec(
    tool_id="task_complete",
    description=(
        "Mark one of the owner's own open tasks as done. Give `task_id` when known, otherwise `title` "
        "to match an open task by its words. If several match, SPIDY asks which one rather than guessing."
    ),
    input_schema={
        "type": "object",
        "properties": {"task_id": {"type": "string"}, "title": {"type": "string"}},
    },
    risk_level=1,
    handler=_task_complete,
    agent="doer",
)

PERSONAL_CALENDAR_ADD_TOOL = SimpleToolSpec(
    tool_id="calendar_add",
    description=(
        "Add a private event to the owner's own calendar. `title` and `starts_at` (ISO 8601) are required. "
        "Optional `ends_at` (ISO 8601, after the start) and `location`. It is the caller's own event and "
        "is not shared with other family members."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "starts_at": {"type": "string", "description": "ISO 8601 date-time"},
            "ends_at": {"type": "string", "description": "ISO 8601 date-time"},
            "location": {"type": "string"},
        },
        "required": ["title", "starts_at"],
    },
    risk_level=1,
    handler=_calendar_add,
    agent="doer",
)

PERSONAL_EXPENSE_ADD_TOOL = SimpleToolSpec(
    tool_id="expense_add",
    description=(
        "Record a spend in the owner's own money log. `amount` (AED) and `category` are required "
        f"(category one of: {', '.join(EXPENSE_CATEGORIES)}). Optional `merchant`, `spent_on` "
        "(YYYY-MM-DD, not in the future, default today), `payment_method_label` (a label only, never a "
        "card number), `recurring`. SPIDY never pays or moves money — this only records what was spent."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "amount": {"type": "number"},
            "category": {"type": "string", "enum": list(EXPENSE_CATEGORIES)},
            "merchant": {"type": "string"},
            "spent_on": {"type": "string", "description": "YYYY-MM-DD"},
            "payment_method_label": {"type": "string"},
            "recurring": {"type": "boolean"},
        },
        "required": ["amount", "category"],
    },
    risk_level=1,
    handler=_expense_add,
    agent="money",
)

PERSONAL_MEMORY_SAVE_TOOL = SimpleToolSpec(
    tool_id="memory_save",
    description=(
        "Remember a lasting preference, fact or routine the owner states about themselves or the "
        "household (e.g. 'we're vegetarian', 'I prefer morning reminders'). Needs long-term memory "
        "switched on; SPIDY refuses to store card, bank, ID, passport numbers, passwords or health "
        "details. Optional `kind`: preference, fact or routine."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "content": {"type": "string"},
            "kind": {"type": "string", "enum": ["preference", "fact", "routine"]},
        },
        "required": ["content"],
    },
    risk_level=1,
    handler=_memory_save,
    agent="memory",
)

PERSONAL_WRITE_TOOLS = (
    PERSONAL_TASK_CREATE_TOOL,
    PERSONAL_TASK_COMPLETE_TOOL,
    PERSONAL_CALENDAR_ADD_TOOL,
    PERSONAL_EXPENSE_ADD_TOOL,
    PERSONAL_MEMORY_SAVE_TOOL,
)
