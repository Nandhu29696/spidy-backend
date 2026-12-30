"""SPIDY Personal agent tools. The agent reads the *household* the app uses
(`family_groups` / `family_members` / `documents` via app.household.service),
not any company data. The renewal reasoning is the same deterministic engine
as everywhere else (app.compliance.planner.plan_for_person): pure functions,
no LLM, so the plan can be shown step by step.

`prepare_renewal_pack` is Level 3: the model can only *propose* it; the
orchestrator turns the proposal into an approval request bound to the exact
payload, and only an approval signed by the owner's device runs it. There is
deliberately no tool that pays, submits to a portal or sends a message on its
own.
"""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.ics import build_calendar
from app.compliance.planner import DocInput, DocStatus, EmployeePlan, SponsorInfo, classify, plan_for_person
from app.compliance.rules import DOC_LABELS
from app.db.models.document import Document
from app.db.models.family import FamilyMember
from app.db.models.reminder import Reminder
from app.household import service as household
from app.tools.base import Proposal, SimpleToolSpec, ToolContext, ToolResult


def _doc_inputs(docs: list[Document]) -> list[DocInput]:
    return [DocInput(doc_type=d.doc_type, expiry_date=d.expiry_date) for d in docs]


def _visa_status(docs: list[Document], today: date) -> DocStatus | None:
    """The residence-visa status for a sponsor, so a dependant's visa can be
    held behind it (same shape the planner produces)."""
    for doc in docs:
        if doc.doc_type == "residence_visa":
            days_left, status = classify("residence_visa", doc.expiry_date, today)
            return DocStatus("residence_visa", DOC_LABELS["residence_visa"], doc.expiry_date.isoformat(), days_left, status)
    return None


async def _household_plans(
    db: AsyncSession, user_id: uuid.UUID, today: date
) -> tuple[household.FamilyGroup | None, list[tuple[FamilyMember, EmployeePlan]]]:
    group = await household.household_for(db, user_id)
    if group is None:
        return None, []
    rows = await household.list_members_with_docs(db, group.id)
    docs_by_member: dict[uuid.UUID, list[Document]] = {m.id: docs for m, docs in rows}
    member_by_id: dict[uuid.UUID, FamilyMember] = {m.id: m for m, _ in rows}
    sponsored_ids = {m.sponsor_id for m, _ in rows if m.sponsor_id is not None}

    plans: list[tuple[FamilyMember, EmployeePlan]] = []
    for member, docs in rows:
        sponsor: SponsorInfo | None = None
        if member.sponsor_id is not None and member.sponsor_id in member_by_id:
            sponsor_member = member_by_id[member.sponsor_id]
            sponsor = SponsorInfo(
                # First name only, the way the plan's reasons and the draft message read.
                name=sponsor_member.full_name.split()[0],
                visa=_visa_status(docs_by_member.get(member.sponsor_id, []), today),
            )
        plan = plan_for_person(
            member.full_name,
            _doc_inputs(docs),
            today,
            sponsor=sponsor,
            is_sponsor=member.id in sponsored_ids,
        )
        plans.append((member, plan))
    return group, plans


def _normalise(text: str) -> str:
    return " ".join(text.lower().split())


def _resolve_member(
    plans: list[tuple[FamilyMember, EmployeePlan]], name: str
) -> tuple[tuple[FamilyMember, EmployeePlan] | None, list[str]]:
    want = _normalise(name)
    if want in {"me", "myself", "my", "i"}:
        for row in plans:
            if (row[0].relationship or row[0].role or "").lower() == "self":
                return row, []
    exact = [row for row in plans if _normalise(row[0].full_name) == want]
    if len(exact) == 1:
        return exact[0], []
    partial = [row for row in plans if want and want in _normalise(row[0].full_name)]
    first = [row for row in plans if want and _normalise(row[0].full_name).split()[0] == want]
    hits = first or partial
    if len(hits) == 1:
        return hits[0], []
    return None, [row[0].full_name for row in (hits or plans)]


# ----------------------------------------------------------------------- handlers


