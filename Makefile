# Everything that matters runs in the container (compose.yaml), so a result does
# not depend on the machine. The *-host targets run the same thing on the host's
# uv / Node for a quicker inner loop.

COMPOSE := podman-compose
DEV     := $(COMPOSE) run --rm dev
# MLX's server (mlx_lm.server), on the host: Apple silicon only.
MLX            := uvx --python 3.14 --from mlx-lm mlx_lm.server --host 0.0.0.0 --decode-concurrency 4 --prompt-concurrency 4
MLX_MODEL      ?= mlx-community/Qwen3.5-4B-MLX-4bit

.PHONY: help image image-dev up down logs dev ci ci-host start-host ui-host mlx clean

help:
	@echo "make up         run five and the web UI in the background; UI on port 5173, API on 5555"
	@echo "make down       stop them (the chat is kept in ./workspace)"
	@echo "make logs       follow their logs"
	@echo "make dev        shell in the dev container (repo at /app)"
	@echo "make ci         uv sync + tests, and the web UI's typecheck, in the dev container"
	@echo "make ci-host    the same on the host's uv (>= 3.14) and Node (>= 24)"
	@echo "make start-host run five's API on the host (uv run), on :5555"
	@echo "make ui-host    the web UI from source, reloading as it changes, on port 5173; API on :5555"
	@echo "make mlx        MLX's server for the model (MLX_MODEL), on :8080"

image:
	$(COMPOSE) build five

image-dev:
	$(COMPOSE) build dev

up: image
	$(COMPOSE) up -d five ui
	@echo "web UI: http://<this host>:5173 (API on :5555)"

down:
	$(COMPOSE) stop five ui

logs:
	$(COMPOSE) logs -f five ui

dev: image-dev
	$(DEV)

ci: image-dev
	$(DEV) make ci-host

ci-host:
	uv sync
	uv run pytest -q
	npm --prefix web run typecheck

start-host:
	uv run uvicorn five.main:app --host 127.0.0.1 --port 5555

ui-host:
	npm --prefix web run dev -- --host 0.0.0.0 --port 5173 --strictPort

# Forward the podman machine's unix API socket to TCP 127.0.0.1:23755 so the
# five container can drive rootless podman (unix sockets don't bridge the VM).
podman-fwd:
	python3 scripts/podman-tcp-forward.py

mlx:
	$(MLX) --model $(MLX_MODEL) --port 8080

clean:
	$(COMPOSE) down --volumes --remove-orphans
