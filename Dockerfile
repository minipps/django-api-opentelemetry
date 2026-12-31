# syntax=docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e

# Immutable slim bases. The named stages let callers keep a single
# PYTHON_VERSION build argument while each supported interpreter stays pinned to
# the manifest-list digest resolved from the official Python image.
ARG PYTHON_VERSION=3.14

# uv is copied from the official digest-pinned image. Dependabot tracks this
# Docker reference; review digest updates rather than restoring an ad-hoc
# package-manager bootstrap.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS python-3.12
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS python-3.13
FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS python-3.14

FROM python-${PYTHON_VERSION} AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH

COPY --from=uv /uv /uvx /bin/

WORKDIR /workspace

FROM base AS deps

COPY pyproject.toml uv.lock README.md LICENSE ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --extra ninja --extra drf --extra otlp --group dev

COPY src ./src

# uv sync installs the source tree editable at /workspace, so a host bind mount
# cannot hide /opt/venv and local edits remain visible.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --extra ninja --extra drf --extra otlp --group dev

FROM deps AS dev

ARG LOCAL_UID=1000
ARG LOCAL_GID=1000

RUN groupadd --gid "${LOCAL_GID}" app \
    && useradd --uid "${LOCAL_UID}" --gid "${LOCAL_GID}" --create-home --shell /bin/bash app \
    && chown -R app:app /workspace

ENV HOME=/home/app

USER app

CMD ["sleep", "infinity"]

FROM dev AS ci

# Copy the whole checkout (minus .dockerignore entries) so tests, scripts and
# shared example projects can evolve without changing this Dockerfile. The copy
# is owned by the unprivileged runtime user.
COPY --chown=app:app . .

CMD ["python", "-m", "pytest"]

FROM deps AS dist-build

# Build once from the checked-out source. uv_build is part of the locked dev
# group, so --no-build-isolation uses the same pinned backend that built the
# environment above.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv run --no-sync python -c "import uv_build" \
    && uv build --no-build-isolation --out-dir /dist \
    && uv run --no-sync twine check /dist/*

FROM scratch AS dist

COPY --from=dist-build /dist/ /
