# five runs and is developed in this image. Two targets:
#
#   dev      the toolchain (all deps, the web UI's too) with the repo
#            bind-mounted at /app by compose.yaml; `make ci` runs here.
#   runtime  production deps and src/, as the unprivileged `five` user. The
#            web UI is NOT served here: compose's `ui` service serves it.
#
# All of five's data — its chat database — lives in the workspace, /workspace.
#
# The base image carries both Python 3.14 (the most recent stable) and uv.

FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS base
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_MANAGED_PYTHON=1
WORKDIR /app

FROM base AS deps
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM base AS dev
COPY --from=deps /app/.venv .venv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked
COPY . .
ENV FIVE_WORKSPACE=/workspace
CMD ["bash"]

FROM base AS runtime
# podman CLI for the tool executor (talks to the mounted rootless socket)
RUN apt-get update \
 && apt-get install -y --no-install-recommends podman \
 && rm -rf /var/lib/apt/lists/*
COPY --from=deps /app/.venv .venv
COPY pyproject.toml uv.lock ./
COPY src src
RUN uv sync --locked --no-dev \
 && chmod -R a+rX src
RUN groupadd -r five && useradd -r -g five -d /workspace -s /usr/sbin/nologin five \
 && mkdir -p /workspace && chown five:five /workspace
# five listens on every interface inside the container; compose publishes the
# port on the host's loopback only. MLX's server runs on the host.
ENV PATH=/app/.venv/bin:$PATH \
    FIVE_WORKSPACE=/workspace \
    FIVE_API_ADDR=0.0.0.0:5555 \
    FIVE_MLX_ENDPOINT=http://host.containers.internal:8080
EXPOSE 5555
USER five
WORKDIR /workspace
VOLUME ["/workspace"]
CMD ["uvicorn", "five.main:app", "--host", "0.0.0.0", "--port", "5555"]
