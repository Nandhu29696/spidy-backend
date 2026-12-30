"""One-off: create spidy_dev.db's schema directly from the SQLAlchemy models,
bypassing Alembic (which needs SQLite "batch mode" for constraint DDL that
these migrations don't use, since they're written for Postgres). Not part of
the app -- a throwaway dev-setup script for the no-Docker demo path, see
backend/README.md. The real migrations in alembic/versions/ are unaffected
and still what ships against Postgres.
"""

import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db.base import Base
import app.db.models  # noqa: F401 -- registers every table, including the Compliance Desk ones


async def main() -> None:
    settings = get_settings()
    if not settings.database_url.startswith("sqlite"):
        raise SystemExit("This script is only for SQLite. Use 'alembic upgrade head' for PostgreSQL and MySQL.")
    engine = create_async_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    print(f"Created schema at {settings.database_url}")


if __name__ == "__main__":
    asyncio.run(main())
