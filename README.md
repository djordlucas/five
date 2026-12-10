<p align="center">
  <img src="docs/logo.svg" width="96" height="96" alt="five">
</p>

<h1 align="center">five</h1>

<p align="center">
  <b>One agent, chatting with a small local model.</b><br>
  A Python experiment: FastAPI, uv, and MLX behind an OpenAI-compatible API.
</p>

<p align="center">
  <img alt="Python 3.14" src="https://img.shields.io/badge/python-3.14-3776ab?logo=python&logoColor=white">
  <img alt="uv" src="https://img.shields.io/badge/uv-managed-ff6a00">
  <img alt="FastAPI" src="https://img.shields.io/badge/api-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="Preact and Vite" src="https://img.shields.io/badge/UI-Preact%20%2B%20Vite-673ab8?logo=preact&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/state-sqlite-003b57?logo=sqlite&logoColor=white">
  <img alt="MLX" src="https://img.shields.io/badge/models-MLX-0b0b0b">
  <img alt="qwen3.5 4B" src="https://img.shields.io/badge/model-qwen3.5%204B-615ced">
  <img alt="GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-blue">
</p>

five is an experiment in running a 4B model on a laptop. This branch is the
reset: the old TypeScript multi-agent system is replaced by the base minimum —
a single agent, one conversation with you, served by a small Python API — and
we iterate from there. The model runs in MLX's server (`mlx_lm.server`) on
Apple silicon; five talks to it through the `openai` package, since MLX speaks
the OpenAI chat completions API. The web UI is kept from before (Preact +
Vite) but is served separately from the API.

