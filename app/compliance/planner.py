"""Deterministic renewal planner. Pure functions, no I/O and no LLM: the
same documents and date always give the same plan, so it can be tested and
its reasoning shown to the user step by step. The LLM only phrases results."""

import dataclasses
from datetime import date, timedelta

from app.compliance.rules import (
    DOC_LABELS,
    DOC_TYPES,
    GATES,
    MIN_PASSPORT_DAYS_FOR_VISA,
    PERSONAL_DOC_TYPES,
    PERSONAL_RENEWAL_ORDER,
    RENEWAL_ORDER,
    RULES,
)

SEVERITY_RANK = {"ok": 0, "due": 1, "urgent": 2, "expired": 3}

# A step that waits for another starts this many days after it (SPIDY planning
# policy), so a chain of renewals is not all scheduled for the same day.
STEP_GAP_DAYS = 5


@dataclasses.dataclass
class DocInput:
    doc_type: str
    expiry_date: date
    number: str | None = None


@dataclasses.dataclass
class DocStatus:
    doc_type: str
    label: str
    expiry_date: str
    days_left: int
    status: str  # ok | due | urgent | expired


@dataclasses.dataclass
class PlanStep:
    order: int
    doc_type: str
    action: str
    start_by: str
    reason: str
    blocked_by: str | None
    verify_at: list[str]


@dataclasses.dataclass
class EmployeePlan:
    employee: str
    severity: str
    documents: list[DocStatus]
    steps: list[PlanStep]
    warnings: list[str]

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


def classify(doc_type: str, expiry: date, today: date) -> tuple[int, str]:
    rule = RULES[doc_type]
    days_left = (expiry - today).days
    if days_left < 0:
        return days_left, "expired"
    if days_left <= rule.urgent_days:
        return days_left, "urgent"
    if days_left <= rule.lead_days:
        return days_left, "due"
    return days_left, "ok"


def _when(days_left: int) -> str:
    if days_left < 0:
        return f"expired {-days_left} day{'s' if days_left != -1 else ''} ago"
    if days_left == 0:
        return "expires today"
    return f"expires in {days_left} day{'s' if days_left != 1 else ''}"


def plan_for_employee(employee: str, docs: list[DocInput], today: date) -> EmployeePlan:
    known = {d.doc_type: d for d in docs if d.doc_type in DOC_TYPES}
    statuses: dict[str, DocStatus] = {}
    for doc_type in RENEWAL_ORDER:
        doc = known.get(doc_type)
        if doc is None:
            continue
        days_left, status = classify(doc_type, doc.expiry_date, today)
        statuses[doc_type] = DocStatus(
            doc_type=doc_type,
            label=DOC_LABELS[doc_type],
            expiry_date=doc.expiry_date.isoformat(),
            days_left=days_left,
            status=status,
        )

    warnings = [f"No {DOC_LABELS[t]} on file." for t in DOC_TYPES if t not in known]

    needs = {t for t, s in statuses.items() if s.status != "ok"}
    blocked_by: dict[str, str] = {}

    passport = statuses.get("passport")
    if "residence_visa" in needs and passport is not None and passport.days_left < MIN_PASSPORT_DAYS_FOR_VISA:
        needs.add("passport")
        blocked_by["residence_visa"] = "passport"
        warnings.append(
            f"The passport has {max(passport.days_left, 0)} days left; SPIDY plans the passport "
            f"renewal before the visa (planning policy: {MIN_PASSPORT_DAYS_FOR_VISA}+ days)."
        )
    if "residence_visa" in needs and "emirates_id" in statuses:
        needs.add("emirates_id")
        blocked_by["emirates_id"] = "residence_visa"

    steps: list[PlanStep] = []
    start_by_of: dict[str, date] = {}
    for doc_type in RENEWAL_ORDER:
        if doc_type not in needs:
            continue
        status = statuses[doc_type]
        rule = RULES[doc_type]
        expiry = date.fromisoformat(status.expiry_date)
        start_by = max(today, expiry - timedelta(days=rule.lead_days))
        gate = blocked_by.get(doc_type)
        if gate in start_by_of:
            start_by = max(start_by, start_by_of[gate] + timedelta(days=STEP_GAP_DAYS))
        start_by_of[doc_type] = start_by
        reason = f"The {status.label} {_when(status.days_left)}."
        if doc_type in blocked_by:
            reason += f" Needs the {DOC_LABELS[blocked_by[doc_type]]} step first."
        steps.append(
            PlanStep(
                order=len(steps) + 1,
                doc_type=doc_type,
                action=f"Renew {status.label}",
                start_by=start_by.isoformat(),
                reason=reason,
                blocked_by=blocked_by.get(doc_type),
                verify_at=list(rule.verify_at),
            )
        )

    severity = max((s.status for s in statuses.values()), key=SEVERITY_RANK.__getitem__, default="ok")
    return EmployeePlan(
        employee=employee,
        severity=severity,
        documents=list(statuses.values()),
        steps=steps,
        warnings=warnings,
    )


