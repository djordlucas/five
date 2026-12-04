"""Context: estimate, calibration, waterfall, trim, warning, compaction."""

import asyncio
import json

from five.agent.loop import AgentLoop
from five.context import (
    Builder,
    Calibration,
    ContextGuard,
    cut_index,
    estimate_tokens,
    trim_front,
)
from five.llm.client import Completion, Message, ToolCall, ToolSpec
from five.llm.queue import CallQueue
from five.tools.dispatch import Dispatcher
from five.tools.registry import ToolRegistry


def msg(role: str, text: str) -> Message:
    return Message(role=role, content=text)


def test_estimate_undercounts_on_purpose() -> None:
    assert estimate_tokens("abcd") == 2  # ceil(4*100/345)
    assert estimate_tokens("") == 0


def test_calibration_learns_upward_only() -> None:
    c = Calibration()
    c.observe(2000, 5000)  # way over → scale up
    assert c.scale > 1000
    before = c.scale
    c.observe(2000, 100)  # under → no change (upward only)
    assert c.scale == before
    c.observe(500, 9999)  # below min estimate → ignored
    assert c.scale == before
    assert c.scale <= 1600
    assert c.budget(16384) == 16384 * 1000 // c.scale


def test_waterfall_drops_lowest_priority_first() -> None:
    b = Builder(window_tokens=400)  # tiny window to force drops
    tools = [ToolSpec(f"t{i}", "x" * 50, {"type": "object"}) for i in range(30)]
    inp = type("I", (), {})  # simple namespace
    from five.context import BuildInput
    bi = BuildInput(system_core="core", tools=tools,
                    history=[msg("user", "old " * 50), msg("user", "newest")],
                    self_model="self " * 200, enrichment="enr " * 100, summary="sum " * 100,
                    extras="extras")
    res = b.build(bi)
    assert res.messages[0].role == "system" and "core" in res.messages[0].content
    assert res.dropped  # something was dropped
    assert res.tokens_used <= 400 * 1000 // 1000 + 10  # budget in estimated tokens
    # history keeps the tail
    hist = [m for m in res.messages if m.role == "user"]
    assert hist and hist[-1].content == "newest"


def test_trim_front_keeps_newest() -> None:
    msgs = [msg("user", f"m{i} " * 20) for i in range(10)]
    kept, used = trim_front(msgs, budget=100)
    assert kept[-1].content.startswith("m9")
    assert len(kept) < 10


def test_warning_latch_rearms() -> None:
    g = ContextGuard(window_tokens=1000)
    assert g.check_warning(950) is not None
    assert g.check_warning(960) is None  # latched
    assert g.check_warning(800) is None
    assert g.check_warning(950) is not None  # re-armed below threshold


def test_cut_index_prefers_user_boundary() -> None:
    hist = [msg("user", "a"), msg("assistant", "b"), msg("tool", "c", ), msg("user", "d"), msg("assistant", "e")]
    cut = cut_index(hist, keep_share=0.4)
    assert hist[cut].role == "user"


def test_loop_compacts_on_overflow_and_resends(tmp_path) -> None:
    import five.context as ctx
    from openai import APIStatusError
    import httpx

    calls = {"n": 0}

    class OverflowOnceLlm:
        def complete(self, messages, max_tokens=None, tools=None):
            calls["n"] += 1
            if tools is not None and not any("final" in (m.content or "") for m in messages):
                if calls["n"] <= 2:  # the first real model call overflows
                    raise APIStatusError("context length exceeded", response=httpx.Response(400, request=httpx.Request("POST", "http://x")), body=None)
            if "Summarize" in (messages[0].content or ""):
                return Completion(content="summary of old stuff", prompt_tokens=10, completion_tokens=20)
            return Completion(content="final answer", prompt_tokens=10, completion_tokens=5)

    registry = ToolRegistry(tmp_path)
    loop = AgentLoop(OverflowOnceLlm(), CallQueue(4), Dispatcher(registry, tmp_path, 4),
                     max_steps=12, window_tokens=200, run_id="t")  # tiny window → compacts
    history = [msg("user", "u" * 300) for _ in range(5)]
    result = asyncio.run(loop.run(history, "sys"))
    assert result.answer == "final answer"
    assert calls["n"] >= 3  # overflow → compact → resend happened


def test_compaction_persists_memories_to_kv(tmp_path) -> None:
    import sqlite3

    from five.state.journal import Journal

    class CompactLlm:
        def __init__(self) -> None:
            self.n = 0

        def complete(self, messages, max_tokens=None, tools=None):
            self.n += 1
            if "Summarize" in (messages[0].content or ""):
                return Completion(content="summary text\n\n## Memories and facts\n- the user prefers short answers\n- project lives in ~/projects/five",
                                 prompt_tokens=10, completion_tokens=50)
            return Completion(content="answer", prompt_tokens=5, completion_tokens=5)

    journal = Journal(sqlite3.connect(tmp_path / "five.db", check_same_thread=False))
    registry = ToolRegistry(tmp_path)
    loop = AgentLoop(CompactLlm(), CallQueue(4), Dispatcher(registry, tmp_path, 4),
                     journal=journal, max_steps=4, window_tokens=200, run_id="t")
    history = [msg("user", "u" * 300) for _ in range(5)]
    asyncio.run(loop.run(history, "sys"))
    mems = journal.kv_list("memory/")
    assert len(mems) == 2
    assert any("short answers" in v for v in mems.values())
    assert journal.kv_get(next(iter(mems))) is not None
