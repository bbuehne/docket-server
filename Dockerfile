# docket-server, as a container. Follows uv's multi-stage example: uv builds
# the environment from the lockfile; the image that runs has Python and that
# environment only, no uv, and runs as a user without privileges.
#
#   docker build -t docket-server .
#   docker compose up -d          (see compose.yaml and docs/self-hosting.md)

FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# The dependencies first, in a layer of their own, so a change to the code
# alone doesn't install them again.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project
COPY pyproject.toml uv.lock README.md LICENSE /app/
COPY src /app/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable


# The same Python, at the same path, as the builder: the environment depends on it.
FROM python:3.13-slim-trixie
RUN groupadd --system --gid 999 docket \
 && useradd --system --gid 999 --uid 999 --home-dir /data --no-create-home docket \
 && mkdir /data && chown docket:docket /data
COPY --from=builder --chown=docket:docket /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DOCKET_SERVER_DB=/data/docket.sqlite3 \
    DOCKET_SERVER_PORT=7390
USER docket
WORKDIR /data
VOLUME ["/data"]
EXPOSE 7390
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7390/v1/health', timeout=4)"]
# Inside the container the server listens on every address, which is only
# safe because nothing but a proxy or tunnel can reach it: compose.yaml
# publishes the port to 127.0.0.1 alone. --behind-proxy says so.
CMD ["docket-server", "serve", "--host", "0.0.0.0", "--behind-proxy"]
