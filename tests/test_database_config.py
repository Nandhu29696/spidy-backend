"""Database selection and the MySQL/MariaDB variants of the schema. No server
is contacted: the DDL is only compiled."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateTable

import app.db.models  # noqa: F401 — registers tables
from app.core.config import Settings
from app.db.base import Base
from app.db.engine import mysql_tls_context
from app.db.types import UTCDateTime

MYSQL_ENV = {
    "MYSQL_DATABASE_HOST": "db.example",
    "MYSQL_DATABASE_PORT": "3307",
    "MYSQL_DATABASE_NAME": "spidy",
    "MYSQL_DATABASE_USER": "spidy_app",
    "MYSQL_DATABASE_PASSWORD": "p@ss:w/rd%41#",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in [*MYSQL_ENV, "SPIDY_DATABASE_URL"]:
        monkeypatch.delenv(name, raising=False)


def settings_with(monkeypatch, env: dict[str, str]) -> Settings:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)


def test_default_is_local_postgres(monkeypatch):
    assert settings_with(monkeypatch, {}).database_url.startswith("postgresql+asyncpg://")


def test_mysql_settings_are_used_and_password_survives(monkeypatch):
    url = make_url(settings_with(monkeypatch, MYSQL_ENV).database_url)
    assert url.drivername == "mysql+aiomysql"
    assert (url.host, url.port, url.database, url.username) == ("db.example", 3307, "spidy", "spidy_app")
    assert url.password == MYSQL_ENV["MYSQL_DATABASE_PASSWORD"]
    assert url.query["charset"] == "utf8mb4"


def test_explicit_url_wins_over_mysql(monkeypatch):
    env = {**MYSQL_ENV, "SPIDY_DATABASE_URL": "sqlite+aiosqlite:///./x.db"}
    assert settings_with(monkeypatch, env).database_url == "sqlite+aiosqlite:///./x.db"


def test_partial_mysql_settings_name_what_is_missing(monkeypatch):
    env = {k: v for k, v in MYSQL_ENV.items() if k != "MYSQL_DATABASE_PASSWORD"}
    with pytest.raises(ValidationError, match="MYSQL_DATABASE_PASSWORD"):
        settings_with(monkeypatch, env)


def test_mysql_tls_verifies_by_default(monkeypatch):
    assert settings_with(monkeypatch, MYSQL_ENV).mysql_tls is True
    context = mysql_tls_context("db.example")
    assert context.check_hostname is True
    assert context.verify_mode.name == "CERT_REQUIRED"


def test_mysql_schema():
    ddl = {t.name: str(CreateTable(t).compile(dialect=mysql.dialect())) for t in Base.metadata.sorted_tables}
    assert "credential_id VARBINARY(1023)" in ddl["passkeys"]
    assert "created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)" in ddl["conversation_messages"]
    assert not any(" DATETIME " in text or " DATETIME," in text for text in ddl.values())


def test_postgres_schema_is_unchanged():
    ddl = {t.name: str(CreateTable(t).compile(dialect=postgresql.dialect())) for t in Base.metadata.sorted_tables}
    assert "credential_id BYTEA" in ddl["passkeys"]
    assert "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL" in ddl["users"]


def test_times_are_stored_as_utc_and_read_back_aware():
    column, dialect = UTCDateTime(), mysql.dialect()
    dubai = datetime(2027, 1, 5, 9, 0, tzinfo=timezone(timedelta(hours=4)))
    stored = column.process_bind_param(dubai, dialect)
    assert stored == datetime(2027, 1, 5, 5, 0)
    assert column.process_result_value(stored, dialect) == dubai


def test_pool_ping_matches_the_installed_driver():
    """SQLAlchemy must know how to call ping() on a reused MySQL connection;
    with PyMySQL 1.2 it guesses wrong and every second request fails."""
    import inspect

    from aiomysql import Connection
    from sqlalchemy.dialects.mysql.aiomysql import AsyncAdapt_aiomysql_connection, dialect

    takes_reconnect = "reconnect" in inspect.signature(AsyncAdapt_aiomysql_connection.ping).parameters
    assert takes_reconnect and "reconnect" in inspect.signature(Connection.ping).parameters
    assert dialect(dbapi=dialect.import_dbapi())._send_false_to_ping is True
