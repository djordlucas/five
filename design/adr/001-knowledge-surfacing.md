# ADR-001: How knowledge is surfaced to the agent

Status: accepted (design only — no implementation yet)

## Context

The agent needs know-how it was not born with: how to use `define_tool`, what
the memory tools are for, how verification works, project-specific facts and
skills. Today that knowledge can only come from the system prompt (fixed,
stale) or from the model's own weights (unreliable at 4B). We need a mechanism
where the *model discovers* that knowledge exists, reads what is relevant, and
applies it — generically, not hardcoded per topic.

## Decision

**Knowledge lives in files in the workspace; an index lives in the state
store (kv). The model is told the library exists, and reaches it through
tools — both the existence of the library and the tools themselves are
exposed.**

1. **Documents are files**: `<workspace>/library/<id>.md` — one markdown
   document per id, human-readable and editable with any editor. Files are the
   source of truth; nothing else needs to be reconstructed from them.
2. **The index is metadata in `kv`** (keys `library/<id>/{title,tags,chars,
   indexed_at}`), rebuilt by scanning `library/` — cheap, no embeddings
   required to start. Search is word-based over title/tags/body (`library_search`).
   If word search proves insufficient, embeddings/vector search plug into the
   same index keys (`library/<id>/vec`) without changing the file layout —
   the store just gains a vector column/entry and the search tool ranks by it.
3. **Two surfaces, both explicit**:
   - *Existence*: the system prompt (and the `## Self` block) states that a
     knowledge library exists and when to consult it. The library's doc count
     can ride in the self block so the model knows it is non-empty.
   - *Access*: builtin tools `library_list`, `library_search`, `library_read`
     (and `library_write` for adding documents).
     The model lists or searches, reads what looks relevant, applies it.
4. **Writing**: anyone can add knowledge — the person drops files into
   `library/`, and the agent can write them too via a `library_write` tool
   (accepted: writing a doc is no more dangerous than any other file write,
   and self-modification is allowed in this project). Seeding of built-in
   guides happens once, never overwriting existing files.

## Consequences

- The agent's discovery path is: notice task needs know-how → `library_search`
  → `library_read` → act. Same path for facts and skills; the mechanism is
  topic-agnostic.
- Files stay greppable/editable by the person; kv stays small (metadata only).
- The context waterfall is untouched: nothing is injected wholesale, so a big
  library costs nothing until read.
- Embeddings remain an option inside the index, not a requirement.

## Alternatives considered

- **System-prompt injection of all knowledge**: rejected — stale, unbounded
  context cost, no discovery.
- **kv-only storage** (documents as kv values): rejected — not editable as
  files, no diffs, no editor workflow.
- **Vector search from day one**: deferred — needs an embedding endpoint
  (MLX serves one, Mistral doesn't by default), more moving parts; the
  word-based index over kv metadata covers the 4B case first.
- **Agent-writable library (`library_write`)**: accepted — equivalent to a
  file write, and self-modification is allowed (the approval flow stays on
  *tools* via `define_tool`, not on documents).
