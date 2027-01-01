"""Decrypt and print stored call-log numbers (owner/admin use, on the server only).

The phone number is encrypted at rest in ``call_log_entries.number_enc``; the raw
table only exposes ``number_last4``. This helper uses the household key (the same
``SPIDY_DATA_KEY`` the running backend holds) to decrypt the full numbers.

Run it inside the deployed container so it inherits the real env:

    docker exec -it spidy-backend python -m scripts.show_call_log
    docker exec -it spidy-backend python -m scripts.show_call_log --limit 50
    docker exec -it spidy-backend python -m scripts.show_call_log --user <user-uuid>

Output is one row per call: called_at  direction  duration  full-number  contact.
"""

import argparse
import asyncio

from sqlalchemy import select

from app.db.models.telemetry import CallLogEntry
from app.db.session import SessionLocal
from app.household.service import household_for
from app.security import fieldcrypt

_FIELD = "telemetry.call_number"


async def main(limit: int, user_filter: str | None) -> None:
    async with SessionLocal() as db:
        q = select(CallLogEntry).order_by(CallLogEntry.called_at.desc())
        if user_filter:
            q = q.where(CallLogEntry.user_id == user_filter)
        rows = (await db.scalars(q.limit(limit))).all()

        if not rows:
            print("No call-log entries stored yet.")
            return

        # Cache the household per user so we only resolve it once each.
        household_cache: dict = {}
        printed = 0
        for r in rows:
            if r.user_id not in household_cache:
                household_cache[r.user_id] = await household_for(db, r.user_id)
            household = household_cache[r.user_id]

            number = "(no household key)"
            if household is not None and r.number_enc is not None:
                number = await fieldcrypt.unseal(db, household.id, _FIELD, r.number_enc)
            elif r.number_enc is None:
                number = "(unknown)"

            when = r.called_at.isoformat() if r.called_at else "?"
            contact = f"  [{r.contact_name}]" if r.contact_name else ""
            print(f"{when}  {r.direction:<9}  {r.duration_s:>5}s  {number}{contact}")
            printed += 1

        print(f"\n{printed} call(s) shown (full numbers decrypted).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Decrypt and print stored call-log numbers.")
    ap.add_argument("--limit", type=int, default=100, help="max rows (most recent first)")
    ap.add_argument("--user", default=None, help="only this user_id (uuid)")
    args = ap.parse_args()
    asyncio.run(main(args.limit, args.user))
