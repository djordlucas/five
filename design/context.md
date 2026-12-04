# Context management

How a model call's context is assembled and kept within budget, so the same
code works with 4B and big models. Ported from nine's `internal/context`.

## Token estimate and calibration

- Estimate: `ceil(chars * 100 / 345)` (integer math on **chars**; the measured
  ratio is 3.48–3.64 **bytes** per token — deliberately under-counted, since
  under-counting is the harmful direction; non-ASCII text is covered because
  UTF-8 bytes ≥ chars).
- Calibration: shared per model, learns only **upward** (scale 1.0 → 1.6,
  quarter-step EMA) from provider-reported input tokens on calls whose
  estimate ≥ 1000 tokens. The budget is spent in **estimated** tokens:
  `budget = window * 1000 / scale` — the scale only shrinks the budget, and
  is used to compare against provider-reported tokens.

## The waterfall (one request per inner-loop iteration)

Against one shared `remaining` counter, in priority order; each section is
included only if it fits, else dropped (never the core):

| Priority | Section | Rule |
|---|---|---|
| P1 | system core (time, agent id, identity) | never trimmed |
| P2 | tools | always-include set first, then embedding-ranked top-N (20) by similarity to the query vector |
| P2.5 | self-model block | cap 600 tokens |
| P2.6 | enrichment / related context | cap 300 tokens |
| P2.7 | compaction summary | cap ~8% of window, rides in the system prompt |
| P3 | history | `trim_front`: keep the newest that fits, drop oldest |
| P4 | scratchpad (ReAct entries) | oldest dropped first |
| P4.5 | advisory plan | cap 512 tokens |
| P5 | extras | only if ≥ 200 tokens remain |

The query vector comes from embedding the user text at turn start.

## Warnings and compaction

- **90% warning**: re-arming latch — at ≥90% of budget a notice is appended
  ("oldest history is being trimmed"); it never blocks.
- **Compaction** at ≥75% of window: pick a cut point (prefer a user-message
  boundary, keep the newest 25%, never orphan a tool result), fold the older
  part into a running summary via chunked self-summarization (chunks of 50%
  of the window, each feeding the next, summary capped at 8% output tokens).
  If summarizing fails, the turn proceeds uncompacted — compaction is never
  an outage.
- **Compaction persists memories and facts.** The summarizer reply must end
  with a `## Memories and facts` section, one durable item per `- ` line
  (facts learned, decisions, preferences, file locations). Code parses that
  section and stores each item in the `kv` table under `memory/…` — durable
  beyond the context — and journals a `memory_saved` event. The summary
  itself stays in the system prompt; memories survive compaction and
  restarts.
- **Overflow at the provider** (400/413/422 "context too long"): compact
  once and resend once; otherwise the turn fails with the error journaled.

## Spill (tool outputs)

Every tool result is capped at 2048 tokens (~7000 chars at the estimate rate).
Over-cap output is written whole to a spill file (see journal-and-state.md:
`<workspace>/.five/spill/<id>`) and replaced by a banner + head
(2/3) + elision marker + tail (1/3) preview (~1536 chars) naming the spill
path and the read-back tool (`read_file` with offset/limit). `read_file`
routes the `spill/` prefix to the store, everything else to the workspace —
one read tool, two namespaces. If the spill sink fails, degrade to plain
head-only truncation. Clipping is UTF-8-safe and counted in chars, so the
model can do offset arithmetic.

## Limits

- Trimming drops oldest first; the system core and always-include tools are
  never dropped.
- Compaction is lossy (the summary replaces the original text); facts that
  must survive belong in workspace files, not the context.
