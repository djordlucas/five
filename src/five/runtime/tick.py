"""The scheduler tick: five's heartbeat. A single supervised asyncio task,
started at app startup, that every `FIVE_TICK_MS` (~1s):

- starts processes whose `next_at` is due (a `pursue` process per active
  goal; the process id is the goal id),
- consumes queued chat messages when the agent is not busy,
- applies journal events since the last tick,
- reaps orphaned tool containers.

The tick never blocks on a model call: everything it starts runs in its own
tracked task. `pause()` stops it from *starting* work; an in-flight turn or
the chat endpoint keep running (old five's pause semantics). When nothing is
due and nothing is waiting, the tick only does one SQLite read — idle costs
almost nothing and writes nothing.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from ..agent.chat import Agent
from ..config import Config
from ..llm.client import Message
from ..state.journal import Journal
from ..state.store import Store

# A pursue process ticks every 5 minutes; after consecutive read-only turns
# (the model did nothing) it backs off, doubling up to 6 hours, so an
# autonomous goal never spins the model.
PURSUE_INTERVAL_S = 5 * 60
PURSUE_MAX_BACKOFF_S = 6 * 3600

REFLECT_INTERVAL_S = 5 * 60

REFLECT_SYSTEM = """You reflect on one finished turn of the agent you are. Read its
events (tool calls and outcomes) below. Then a section exactly titled
"## Learned" with one durable lesson per line, each starting with "- ":
what worked, what failed, which tools misbehaved. No chatter, no restating
the turn. If there is nothing worth learning, write "## Learned" and no
lines."""

LEARNED_MARKER = "## Learned"


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _fmt(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


def now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


class Ticker:
    """Supervised tick loop. All spawned work is tracked and cancelled on stop."""

    def __init__(self, cfg: Config, agent: Agent, store: Store, journal: Journal,
                 executor=None) -> None:
        self.cfg = cfg
        self.agent = agent
        self.store = store
        self.journal = journal
        self.executor = executor
        self.paused = False
        self._task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self._last_seen = journal.last_seq()
        self._stopping = False
        self._turn_had_tools = False
        self._reflecting = False
        self._last_embed = 0.0

    # -- lifecycle --

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping = False
            self._last_embed = now_ts()  # startup already indexed vectors
            self._task = asyncio.create_task(self._run(), name="five-tick")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    @property
    def state(self) -> str:
        if self.paused:
            return "paused"
        if self.agent.busy or any(not t.done() for t in self._tasks):
            return "running"
        return "idle"

    # -- the loop --

    async def _run(self) -> None:
        while not self._stopping:
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception as err:
                self.journal.append("five", 0, f"tick-error-{self.journal.last_seq() + 1}",
                                    "tick_error", {"error": str(err)})
            await asyncio.sleep(self.cfg.tick_ms / 1000)

    async def tick_once(self) -> None:
        """One tick. Exposed for tests; the loop calls it every tick_ms."""
        # Journal events since the last tick (checkpoint/recovery bookkeeping).
        for ev in self.journal.after(self._last_seen):
            self._last_seen = ev["seq"]
            self._apply_event(ev)
        # Re-embed library vectors hourly when embeddings are configured, so
        # docs edited outside library_write don't keep stale vectors.
        reg = getattr(self.agent.loop.dispatcher.registry, "embedder", None) if self.agent.loop else None
        if reg is not None and now_ts() - self._last_embed > 3600:
            from ..library import index_vectors

            index_vectors(self.agent.cfg.workspace, self.store, reg)
            self._last_embed = now_ts()
        # Reap tool containers whose turn died mid-run.
        if self.executor is not None and hasattr(self.executor, "reap_orphans"):
            await self.executor.reap_orphans()
        if self.paused:
            return
        # Every active goal gets its pursue process (id == goal id).
        for goal in self.store.goals_list():
            if goal["status"] == "active":
                self._ensure_pursue(goal)
        # Start due processes.
        for proc in self.store.processes_due():
            self._spawn(self._run_process(proc))
        # Answer what the person queued while a turn was busy.
        if self.store.queued_count() and not self.agent.busy:
            self._spawn(self._consume_queue())

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _apply_event(self, ev: dict) -> None:
        # State transitions that arrive as journal events land here. The tick
        # also watches turn boundaries: a finished turn with tool calls is
        # what the reflect process learns from.
        if ev["type"] == "tool_end":
            self._turn_had_tools = True
        elif ev["type"] == "turn_end":
            had_tools = self._turn_had_tools
            self._turn_had_tools = False
            if ev.get("reason") == "done" and had_tools:
                self._maybe_reflect(ev.get("span", ""))

    def _maybe_reflect(self, span: str) -> None:
        """One reflection call per turn at most; skipped when paused, while
        the agent is busy, or while a reflection is already in flight."""
        if not span or self.paused or self.agent.busy or self._reflecting:
            return
        existing = {p["id"] for p in self.store.processes_list()}
        if "reflect" not in existing:
            self.store.process_upsert("reflect", {"kind": "reflect", "on_events": "turn_end",
                                                   "interval_s": REFLECT_INTERVAL_S})
        self._spawn(self._reflect(span))

    async def _reflect(self, span: str) -> None:
        """Read the turn's journal span and persist what it taught us to
        self/learned/* (kv). Backs off like pursue when nothing was learned."""
        self._reflecting = True
        try:
            events = self.journal.span(span)
            transcript = "\n".join(
                f"- {e['type']}: { {k: v for k, v in e.items() if k not in ('seq', 'agent', 'span', 'parentSpan', 'type', 'at')} }"
                for e in events
            )
            if self.agent.loop is not None:
                self.agent.loop.run_id = f"reflect-{span}"
                result = await self.agent.loop.run(
                    [Message(role="user", content=f"Turn {span} events:\n{transcript}")],
                    REFLECT_SYSTEM,
                )
                content = result.answer
            else:
                reply = await asyncio.to_thread(
                    self.agent.llm.complete,
                    [Message(role="system", content=REFLECT_SYSTEM),
                     Message(role="user", content=f"Turn {span} events:\n{transcript}")],
                )
                content = reply.content
            lessons = []
            if LEARNED_MARKER in content:
                _, _, tail = content.partition(LEARNED_MARKER)
                lessons = [l[2:].strip() for l in tail.splitlines() if l.strip().startswith("- ")]
                lessons = [l for l in lessons if l]
            for i, lesson in enumerate(lessons):
                self.store.kv_set(f"self/learned/{span}/{i}", lesson)
            from ..library import prune_memory

            pruned = prune_memory(self.store, keep=self.cfg.memory_cap)
            # demote: a memory that just duplicates a learned lesson moves
            # entirely to self/learned — facts and lessons share no content
            learned_vals = set(self.store.kv_list("self/learned/").values())
            demoted = 0
            for key, val in list(self.store.kv_list("memory/").items()):
                if val in learned_vals:
                    self.store.kv_delete_prefix(key)
                    demoted += 1
            pruned["demoted_to_learned"] = demoted
            self.journal.append("five", 0, f"reflect-{span}:prune", "memory_pruned", pruned)
            now = datetime.now(timezone.utc)
            streak = 1 if not lessons else 0
            next_at = _fmt(now + timedelta(seconds=Ticker._interval(streak)))
            self.store.process_start("reflect", next_at)
            self.store.process_finish("reflect", ok=True, next_at=next_at, failures=streak)
            self.journal.append("five", 0, f"reflect-{span}", "reflect",
                                {"turn": span, "lessons": lessons})
        except Exception as err:
            self.journal.append("five", 0, f"reflect-{span}-err", "reflect",
                                {"turn": span, "error": str(err)})
        finally:
            self._reflecting = False

    # -- processes and goals --

    def _ensure_pursue(self, goal: dict) -> None:
        gid = goal["id"]
        existing = {p["id"] for p in self.store.processes_list()}
        if gid not in existing:
            self.store.process_upsert(gid, {
                "kind": "pursue",
                "goal": goal["description"],
                "interval_s": PURSUE_INTERVAL_S,
            })
            self.store.process_start(gid, _fmt(datetime.now(timezone.utc)))
            self.journal.append("five", 0, f"pursue-{gid}", "process_start",
                                {"process": gid, "kind": "pursue"})

    async def _run_process(self, proc: dict) -> None:
        pid = proc["id"]
        now = datetime.now(timezone.utc)
        if proc.get("kind") != "pursue":
            # Unknown process kind: stop it rather than spin.
            self.store.process_set_stopped(pid)
            return
        self.store.process_start(pid, _fmt(now + timedelta(seconds=PURSUE_INTERVAL_S)))
        self.journal.append("five", 0, f"pursue-{pid}:run", "process_run", {"process": pid})
        read_only = True
        try:
            if self.agent.loop is not None:
                self.agent.loop.run_id = f"pursue-{pid}"
                # Empty history, but MLX refuses a request with no user
                # message, so the goal itself is the user turn.
                result = await self.agent.loop.run(
                    [Message(role="user", content=f"Pursue your goal: {proc.get('goal', pid)}. "
                                                  "Check the workspace and journal; act if there is something to do.")],
                    self.agent.system,
                )
                read_only = not result.tool_calls
            else:
                reply = await asyncio.to_thread(
                    self.agent.llm.complete, [Message(role="system", content=self.agent.system)]
                )
                read_only = not getattr(reply, "tool_calls", None)
        except Exception as err:
            streak = proc.get("failures", 0) + 1
            next_at = _fmt(now + timedelta(seconds=self._interval(streak)))
            self.journal.append("five", 0, f"pursue-{pid}:fail", "process_end",
                                {"process": pid, "ok": False, "error": str(err)})
            self.store.process_finish(pid, ok=False, next_at=next_at, failures=streak)
            return
        streak = proc.get("failures", 0) + 1 if read_only else 0
        next_at = _fmt(now + timedelta(seconds=self._interval(streak)))
        self.journal.append("five", 0, f"pursue-{pid}:done", "process_end",
                            {"process": pid, "ok": True, "readOnly": read_only, "nextAt": next_at})
        self.store.process_finish(pid, ok=True, next_at=next_at, failures=streak)

    @staticmethod
    def _interval(read_only_streak: int) -> int:
        """5 min base; each consecutive read-only turn doubles it, capped at 6 h."""
        return min(PURSUE_INTERVAL_S * (2 ** min(read_only_streak, 8)), PURSUE_MAX_BACKOFF_S)

    # -- queued chat messages --

    async def _consume_queue(self) -> None:
        """Drain queued messages one turn at a time (the agent serializes)."""
        for msg in self.store.queued_take():
            if self.paused or self.agent.busy:
                # Put back what we took but did not run.
                remaining = [msg] + [m for m in self.store.queued_take()]
                for m in remaining:
                    self.store.queued_add(m["text"])
                return
            try:
                await self.agent.say_async(msg["text"])
            except Exception as err:
                self.journal.append("five", 0, f"queued-{self.journal.last_seq() + 1}",
                                    "queued_message_failed", {"error": str(err)})
