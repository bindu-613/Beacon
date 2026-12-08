# syntax=docker/dockerfile:1
# Pinned to a patch release: the same bytes build locally, in CI and on Render.
FROM python:3.12.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

# Everything the package needs is copied together: setuptools resolves
# `app*` from the source tree while building.
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir ".[postgres]"

COPY alembic.ini ./
COPY alembic ./alembic

# Non-root runtime user; /data backs the SQLite default when no DATABASE_URL is set.
# /tmp stays world-writable so the non-root user can create sqlite:////tmp/beacon.db.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data \
    && chmod 1777 /tmp
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=6 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=3)"

# Migrations and optional seeding run through the entrypoint; uvicorn is the
# final exec'd process so it receives SIGTERM directly.
COPY --chown=appuser:appuser docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
