"""The loop, dispatcher, executor and registry — with a scripted model."""

import asyncio
import json
from pathlib import Path

from five.agent.loop import AgentLoop
from five.llm.client import Completion, Llm, Message, ToolCall, ToolSpec
from five.llm.queue import CallQueue
from five.tools.dispatch import Dispatcher, RepeatGuard, cap_or_spill
from five.tools.executor import LocalExecutor
from five.tools.registry import ToolRegistry


class ScriptedLlm(Llm):
    """Plays a list of completions, then answers."""

    def __init__(self, script: list[Completion]) -> None:
        self.script = list(script)
        self.calls: list[list[Message]] = []

    def complete(self, messages: list[Message], max_tokens: int | None = None, tools: list | None = None) -> Completion:
        self.calls.append(list(messages))
        if self.script:
            return self.script.pop(0)
        return Completion(content="done", prompt_tokens=1, completion_tokens=1)


def make_stack(tmp_path: Path, llm: Llm, slots: int = 4) -> tuple[ToolRegistry, Dispatcher, AgentLoop]:
    registry = ToolRegistry(tmp_path)
    dispatcher = Dispatcher(registry, tmp_path, slots)
    loop = AgentLoop(llm, CallQueue(4), dispatcher, max_steps=12, window_tokens=16384, run_id="t1")
    return registry, dispatcher, loop


def run(coro):
    return asyncio.run(coro)


def test_turn_with_tool_call_then_answer(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("hello workspace")
    llm = ScriptedLlm([
        Completion(content="", tool_calls=[ToolCall("c1", "read_file", json.dumps({"path": "notes.md"}))]),
        Completion(content="the file says hello workspace", prompt_tokens=5, completion_tokens=5),
    ])
    _, _, loop = make_stack(tmp_path, llm)
    result = run(loop.run([Message(role="user", content="what does notes.md say?")], "sys"))
    assert result.answer == "the file says hello workspace"
    assert result.steps == 2
    # the model saw the tool result on the second call
    roles = [(m.role, m.tool_call_id) for m in llm.calls[1]]
    assert ("tool", "c1") in roles
    tool_msg = [m for m in llm.calls[1] if m.role == "tool"][0]
    assert "hello workspace" in tool_msg.content


def test_max_steps_caps_turn(tmp_path: Path) -> None:
    llm = ScriptedLlm([
        Completion(content="", tool_calls=[ToolCall(f"c{i}", "list_files", "{}")]) for i in range(20)
    ])
    _, _, loop = make_stack(tmp_path, llm)
    loop.max_steps = 3
    result = run(loop.run([Message(role="user", content="go")], "sys"))
    assert result.stopped_reason == "max_steps" and result.steps == 3


def test_empty_answer_redrawn(tmp_path: Path) -> None:
    llm = ScriptedLlm([Completion(content="  "), Completion(content="real answer")])
    _, _, loop = make_stack(tmp_path, llm)
    result = run(loop.run([Message(role="user", content="hi")], "sys"))
    assert result.answer == "real answer" and len(llm.calls) == 2


def test_parallel_dispatch_preserves_order(tmp_path: Path) -> None:
    registry = ToolRegistry(tmp_path)
    dispatcher = Dispatcher(registry, tmp_path, slots=2)
    peak = 0
    running = 0

    async def fake_run(call):
        nonlocal peak, running
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.03)
        running -= 1
        return f"out-{call.name}"

    dispatcher._run = fake_run  # type: ignore[method-assign]  # semaphore stays in _dispatch_one
    calls = [ToolCall(f"c{i}", f"t{i}", "{}") for i in range(5)]
    results = run(dispatcher.dispatch_many(calls))
    assert [r[1] for r in results] == [f"out-t{i}" for i in range(5)]
    assert peak == 2


def test_repeat_guard_stops(tmp_path: Path) -> None:
    g = RepeatGuard()
    call = ToolCall("c", "list_files", "{}")
    for i in range(1, 6):
        n, stop = g.note(call, "same")
        assert stop == (i == 5)


def test_spill_cap(tmp_path: Path) -> None:
    spill = tmp_path / ".five" / "spill"
    out = cap_or_spill("x" * 10000, spill)
    assert "whole output in" in out and len(out) < 2500
    assert len(list(spill.iterdir())) == 1
    assert cap_or_spill("short", spill) == "short"


