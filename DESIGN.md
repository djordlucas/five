# Experiment Design

Design for the experiment: five, a single-agent LLM system in Python. The
requirements are below; the sections after them are the design.

## Design elements (detailed)

- [Agent loop](design/agent-loop.md) — ReAct turn lifecycle, guards, parallel tool dispatch, hooks
- [Event journal and state](design/journal-and-state.md) — SQLite schema, event kinds, checkpoint vs journal
- [Context management](design/context.md) — token calibration, waterfall builder, compaction, spill
- [LLM backends and queue](design/backends-and-queue.md) — MLX + Mistral, N-slot queue, retries, sampling
- [Tools and self-modification](design/tools-and-self-modification.md) — hot-loaded tools, trial, approval, podman isolation
- [Scheduler tick](design/scheduler-tick.md) — the heartbeat, processes/goals/jobs, idle/paused
- [API and UI](design/api-and-ui.md) — endpoints, SSE events, the separate UI, the one config table
- [Verification](design/verification.md) — code checks what the model says; the primary metric's mechanism
- [Self-model and learning](design/self-model.md) — the live self block and the reflection process
<<<<<<< HEAD
- [Knowledge library](design/knowledge-library.md) — long-form know-how in `library/*.md`, indexed in kv, exposed via `library_*` tools (see ADR-001)
=======
- ADRs: [ADR-001 knowledge surfacing](design/adr/001-knowledge-surfacing.md) — files in the workspace, index in kv, tools expose both
>>>>>>> e5df7a3 (ADR-001: knowledge surfacing — files in workspace, index in kv, tools expose both)

## Context

- Five is being rebuilt from Node/TypeScript to Python; the base (single agent,
  chat, FastAPI, podman) is merged. This document is the experiment design on
  top of that base.

## Requirements