![five's architecture: the browser talks to the UI (Vite, :5173), which proxies /api to five (FastAPI, :5555) in a rootless podman VM; five calls MLX on the host or the Mistral API, runs tools in isolated containers, and keeps its journal and chat in the workspace volume](docs/architecture.svg)

## How it works

| Part | What it does |
|---|---|
| The agent | `src/five/agent/`: one conversation in `<workspace>/.five/journal.db`, one turn at a time. A turn runs the ReAct loop (`loop.py`): model call → tool calls (parallel, capped at `FIVE_TOOL_SLOTS`) → observations, up to `FIVE_MAX_STEPS`, with a repeat guard and empty-answer redraws. Built-in tools: `list_files`, `read_file`, `fetch_url`, `memory_list`, `memory_search` (durable memories from compaction). A turn whose model call fails is rolled back and answered with a `502`. |
| The model | `src/five/llm.py`: one `openai` client, two backends by config — local MLX or Mistral's hosted API (`FIVE_BACKEND`). Sampling as before: temperature 1.0, top_p 0.95, top_k 20, presence penalty 1.5; thinking via `chat_template_kwargs`. For MLX the `model` sent must match the server's `--model` (404 otherwise). All calls go through `src/five/queue.py`: at most `FIVE_LLM_SLOTS` in flight, 429s retried on a fixed schedule, per-run token budget enforced before dispatch. |
| The API | `src/five/main.py`: FastAPI, JSON. `GET /api/v1/status`, `GET`/`POST /api/v1/chat`, `POST /api/v1/reset`. Errors are `{"error": {"message": …}}` (`400` bad input, `502` model down). It serves no static files; CORS is open to `FIVE_CORS_ORIGINS` for the separate UI. |
| The UI | `web/`: Preact + Vite, kept from the old five — the shell, theme, markdown and chat styles — reduced to one Chat page: the conversation as bubbles, markdown replies, a composer (Enter sends), Reset. Served by its own process, proxying `/api` to five. |
| Podman | `Containerfile` on `ghcr.io/astral-sh/uv:python3.14-bookworm-slim` (Python 3.14 + uv), `dev` and `runtime` targets, unprivileged user, workspace volume. `compose.yaml` (run with `podman-compose`) runs two services: `five` (the API) and `ui` (Vite). |

## Running

```sh
make mlx        # MLX's server for the model, on :8080 (MLX_MODEL)
make up         # podman-compose: API on :5555, UI on :5173
```

| How | Commands | UI |
|---|---|---|
| Podman (rootless, `podman machine` on macOS; `brew install podman-compose`) | `make up` · `make logs` · `make down` | `http://<host>:5173` (API on `:5555`) |
| Host, uv with Python ≥ 3.14 | `uv sync && make start-host` and `make ui-host` | `http://127.0.0.1:5173` (API on `:5555`) |
| Tests | `make ci-host` (or `make ci` in the dev container): pytest + the UI's typecheck | — |

Under podman all of five's data lives in `./workspace`. Configuration is
environment only; `.env.example` lists every variable:

| Variable | Default | Meaning |
|---|---|---|
| `FIVE_BACKEND` | `mlx` | `mlx` (local `mlx_lm.server`) or `mistral` (hosted) — one OpenAI-compatible client serves both |
| `FIVE_MODEL` | `mlx-community/Qwen3.5-4B-MLX-4bit` | for MLX must equal the server's `--model` (it 404s otherwise); Mistral's model name when `FIVE_BACKEND=mistral` |
| `FIVE_MLX_ENDPOINT` | `http://localhost:8080` (podman: `host.containers.internal:8080`) | MLX's server. If host port 8080 is taken, run MLX on another port and point this at it |
| `FIVE_MISTRAL_ENDPOINT` | `https://api.mistral.ai/v1` | Mistral's API |
| `MISTRAL_API_KEY` | — | required for `mistral`; env only, never logged, never passed to tool containers |
| `FIVE_MAX_TOKENS` | `8192` | a reply's token limit (the servers' own default is 512) |
| `FIVE_CONTEXT_TOKENS` | `16384` | the context window budget per model call |
| `FIVE_THINK` | `off` | let a thinking model think before replying |
| `FIVE_LLM_SLOTS` | `4` | model calls in flight at once (match MLX's `--decode-concurrency`) |
| `FIVE_TOOL_SLOTS` | `4` | tool calls in parallel per turn |
| `FIVE_MAX_STEPS` | `12` | model calls per turn |
| `FIVE_TICK_MS` | `1000` | scheduler tick interval |
| `FIVE_EMBED_ENDPOINT` / `FIVE_EMBED_MODEL` | unset | optional embeddings endpoint/model for the library's vector search; unset = word search only |
| `FIVE_MEMORY_CAP` | `5000` | cap on long-term memory entries (`memory/*`); reflect prunes to this |
| `FIVE_TOKEN_BUDGET_PER_RUN` | `0` (unlimited) | per-run token budget, enforced by the queue |
| `FIVE_TOOL_EXECUTOR` | `podman` | `podman` (production) or `local` (dev/test; refused on non-loopback API) |
| `FIVE_WORKSPACE` | current directory (podman: `/workspace`) | where everything lives, under `.five/` |
| `FIVE_API_ADDR` | `127.0.0.1:5555` (podman container: `0.0.0.0:5555`) | where the API listens |
| `FIVE_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | whitelisted UI origins; never `*` |
| `FIVE_PUBLISH`, `FIVE_UI_PUBLISH` | `127.0.0.1` | podman: host interface ports 5555 / 5173 publish on (loopback unless changed) |

## API

JSON over HTTP; writes need `content-type: application/json`.

| Method | Path | Does |
|---|---|---|
| GET | `/api/v1/status` | `{backend, model, endpoint, think, workspace, busy, state, lastSeq}` |
| GET | `/api/v1/chat` | the conversation: `{messages: [{id, at, role, content, thinking?, durationMs?}]}` |
| GET | `/api/v1/events?after=<seq>&limit=` | the journal since seq: `{events: [...], last}` — `turn_start`/`llm_response`/`turn_end`/`reset`, with usage on `llm_response` |
| GET | `/api/v1/events/stream?after=<seq>` | the same journal as an SSE stream (`text/event-stream`, keepalive comments) for the UI's live view |
| POST | `/api/v1/chat` | say `{text}` (at most 4000 characters); the model answers, then the whole conversation comes back. While a turn is busy the message is queued and the tick answers it next |
| POST | `/api/v1/reset` | start the conversation over |
| POST | `/api/v1/pause` | stop the tick from starting work (chat still answers); `state` becomes `paused` |
| POST | `/api/v1/resume` | lift the pause |
| GET | `/api/v1/processes` | the scheduled processes: `{processes: [{id, kind, state, nextAt, failures, …}]}` |
| GET | `/api/v1/goals` | the goals: `{goals: [{id, description, status, parentId?}]}` |
| POST | `/api/v1/goals` | create one: `{id?, description}` — the tick gives each active goal a `pursue` process (id = goal id) |
| GET | `/api/v1/library?query=` | the library's documents, or ranked search results when `query` is set: `{docs: [...]}` |
| GET | `/api/v1/library/{id}` | one document's full content: `{id, content}` |
| POST | `/api/v1/library/{id}` | write/replace a document: `{content, overwrite?}` |
| DELETE | `/api/v1/library/{id}` | delete a document |
| GET | `/api/v1/approvals?status=pending` | pending tool activations (from `define_tool`) |
| POST | `/api/v1/approvals/{id}` | decide one: `{decision: "approved"|"refused", by?}` — approved tools are hot-loaded |

## Layout

| Path | Holds |
|---|---|
| `src/five/config.py` | configuration, from the environment only (the one table is above) |
| `src/five/main.py` | entry point (`uvicorn five.main:app`) |
| `src/five/api/` | the FastAPI app and its endpoints |
| `src/five/agent/` | the agent: chat conversation store + the ReAct loop (`loop.py`) |
| `src/five/llm/` | the OpenAI-compatible client (mlx/mistral) and the call queue |
| `src/five/state/` | the journal (`journal.db`, append-only events) and the state store (`state.db`: messages, kv, approvals) |
| `src/five/context.py` | context management: token estimate + calibration, waterfall builder, trim, 90% warning, compaction at 75% |
| `src/five/runtime/` | the scheduler tick (processes, goals, queued messages, reflect) |
| `src/five/selfmodel.py` | the `## Self` block, rebuilt from live state every turn |
| `src/five/library.py` | the knowledge library (design/knowledge-library.md, ADR-001): long-form guides in `<workspace>/library/*.md`, kv index, `library_list/search/read/write/delete` tools, seeded guides, self-block counts; vector search via optional `FIVE_EMBED_ENDPOINT`/`FIVE_EMBED_MODEL` (`library/<id>/vec` in kv), word search as fallback |
| `src/five/verify.py` | the verification checker: pure functions over (claim, cached page); fetched pages are cached under `pages/` |
| `src/five/tools/` | the tool registry (hot-loaded `.five/tools/`), built-ins, dispatcher (parallel calls, retries, spill), `LocalExecutor` |
| `harness/` | the news-desk protocol runner: a 30-min experiment run over the HTTP API, reporting code-verified claim counts |
| `web/` | the web UI (Preact + Vite), served separately: Chat, Work, Events, Library, Config |
| `test/` | pytest, with the model stubbed — nothing calls a real model |
| `Containerfile`, `compose.yaml`, `Makefile` | the container setup and the everyday commands |
| `docs/` | the logo |

## Limits

- **No sign-in.** The ports publish on loopback by default: anyone who can
  reach them can drive five. `FIVE_PUBLISH=0.0.0.0` opens them to the network.
- **One conversation, no streaming yet.** The UI waits for the whole reply;
  `busy` says five is answering.
- **One model server per model**, and the name sent must match the one it
  loaded.