async def _overview_handler(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    today = household.uae_now().date()
    group, plans = await _household_plans(db, context.user_id, today)
    if group is None:
        return ToolResult(
            ok=False,
            data={"error": "no_household", "hint": "No household is set up yet."},
            spoken_hint="You haven't set up your household yet.",
        )
    members = [
        {
            "member": plan.employee,
            "severity": plan.severity,
            "documents": [{"type": d.label, "days_left": d.days_left, "status": d.status} for d in plan.documents],
            "steps_needed": len(plan.steps),
        }
        for _, plan in plans
    ]
    attention = [m for m in members if m["severity"] != "ok"]
    return ToolResult(
        ok=True,
        data={
            "household": group.name,
            "synthetic_data": group.synthetic,
            "today": today.isoformat(),
            "members_total": len(members),
            "needing_attention": len(attention),
            "members": members,
        },
        spoken_hint=f"{len(attention)} of {len(members)} family members need attention.",
    )


async def _plan_handler(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    today = household.uae_now().date()
    _, plans = await _household_plans(db, context.user_id, today)
    row, candidates = _resolve_member(plans, str(args.get("employee") or ""))
    if row is None:
        error = {"error": "ambiguous_member" if candidates else "member_not_found", "candidates": candidates}
        return ToolResult(ok=False, data=error, spoken_hint="I couldn't tell which family member you mean.")
    member, plan = row
    return ToolResult(ok=True, data=plan.as_dict(), spoken_hint=f"Plan ready for {member.full_name}.")


def _build_pack(member: FamilyMember, plan: EmployeePlan) -> dict | None:
    if not plan.steps:
        return None
    first_name = member.full_name.split()[0]
    reminders = [
        {"title": f"{step.action} for {member.full_name}", "due_at": f"{step.start_by}T09:00:00+04:00"}
        for step in plan.steps
    ]
    events = [
        {
            "date": step.start_by,
            "summary": f"SPIDY: {step.action} – {member.full_name}",
            "description": f"{step.reason} Verify current requirements: {', '.join(step.verify_at)}",
        }
        for step in plan.steps
    ]
    docs_needed = ", ".join(DOC_LABELS[s.doc_type] for s in plan.steps)
    plural = "" if len(plan.steps) == 1 else "s"
    if (member.relationship or "self").lower() == "self":
        draft = None  # your own renewals: reminders and calendar only, no message
    else:
        sponsor_step = next((s for s in plan.steps if (s.blocked_by or "").startswith("sponsor:")), None)
        after = f" We'll do it after {sponsor_step.blocked_by.split(':', 1)[1]}'s visa is renewed." if sponsor_step else ""
        draft = (
            f"Hi {first_name}, your {docs_needed} need{plural} renewing soon.{after} "
            f"Please keep your passport and a recent photo ready. SPIDY has put the dates in our calendar."
        )
    return {
        "member_id": str(member.id),
        "employee": member.full_name,
        "reminders": reminders,
        "calendar_events": events,
        "draft_message": {"to": member.full_name, "text": draft, "channel": "share_sheet"} if draft else None,
    }


async def _prepare_pack(args: dict, context: ToolContext, db: AsyncSession) -> Proposal:
    today = household.uae_now().date()
    _, plans = await _household_plans(db, context.user_id, today)
    row, candidates = _resolve_member(plans, str(args.get("employee") or ""))
    if row is None:
        return Proposal(args=None, error={"error": "ambiguous_member" if candidates else "member_not_found", "candidates": candidates})
    member, plan = row
    pack = _build_pack(member, plan)
    if pack is None:
        return Proposal(args=None, error={"error": "nothing_due", "employee": member.full_name})
    n = len(pack["reminders"])
    message = " and a draft message to them" if pack.get("draft_message") else ""
    summary = (
        f"I've prepared a renewal pack for {pack['employee']}: {n} reminder{'s' if n != 1 else ''}, "
        f"a calendar file{message}. Nothing is sent or paid. Approve it on your phone?"
    )
    return Proposal(args=pack, summary=summary)


async def _execute_pack(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    if not args.get("reminders"):
        return ToolResult(ok=False, data={"error": "empty_pack"}, spoken_hint="There was nothing to do.")
    created: list[str] = []
    for item in args["reminders"]:
        due_at = datetime.fromisoformat(item["due_at"]).astimezone(timezone.utc)
        reminder = Reminder(user_id=context.user_id, title=item["title"][:500], due_at=due_at, created_via="agent")
        db.add(reminder)
        await db.flush()
        created.append(str(reminder.id))
    calendar = build_calendar(
        [(date.fromisoformat(e["date"]), e["summary"], e["description"]) for e in args["calendar_events"]]
    )
    await db.commit()
    n = len(created)
    return ToolResult(
        ok=True,
        data={"reminder_ids": created, "calendar_ics": calendar, "draft_message": args.get("draft_message")},
        spoken_hint=(
            f"Done. {n} reminder{'s' if n != 1 else ''} set, the calendar file is ready, and the "
            f"draft message to {args['employee']} is waiting for you to send."
            if args.get("draft_message")
            else f"Done. {n} reminder{'s' if n != 1 else ''} set and the calendar file is ready."
        ),
    )


# ------------------------------------------------------------------------- tools

_PERSON_ARG = {
    "type": "object",
    "properties": {"employee": {"type": "string", "description": "Family member's name as the user said it (or 'me')"}},
    "required": ["employee"],
}

PERSONAL_OVERVIEW_TOOL = SimpleToolSpec(
    tool_id="compliance_overview",
    description=(
        "List the household's family members with each document's days left and status (ok, due, "
        "urgent, expired): passports, residence visas, Emirates IDs, health insurance, driving licence, "
        "car insurance and registration, tenancy contract. Use for 'what needs attention' questions."
    ),
    input_schema={"type": "object", "properties": {}},
    risk_level=0,
    handler=_overview_handler,
    agent="planner",
)

PERSONAL_PLAN_TOOL = SimpleToolSpec(
    tool_id="renewal_plan",
    description=(
        "Build the ordered renewal plan for one family member: which documents to renew and in what order "
        "(health insurance and passport before the visa, Emirates ID after the visa, car insurance before "
        "registration, and a dependant's visa after the sponsor's visa), with start-by dates and reasons."
    ),
    input_schema=_PERSON_ARG,
    risk_level=0,
    handler=_plan_handler,
    agent="planner",
)

PERSONAL_PACK_TOOL = SimpleToolSpec(
    tool_id="prepare_renewal_pack",
    description=(
        "Propose a renewal pack for one family member: reminders, a calendar file and, for others in the "
        "family, a draft message. Requires the user's approval on their phone before anything happens. It "
        "never sends messages, pays fees or submits applications."
    ),
    input_schema=_PERSON_ARG,
    risk_level=3,
    handler=_execute_pack,
    agent="doer",
    prepare=_prepare_pack,
    approval_ttl_seconds=600,
)
