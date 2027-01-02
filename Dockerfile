# SPIDY backend: production image (Render free web service, or any Docker host).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY scripts ./scripts

RUN useradd --create-home spidy
# Create the voice-sample dir owned by spidy BEFORE dropping privileges, so a
# Docker named volume mounted here (docker-compose.yml) inherits spidy ownership
# and the non-root process can write the owner's encrypted voice sample.
RUN mkdir -p /app/var/voice_samples && chown -R spidy:spidy /app/var
USER spidy

# One process on purpose: the replay-nonce cache and the AI rate cap are in memory.
# Migrations run on every start (no-op when already at head).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
