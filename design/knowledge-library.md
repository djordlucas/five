# The knowledge library (design)

Builds on [ADR-001](adr/001-knowledge-surfacing.md). The library is where
long-form know-how lives: `<workspace>/library/<id>.md`, one markdown
document per id. Facts stay in kv memory (`memory/*`); the library is only
for documents too big or too structured for kv. This document is the full
implementation design.

## Iteration log

- **Iteration 1** — first complete pass.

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
whose file no longer exists. Triggers: app startup, after every
`library_write`, and lazily when a read/list hits an id with no index key.

## Tools (builtins)

| Tool | Args | Returns |
|---|---|---|
| `library_list` | — | `- id: title [tags] (chars)` per doc, index order |
| `library_search` | `query` | ranked `- id (score N): snippet`, top 10 |
| `library_read` | `id` | full document text, capped (see limits) |
| `library_write` | `id`, `content` | confirmation; rebuilds index for that id |

All four take the dispatcher's 4-arg signature. `library_read`/`library_write`
reject ids outside `[a-z0-9][a-z0-9_.-]*` (no traversal). Write refuses to
overwrite unless `overwrite: true` — except the seeded docs are never
overwritten by seeding, only by explicit agent/person writes.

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
  context only when it reads a doc.

## Seeding

On app startup, if `library/` has no `*.md` files, write the built-in guides
(`concepts.md`, `define-tool.md`, `memory.md`, `verification.md`). Never
overwrite existing files. Seeding is idempotent and cheap.

## Limits and safety

- `library_read` caps at 20k chars like other tool output; past the cap the
  result spills to `.five/spill/` and the observation says where (same as
  dispatcher spill).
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

## Tests

- unit: index build/sync (add, delete, stale keys), search ranking, id
  validation, read cap, write overwrite rules, seeding idempotency
- dispatcher: all four tools accept the 4-arg signature
- api: self block shows counts (via status? no — via a context build test)

## Rollout

One PR: library.py (storage+index+seed), 4 builtins, system prompt sentence,
self-block counts, tests, this design doc linked from DESIGN.md.
