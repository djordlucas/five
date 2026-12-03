# Implementation plan

Steps that each merge as one PR, in order. Every step leaves the repo
consistent: `uv run pytest -q` and `npm --prefix web run typecheck` pass,
`make up` still runs, and the README/API table matches the code (AGENT.md's
cross-layer rule). The design each step implements is in `design/*.md`
(indexed from DESIGN.md). No step calls a real model in tests — the model is
stubbed.

## Steps

| # | PR | Implements | Scope (files) | Acceptance |
|---|---|---|---|---|
| 1 | `feat/config-and-hardening` | design/api-and-ui.md (config table) | `src/five/config.py` (all `FIVE_*` vars + defaults, `MISTRAL_API_KEY`), CORS default off `*`, `chat.db` → `five.db`, `.env.example`, README table, tests | all env vars from the design table exist with defaults; CORS refuses a foreign origin; tests green |
| 2 | `feat/backends-and-queue` | design/backends-and-queue.md | `src/five/llm.py` (backend switch mlx/mistral, sampling, think), `src/five/queue.py` (N-slot asyncio queue, 429 fixed-wait retry, per-run token budget check), tests with a stub HTTP server | both backends construct; queue caps in-flight at `FIVE_LLM_SLOTS`; 429 retried per schedule; over-budget call refused with observation |
| 3 | `feat/journal-and-state` | design/journal-and-state.md | `src/five/journal.py` (schema: `session_events`, `conversations`, `approvals`, `kv`; WAL + busy_timeout; scrub), checkpoint save per model call, `reset` journaled as event, `GET /api/v1/events?after=` (JSON now, SSE later), tests | events append/read/resume; restart replays; reset event visible; UI chat still works |
| 4 | `feat/agent-loop-and-tools` | design/agent-loop.md, tools (registry part) | `src/five/loop.py` (`run_turn`, max steps, repeat guard, empty-answer redraw, hooks), `src/five/dispatch.py` (parallel dispatch `FIVE_TOOL_SLOTS`, retry+backoff, spill cap), `src/five/tools.py` (hot-load registry, `LocalExecutor`, built-ins `list_files`/`read_file`/`fetch_url`), chat endpoint runs a turn, tests | a turn with tool calls loops to an answer; parallel calls capped; repeat guard stops at 5; spill caps output; tests green |
| 5 | `feat/context-management` | design/context.md | `src/five/context.py` (waterfall builder, calibration, trim-front, 90% warning, compaction at 75%, overflow→compact+resend), loop integration, tests | builder drops lowest-priority sections first; compaction fires at threshold in a stubbed long conversation; tests green |
| 6 | `feat/self-modification` | design/tools-and-self-modification.md | `define_tool` tool, staging + trial-on-a-copy, `approvals` table + `POST /api/v1/approvals/{id}`, `PodmanExecutor` (image build at approval, `--network none` runtime), tool packaging/manifest, `libs/`, UI approval banner, tests (local executor) | a tool defined via API is trialed, approved, hot-loaded, callable; refused trials don't activate; podman path config-gated |
| 7 | `feat/scheduler-tick-and-autonomy` | design/scheduler-tick.md | `src/five/tick.py` (supervised tick, task tracking, orphaned-container reaping), `processes`/`goals`/`jobs` tables, queued messages, `pursue` process, pause/resume endpoints, status `state: idle\|paused\|running`, tests | tick starts due work; idle when nothing due; pause stops starts, chat continues; interrupted turn recovers on restart |
| 8 | `feat/verification-and-self-model` | design/verification.md, design/self-model.md | verification checker (claim vs cached page, pure function + tests), self-model block in context, `reflect` process, news-desk test harness (feeds + research seeds as processes), protocol runner script for 30-min runs | checker unit tests pass without a model; self block appears in built context; a scripted 30-min run produces the metrics |
| 9 | `feat/ui-live` | design/api-and-ui.md (UI part) | web: SSE event stream (replaces polling for events), live turn view (streamed chunks via hooks), jobs/processes/goals pages, approvals UI, pause/resume | UI shows a turn live; approvals approvable from UI; typecheck + build green |

## Ordering rationale

1 before everything (names/defaults fixed once). 2 and 3 are independent of
each other but both precede 4 (the loop calls the queue, journals events).
4 is the core: after it, five is a tool-using agent. 5 makes contexts bounded.
6 adds self-modification on top of tools. 7 adds the always-on tick. 8 adds
the experiment's measurement machinery. 9 lands the UI for what exists.

## Per-PR checklist (AGENT.md)

- branch `feat/<slug>` off latest main; one PR per step
- `uv run pytest -q` + `npm --prefix web run typecheck` before committing
- README API table + config table updated in the same PR; design doc
  cross-referenced; if a step changes a design decision, edit `design/*.md`
  in the same PR
- PR description: one sentence + bullets
