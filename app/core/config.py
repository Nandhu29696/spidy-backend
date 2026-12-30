"""Backend environment configuration (§5.7.1). Loaded once from environment
variables / a git-ignored .env file — never bundled into a client build."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="SPIDY_",
        extra="ignore",
    )

    # "dev" (local) or "production" (hosted). Production refuses to start with
    # the placeholder JWT secret.
    environment: Literal["dev", "production"] = "dev"

    # Which SPIDY entry this deployment serves. SPIDY is now the personal
    # household edition; "business" remains only until the legacy Compliance
    # Desk code is fully removed.
    product: Literal["business", "personal"] = "personal"

    # A "family" server holds a real household's data and must have consent on
    # record before AI/cross-border processing; "judge_demo" holds synthetic
    # data only. Only consulted when environment is "production".
    deployment: Literal["family", "judge_demo"] = "family"

    # Folder with the entry's Expo web export (index.html), served at "/".
    web_dist: str | None = None

    # Order: SPIDY_DATABASE_URL if set, else the MYSQL_DATABASE_* settings below
    # if set, else this local PostgreSQL.
    database_url: str = "postgresql+asyncpg://spidy:spidy@localhost:5432/spidy_dev"

    # MySQL / MariaDB, as separate values the way hosting panels show them.
    mysql_host: str | None = Field(default=None, validation_alias="MYSQL_DATABASE_HOST")
    mysql_port: int = Field(default=3306, validation_alias="MYSQL_DATABASE_PORT")
    mysql_name: str | None = Field(default=None, validation_alias="MYSQL_DATABASE_NAME")
    mysql_user: str | None = Field(default=None, validation_alias="MYSQL_DATABASE_USER")
    mysql_password: str | None = Field(default=None, validation_alias="MYSQL_DATABASE_PASSWORD")
    # Encrypted and verified by default. Set to false only for a database on this machine.
    mysql_tls: bool = Field(default=True, validation_alias="MYSQL_DATABASE_TLS")
    # A name on the server's certificate, when MYSQL_DATABASE_HOST is an IP address.
    mysql_tls_name: str | None = Field(default=None, validation_alias="MYSQL_DATABASE_TLS_NAME")

    # Per-user cap on model-backed requests (agent turns + document reads), so a
    # public demo URL cannot exhaust the model quota. 0 disables the cap.
    ai_requests_per_hour: int = 60

    # Monthly AI allowance shown on the usage screen. ai_monthly_actions caps
    # distinct agent runs; ai_monthly_budget_usd caps estimated model spend.
    # 0 means "no limit" (the screen then shows usage without a ceiling).
    ai_monthly_actions: int = Field(default=0, validation_alias="AI_MONTHLY_ACTIONS")
    ai_monthly_budget_usd: float = Field(default=0.0, validation_alias="AI_MONTHLY_BUDGET_USD")

    # Where the owner's (encrypted) voice-clone sample is written, and the max
    # upload size. The audio is AES-GCM encrypted at rest under a per-user key.
    voice_sample_dir: str = Field(default="var/voice_samples", validation_alias="VOICE_SAMPLE_DIR")
    voice_sample_max_bytes: int = Field(default=12_000_000, validation_alias="VOICE_SAMPLE_MAX_BYTES")

    # Comma-separated browser origins allowed to call the API (the Expo web
    # apps when they are not served from this backend), e.g.
    # "http://localhost:8081,https://spidy-personal.example". Empty = same origin only.
    cors_origins: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_family_server(self) -> bool:
        """A production family server holds a real household's data, so
        cross-border AI needs explicit consent on record (never-asked is
        refused there); dev and judge_demo hold synthetic data only (ADR 0053)."""
        return self.environment == "production" and self.deployment == "family"
    redis_url: str = "redis://localhost:6379/0"
    # "redis" (required outside a single-process local run) or "memory" (§25.0
    # $0 stack fallback when Docker/Redis isn't installed yet — explicit, not
    # auto-detected, so replay protection never silently weakens).
    nonce_cache_backend: Literal["redis", "memory"] = "redis"

    jwt_secret: str = "change-me-dev-only-not-a-real-secret"
    # Master secret for field-level envelope encryption of DC2 data (ADR 0010).
    # Two keys are derived from it: the key-encryption key that wraps each
    # household's data key, and the HMAC key for exact lookups. Required in
    # production; losing it makes every encrypted field unreadable.
    data_key: str = "dev-only-data-key-not-a-real-secret-0000"
    # Set only while a rotation is under way (ADR 0026): the master secret that
    # was current before. It opens what it wrapped or sealed; it wraps nothing new.
    data_key_previous: str | None = None
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30

    # "dev" (accepts any non-empty token, local dev only) or "play_integrity"
    # (not implemented — see IntegrityVerifier in app/security/integrity.py)
    integrity_verifier: Literal["dev", "play_integrity"] = "dev"

    # Request-signature replay window (§10.6)
    signature_window_seconds: int = 300
    nonce_ttl_seconds: int = 300

    # Unprefixed on purpose — matches the literal example in §5.7.1 (GEMINI_API_KEY,
    # GEMINI_MODEL), not read yet by this scaffold (Gemini integration is dev order step 9).
    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    gemini_model: str | None = Field(default=None, validation_alias="GEMINI_MODEL")
    # Used when the primary model times out or errors (reliability for live demos).
    gemini_fallback_model: str | None = Field(default=None, validation_alias="GEMINI_FALLBACK_MODEL")
    # Gemini 3 "thinkingLevel" ("low" | "high"); unset = the model's default.
    gemini_thinking_level: str | None = Field(default=None, validation_alias="GEMINI_THINKING_LEVEL")
    gemini_timeout_seconds: float = Field(default=20.0, validation_alias="GEMINI_TIMEOUT_SECONDS")

    # Live two-way voice (Gemini Live). "off" = the live-call feature is not
    # served; "gemini" = turn it on (also needs GEMINI_API_KEY and a key with
    # access to the live model). The person's own "voice" consent is still
    # required per call. Unprefixed aliases, matching the GEMINI_* convention.
    live_voice: Literal["off", "gemini"] = Field(default="off", validation_alias="LIVE_VOICE")
    live_model: str = Field(default="gemini-3.8-live", validation_alias="LIVE_MODEL")
    live_voice_name: str = Field(default="Kore", validation_alias="LIVE_VOICE_NAME")
    # Hard cap on one call's length. 420 = 7 minutes.
    live_max_seconds: int = Field(default=420, validation_alias="LIVE_MAX_SECONDS")

    # Google Sign-In (§11.2 SPIDY Account — "social login" auth method). This is
    # a separate OAuth client registration from any other integration that might
    # someday use Google/Microsoft APIs on the user's behalf (e.g. a future
    # Calendar/Contacts integration, P1) — do not reuse these credentials for that.
    google_oauth_client_id: str | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_ID")
    google_oauth_client_secret: str | None = Field(default=None, validation_alias="GOOGLE_OAUTH_CLIENT_SECRET")
    google_oauth_redirect_uri: str | None = Field(default=None, validation_alias="GOOGLE_OAUTH_REDIRECT_URI")

    @field_validator("database_url")
    @classmethod
    def _async_driver_url(cls, value: str) -> str:
        """Accept the plain URLs hosted Postgres providers hand out
        (postgres://... ?sslmode=require) and turn them into asyncpg form."""
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _use_mysql_settings(self) -> "Settings":
        if "database_url" in self.model_fields_set:
            return self
        parts = {
            "MYSQL_DATABASE_HOST": self.mysql_host,
            "MYSQL_DATABASE_NAME": self.mysql_name,
            "MYSQL_DATABASE_USER": self.mysql_user,
            "MYSQL_DATABASE_PASSWORD": self.mysql_password,
        }
        missing = [name for name, value in parts.items() if not value]
        if len(missing) == len(parts):
            return self
        if missing:
            raise ValueError(f"MySQL is only partly configured; also set {', '.join(missing)}")
        self.database_url = URL.create(
            "mysql+aiomysql",
            username=self.mysql_user,
            password=self.mysql_password,
            host=self.mysql_host,
            port=self.mysql_port,
            database=self.mysql_name,
            query={"charset": "utf8mb4"},
        ).render_as_string(hide_password=False)
        return self


def normalize_database_url(url: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    if not url.startswith("postgresql+asyncpg://"):
        return url
    parts = urlsplit(url)
    query = []
    for key, val in parse_qsl(parts.query):
        if key == "sslmode":
            query.append(("ssl", val))
        elif key == "channel_binding":
            continue  # libpq-only option; asyncpg rejects it
        else:
            query.append((key, val))
    return urlunsplit(parts._replace(query=urlencode(query)))


_PLACEHOLDER_JWT_SECRET = "change-me-dev-only-not-a-real-secret"
_PLACEHOLDER_DATA_KEY = "dev-only-data-key-not-a-real-secret-0000"


def check_production_settings(settings: "Settings") -> None:
    if settings.environment == "production" and (
        settings.jwt_secret == _PLACEHOLDER_JWT_SECRET or len(settings.jwt_secret) < 32
    ):
        raise RuntimeError("SPIDY_JWT_SECRET must be set to a random value of 32+ characters in production")


def check_data_key(settings: "Settings") -> None:
    """ADR 0010: production never encrypts DC2 data under the development placeholder."""
    if settings.environment == "production" and (
        settings.data_key == _PLACEHOLDER_DATA_KEY or len(settings.data_key) < 32
    ):
        raise RuntimeError("SPIDY_DATA_KEY must be set to a random value of 32+ characters in production")
    previous = settings.data_key_previous or None
    if previous is not None and previous == settings.data_key:
        raise RuntimeError("SPIDY_DATA_KEY_PREVIOUS is the same as SPIDY_DATA_KEY: set the new key, or remove the previous one")
    if settings.environment == "production" and previous is not None and (
        previous == _PLACEHOLDER_DATA_KEY or len(previous) < 32
    ):
        raise RuntimeError("SPIDY_DATA_KEY_PREVIOUS must be the earlier production key, not a placeholder or a short value")


@lru_cache
def get_settings() -> Settings:
    return Settings()
