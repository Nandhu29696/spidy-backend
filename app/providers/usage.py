"""AI-usage metering helpers (ported/adapted from spidy_personal).

Records one row per model call under the agent turn's run id, and sums this
month's use into an allowance. Tokens are metered exactly; cost is filled only
when the model's price is listed in `_PRICES` (otherwise 0, price_known False).
An "AI action" is a distinct `execution_id` (so several model rounds in one
turn count as one action). Limits come from settings and default to 0 (no
limit).
"""

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.time import utcnow
from app.db.models.family import FamilyGroup
from app.db.models.usage import UsageRecord

# Rough list prices in USD per 1,000,000 tokens (input, output) for the models
# we actually call. Unknown models meter tokens but report cost 0.
_PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-3.8-live": (Decimal("0.50"), Decimal("2.00")),
}


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> tuple[Decimal, bool]:
    price = _PRICES.get(model)
    if price is None:
        return Decimal(0), False
    pin, pout = price
    cost = (Decimal(tokens_in) * pin + Decimal(tokens_out) * pout) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001")), True


async def tenant_for(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    """The household the usage belongs to (the account's owned household), or
    None before the account has one."""
    return await db.scalar(
        select(FamilyGroup.id).where(FamilyGroup.owner_user_id == user_id).order_by(FamilyGroup.created_at).limit(1))


def record_turn(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    execution_id: uuid.UUID,
    usage: dict | None,
    latency_ms: int = 0,
    kind: str = "agent_turn",
) -> None:
    """Add a usage row for one model call. Added to the session; the caller
    commits (the agent turn already commits as it progresses)."""
    usage = usage or {}
    model = str(usage.get("model") or "unknown")[:64]
    tokens_in = int(usage.get("prompt_tokens") or 0)
    tokens_out = int(usage.get("output_tokens") or 0)
    cost, known = cost_usd(model, tokens_in, tokens_out)
    db.add(UsageRecord(
        user_id=user_id, tenant_id=tenant_id, execution_id=execution_id, kind=kind, model_id=model,
        tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost, price_known=1 if known else 0,
        latency_ms=latency_ms, occurred_at=utcnow(),
    ))


def _month_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    renews = (start.replace(day=28) + timedelta(days=7)).replace(day=1)
    return start, start, renews


async def allowance(
    db: AsyncSession, user_id: uuid.UUID, tenant_id: uuid.UUID | None, now: datetime | None = None,
) -> dict:
    """This month's AI use against the allowance: actions, tokens, cost, limits."""
    now = now or utcnow()
    start, first, renews = _month_bounds(now)
    whose = (UsageRecord.tenant_id == tenant_id) if tenant_id is not None else and_(
        UsageRecord.tenant_id.is_(None), UsageRecord.user_id == user_id)
    this_month = and_(whose, UsageRecord.occurred_at >= start)

    row = (await db.execute(select(
        func.count(distinct(UsageRecord.execution_id)),
        func.coalesce(func.sum(UsageRecord.tokens_in), 0),
        func.coalesce(func.sum(UsageRecord.tokens_out), 0),
        func.coalesce(func.sum(UsageRecord.cost_usd), 0),
    ).where(this_month))).one()
    by_kind = dict((await db.execute(
        select(UsageRecord.kind, func.count(distinct(UsageRecord.execution_id)))
        .where(this_month).group_by(UsageRecord.kind))).all())

    settings = get_settings()
    limit = max(0, int(getattr(settings, "ai_monthly_actions", 0) or 0))
    budget = Decimal(str(max(0.0, float(getattr(settings, "ai_monthly_budget_usd", 0.0) or 0.0))))
    actions = int(row[0] or 0)
    cost = Decimal(str(row[3] or 0))
    exhausted = "actions" if limit and actions >= limit else "budget" if budget and cost >= budget else None
    return {
        "period": {"start": first.date().isoformat(), "renews_on": renews.date().isoformat(), "time_zone": "Asia/Dubai"},
        "ai_actions": actions,
        "agent_turns": int(by_kind.get("agent_turn", 0)),
        "document_reads": int(by_kind.get("document_read", 0)),
        "tokens_in": int(row[1] or 0),
        "tokens_out": int(row[2] or 0),
        "cost_usd": str(cost.quantize(Decimal("0.0001"))),
        "limits": {"ai_actions": limit or None, "cost_usd": str(budget.quantize(Decimal("0.01"))) if budget else None},
        "exhausted": exhausted,
    }
