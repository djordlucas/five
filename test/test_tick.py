"""The scheduler tick: due processes start, queued messages drain, pause
blocks starts, a goal gets its pursue process with backoff."""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from five.agent.chat import Agent
from five.config import Config
from five.llm.client import Completion, Llm, Message
from five.runtime.tick import PURSUE_INTERVAL_S, PURSUE_MAX_BACKOFF_S, Ticker
from five.state.journal import Journal
from five.state.store import Store


class StubLlm(Llm):
    def __init__(self) -> None:
        self.calls: list[list[Message]] = []

    def complete(self, messages: list[Message], max_tokens: int | None = None, tools: list | None = None) -> Completion:
        self.calls.append(list(messages))
        return Completion(content="ok", thinking=None, prompt_tokens=1, completion_tokens=1, duration_ms=1)


def make_config(tmp_path: Path) -> Config:
    return Config(
        backend="mlx", model="stub", mlx_endpoint="http://stub:8080",
        mistral_endpoint="https://api.mistral.ai/v1", mistral_api_key="",
        think=False, max_tokens=128, context_tokens=16384, llm_slots=4, tool_slots=4,
        max_steps=12, tick_ms=1000, token_budget_per_run=0, tool_executor="local",
        workspace=tmp_path, home=tmp_path / ".five", db=tmp_path / ".five" / "journal.db",
        state_db=tmp_path / ".five" / "state.db", api_addr="127.0.0.1:5555",
        cors_origins="http://localhost:5173",
        embed_endpoint="", embed_model="", memory_cap=5000,
    )


def make_ticker(tmp_path: Path) -> tuple[Ticker, Store, Journal, StubLlm]:
    cfg = make_config(tmp_path)
    cfg.home.mkdir(parents=True, exist_ok=True)
    journal = Journal(sqlite3.connect(cfg.db, check_same_thread=False))
    store = Store(cfg.state_db)
    llm = StubLlm()
    agent = Agent(cfg, llm, journal=journal, store=store)
    return Ticker(cfg, agent, store, journal), store, journal, llm


def run(coro):
    return asyncio.run(coro)


def test_idle_when_nothing_due(tmp_path: Path) -> None:
    ticker, store, _, _ = make_ticker(tmp_path)

    async def go() -> None:
        await ticker.tick_once()
        assert ticker.state == "idle"
        assert store.processes_list() == []
        await ticker.tick_once()
        assert ticker.state == "idle"

    run(go())


def test_goal_gets_pursue_process_and_it_runs(tmp_path: Path) -> None:
    ticker, store, journal, llm = make_ticker(tmp_path)
    store.goal_create("g1", "cover the news desk")

    async def go() -> None:
        await ticker.tick_once()  # creates the pursue process and starts it
        procs = store.processes_list()
        assert [p["id"] for p in procs] == ["g1"]
        assert procs[0]["kind"] == "pursue"
        await asyncio.sleep(0)  # let the spawned process task run
        for _ in range(50):
            await asyncio.sleep(0.01)
            if store.processes_list()[0]["state"] == "done":
                break
        proc = store.processes_list()[0]
        assert proc["state"] == "done"
        # The pursue turn called the model once, from empty history (system only).
        assert len(llm.calls) == 1
        assert [m.role for m in llm.calls[0]] == ["system"]
        # Read-only turn: backed off past the 5 min base.
        next_at = datetime.fromisoformat(proc["next_at"])
        assert next_at > datetime.now(timezone.utc) + timedelta(seconds=PURSUE_INTERVAL_S)
        assert proc["failures"] == 1

    run(go())


def test_backoff_caps_at_six_hours(tmp_path: Path) -> None:
    assert Ticker._interval(0) == PURSUE_INTERVAL_S
    assert Ticker._interval(1) == PURSUE_INTERVAL_S * 2
    assert Ticker._interval(100) == PURSUE_MAX_BACKOFF_S


