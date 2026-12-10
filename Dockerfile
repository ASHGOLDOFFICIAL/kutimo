FROM docker.io/library/python:3.13-alpine

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev --no-install-project

COPY README.md alembic.ini ./
COPY migrations/ ./migrations/
COPY src/ ./src/

RUN uv sync --locked --no-dev --no-editable

ENV PATH="/app/.venv/bin:$PATH"

RUN addgroup -S kutimo \
    && adduser -S -D -H -G kutimo kutimo

USER kutimo

CMD ["sh", "-ec", ": \"${UVICORN_HOST:?Set UVICORN_HOST}\" \"${UVICORN_PORT:?Set UVICORN_PORT}\"; exec uvicorn kutimo.main:app"]
