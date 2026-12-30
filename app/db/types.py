"""Column types that behave the same on PostgreSQL, MySQL/MariaDB and SQLite.

PostgreSQL keeps exactly the column types it always had; only the other
databases get a variant. Used by the models and by the migrations.
"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, LargeBinary, func
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import TypeDecorator

_MYSQL = ("mysql", "mariadb")


class UTCDateTime(TypeDecorator):
    """A moment in time: always written as UTC and read back timezone-aware.

    MySQL and SQLite have no timezone-aware column type and would silently drop
    the offset ("09:00+04:00" would be stored as 09:00). MySQL also keeps whole
    seconds by default, which loses the order of chat messages saved 1 ms apart,
    hence DATETIME(6).
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name in _MYSQL:
            return dialect.type_descriptor(mysql.DATETIME(fsp=6))
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None or dialect.name == "postgresql":
            return value
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class utc_now(FunctionElement):
    """Server-side default for UTCDateTime columns: now(), except on MySQL,
    where the default must have the same precision as the column."""

    type = DateTime(timezone=True)
    inherit_cache = True


@compiles(utc_now)
def _utc_now_default(element, compiler, **kw) -> str:
    return compiler.process(func.now(), **kw)


@compiles(utc_now, "mysql")
@compiles(utc_now, "mariadb")
def _utc_now_mysql(element, compiler, **kw) -> str:
    # The connection runs with time_zone = '+00:00' (app/db/engine.py).
    return "CURRENT_TIMESTAMP(6)"


# WebAuthn credential ids are at most 1023 bytes. MySQL cannot put a unique
# index on a BLOB without a length, so it gets a sized binary column.
CredentialId = LargeBinary().with_variant(mysql.VARBINARY(1023), *_MYSQL)
