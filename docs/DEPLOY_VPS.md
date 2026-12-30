# Deploying the SPIDY backend on the VPS

This runs the FastAPI backend in **one Docker container** with hard resource
caps, behind the VPS's **nginx**. Docker isolates SPIDY from the 3 projects
already live on this box, and the caps (`cpus: 1.5`, `mem_limit: 768m`) mean it
can never starve them.

Everything here is in `backend/`. All secrets live in `backend/.env.production`,
which is **gitignored and never committed**.

---

## What runs where

```
 phone / web ──► nginx (:443, TLS)  ──►  127.0.0.1:8010  ──►  Docker: spidy-backend
                 deploy/nginx-spidy.conf      (loopback)        docker-compose.prod.yml
                                                                       │
                                                      Hostinger MySQL (remote, TLS)
                                                      named volume: spidy_voice
                                                        (encrypted voice sample)
```

- **One uvicorn process** on purpose → the replay-nonce cache and AI rate cap
  are in-memory, so **no Redis is needed** (`SPIDY_NONCE_CACHE_BACKEND=memory`).
- **Migrations run automatically** on container start (`alembic upgrade head`).
- **Live voice** (`/api/v1/me/voice/live/socket`) is a WebSocket — the nginx
  config passes the `Upgrade` headers it needs.

---

## Prerequisites on the VPS

- Docker + the Compose plugin: `docker --version && docker compose version`
  (install: `curl -fsSL https://get.docker.com | sh`).
- nginx (you already have it for the other projects).
- The VPS's **public IP added to the database's Remote-MySQL allow-list**
  (Hostinger hPanel → Databases → Remote MySQL). Without this the backend gets
  `Access denied / host not allowed`.

---

## First-time setup

```bash
# 1. Clone (or copy) the repo onto the VPS, then:
cd <repo>/backend

# 2. Create the production env file from the template and fill it in.
cp .env.production.example .env.production
nano .env.production            # see "Filling .env.production" below

# 3. Build + start (also runs DB migrations).
docker compose up -d --build

# 4. Confirm it's healthy on loopback.
curl -s http://127.0.0.1:8010/health      # -> {"status":"ok","product":"personal"}

# 5. Put nginx in front.
sudo cp deploy/nginx-spidy.conf /etc/nginx/sites-available/spidy
#    edit server_name in that file to your API hostname first:
sudo nano /etc/nginx/sites-available/spidy
sudo ln -s /etc/nginx/sites-available/spidy /etc/nginx/sites-enabled/spidy
sudo nginx -t && sudo systemctl reload nginx

# 6. TLS (after DNS points the hostname at the VPS):
sudo certbot --nginx -d api.daftar.sugas-aitech.in
```

Then point the mobile app at `https://api.daftar.sugas-aitech.in` (build with
`--dart-define=SPIDY_API_BASE_URL=https://api.daftar.sugas-aitech.in`).

---

## Filling `.env.production`

Generate each secret on the VPS with `openssl rand -hex 32`.

| Key | Notes |
|---|---|
| `SPIDY_JWT_SECRET` | 32+ random chars. Required. |
| `SPIDY_DATA_KEY` | 32+ random chars. **Back this up** — losing it makes every encrypted field and the voice sample permanently unreadable. |
| `MYSQL_DATABASE_*` | Host/port/name/user/password from hPanel. Keep `MYSQL_DATABASE_TLS=true` for a remote DB; if the host is an IP, set `MYSQL_DATABASE_TLS_NAME` to the cert name. |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Chat + voice. |
| `LIVE_VOICE=gemini` | Enables the live call (needs a key with Live-model access). |
| `VOICE_SAMPLE_DIR=/app/var/voice_samples` | Matches the named volume — don't change. |
| `SPIDY_CORS_ORIGINS` | Leave empty for the mobile app. Set only for an Expo **web** build on another origin. |

---

## Updating after a code change

```bash
cd <repo>/backend
BRANCH=feat/personal-parity ./deploy/deploy.sh
```

The script fetches the branch, rebuilds, restarts, runs migrations on boot, and
waits for `/health`. (Make it executable once: `chmod +x deploy/deploy.sh`.)

---

## Operating

```bash
docker compose logs -f api          # live logs
docker compose ps                   # status + health
docker stats spidy-backend          # live CPU / memory (confirm it stays capped)
docker compose restart api          # restart
docker compose down                 # stop (the spidy_voice volume is kept)
```

**Back up the voice sample volume:**
```bash
docker run --rm -v spidy_voice:/v -v "$PWD":/out alpine \
  tar czf /out/spidy_voice_backup.tgz -C /v .
```

---

## Known limits

- **CPU-only.** Fine for chat and the HTTP API. A future on-VPS TTS voice-clone
  model will be a **separate** container with its own caps (planned, not here
  yet) — a few seconds per sentence on CPU.
- The container runs a single worker by design; scale by VPS resources, not by
  adding workers (the in-memory nonce cache is per-process).

---

## Host port (avoiding conflicts with other VPS projects)

SPIDY's container listens on 8000 **inside** the container, but publishes to
**`127.0.0.1:8010`** on the host (8000 was already taken by another project).
If 8010 is also in use, pick a free one without editing files:

```bash
# check what's free
sudo ss -ltnp | grep -E ':(8010|8011|8012)'    # empty line = free
# run on a different host port:
SPIDY_HOST_PORT=8011 docker compose up -d --build
```

If you change the host port, update `proxy_pass` in `deploy/nginx-spidy.conf`
and the health-check port in `deploy/deploy.sh` to match.

This repo's compose file is named **`docker-compose.prod.yml`** to match this
VPS's `COMPOSE_FILE` convention, so `docker compose up` finds it with no `-f`.
