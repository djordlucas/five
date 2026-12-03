# Self-model and learning

Five keeps a model of itself, rebuilt from live state every turn, and a
reflection process that updates what it has learned.

## The self-model block

Each turn the system prompt carries a `## Self` block assembled live (cap
600 tokens in the context waterfall, dropped when the budget is tight):

- **Environment**: current time, agent id, active tool list (from the
  registry callback, so it is always current).
- **`self/identity`, `self/persona`, `self/capabilities`, `self/learned`** —
  `kv` rows, present only when set. Written by the reflection process, never
  by the chat turn directly.

Because it is rebuilt from live state each turn, it cannot go stale.

## Reflection

A `reflect` process (row in `processes`, `on_events: turn_end`, lowest
priority, backs off like `pursue`) runs after turns: it reads the turn's
journal span, and updates `self/learned` (what worked / what failed — e.g.
which tools got repeat-guard stops, which verifications failed) and
occasionally `self/capabilities`. Reflection calls are ordinary queued model
calls and count against the run's token budget.

## Limits

- The self-model is a prompt block, not a memory of conversations; durable
  facts go to workspace files or `kv`, not the journal.
- Reflection is bounded: at most one call per turn, and it is skipped when
  the turn produced no tool calls (nothing to reflect on).
