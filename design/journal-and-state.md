# Event journal and state

Everything that happens is appended to one journal and readable by the model
and the UI. Ported from nine's `internal/memory`.

## Two databases

- **`<workspace>/.five/journal.db` — the journal** (append-only `session_events`
  only). WAL mode.
- **`<workspace>/.five/state.db` — the state** (`src/five/state/store.py`):
  chat `messages`, `kv` (memories, self-model keys), `approvals`, and the
  `conversations`/`processes`/`goals`/`jobs` tables. WAL + `busy_timeout=5000`
  so the tick and in-flight job tasks can write concurrently.

```sql
-- journal.db (journal)
session_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,  -- AUTOINCREMENT is load-bearing:
               agent_id TEXT NOT NULL,                  -- scrub deletes rows, plain rowid would reuse seqs
               turn INTEGER NOT NULL,
               span_id TEXT NOT NULL,                   -- spans make the journal a tree:
               parent_span_id TEXT,                     -- turn → llm call → tool call → http
               type TEXT NOT NULL,
               ts TEXT NOT NULL,
               payload TEXT NOT NULL DEFAULT '{}')      -- JSON

-- state.db (store)
messages(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, role TEXT, content TEXT, thinking TEXT, duration_ms INTEGER)
kv(key TEXT PRIMARY KEY, value TEXT)              -- memories, self-model keys
approvals(id TEXT PRIMARY KEY, tool TEXT, source TEXT, status TEXT, requested_at TEXT, decided_at TEXT, decided_by TEXT)
conversations(id TEXT PRIMARY KEY, history TEXT, scratchpad TEXT, queued_messages TEXT)
processes(id TEXT PRIMARY KEY, definition TEXT, state TEXT, cursor TEXT, next_at TEXT, failures INTEGER)
goals(id TEXT PRIMARY KEY, description TEXT, status TEXT, parent_id TEXT)
jobs(handle TEXT PRIMARY KEY, owner_id TEXT, state TEXT, progress TEXT, output TEXT, spill_path TEXT, cursor TEXT, next_at TEXT)
```

**Spill store**: over-cap tool output lives as files at
`<workspace>/.five/spill/<id>`, not in the DB. Retention: keep the newest 100,
delete older at boot scrub; `read_file` routes the `.five/spill/` prefix to
these files, everything else to the workspace.

**Approvals**: one pending row per `define_tool` activation; `POST
/api/v1/approvals/{id}` with `{decision: approved|refused}` resolves it
(`decided_by` is the caller — there is no sign-in, see api-and-ui.md). A
pending row older than 24 h is auto-refused at boot.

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
saved after **each model call**, not just each turn — a crash mid-turn loses
at most the in-flight call, not the turn or its spend). Restart = load
checkpoint + replay journal after its last seq; an interrupted turn is
journaled `turn_end {reason: interrupted}` and its user message, still in
`queued_messages`, starts a fresh turn.

## Limits

- One agent, one conversation in v1; the schema generalizes to many.
- Scrub is lossy by design (200 turns); anything that must last goes to
  workspace files or the `kv`/goals tables, not the journal.
