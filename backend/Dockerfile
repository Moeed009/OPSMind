FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    FORWARDED_ALLOW_IPS="127.0.0.1" \
    PORT="8000"

WORKDIR /app

RUN groupadd --system --gid 1001 opsmind \
    && useradd --system --uid 1001 --gid opsmind --create-home opsmind

COPY --from=builder --chown=opsmind:opsmind /app/.venv /app/.venv
COPY --chown=opsmind:opsmind alembic.ini ./
COPY --chown=opsmind:opsmind app ./app
COPY --chown=opsmind:opsmind migrations ./migrations
COPY --chown=opsmind:opsmind scripts ./scripts

RUN chown opsmind:opsmind /app

USER opsmind

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
