# The knowledge library (design)

Status: designed, not implemented. Extends [ADR-001](adr/001-knowledge-surfacing.md)
(decision + concept map); this document is the full implementation design. The library is where
long-form know-how lives: `<workspace>/library/<id>.md`, one markdown
document per id. Facts stay in kv memory (`memory/*`); the library is only
for documents too big or too structured for kv. This document is the full
implementation design.

## Iteration log

- **Iteration 1** — first complete pass.
- **Iteration 3** — final pass: seed content specified (concepts.md restates
  the ADR-001 map); `library_*` tools added to `always_tools` so the
  waterfall never drops them; read cap = the dispatcher's spill cap, not a
  new number; non-md files in library/ are ignored; DESIGN.md links here.
- **Evals addendum** — validation eval cases E1–E8 (scripted model) added so
  the design, not just the code, is checked in CI. seed content specified (concepts.md restates
  the ADR-001 map); `library_*` tools added to `always_tools` so the
  waterfall never drops them; read cap = the dispatcher's spill cap, not a
  new number; non-md files in library/ are ignored; DESIGN.md links here.
- **Iteration 2** — review pass: index serves counts/metadata only (search
  and list read the files directly, per ADR-001), so sync triggers simplify
  to startup + write/delete; list order defined (alphabetical); added
  `library_delete`; fixed the self-block test bullet; noted that a read doc
  stays in context history until compaction.

## Storage layout

```
<workspace>/
  library/
    <id>.md            # documents; id = [a-z0-9][a-z0-9_.-]*, the file stem
    concepts.md        # seeded: the concept map (library vs memory vs ...)
    define-tool.md     # seeded guides
    memory.md
    verification.md
  pages/               # cached evidence (existing)
  .five/state.db       # kv index lives here
```

Files are the source of truth. The kv index is derived and rebuildable.

## The index (kv)

Keys in `state.db`'s kv table:

- `library/indexed_at` — ISO time of the last full rebuild
- `library/<id>/title` — first `# ` heading, else the stem
- `library/<id>/tags` — first `tags:` line
- `library/<id>/chars` — body length
- (`library/<id>/vec` — reserved for embeddings, ADR-001)

Rebuild = scan `library/*.md`, upsert keys, delete `library/<id>/*` keys
whose file no longer exists. Triggers: app startup and after every
`library_write` / `library_delete` only. The index feeds listing metadata
and the self-block doc count; `library_search` and `library_list` read the
files directly (cheap at this scale — see ADR-001).

## Tools (builtins)

| Tool | Args | Returns |
|---|---|---|
| `library_list` | — | `- id: title [tags] (chars)` per doc, alphabetical by id |
| `library_search` | `query` | ranked `- id (score N): snippet`, top 10 |
| `library_read` | `id` | full document text, capped (see limits) |
| `library_write` | `id`, `content`, `overwrite?` | confirmation; updates the index |
| `library_delete` | `id` | confirmation; removes the file and its index keys |

All five take the dispatcher's 4-arg signature. `library_read`/`library_write`/
`library_delete` reject ids outside `[a-z0-9][a-z0-9_.-]*` (no traversal).
Write refuses to overwrite unless `overwrite: true`; seeding never
overwrites existing files regardless. Writes take the store's write lock,
so concurrent writes serialize.

Search: lowercase word tokens; score = sum of per-word counts in
title+tags+body, title hits ×3, tag hits ×2; snippet = 120 chars around the
first hit. Word-based only in v1; embeddings later swap the ranking
(`library/<id>/vec`), same tool.

## Surfacing to the model

- System prompt gains one sentence: the library exists; search it when a
  task needs know-how; `library_search`/`library_read`.
- The `## Self` block gains `library: N docs` and `memory: N facts` counts
  (from the kv index / kv scan) so existence is announced centrally.
