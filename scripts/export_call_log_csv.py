"""Export call-log rows to CSV with the full number decrypted (server-only).

The phone number is encrypted at rest in ``call_log_entries.number_enc``; a raw
DB/phpMyAdmin export therefore only exposes ``number_last4``. This helper uses the
household key (the same ``SPIDY_DATA_KEY`` the running backend holds) to decrypt the
full numbers and writes a CSV identical to the raw table plus a ``number`` column.

Run it inside the deployed container so it inherits the real env and DB. The CSV
goes to stdout; the summary goes to stderr, so you can redirect cleanly:

    docker exec spidy-backend python -m scripts.export_call_log_csv > call_log_decrypted.csv
    docker exec spidy-backend python -m scripts.export_call_log_csv --limit 5000 > out.csv
    docker exec spidy-backend python -m scripts.export_call_log_csv --user <user-uuid> > out.csv

Columns: id, user_id, device_id, number, number_last4, contact_name, direction,
called_at, duration_s, created_at  (number = full decrypted number).
"""

import argparse
import asyncio
import csv
import sys

from sqlalchemy import select

from app.db.models.telemetry import CallLogEntry
from app.db.session import SessionLocal
from app.household.service import household_for
from app.security import fieldcrypt

_FIELD = "telemetry.call_number"

_COLUMNS = [
    "id",
    "user_id",
    "device_id",
    "number",
    "number_last4",
    "contact_name",
    "direction",
    "called_at",
    "duration_s",
    "created_at",
]


async def main(limit: int, user_filter: str | None) -> None:
    writer = csv.writer(sys.stdout)
    writer.writerow(_COLUMNS)

    async with SessionLocal() as db:
        q = select(CallLogEntry).order_by(CallLogEntry.called_at.desc())
        if user_filter:
            q = q.where(CallLogEntry.user_id == user_filter)
        rows = (await db.scalars(q.limit(limit))).all()

        # Cache the household per user so we only resolve it once each.
        household_cache: dict = {}
        written = 0
        for r in rows:
            if r.user_id not in household_cache:
                household_cache[r.user_id] = await household_for(db, r.user_id)
            household = household_cache[r.user_id]

            number = ""
            if household is not None and r.number_enc is not None:
                number = await fieldcrypt.unseal(db, household.id, _FIELD, r.number_enc)

            writer.writerow(
                [
                    r.id,
                    r.user_id,
                    r.device_id,
                    number,
                    r.number_last4,
                    r.contact_name or "",
                    r.direction,
                    r.called_at.isoformat() if r.called_at else "",
                    r.duration_s,
                    r.created_at.isoformat() if r.created_at else "",
                ]
            )
            written += 1

    print(f"{written} call(s) exported with full numbers decrypted.", file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Export call-log CSV with decrypted numbers.")
    ap.add_argument("--limit", type=int, default=100000, help="max rows (most recent first)")
    ap.add_argument("--user", default=None, help="only this user_id (uuid)")
    args = ap.parse_args()
    asyncio.run(main(args.limit, args.user))