- Target system: five as a single-agent LLM system, written in Python.
- Architecture: API + service layers, with a separate web UI consuming the API.
- Internals: capable of concurrency and parallelism in its internal processes.
- Storage: a workspace (a dedicated filesystem directory) holds its data, either as files or within one or more SQLite databases.
- LLM calls: asynchronous by nature and queued when N max in-flight requests are already running, to keep the system responsive and leave room for concurrency, parallelism and future needs.
- LLM backends: local MLX (`mlx_lm.server` on Apple silicon) **or Mistral's hosted API** (`api.mistral.ai`) — both speak the OpenAI chat completions API, so one client serves both; the backend is chosen by configuration (endpoint + key), not code. The API key comes from the environment only and is never logged.
- Tools: supports tool calls from the model, with tools hot-addable at runtime.
  - **Parallel tool calls:** when the model issues several calls in one reply,
    five runs them in parallel (up to `FIVE_TOOL_SLOTS` at once, the dispatcher's
    only concurrency limit) and joins the results in call order. Independent
    calls never wait on each other.
  - **The tick watches the work:** every scheduler tick (code, every
    `FIVE_TICK_MS`, never the model) starts what is due, and detects what
    finished — from the journal events and the jobs/processes state tables.
    Whatever is not done is monitored: its state, progress and last output are
    readable by the model through tools (`job_check`, `process_list`) and by
    the UI through status/events.
  - **Idle is a first-class state.** A tick with nothing due (no process
    running, no message waiting, no goal pursuing) does nothing and sleeps —
    no model call, no journal spam; status says `idle`. A `pursue` process
    whose turns are read-only backs off (5 min → up to 6 h, nine's rule), so
    autonomy doesn't spin the model when there is nothing new. Separately,
    `paused` stops the tick from *starting* work while the chat keeps
    answering (old five's pause semantics); `idle` is the tick's own
    observation that there is currently nothing to do.
- Self-modification: five can write its own tools, data, memories, knowledge, databases and processes.
  - Processes are the background work mechanism, akin to sub-agents. A process can be ephemeral, continuous, scheduled or reactive.
- Events: all events are persisted and readable by the model through tooling.
- Context: efficient and dynamically managed, so it works with both small and big models.
- Learning: self-reflects and continuously learns as it works.
  - Self model: five maintains a model of itself, kept up to date through self-reflection.
- Autonomy: moves forward on its own; no user message is required to keep it going.
- Chat: a user can also talk to five directly, as it does today.

## Goals

Get real, unattended work out of a 4B model on a laptop, and learn what makes
that work. Concretely: five runs on its own against a standing goal, and every
claim it produces is checked by code, not by the model. Success is measured in
verified output per run, not in chat quality.

**The news desk is the test use case, not a component.** It is the standing
goal the protocol runs against because it needs fetching, judgment and
verifiable facts; any other standing goal with checkable output works just as
well. Nothing in the architecture depends on it.

## Non-goals

- A multi-user product, sign-in, or any safety boundary beyond "keep it on
  loopback unless published deliberately".
- Beating large models at judgment. The model is used only where judgment is
  needed; fetching, parsing, filing and checking are code.
- Long-context reasoning. One big agent with a long context drifts, repeats
  itself and forgets; that is the failure mode this design avoids.
- Shipping a specific news product. The news desk is only the test use case
  (see Goals); it is not a required component.

## Hypotheses

1. **Small contexts beat long ones for a 4B model.** Every agent starts from
   a fresh, small context that only grows by appending; what lasts goes to
   the workspace, not the context. (Supported by the old five: budgeted
   contexts kept facts the long-context runs lost.)
2. **Code around the model does most of the work.** A fact is kept only if
   its sentence is on a page the agent read, with every number in it. The
   model proposes; code disposes.
3. **Autonomy comes from the loop, not the model.** A scheduler in code
   decides what runs next, so nothing depends on a small model remembering to
   keep going.
4. **Queued, bounded model calls keep the system responsive.** At most N
   calls in flight (matching the server's concurrency), the rest queued —
   chat first — so a burst of work never blocks the person.

## Variables

- Independent: what code does around the model (verification strictness,
  context budget per agent, scheduler policy, tool set), the model (4B vs
  9B), and the backend (local MLX vs Mistral's hosted API — same model
  family served either way, so provider effects are isolated).
- Dependent: verified facts kept per 30-minute run, stories produced,
  tasks completed without failing, self-corrections caught by code.
- Controlled: the test use case (news desk by default) and its feeds'
  cadence, the run length (30 minutes), the hardware (16 GB M4), the model
  quant (4-bit), the starting state (clean workspace, first goal).

## Metrics

- **Primary:** verified outputs per 30-minute run — in the news-desk test
  case, facts that passed the checks, and the share of research runs that
  kept at least one (old five's best: 78 facts in 13 stories).
- **Secondary:** jobs done vs failed, model calls per verified output,
  wall-clock per run, restarts recovered without losing a job.
- **Guardrail:** zero unverified facts shipped; a run that ships none is a
  failed run, whatever else it did.

## Protocol

Each test runs five from a clean start for 30 minutes on the test use case
(news-desk goal by default), then counts the verified outputs (facts that
passed the checks). Repeat across the independent variables; compare against
the old TypeScript five's recorded runs.
Nothing in the test harness calls a model directly; the model is only ever
called by five itself.

## What we borrow from nine

Nine (the sibling Go project) already implements most of this design's
machinery. We analyzed its agent loop (`internal/agent/loop.go` and around)
and port the mechanisms below to Python — a clean ~500-line port, not a
code copy, so fixes don't have to travel between the two. Not borrowed:
the daemon/socket/wire protocol, plugins, MCP, browser automation,
workflows, roles, sub-agents/board, and the HITL request tables (approvals
become plain API endpoints).

| Borrowed from nine | Where it lands in five (Python) |
|---|---|
| ReAct loop with per-turn scratchpad; turns serialized per conversation | `agent.py`: `AgentLoop.run_turn()` — build messages → model call → dispatch tool calls → observations → loop until no tool calls |
| Append-only event journal (`session_events` with AUTOINCREMENT seq, spans) | `journal.py`: same table in the workspace SQLite; `after(seq)` feeds the UI live, and the model can read it through tooling |
| Repeat guard (notice at 3, stop at 5 identical tool+args+result) | `RepeatGuard` keyed on canonical JSON of name+args+observation |
| Tool retry (3 attempts) as instructive observations, never turn-fatal | `dispatch_with_retry`; **add jittered backoff — nine has none** |
| 429 retry with fixed waits [5,15,30,60]s, `Retry-After` capped at 2 min | in the LLM client wrapper |
| Empty-answer redraw (≤2), fallback answer not appended to history | in the loop |
| Output cap (~2048 tokens) + spill to file with head/tail preview banner | `cap_or_spill()`; one `read_file` routing the `spill/` prefix |
| Context waterfall (system → tools → self-model → history → scratchpad) with trim-from-front, token calibration, 90% warning latch | `context.py` `Builder`; estimate `ceil(bytes*100/345)`, calibrate upward from provider-reported tokens |
| Compaction at ≥75% of window (chunked self-summarization into the system prompt); overflow → compact once and resend once | `maybe_compact()` in the loop |
| Self-model block rebuilt each turn from live state, capped ~600 tokens | `selfmodel.py` |
| Hooks (OnToolStart/End, OnChunk, OnContextUpdate) | a `Hooks` dataclass per turn, pushed to the UI over SSE |
| Checkpoint (history + summary) persisted per turn | JSON columns on the conversation row in the workspace SQLite |
| Goals / processes / queued messages, scaled down | `goals`, `processes`, `queued_messages` tables; one in-process `asyncio` scheduler, no sweeper daemons |
| Parallel tool dispatch (nine runs calls sequentially per turn — five extends this) | dispatcher: `await asyncio.gather(...)` over the turn's tool calls, capped at `FIVE_TOOL_SLOTS`, results appended in call order; the tick loop polls journal/state for finished work |

Two things nine lacks that five adds: **exponential backoff on tool retries**
and a **max-steps cap per turn**.

## Self-modification

Five can change itself, but only through tools, and every change is journaled.
What it can modify: **tools** (Python code it writes), **memories and
knowledge** (KV rows / workspace files), **data** (workspace files),
**processes** (background job definitions — data, not code), and **its own
self-model keys**.

- **Tools are Python files.** A tool lives at `<workspace>/.five/tools/<name>.py`,
  exposing `run(args: dict) -> str` plus a JSON schema for `args`. The registry
  hot-loads the directory: a new or changed file is imported and activated at
  runtime — that is the "hot-addable" requirement, without nine's plugin
  processes. Tool code gets the stdlib and the workspace as cwd; it cannot
  import five's internals.
- **Trial before save.** `define_tool` writes the candidate to a staging path
  and runs it once with a `test_input` in a **copy of the workspace**. It is
  moved into the live tools directory only if the trial succeeds — old five's
  rule that a change which breaks nothing and writes nothing is refused. A
  revision is refused while the tool's recent trials all succeeded, so working
  code isn't rewritten for the sake of it.
- **Execution is isolated, and pluggable.** Tool code never runs in five's own
  process: an `Executor` interface (`run(code, args, workspace, timeout) ->
  result`) has two backends. **Production: rootless podman**, one container
  per call — `python:3.14-slim` image, workspace mounted, a copy of it for
  trials, `--network none`, read-only rootfs, dropped caps, memory/CPU limits,
  and no environment passed, so a self-written tool cannot reach five's
  secrets (API keys), the host filesystem, or the network. **Dev/test:
  subprocess**, so tests and the dev container need no podman. The five
  container reaches podman through the mounted rootless socket. Network-needing
  work is a host-side built-in (`fetch_url`), not a tool-container capability.
- **Approval gate.** Activating or replacing tool *code* requires human
  approval through the API (a pending row in SQLite that the UI shows) — nine's
  approval gate, simplified. Writes to data, memories and process definitions
  don't need approval; they're journaled.
- **Rollback and auto-disable.** Every activation journals the previous
  content, so any version is restorable. A tool whose calls fail repeatedly is
  auto-disabled (not deleted).
- **Caps.** Max tool count (20), max source size, per-call timeout, and the
  spill cap on outputs all apply to self-written tools exactly as to built-ins.
- **Not borrowed from nine:** plugin processes, MCP servers, capability
  grants, and the tool VM — five runs generated code only through the
  isolated Executor above, never in-process.

## Risks and open questions

- **16 GB holds one small model with room, not two.** A 9B planner beside
  4B workers did not fit (old five, tests 9–10). Open: is a separate lead
  model worth its own server, or is one model with a code scheduler enough?
- **Small models loop and repeat.** Mitigated by small contexts, step
  budgets and reminders two steps before the last; needs re-measuring in the
  new architecture.
- **Self-modification is sharp** — answered above: trial-on-a-copy, podman
  isolation in production, a human approval gate for code changes, caps,
  journaled rollback. Residual risks: podman on macOS runs a VM (cold-start
  and IO overhead, and the socket/workspace plumbing into the five container),
  and the dev subprocess executor is weaker isolation — tests only, never
  production. "No sign-in" stays a limit.
- **MLX cannot constrain output to a JSON schema**, and greedy sampling
  loops; sampling parameters and prompt-side schemas carry that load (old
  five, tests 13–14). Mistral's API does support response formats, which
  changes the trade-off per backend. Open: how much of that belongs in code
  vs prompts, per backend.
- **Hosted API costs money and has rate limits.** Mistral calls are billed
  per token and throttled; the queue (N in flight) must respect the
  provider's limits, and runs in the protocol should keep a token budget.
  Open: per-run token budget, and whether Mistral runs are for comparison
  only or for production runs too.
