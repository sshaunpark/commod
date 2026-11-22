# syntax=docker/dockerfile:1
FROM python:3.12-slim-trixie

ARG GIT_COMMIT=""
LABEL org.opencontainers.image.revision=$GIT_COMMIT

# Install the security update for zlib from Debian's package repositories.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    COMMOD_CONTAINERIZED=1 \
    COMMOD_GIT_COMMIT=$GIT_COMMIT \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY dash_app/ ./dash_app/
COPY data/ ./data/
COPY database/ ./database/
COPY strategies/ ./strategies/
COPY backtests/ ./backtests/
COPY system/ ./system/
COPY utilities/ ./utilities/

RUN groupadd --gid 10001 commod \
    && useradd --uid 10001 --gid commod --no-create-home commod \
    && mkdir -p storage/raw storage/db storage/cache \
    && chown -R commod:commod storage

USER commod
EXPOSE 8050

# Clear the base image's default so each run supplies its command explicitly.
CMD []
