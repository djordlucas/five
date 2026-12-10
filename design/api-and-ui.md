# API and UI

Five is one FastAPI process; the web UI is a separate process that consumes
the API over HTTP. No static files are served by the API.

## Endpoints (JSON; writes need `content-type: application/json`)

| Method | Path | Does |
|---|---|---|
| GET | `/api/v1/status` | **target:** `{backend, model, workspace, state: idle\|paused\|running, busy, active: [...], lastSeq}` (the current base returns a subset: `{model, endpoint, think, workspace, busy}`) |
| GET | `/api/v1/chat` | the conversation `{messages: [...]}` |
| POST | `/api/v1/chat` | say `{text}` (≤4000 chars) → runs a turn → returns the conversation |
| POST | `/api/v1/reset` | clear the conversation |
| GET | `/api/v1/events?after=<seq>` | journal events since seq (SSE stream for live) |
| GET | `/api/v1/jobs`, `/api/v1/processes`, `/api/v1/goals` | monitored work, with state/progress |
| POST | `/api/v1/approvals/{id}` | approve/refuse a pending tool activation |
| POST | `/api/v1/pause`, `/api/v1/resume` | the paused state |

Errors are `{"error": {"message": …}}` — 400 bad input, 409 conflict,
502 model/backend down.

## Events to the UI

The UI polls `/api/v1/status` once a second and follows
`/api/v1/events?after=` as an SSE stream: `turn_*`, `llm_*` (with streamed
chunks via the loop hooks), `tool_*`, `context_update`, `process_*`/`job_*`,
`approval_requested`, `reset`. Because `seq` is an AUTOINCREMENT high-water
mark and never goes backwards, a reset is signalled by a `reset` **event** —
the UI clears its view and keeps following from the new `lastSeq`.

## CORS and safety

- No sign-in: whoever reaches the API can drive five. Loopback everywhere by
  default (`FIVE_API_ADDR=127.0.0.1:5555` on the host; the container binds
  `0.0.0.0` internally but podman publishes on `127.0.0.1` unless
  `FIVE_PUBLISH=0.0.0.0`).
- The separate UI is whitelisted via `FIVE_CORS_ORIGINS`, **default
  `http://localhost:5173,http://127.0.0.1:5173`** — never `*` (the current
  base code defaults to `*`; that must change with the loop work). Writes
  from any other origin are refused.
- The UI is Preact + Vite (`web/`), served by its own process (podman `ui`
  service on :5173, or `make ui-host`), proxying `/api` to five
  (`VITE_API_TARGET`).

## Configuration (environment only; one table, all variables)

| Variable | Default | Meaning |
|---|---|---|
| `FIVE_BACKEND` | `mlx` | `mlx` or `mistral` |
| `FIVE_MODEL` | `mlx-community/Qwen3.5-4B-MLX-4bit` | must equal MLX's `--model`; Mistral model name for the hosted API |
| `FIVE_MLX_ENDPOINT` | `http://localhost:8080` (podman: `http://host.containers.internal:8080`) | MLX's server |
| `MISTRAL_API_KEY` | — | Mistral API key; env only, never logged, never passed to tool containers |
| `FIVE_MAX_TOKENS` | `8192` | per-call reply limit |
| `FIVE_CONTEXT_TOKENS` | `16384` | context window budget per model call |
| `FIVE_THINK` | `off` | thinking models think before replying |
| `FIVE_LLM_SLOTS` | `4` | model calls in flight at once (match the server's concurrency) |
| `FIVE_TOOL_SLOTS` | `4` | tool calls in parallel per turn |
| `FIVE_MAX_STEPS` | `12` | model calls per turn cap |
| `FIVE_TICK_MS` | `1000` | scheduler tick interval |
| `FIVE_EMBED_ENDPOINT` / `FIVE_EMBED_MODEL` | unset | optional embeddings endpoint/model for the library's vector search; unset = word search only |
| `FIVE_MEMORY_CAP` | `5000` | cap on long-term memory entries (`memory/*`); reflect prunes to this |
| `FIVE_TOKEN_BUDGET_PER_RUN` | `0` (unlimited) | per-run token budget, enforced by the queue (hosted backends) |
| `FIVE_TOOL_EXECUTOR` | `podman` | `podman` (production) or `local` (dev/test subprocess) — `local` is refused when `FIVE_API_ADDR` binds non-loopback |
| `FIVE_WORKSPACE` | cwd (podman: `/workspace`) | where all data lives, under `.five/` |
| `FIVE_API_ADDR` | `127.0.0.1:5555` (podman container: `0.0.0.0:5555`) | where the API listens |
| `FIVE_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | whitelisted UI origins; never `*` |
| `FIVE_PUBLISH`, `FIVE_UI_PUBLISH` | `127.0.0.1` | host interface the podman ports publish on — loopback unless deliberately changed |

## Limits

- v1 keeps one conversation; the endpoints generalize to many later.
- SSE, not WebSockets: the UI is a follower of the journal, nothing more.
