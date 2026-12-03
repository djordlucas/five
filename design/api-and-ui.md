# API and UI

Five is one FastAPI process; the web UI is a separate process that consumes
the API over HTTP. No static files are served by the API.

## Endpoints (JSON; writes need `content-type: application/json`)

| Method | Path | Does |
|---|---|---|
| GET | `/api/v1/status` | `{backend, model, workspace, state: idle\|paused\|running, busy, active: [...], lastSeq}` |
| GET | `/api/v1/chat` | the conversation `{messages: [...]}` |
| POST | `/api/v1/chat` | say `{text}` (≤4000 chars) → runs a turn → returns the conversation |
| POST | `/api/v1/reset` | clear the conversation |
| GET | `/api/v1/events?after=<seq>` | journal events since seq (SSE stream for live) |
| GET | `/api/v1/jobs`, `/api/v1/processes`, `/api/v1/goals` | monitored work, with state/progress |
| POST | `/api/v1/approvals/:id` | approve/refuse a pending tool activation |
| POST | `/api/v1/pause`, `/api/v1/resume` | the paused state |

Errors are `{"error": {"message": …}}` — 400 bad input, 409 conflict,
502 model/backend down.

## Events to the UI

The UI polls `/api/v1/status` once a second and follows
`/api/v1/events?after=` as an SSE stream: `turn_*`, `llm_*` (with streamed
chunks via the loop hooks), `tool_*`, `context_update`, `process_*`/`job_*`,
`approval_requested`. A reset shows up as `lastSeq` going backwards.

## CORS and safety

- No sign-in: whoever reaches the API can drive five. Loopback by default
  (`FIVE_API_ADDR=127.0.0.1:5555`); in podman the ports publish on every
  interface unless `FIVE_PUBLISH=127.0.0.1`.
- The separate UI is whitelisted via `FIVE_CORS_ORIGINS`; writes from any
  other origin are refused.
- The UI is Preact + Vite (`web/`), served by its own process (podman `ui`
  service on :5173, or `make ui-host`), proxying `/api` to five
  (`VITE_API_TARGET`).

## Limits

- v1 keeps one conversation; the endpoints generalize to many later.
- SSE, not WebSockets: the UI is a follower of the journal, nothing more.
