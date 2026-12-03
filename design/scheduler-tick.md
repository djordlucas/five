# The scheduler tick

Five's heartbeat: a pure-code loop that runs every `FIVE_TICK_MS` (~1s). It
never calls the model and never blocks on one; all model calls happen inside
turns, bounded by the queue.

## One tick

```python
async def tick():
    for job in store.due():                 # next_at <= now
        asyncio.create_task(run_job(job))   # process / pursue / tool job
    for ev in journal.after(last_seen):     # completions since last tick
        last_seen = ev.seq
        store.apply(ev)                     # update job/process state
        notify(ev)                          # UI event; model-visible via tools
    if person_waiting and not agent.busy:
        asyncio.create_task(agent.run_turn(...))
    await asyncio.sleep(cfg.tick_ms / 1000)
```

## States

- **`idle`** — nothing due, nothing running, no message waiting: the tick
  sleeps, makes no model call, writes nothing; status says `idle`.
- **`paused`** — user-set: the tick stops *starting* work; the chat keeps
  answering (old five's pause semantics).
- **`running`** — work in flight; status lists it (jobs, processes, the
  current turn with its phase).

## Processes and goals

- `processes` splits **definition** (tool, args, interval/cron, `on_events`)
  from **run state** (state, cursor, failures, `next_at`). The tick starts
  due ones; a turn never waits on a process — results arrive via what it
  writes and the journal.
- A **goal** pairs 1:1 with a `pursue` live process (the process id *is* the
  goal id). `pursue` ticks every 5 min, **backing off to 6 h after
  consecutive read-only turns** — autonomy without spinning the model.
  Each pursue turn starts from empty history and rewrites
  `goals/<slug>/notes.md` in the workspace.
- `jobs` are one-off background runs with progress, output/spill path and a
  resumable cursor; the model reads them with `job_check`/`job_list`/
  `job_wait` (a wait returns progress on timeout, not an error).

## Queued messages

Messages arriving while a turn is busy land in `queued_messages`; the context
builder adds a one-line notice with the count; the model pulls them with
`queued_messages_get`, which moves them into history.

## Limits

- All state transitions go through the tick, so the journal and the tables
  never disagree; a crash mid-tick is recovered from the checkpoint +
  journal replay.
- The tick's own cost is one SQLite read per second — the only always-on
  cost when idle.
