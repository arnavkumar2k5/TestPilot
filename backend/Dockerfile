# syntax=docker/dockerfile:1

FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PORT=10000

WORKDIR /app

# Install system prerequisite for Playwright's Node driver (libatomic.so.1),
# Python dependencies, and Chromium with its required Linux OS dependencies.
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# Copy only production runtime and Alembic migration files (never .env, venv, data, or run.py).
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

# Create non-root runtime user and ensure writable artifact/store directories.
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/data/explorations /app/data/test_plans /app/data/executions \
    && chown -R appuser:appuser /app /ms-playwright

USER appuser

EXPOSE 10000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1"]
