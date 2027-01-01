"""Export call-log rows to CSV with the full number decrypted (server-only).

The phone number is encrypted at rest in ``call_log_entries.number_enc``; a raw
DB/phpMyAdmin export therefore only exposes ``number_last4``. This helper uses the
household key (the same ``SPIDY_DATA_KEY`` the running backend holds) to decrypt the
full numbers and writes a CSV identical to the raw table plus a ``number`` column.

Decryption must run inside the deployed container: only there are both the
``SPIDY_DATA_KEY`` master secret AND the MySQL ``family_groups.dek_wrapped`` rows
that the per-household data key is unwrapped from. The encrypted bytes alone
(e.g. a phpMyAdmin CSV of ``number_enc``) cannot be decrypted anywhere else, and
survive a CSV round-trip lossily anyway.

The CSV goes to stdout; the summary goes to stderr. To RUN FROM YOUR LAPTOP AND
STORE THE RESULT LOCALLY (nothing is written on the VPS), pipe the container's
stdout back over SSH into a local file:

    # Windows PowerShell / Git Bash, from your machine:
    ssh root@srv1843343 "docker exec spidy-backend python -m scripts.export_call_log_csv" \
        > "D:/Suga S AI Tech/Spidy/call_log_decrypted.csv"

    # only the most recent 5000, or one user:
    ssh root@srv1843343 "docker exec spidy-backend python -m scripts.export_call_log_csv --limit 5000" > recent_decrypted.csv
    ssh root@srv1843343 "docker exec spidy-backend python -m scripts.export_call_log_csv --user <user-uuid>" > user_decrypted.csv

Timestamps are converted to Indian format (DD-MM-YYYY HH:MM:SS, IST) by default;
pass --iso for raw ISO-8601 UTC.

Columns: id, user_id, device_id, number, number_last4, contact_name, direction,
called_at, duration_s, created_at  (number = full decrypted number).
"""

import argparse
import asyncio
import csv
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db.models.telemetry import CallLogEntry
from app.db.session import SessionLocal
from app.household.service import household_for
from app.security import fieldcrypt

_FIELD = "telemetry.call_number"

# India Standard Time. India has no DST, so a fixed +5:30 offset is exact.
# Timestamps are stored in UTC (see telemetry ingest), so we shift before formatting.
_IST = timezone(timedelta(hours=5, minutes=30))


def _fmt(dt: datetime | None, *, ist: bool, iso: bool) -> str:
    """Format a stored UTC timestamp. Default: Indian format in IST
    (DD-MM-YYYY HH:MM:SS). --iso keeps the raw ISO-8601 UTC value instead."""
    if dt is None:
        return ""
    if dt.tzinfo is None:  # stored values are UTC; treat naive as UTC
        dt = dt.replace(tzinfo=timezone.utc)
    if iso:
        return dt.isoformat()
    if ist:
        dt = dt.astimezone(_IST)
    return dt.strftime("%d-%m-%Y %H:%M:%S")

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


async def main(limit: int, user_filter: str | None, iso: bool) -> None:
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
                    _fmt(r.called_at, ist=True, iso=iso),
                    r.duration_s,
                    _fmt(r.created_at, ist=True, iso=iso),
                ]
            )
            written += 1

    print(f"{written} call(s) exported with full numbers decrypted.", file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Export call-log CSV with decrypted numbers.")
    ap.add_argument("--limit", type=int, default=100000, help="max rows (most recent first)")
    ap.add_argument("--user", default=None, help="only this user_id (uuid)")
    ap.add_argument("--iso", action="store_true",
                    help="keep raw ISO-8601 UTC timestamps (default: Indian format DD-MM-YYYY HH:MM:SS in IST)")
    args = ap.parse_args()
    asyncio.run(main(args.limit, args.user, args.iso))
