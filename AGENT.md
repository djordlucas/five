# five — working agreement

## Branching & pull requests

**Every change goes on a feature branch with a pull request. Never commit
directly to `main`.**

1. **Branch first:** `git checkout -b <type>/<slug>` — `fix/…`, `feat/…`,
   `chore/…`, `docs/…`. (`git checkout -b` carries any uncommitted work over,
   so it is safe to branch after you have started editing.)
2. **Commit on the branch**, not on `main`.
3. **Push and open a PR:** `git push -u origin HEAD && gh pr create --fill`.
   Work reaches `main` by merging the PR, never by a local commit to `main`.
4. **PR description format:** one sentence summarizing the change, then a
   concise bullet list of what changed and why.

This rule is enforced by convention, not tooling: **never `git commit` while
HEAD is on `main`** — if you are about to, you are on `main`; branch first and
retry there. Do not push branches or open PRs beyond what the user asked for.

## Architecture at a glance

Five is a **single agent behind a small HTTP API**, with the web UI served
separately:

- `src/five/` is the whole backend, in Python: `config.py` (environment-only
  configuration), `llm.py` (the model client), `agent.py` (the one agent and
  its conversation), `main.py` (the FastAPI app).
- The model is MLX's server (`mlx_lm.server`, run with `uvx` on the host,
  `make mlx`), spoken to through the `openai` package — MLX serves the OpenAI
  chat completions API. **The `model` sent must equal the server's `--model`**
  (its Hugging Face repo id): MLX answers any other with a 404.
- The web UI (`web/`, Preact + Vite) is a **separate process** — compose's
  `ui` service, or `make ui-host` — proxying `/api` to the API. The API never
  serves static files.
- All of five's data lives in the workspace, under `<workspace>/.five/`
  (currently the chat database). Docker mounts `./workspace` at `/workspace`.
- Docker: `Dockerfile` on `ghcr.io/astral-sh/uv:python3.14-bookworm-slim` with
  `dev` and `runtime` targets; `compose.yaml` runs `five` (API, :5555) and
  `ui` (:5173). MLX runs on the host, reached as `host.docker.internal` —
  pick another host port via `FIVE_MLX_ENDPOINT` when 8080 is taken.

## Changes that cross layers

One rule covers it: **an API change touches everything that speaks it, in the
same change.**

- The endpoints live in `src/five/main.py`; their request/response shapes are
  mirrored by hand in `web/src/api/types.ts` (the UI imports nothing from
  `src/`). A change touches `main.py`, `web/src/api/types.ts` and
  `web/src/api/client.ts`, the test in `test/test_api.py`, the README's API
  table, and the UI page that uses the endpoint.
- Configuration is environment only: a new variable goes in
  `src/five/config.py` and `.env.example` together.
- `compose.yaml`, `Dockerfile` and `Makefile` change together when ports,
  targets or commands move.

## Documentation style

The **README is the doc**: conclusion first, every sentence carries a fact,
headings name their subject, tables for anything with more than one attribute,
a `## Limits` section last, and no superseded content (the old experiment's
charts stay in `docs/`, unlinked). `.env.example` lists every variable.

## Commit discipline

**Always verify before committing:**

- `uv run pytest -q` — the API tests (the model is stubbed; nothing calls a real model)
- `npm --prefix web run typecheck` — the UI

A change that does not pass both is not ready to commit. **`make ci-host`
(or `make ci` in the dev container) is the gate before merging.**

## Tests & toolchain

- **Python 3.14** (the most recent stable), managed with **uv**: `uv sync`,
  `uv run …`. The package is `src/five` (src layout, hatchling).
- The web UI needs **Node ≥ 24**: `npm ci --prefix web`, then
  `npm --prefix web run dev|build|typecheck`.
- Docker for the full stack: `make up` / `make down` / `make logs` / `make dev`.
- `make mlx` runs MLX's server for the model (`MLX_MODEL`,
  `mlx-community/Qwen3.5-4B-MLX-4bit` by default) on host :8080.
