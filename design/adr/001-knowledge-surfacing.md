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
   indexed_at}`), rebuilt by scanning `library/` at startup, after every
   `library_write`, and lazily on read (stale keys for deleted files are
   dropped on rebuild). The index serves listing and the self-block doc
   count. `library_search` is word-based over title/tags/body — at this
   scale it scans the files directly, which is cheap; if that proves
   insufficient, embeddings plug into the same index keys
   (`library/<id>/vec`) and the search tool ranks by vector instead,
   without changing the file layout.
3. **Two surfaces, both explicit**:
   - *Existence*: the system prompt (and the `## Self` block) states that a
     knowledge library exists and when to consult it. The library's doc count
     can ride in the self block so the model knows it is non-empty.
   - *Access*: builtin tools `library_list`, `library_search`, `library_read`
     (and `library_write` for adding documents).
     The model lists or searches, reads what looks relevant, applies it.
     `library_read` caps output like any tool result (spill to a file past
     the cap), so a huge doc cannot blow the context window.
4. **Writing**: anyone can add knowledge — the person drops files into
   `library/`, and the agent can write them too via a `library_write` tool
   (accepted: writing a doc is no more dangerous than any other file write,
   and self-modification is allowed in this project). Seeding of built-in
   guides happens once, never overwriting existing files.

## Concept boundaries (so the model does not confuse them)

One concept, one home, one access path. A seeded `library/concepts.md`
restates this map to the agent itself.

| Concept | Lives in | Written by | The model reaches it via |
|---|---|---|---|
| **Library / knowledge** (know-how, guides) | `library/*.md` files + kv index | person, agent (`library_write`), seed | `library_list/search/read/write` — note: `library_write` is the only file-write path today |
| **Long-term memory / facts** (durable, cross-conversation) | kv, keys `memory/*` | compaction, reflect process | `memory_list` / `memory_search` |
| **Cached pages** (evidence for verification) | `pages/*.txt` | `fetch_url` | `read_file` (+ verification flow) |
| **Tools** (capabilities) | registry, `.five/tools/` | agent via `define_tool` + human approval | the tool list in every prompt; called directly |
| **Events** (what happened) | `journal.db` (append-only) | everything | the person via `/api/v1/events` + UI; the model sees its own turn's events in context |
| **Self-model** (identity, learned lessons) | kv, keys `self/*` | reflect process | the `## Self` block in every prompt |
| **Short-term memory / context** (this conversation, its summary) | in the prompt itself; messages in `state.db`, summary rebuilt per turn | the context builder / compaction | implicitly — it is what the model is reading; `memory_*` holds what must outlive it |

Rules that keep them distinct:

- **Library = know-how ("how") — the word is "library" everywhere: the
  directory, the tool prefix, the prompt. "Knowledge" is only prose.**,
  memory = facts ("what"), pages = evidence,
  tools = capability, journal = history, context = short-term memory (the
  present conversation).** Context is ephemeral by design: when it overflows,
  compaction folds it into a summary and pushes durable facts to
  `memory/*` — never into the library. A doc never stores a fact that
  belongs in memory; a memory never stores a guide that belongs in the
  library. When unsure, the agent writes a library doc pointing at the memory
  key, not a copy.
- **The prompt names them, the tools match the names**: the same words in the
  system prompt, the self block, and the tool names (`library_*`,
  `memory_*`) — no synonyms.
- **Existence is announced once, centrally** (self block: library doc count,
  memory count, tool list) so the model always knows what exists before it
  searches.

## Consequences

- The agent's discovery path is: notice task needs know-how → `library_search`
  → `library_read` → act. Same path for facts and skills; the mechanism is
  topic-agnostic.
- Files stay greppable/editable by the person; kv stays small (metadata only).
- The context waterfall is untouched: nothing is injected wholesale, so a big
  library costs nothing until read.
- Embeddings remain an option inside the index, not a requirement.

## Challenge: is memory alone enough?

Question raised in review: with good tooling and context management, could
kv memory (`memory/*` + `memory_search`) be the *only* knowledge surface?

**What memory-only does well:** facts and lessons are small, atomic, and
text-searchable — exactly what kv is for. And context management can do
better than tool-time search: the context builder could inject the top-k
relevant memories into every prompt (retrieval at build time), so the model
never has to remember to search. That removes the "model forgets to look"
failure mode entirely, at the cost of prompt space.

**Where memory-only breaks down:** long-form know-how. A guide (how
`define_tool` works, the verification protocol, a skill like "how we run
experiments") is hundreds of lines. As kv values: no editor workflow, no
diffs, no partial reads — the model must pull the whole entry or nothing,
paying context every time. As files: greppable, diffable, readable in
pieces, and the model pays only when it actually reads (`library_read`).

**Verdict:** memory-only is adequate for *facts*; it is not adequate for
*guides*. The split in the concept map stands, but with a sharper rule:
**memory is the default surface; the library exists for documents too big
or too structured for kv.** A memory entry may hold a pointer
(`see library/define-tool`) instead of a copy. If retrieval-at-build-time
(injecting top-k memories into the prompt) is added later, it complements
rather than replaces the library: it serves facts automatically, the model
still pulls guides on demand.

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
