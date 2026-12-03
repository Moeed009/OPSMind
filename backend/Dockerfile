FROM python:3.12-slim

# Pinned for reproducible builds (F4-09); bump deliberately.
COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN groupadd --system --gid 1001 opsmind \
    && useradd --system --uid 1001 --gid opsmind --create-home opsmind

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY --chown=opsmind:opsmind alembic.ini ./
COPY --chown=opsmind:opsmind app ./app
COPY --chown=opsmind:opsmind migrations ./migrations
COPY --chown=opsmind:opsmind scripts ./scripts

RUN chown opsmind:opsmind /app

USER opsmind

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

# Trust X-Forwarded-For/Proto only from the reverse proxy. uvicorn reads FORWARDED_ALLOW_IPS
# (default 127.0.0.1); docker-compose sets it for the nginx container. Without this the
# per-IP auth rate limits see every user as the proxy's IP.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
