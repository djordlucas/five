# Agent loop

The core primitive: a stateful ReAct loop, one per conversation, turns
serialized (one turn at a time per agent). Ported from nine's
`internal/agent/loop.go`, extended where noted.

## Turn lifecycle

```
run_turn(user_text)
  ├─ append user message to history; clear per-turn scratchpad
  ├─ optional plan pass (tool-free call, ≤512 tokens — the same cap the context builder gives the advisory plan) — only if the model
  │   has no native thinking; a plan-review refusal re-runs the pass
  └─ inner loop, up to MAX_STEPS (five adds this — nine has no cap):
      ├─ maybe_compact()            — context ≥75% of window
      ├─ build request (context.md) — system + tools + history + scratchpad
      ├─ warn once at ≥90% of budget (re-arming latch)
      ├─ llm call via the queue (backends-and-queue.md)
      │    ├─ context-overflow error → compact once, resend once
      │    └─ empty answer → redraw ≤2 times; then fallback from tool
      │        errors, NOT appended to history
      ├─ no tool calls → append assistant message, clear scratchpad, return
      └─ tool calls → dispatch (possibly in parallel, see below):
           each call → retry ≤3 with jittered backoff (five adds backoff —
           nine retries immediately) → observation appended to scratchpad;
           approval-refused and non-retryable errors are terminal for that
           call; the observation says so ("cannot succeed on retry")
```

## Guards

- **Repeat guard**: same tool + canonical JSON args + same observation —
  notice from the 3rd occurrence, turn ends at the 5th with a "Stopped this
  turn" answer.
- **Max steps**: a turn ends at `MAX_STEPS` model calls with whatever the
  last answer was; journaled as `turn_end {reason: max_steps}`.
- **Stall detection** (worker level): N consecutive turns with zero tool
  calls → stall event in the journal.

## Parallel tool dispatch

When one reply carries several tool calls, they run concurrently with
`asyncio.gather`, capped at `FIVE_TOOL_SLOTS`; results are appended to the
scratchpad **in call order**, so the model sees them deterministically. Nine
dispatches sequentially — five extends this (DESIGN.md requirement).

## Hooks

Per-turn `Hooks` dataclass — `on_tool_start/end`, `on_chunk` (streamed
tokens), `on_context_update`, `on_llm_request` — pushed to the UI over SSE
(api-and-ui.md). Hooks swap between turns, never mid-turn.

## Limits

- One turn at a time per agent; parallelism is *inside* a turn (tool calls)
  and across background processes, not across turns of one conversation.
- A turn whose model call fails hard (not overflow/empty) ends with an error
  observation; the user message stays, the turn is journaled as failed.
