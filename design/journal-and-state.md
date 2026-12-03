# Event journal and state

Everything that happens is appended to one journal and readable by the model
and the UI. Ported from nine's `internal/memory`.

## Schema (one SQLite file, `<workspace>/.five/five.db`)

```sql
session_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,  -- AUTOINCREMENT is load-bearing:
               agent_id TEXT NOT NULL,                  -- scrub deletes rows, plain rowid would reuse seqs
               turn INTEGER NOT NULL,
               span_id TEXT NOT NULL,                   -- spans make the journal a tree:
               parent_span_id TEXT,                     -- turn → llm call → tool call → http
               type TEXT NOT NULL,                      -- see kinds below
               ts TEXT NOT NULL,
               payload TEXT NOT NULL DEFAULT '{}')      -- JSON

jobs(handle TEXT PRIMARY KEY, owner_id TEXT, state TEXT, progress TEXT,
     output TEXT, spill_path TEXT, cursor TEXT, next_at TEXT, ...)
processes(id TEXT PRIMARY KEY, definition TEXT,  -- config-owned: tool, args, schedule, on_events
          state TEXT, cursor TEXT, next_at TEXT, failures INTEGER, ...)  -- run state: runtime-owned
goals(id TEXT PRIMARY KEY, description TEXT, status TEXT, parent_id TEXT)
conversations(id TEXT PRIMARY KEY, history TEXT, scratchpad TEXT, queued_messages TEXT)  -- checkpoint
kv(key TEXT PRIMARY KEY, value TEXT)              -- self-model keys, memories
```

## Event kinds

`turn_start/end`, `llm_request/response` (full bodies both ways), `thinking`,
`tool_start/end`, `tool_http` (including refused requests with reason),
`context_update`, `process_*`, `job_*`, `goal_*`, and out-of-turn state
changes at `turn = 0` (attributed to `"daemon"`-equivalent: `"five"`).

## Append / read

- Appends batch multi-row INSERTs in one transaction, one timestamp per batch;
  within-batch order is carried by `seq`.
- Reads: `by_agent()` (ORDER BY seq, replay), `after(seq)` (resume — the UI's
  live feed and the model's event tools both use this), `last_seq()`.
- Boot-time scrub: keep the last 200 turns per agent (`DELETE` + `AUTOINCREMENT`
  keeps seqs monotonic for cursor holders).
- Every mutating path journals — nothing happens off the record.

## Checkpoint vs journal

The journal is the *history* (append-only, replayable); the `conversations`
row is the *checkpoint* (history + scratchpad + queued messages as JSON,
saved after each turn). Restart = load checkpoint + replay journal after its
last seq.

## Limits

- One agent, one conversation in v1; the schema generalizes to many.
- Scrub is lossy by design (200 turns); anything that must last goes to
  workspace files or the `kv`/goals tables, not the journal.
