"""Creates the database engine for the app and for Alembic."""

import asyncio
import ssl
import sys

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings

# Shared hosting drops a MySQL connection after a few idle seconds. One request
# can wait longer than that for the model, so each session asks for more.
_MYSQL_IDLE_SECONDS = 600

_MYSQL_SESSION = (
    "SET SESSION time_zone = '+00:00', "
    # Without strict mode MySQL cuts long text short instead of refusing it.
    "sql_mode = 'STRICT_TRANS_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION', "
    f"wait_timeout = {_MYSQL_IDLE_SECONDS}"
)


class _NamedTLSContext(ssl.SSLContext):
    """Verifies the server certificate against a given name instead of the
    address we connect to (a database reached by IP address has a certificate
    for its host name)."""

    certificate_name: str | None = None

    def wrap_bio(self, incoming, outgoing, server_side=False, server_hostname=None, session=None):
        return super().wrap_bio(
            incoming,
            outgoing,
            server_side=server_side,
            server_hostname=self.certificate_name or server_hostname,
            session=session,
        )


def mysql_tls_context(certificate_name: str | None) -> ssl.SSLContext:
    context = _NamedTLSContext(ssl.PROTOCOL_TLS_CLIENT)  # verifies chain and name
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_default_certs()
    context.certificate_name = certificate_name
    return context


def make_engine(settings: Settings, **kwargs) -> AsyncEngine:
    url = make_url(settings.database_url)
    if url.get_backend_name() not in ("mysql", "mariadb"):
        return create_async_engine(url, pool_pre_ping=True, **kwargs)

    connect_args: dict = {"init_command": _MYSQL_SESSION, "connect_timeout": 15}
    if settings.mysql_tls:
        connect_args["ssl"] = mysql_tls_context(settings.mysql_tls_name)
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=_MYSQL_IDLE_SECONDS // 2,
        isolation_level="READ COMMITTED",  # PostgreSQL's default, which the app was written for
        connect_args=connect_args,
        **kwargs,
    )
    if settings.mysql_tls and sys.platform == "win32":
        event.listen(engine.sync_engine, "do_connect", _require_selector_loop)
    return engine


def _require_selector_loop(dialect, conn_rec, cargs, cparams) -> None:
    """aiomysql cannot start TLS on Windows' default (Proactor) event loop; it
    fails with an unhelpful "[WinError 87] The parameter is incorrect"."""
    if isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):
        raise RuntimeError(
            "MySQL over TLS needs the selector event loop on Windows: start the API with "
            "'uvicorn app.main:app --reload' (the --reload flag selects it)."
        )