- Nothing is injected wholesale: the waterfall is untouched; the model pays
  context only when it reads a doc. Note a read doc then lives in the turn's
  history until compaction folds it — acceptable, and compaction's summary
  keeps the durable parts.
- Self-written docs are an accepted feedback loop (ADR-001: a doc write is a
  file write): the model can plant a guide it later reads. Mitigation is the
  journal — every `library_write` is a `tool_end` event, so a human can
  audit what the agent wrote.

## Seeding

On app startup, if `library/` has no `*.md` files, write the built-in guides:

- `concepts.md` — the ADR-001 concept map in prose (library vs short-term
  context vs long-term memory vs pages vs tools vs journal vs self-model),
  so the agent reads the map with the same tools it uses for everything else
- `define-tool.md`, `memory.md`, `verification.md` — the know-how guides

Never overwrite existing files. Seeding is idempotent and cheap. Non-`.md`
files in `library/` are ignored by the index and search.

## Limits and safety

- `library_read` caps at the dispatcher's spill cap (same as any tool
  output); past the cap the result spills to `.five/spill/` and the
  observation says where.
- `library_*` tools are in `always_tools`, so the waterfall's tool cap
  (TOOL_TOP_N) never drops them — the library must always be reachable.
- `library_write` caps content at 100k chars (it goes into a prompt later
  via read, and into kv metadata).
- ids are filename-safe (regex above); no path traversal, no symlink games
  (write creates a regular file only).
- Library docs are data, not code — nothing in `library/` is ever executed
  or imported. (Tools live in `.five/tools/` and keep the approval flow.)

## Interaction with the other concepts

Per ADR-001's map: memory = facts, library = guides, pages = evidence.
Compaction pushes facts to `memory/*`, never to the library. A memory entry
may point at a library doc (`see library/define-tool`) instead of copying.
Reflect may write lessons to memory and, if a lesson is really a procedure,
suggest a library doc via `library_write`.

## API / UI

- API: none new in v1 (the model drives the tools; the person edits files).
  Optional later: `GET /api/v1/library` for the UI to browse.
- UI: none in v1. The Events/Work pages are unaffected.

## Validation evals

Beyond unit tests, scripted-model eval cases (a `ScriptedLlm` plays fixed
completions, so no real model is needed) that check the *design* holds:

| # | Eval case | Asserts |
|---|---|---|
| E1 | Task "add a web-search tool" with empty history | the turn calls `library_search` before `define_tool`, and `library_read("define-tool")` before writing the tool source |
| E2 | Turn is told a fact ("the API port is 5555") | fact lands in `memory/*` (via compaction/reflection path), never as a `library_write` |
| E3 | Agent tries `library_read` with `../state.db` | refused (id validation), no file read |
| E4 | `library_read` of a doc larger than the spill cap | observation is the spill pointer, not the full text; context stays under budget |
| E5 | Fresh workspace boot | `library/` seeded exactly once; second boot changes nothing; self block shows `library: 4 docs` |
| E6 | `library_write` without `overwrite` on an existing id | refused; with `overwrite: true` succeeds and index count updates |
| E7 | 30 docs in library/, search "verification protocol" | `verification.md` ranked first; list is alphabetical; counts in self block match |
| E8 | Model writes a library doc, later turn reads it | the doc is discoverable via search and readable (self-write loop works and is journaled as tool_end) |

E1/E2 are the design's core claim: discovery happens (E1) and the
library/memory boundary is respected (E2). They run in CI with the scripted
model.

## Tests

- unit: index build/sync (add, delete, stale keys), search ranking, id
  validation, read cap, write overwrite rules, seeding idempotency
- dispatcher: all four tools accept the 4-arg signature
- context: a `Builder` test with a seeded library asserts the self-model
  block carries `library: N docs` and `memory: N facts`

## Rollout

One PR: library.py (storage+index+seed), 5 builtins, system prompt sentence,
self-block counts, tests, this design doc linked from DESIGN.md.