def test_executor_runs_tool_py(tmp_path: Path) -> None:
    tool_dir = tmp_path / ".five" / "tools" / "echo"
    tool_dir.mkdir(parents=True)
    (tool_dir / "tool.py").write_text(
        "import json,sys; args=json.load(sys.stdin); print('echo:'+args['x'])"
    )
    (tool_dir / "manifest.json").write_text(json.dumps(
        {"name": "echo", "description": "echo", "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}))
    registry = ToolRegistry(tmp_path)
    assert registry.get("echo") is not None
    out = run(LocalExecutor().run(tool_dir, {"x": "hi"}, tmp_path))
    assert out.strip() == "echo:hi"


def test_builtin_list_read_safe_paths(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("A")
    (tmp_path / ".five" / "x").mkdir(parents=True)
    (tmp_path / ".five" / "x" / "secret").write_text("s")
    registry = ToolRegistry(tmp_path)
    listing = registry.tools["list_files"].run_impl({"path": ""}, tmp_path, None)
    assert "a.txt" in listing and "secret" not in listing
    content = registry.tools["read_file"].run_impl({"path": "a.txt"}, tmp_path, None)
    assert content == "A"
    try:
        registry.tools["read_file"].run_impl({"path": "../outside"}, tmp_path, None)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_memory_tools_read_kv(tmp_path) -> None:
    import sqlite3

    from five.state.store import Store

    store = Store(tmp_path / "state.db")
    store.kv_set("memory/t1/3/0", "the user prefers short answers")
    store.kv_set("memory/t1/3/1", "project lives in ~/projects/five")
    registry = ToolRegistry(tmp_path, store=store)
    listing = registry.tools["memory_list"].run_impl({}, tmp_path, store)
    assert "short answers" in listing and "~/projects/five" in listing
    hits = registry.tools["memory_search"].run_impl({"query": "prefers"}, tmp_path, store)
    assert "short answers" in hits and "~/projects/five" not in hits
    empty = registry.tools["memory_search"].run_impl({"query": "zzz"}, tmp_path, store)
    assert "no matching" in empty


def test_tool_http_error_becomes_observation_not_crash(tmp_path: Path) -> None:
    """A tool raising a non-ToolError (e.g. httpx.HTTPStatusError) must not
    crash the turn; it becomes the model's error observation."""
    import httpx

    from five.tools.registry import ToolSpec

    class BoomLlm(ScriptedLlm):
        def complete(self, messages, max_tokens=None, tools=None):
            if not self.script:
                return Completion(content="done", prompt_tokens=1, completion_tokens=1)
            return self.script.pop(0)

    from five.llm.client import ToolCall as TC

    registry, dispatcher, loop = make_stack(tmp_path, BoomLlm([
        Completion(content="", prompt_tokens=1, completion_tokens=1,
                   tool_calls=[TC(id="1", name="fetch_url", arguments='{"url": "https://x"}')]),
    ]))

    def boom(args, workspace, store=None, ctx=None):
        raise httpx.HTTPStatusError("401", request=None, response=None)

    registry.tools["fetch_url"] = type(registry.tools["fetch_url"])(
        spec=ToolSpec("fetch_url", "x", {}), run_impl=boom, is_file_tool=False, dir=None)

    async def go():
        res = await loop.run([Message(role="user", content="hi")], "sys")
        return res

    res = asyncio.run(go())
    assert res.stopped_reason == "done"
    assert "error" in res.answer or res.tool_calls  # turn completed, error was observed


def test_all_builtins_accept_the_dispatcher_signature(tmp_path: Path) -> None:
    """The dispatcher calls run_impl(args, workspace, store, registry) with 4
    positional args; every builtin must accept that (memory_list once didn't)."""
    from five.state.store import Store
    from five.tools.registry import BUILTINS, ToolRegistry

    store = Store(tmp_path / "state.db")
    registry = ToolRegistry(tmp_path, store=store)
    for name, (spec, impl) in BUILTINS.items():
        try:
            impl({}, tmp_path, store, registry)
        except TypeError as err:
            raise AssertionError(f"builtin {name} does not accept the dispatcher signature: {err}")
        except Exception:
            pass  # ValueError etc. are fine — they become error observations
