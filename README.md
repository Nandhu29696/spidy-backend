> **Standalone SPIDY backend** — extracted from the SPIDY monorepo to deploy
> independently (API at `https://api.daftar.sugas-aitech.in`).
> **Deploy:** see [`docs/DEPLOY_VPS.md`](docs/DEPLOY_VPS.md) (Docker Compose on the VPS).
> The `SPIDY_BUILD_PLAN.md` referenced below lives in the original monorepo.

# SPIDY backend

FastAPI backend scaffold implementing **§0.10 dev order step 3 (backend auth + device registration, Phase 1)** plus, **out of the fixed dev order on purpose**, a first cut of **§6/§19's AI agent + tool engine** (text-only — see "Why the AI agent was built out of order" below). Read `SPIDY_BUILD_PLAN.md` first — this file only covers running this code.

## What's implemented

- `POST /api/v1/auth/signup`, `/auth/login`, `/auth/refresh` (rotating, device-bound), `/auth/logout-all` — email + password (Argon2id), JWT access tokens (15 min default) + hashed 256-bit refresh tokens (§10.4, §10.6).
- `POST /api/v1/devices` (register), `GET /api/v1/devices` (list), `DELETE /api/v1/devices/{id}` (revoke), `POST /api/v1/devices/{id}/integrity` — device-bound requests are verified against the §10.6 signing scheme (`X-Spidy-Device` / `-Timestamp` / `-Nonce` / `-Signature` headers, ECDSA P-256 over SHA-256, single-use nonce, ±5 min window).
- `POST /api/v1/auth/oauth/google` — Google Sign-In (§11.2 "social login"). The client drives Google's consent screen itself and hands this endpoint the resulting authorization `code`; the backend exchanges it server-to-server (Google client secret never leaves the backend, same rule as Gemini in §5.7.1) and finds-or-creates the SPIDY account by verified email, then issues tokens exactly like `/auth/login` (device_id optional, same access-only-vs-full-pair rule). See `app/auth/oauth_google.py` for why no local ID-token verification is needed here (unlike the intentionally-unimplemented WebAuthn ceremony).
- `POST /api/v1/agent/message` — a text-first AI agent (§6/§19). Runs the user's text through `GeminiProvider` (§6.1's `LLMProvider`, function-calling) with the P0 tool registry (§19.2); Level 0-1 tools (`datetime_now`, `calculator`, `weather`, `reminder_create`) execute immediately and the result is fed back to the model for final phrasing; a Level 3+ tool call (`reminder_delete`) is **never executed from this endpoint** — it's intercepted and turned into a `PendingAction` instead (§19.3, §8.1), returned to the caller as a confirmation prompt.
- `POST /api/v1/actions/{id}/authorize`, `POST /api/v1/actions/{id}/cancel` (§35.1) — confirm-or-cancel a pending Level 3+ action. Authorizing actually runs the tool (e.g. deletes the reminder) and marks the action `executed`.
- Database models for `users`, `devices`, `refresh_tokens`, `passkeys`, `oauth_accounts`, `reminders`, `pending_actions` (§35.2 subset relevant to these steps), with Alembic migrations.
- 30 passing tests (`pytest`) — the auth/device/OAuth coverage above, plus: the safe arithmetic evaluator (including rejecting `__import__(...)`, attribute-chain sandbox escapes, and an exponent-bomb `9**9**9`), the agent loop with a scripted fake `LLMProvider` (no-tool replies, a Level 0 tool round-trip, a Level 3 tool producing a pending action instead of executing), and the full reminder-delete confirm/execute flow through `/actions/{id}/authorize`. All run against in-memory SQLite so they don't need Docker.

### Why the AI agent was built out of order