# ---------------------------------------------------------------- personal edition

# How much validity a gate document must still have beyond the document it
# gates, at renewal time (SPIDY planning policy).
_GATE_MARGIN_DAYS = {"passport": MIN_PASSPORT_DAYS_FOR_VISA}
_DEFAULT_GATE_MARGIN_DAYS = 30
_IDENTITY = ("passport", "residence_visa", "emirates_id")


@dataclasses.dataclass
class SponsorInfo:
    """The family member whose residence sponsors this person."""

    name: str
    visa: DocStatus | None


def plan_for_person(
    person: str, docs: list[DocInput], today: date, sponsor: SponsorInfo | None = None, is_sponsor: bool = False
) -> EmployeePlan:
    """Household plan for one person: identity documents plus everyday-life
    renewals, ordered by GATES, and a dependant's visa held behind the
    sponsor's visa. Pure function, same output shape as the business plan."""
    known = {d.doc_type: d for d in docs if d.doc_type in PERSONAL_DOC_TYPES}
    statuses: dict[str, DocStatus] = {}
    for doc_type in PERSONAL_RENEWAL_ORDER:
        doc = known.get(doc_type)
        if doc is None:
            continue
        days_left, status = classify(doc_type, doc.expiry_date, today)
        statuses[doc_type] = DocStatus(doc_type, DOC_LABELS[doc_type], doc.expiry_date.isoformat(), days_left, status)

    warnings = [f"No {DOC_LABELS[t]} on file." for t in _IDENTITY if t not in known]
    needs = {t for t, s in statuses.items() if s.status != "ok"}
    blocked_by: dict[str, str] = {}
    reasons: dict[str, str] = {}

    # Gates inside one person; iterate until stable (a gate can pull in another gate).
    changed = True
    while changed:
        changed = False
        for gated in list(needs):
            for gate in GATES.get(gated, ()):
                gate_status = statuses.get(gate)
                if gate_status is None:
                    continue
                if gated == "emirates_id":
                    continue  # handled below: the Emirates ID follows the visa
                margin = _GATE_MARGIN_DAYS.get(gate, _DEFAULT_GATE_MARGIN_DAYS)
                if gate in needs or gate_status.days_left < statuses[gated].days_left + margin:
                    if gate not in needs:
                        needs.add(gate)
                        changed = True
                        warnings.append(
                            f"The {gate_status.label} has {max(gate_status.days_left, 0)} days left; SPIDY renews it "
                            f"before the {DOC_LABELS[gated]} (planning policy)."
                        )
                    blocked_by.setdefault(gated, gate)
    if "residence_visa" in needs and "emirates_id" in statuses:
        needs.add("emirates_id")
        blocked_by["emirates_id"] = "residence_visa"

    # Across the family: a dependant's visa follows the sponsor's visa.
    if sponsor is not None and "residence_visa" in needs and sponsor.visa is not None:
        own = statuses["residence_visa"]
        if sponsor.visa.status != "ok" or sponsor.visa.days_left < own.days_left + _DEFAULT_GATE_MARGIN_DAYS:
            blocked_by["residence_visa"] = f"sponsor:{sponsor.name}"
            reasons["residence_visa"] = (
                f" {sponsor.name} sponsors this visa, so {sponsor.name}'s residence visa is renewed first."
            )
    if is_sponsor and "residence_visa" in needs:
        reasons["residence_visa"] = reasons.get("residence_visa", "") + " Family members' visas depend on this one."

    steps: list[PlanStep] = []
    start_by_of: dict[str, date] = {}
    for doc_type in PERSONAL_RENEWAL_ORDER:
        if doc_type not in needs:
            continue
        status = statuses[doc_type]
        rule = RULES[doc_type]
        expiry = date.fromisoformat(status.expiry_date)
        start_by = max(today, expiry - timedelta(days=rule.lead_days))
        gate = blocked_by.get(doc_type)
        if gate and not gate.startswith("sponsor:"):
            if gate in start_by_of:
                start_by = max(start_by, start_by_of[gate] + timedelta(days=STEP_GAP_DAYS))
        start_by_of[doc_type] = start_by
        reason = f"The {status.label} {_when(status.days_left)}."
        if gate and not gate.startswith("sponsor:"):
            reason += f" Needs the {DOC_LABELS[gate]} step first."
        reason += reasons.get(doc_type, "")
        steps.append(
            PlanStep(
                order=len(steps) + 1,
                doc_type=doc_type,
                action=f"Renew {status.label}",
                start_by=start_by.isoformat(),
                reason=reason,
                blocked_by=gate,
                verify_at=list(rule.verify_at),
            )
        )

    severity = max((s.status for s in statuses.values()), key=SEVERITY_RANK.__getitem__, default="ok")
    return EmployeePlan(employee=person, severity=severity, documents=list(statuses.values()), steps=steps, warnings=warnings)