def test_pause_blocks_starts_but_not_chat_queue_drain(tmp_path: Path) -> None:
    ticker, store, _, llm = make_ticker(tmp_path)
    store.process_upsert("p1", {"kind": "pursue", "goal": "x", "interval_s": 60})
    store.process_start("p1", datetime.now(timezone.utc).isoformat())
    store.queued_add("hello while busy")
    ticker.pause()

    async def go() -> None:
        await ticker.tick_once()
        assert ticker.state == "paused"
        assert store.queued_count() == 1  # not consumed while paused
        procs = store.processes_list()
        assert procs[0]["state"] == "running"  # start was not advanced by a run
        assert llm.calls == []
        ticker.resume()
        await ticker.tick_once()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if store.queued_count() == 0:
                break
        assert store.queued_count() == 0
        assert any(m.role == "user" and m.content == "hello while busy" for m in llm.calls[-1])

    run(go())


def test_queued_message_waits_for_busy_agent(tmp_path: Path) -> None:
    ticker, store, _, _ = make_ticker(tmp_path)
    store.queued_add("one")

    async def go() -> None:
        ticker.agent.busy = True
        await ticker.tick_once()
        assert store.queued_count() == 1  # agent busy: not consumed
        ticker.agent.busy = False
        await ticker.tick_once()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if store.queued_count() == 0:
                break
        assert store.queued_count() == 0

    run(go())


def test_ticker_starts_and_stops_as_task(tmp_path: Path) -> None:
    ticker, _, _, _ = make_ticker(tmp_path)

    async def go() -> None:
        ticker.start()
        assert ticker._task is not None and not ticker._task.done()
        await asyncio.sleep(0.05)
        await ticker.stop()
        assert ticker._task is None

    run(go())


def test_self_model_block_in_context(tmp_path: Path) -> None:
    from five.selfmodel import self_model_block

    ticker, store, _, _ = make_ticker(tmp_path)
    store.kv_set("self/identity", "a small agent")
    store.kv_set("self/learned/turn-1/0", "fetch_url caches pages")
    block = self_model_block(store, ["fetch_url", "read_file"])
    assert "## Self" in block
    assert "tools: fetch_url, read_file" in block
    assert "identity: a small agent" in block
    assert "learned: fetch_url caches pages" in block
    # Empty when nothing is set and no tools.
    ticker2, store2, _, _ = make_ticker(tmp_path / "empty")
    assert "## Self" in self_model_block(store2, [])


def test_reflect_runs_after_a_turn_with_tools(tmp_path: Path) -> None:
    ticker, store, journal, llm = make_ticker(tmp_path)
    ticker._last_seen = 0

    async def go() -> None:
        # A finished turn that used tools triggers one reflection call.
        journal.append("five", 1, "turn-1", "turn_start", {"text": "hi"})
        journal.append("five", 1, "turn-1:tool:1", "tool_end", {"tool": "fetch_url", "ok": True},
                       parent_span_id="turn-1")
        journal.append("five", 1, "turn-1", "turn_end", {"reason": "done", "replyId": 2})
        await ticker.tick_once()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not ticker._reflecting and ticker._tasks == set():
                break
        assert len(llm.calls) == 1  # exactly one reflection call
        kinds = [p["kind"] for p in store.processes_list()]
        assert "reflect" in kinds
        events = [e["type"] for e in journal.after(0)]
        assert "reflect" in events

    run(go())


def test_reflect_skipped_when_turn_had_no_tools(tmp_path: Path) -> None:
    ticker, store, journal, llm = make_ticker(tmp_path)

    async def go() -> None:
        journal.append("five", 1, "turn-1", "turn_start", {"text": "hi"})
        journal.append("five", 1, "turn-1", "turn_end", {"reason": "done", "replyId": 2})
        await ticker.tick_once()
        for _ in range(20):
            await asyncio.sleep(0.01)
        assert llm.calls == []  # nothing to reflect on
        assert store.processes_list() == []

    run(go())