§0.10's fixed dev order puts the AI/tool engine at step 9+, *after* the Android voice pipeline (steps 4-8: wake word, audio capture, owner voice enrollment) — none of which exist yet, since that's native Kotlin/Flutter work requiring a device or emulator. This was a deliberate, user-requested reorder (recorded in `SPIDY_BUILD_PLAN.md`'s changelog), not a silent one: the agent here is **text-only**, talking to `LLMProvider.complete(...)` directly rather than the full realtime `VoiceProvider` audio interface §6.1 describes. Wiring it to actual voice is additive work once the audio pipeline exists, not a rewrite of this layer.

## Known gaps — do not treat as done

- **Passkey / WebAuthn (`/auth/passkey/*`) is not implemented.** The routes exist (matching §35.1's contract) but return `501`. WebAuthn ceremony verification is security-critical and wasn't hand-written without a live browser/authenticator to test it against — see `app/auth/passkey_router.py`.
- **Google Play Integrity verification is not implemented.** `SPIDY_INTEGRITY_VERIFIER=dev` (the default) accepts any non-empty attestation token and marks the device trust level `basic` — **local development only**. See `app/security/integrity.py`.
- **The Postgres migrations (`alembic/versions/0001…0003`) have not been run against a real PostgreSQL database** — this machine doesn't have Docker installed. They're exercised in CI (`.github/workflows/backend-ci.yml`, `migration-check` job) against a real Postgres service container; treat them as unverified until that job has run green at least once, or until you run it yourself per below.
- **Google Sign-In needs real Google Cloud OAuth credentials to actually work** (`GOOGLE_OAUTH_CLIENT_ID`/`_CLIENT_SECRET`/`_REDIRECT_URI` in `.env`) — without them the endpoint returns `501`. Nobody has run it against real Google endpoints yet, only against the fake client in tests.
- **`GeminiProvider` (`app/providers/gemini.py`) has never been run against the live Gemini API** — no API key available in this environment. The request/response shape for plain text + function calling is built from Google's documented `generateContent` contract with reasonable confidence; the one piece flagged in that file's own comments as uncertain is the exact `functionResponse` wire shape sent back after a tool call. Get a real `GEMINI_API_KEY`, set it in `.env`, and smoke-test `/api/v1/agent/message` with a tool-triggering question before trusting this beyond the scripted-fake tests.
- **The `weather` tool (Open-Meteo) has never been run against the live API either** — same reasoning, no network access to verify from here. `calculator` and `datetime_now` have no external dependency and are fully verified by tests.
- **No permission enforcement.** `ToolSpec` doesn't currently declare `required_permissions` and nothing checks them — §12 (SPIDY Permission System) doesn't exist yet. Every registered tool is available to every authenticated, device-signed caller. Not a problem for the current P0 tools (none touch anything beyond the caller's own reminders), but must be closed before any Level 2+ data-reading tool is added.
- **Level 3+ authorization isn't the real thing yet.** `/actions/{id}/authorize` is gated by the same identity-key device signature as every other request (§10.6) — proof of *which device*, not proof of a fresh biometric check. §8.1's actual requirement (a `BiometricPrompt`-bound `confirm_pubkey` signature) needs a mobile client that doesn't exist yet. Flagged loudly in `app/actions/service.py`.
- **Only 5 of the 9 P0 tools are implemented**: `datetime_now`, `calculator`, `weather`, `reminder_create`, `reminder_delete`. Not yet built: `route_distance`, `route_duration`, `web_search`, `alarm.set`, `app.launch` (§19.2) — `reminder.list` is also missing.
- **`Reminder.title` and `PendingAction.args` are plaintext**, not the `_enc` envelope-encrypted fields §10.4/§35.2 call for — no KMS/DEK infrastructure exists yet. Flagged in both models' docstrings.
- No rate limiting, no request logging/observability, no `sessions` (voice session engine) module yet — those are later dev-order steps, not this one.

## Running on MySQL / MariaDB

Put the `MYSQL_DATABASE_*` values in `backend/.env` (see `.env.example`), then:

```bash
alembic upgrade head
uvicorn app.main:app --reload      # on Windows, --reload is required for encrypted MySQL connections
```

- `SPIDY_DATABASE_URL`, if set, wins over the `MYSQL_DATABASE_*` values.
- The connection uses TLS and checks the server's certificate. If the host is an IP address, set `MYSQL_DATABASE_TLS_NAME` to a name on the certificate.
- Tested on MariaDB 12.3 only. Oracle MySQL has not been tried.
- In models and migrations, use `UTCDateTime` and `utc_now` (`app/db/types.py`) for times. PostgreSQL gets the same columns as before.

## Running with Docker (recommended once installed)

```bash
docker compose -f infra/docker/docker-compose.dev.yml up -d
cp backend/.env.example backend/.env   # edit SPIDY_JWT_SECRET at minimum; add GEMINI_API_KEY to use /agent/message
cd backend
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

## Running without Docker (single-process local dev only)

Postgres and Redis aren't installed on this machine either. Until one of Docker / a native Postgres+Redis install is available:

```bash
cd backend
pip install -r requirements-dev.txt
pytest -q          # runs fully against in-memory SQLite, no external services needed
```

`uvicorn app.main:app` will still fail to serve real requests without a reachable Postgres — the test suite is the only thing that runs end-to-end right now. To try the API by hand without Postgres, you'd need to point `SPIDY_DATABASE_URL` at a local SQLite file and `SPIDY_NONCE_CACHE_BACKEND=memory` in `.env`; this is not how staging/production run and is only useful for manual poking.

## Tests and lint

```bash
pytest -q
ruff check app tests
```
