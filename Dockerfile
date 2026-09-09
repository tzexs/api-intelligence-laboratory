# The web image. One image, three configurations (Proposal 0013 §4): nothing is
# true of `prod` that is not also true of `qa` except the data and who holds the
# credentials, so there is no build argument here that changes behaviour.
#
# What the image contains and what it does not is the whole design:
#
#   contains   the application, its locked dependencies, and the corpus — the
#              research APIs are part of what this build *is*, and an image
#              that fetched them at start would be a different program on
#              Tuesday. Every optional dependency a deployment can *configure*
#              is installed: `REDIS_URL` set against an image without the redis
#              package is a crash on a variable the deploy guide asks for, and
#              an install-time choice is the wrong place to make a runtime one.
#   does not   any workspace, any database, any credential, any bucket. Those
#              are addresses in the environment, and the process reads them
#              once at start. There is no default that reaches a real service.
#
# One image, two roles (`FORGE_ROLE`): the web process, and the worker that
# drains the run queue. Two images would be two things to keep in step for one
# codebase's sake.
#
# Build:  docker build -t forge-api .
# Run:    docker run -p 8765:8765 -e LAB_DATABASE_URL=... forge-api
# Worker: docker run -e FORGE_ROLE=worker -e LAB_DATABASE_URL=... -e REDIS_URL=... forge-api

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS build

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

# The lock file first, and `--no-install-project`: dependencies change far less
# often than the source, and this is the layer that makes a rebuild after a
# one-line edit take seconds instead of minutes.
#
# `--locked` rather than a bare sync, for the reason CI uses it: a pyproject
# edited without re-locking describes something else, and the image is the last
# place to find that out.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev \
      --extra workbench --extra db --extra postgres --extra azure --extra s3 \
      --extra redis

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev \
      --extra workbench --extra db --extra postgres --extra azure --extra s3 \
      --extra redis


FROM python:3.13-slim-bookworm AS runtime

# Not root. The process reads a corpus and writes nothing inside the image; on
# Container Apps the filesystem is ephemeral anyway, which is why
# LAB_AZURE_BLOB_CONTAINER matters more here than it does on a laptop.
RUN useradd --create-home --uid 10001 forge
WORKDIR /app

COPY --from=build --chown=forge:forge /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    # Where `bench serve` looks for corpus/ — the copy baked in above.
    LAB_WORKBENCH_ROOT=/app \
    PORT=8765

USER forge
EXPOSE 8765

# Every route is behind this one process; the platform's probe asks the same
# question a person would. `/api/health` is deliberately the one path that
# needs no session.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8765\")}/api/health').read()"

ENTRYPOINT ["/app/bin/container-start"]
