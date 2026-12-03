# Python knowledge-сервіс: один образ для HTTP API (`al serve`), воркера (`al worker`)
# і міграцій (`alembic upgrade head`) — команда задається в docker-compose.yml.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    AL_STORAGE_DIR=/data

WORKDIR /app

# Спершу лише залежності — шар кешується, доки не змінився uv.lock.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY configs ./configs
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 al \
    && mkdir -p /data \
    && chown al:al /data
USER al

EXPOSE 8100
CMD ["al", "serve", "--host", "0.0.0.0", "--port", "8100"]
