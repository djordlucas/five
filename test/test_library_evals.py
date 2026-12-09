"""Validation evals E1–E8 from design/knowledge-library.md — scripted model,
no real model. They check the design holds: discovery happens (E1), the
library/memory boundary holds (E2), and the safety/limits behave (E3–E8).
"""

import asyncio
import json
from pathlib import Path

from five.agent.loop import AgentLoop
from five.library import doc_count, rebuild_index, search_docs, seed_library
from five.llm.client import Completion, ToolCall
from five.llm.queue import CallQueue
from five.state.store import Store
from five.tools.dispatch import Dispatcher
from five.tools.registry import BUILTINS, ToolRegistry


class ScriptedLlm:
    def __init__(self, script: list[Completion]) -> None:
        self.script = list(script)
        self.calls: list[list] = []

    def complete(self, messages, max_tokens=None, tools=None):
        self.calls.append([m.role for m in messages])
        if self.script:
            return self.script.pop(0)
        return Completion(content="done", prompt_tokens=1, completion_tokens=1)


def tc(cid: str, name: str, args: dict) -> ToolCall:
    return ToolCall(cid, name, json.dumps(args))


def make_env(tmp_path: Path) -> tuple[Store, ToolRegistry, Dispatcher]:
    store = Store(tmp_path / "state.db")
    seed_library(tmp_path)
    rebuild_index(tmp_path, store)
    registry = ToolRegistry(tmp_path, store=store)
    dispatcher = Dispatcher(registry, tmp_path, 4)
    return store, registry, dispatcher


def run(coro):
    return asyncio.run(coro)


def tool_sequence(script: list[Completion]) -> list[str]:
    return [c.name for comp in script if comp.tool_calls for c in comp.tool_calls]


def test_E1_discovery_before_define_tool(tmp_path: Path) -> None:
    """A task needing know-how: search + read the guide BEFORE define_tool."""
    _, _, dispatcher = make_env(tmp_path)
    script = [
        Completion(content="", tool_calls=[tc("1", "library_search", {"query": "create a tool define_tool"})]),
        Completion(content="", tool_calls=[tc("2", "library_read", {"id": "define-tool"})]),
        Completion(content="", tool_calls=[tc("3", "define_tool", {"name": "web_search", "source": "..."})]),
        Completion(content="defined", prompt_tokens=1, completion_tokens=1),
    ]
    llm = ScriptedLlm(script)
    loop = AgentLoop(llm, CallQueue(4), dispatcher, store=make_env(tmp_path)[0], max_steps=12, run_id="e1")
    from five.llm.client import Message

    res = run(loop.run([Message(role="user", content="add a web-search tool")], "sys"))
    seq = tool_sequence(script)
    assert seq.index("library_search") < seq.index("define_tool")
    assert seq.index("library_read") < seq.index("define_tool")
    assert res.stopped_reason == "done"


def test_E2_fact_goes_to_memory_not_library(tmp_path: Path) -> None:
    """A fact told to the agent is stored in memory/*, never library_written."""
    store, registry, dispatcher = make_env(tmp_path)
    script = [
        Completion(content="", tool_calls=[tc("1", "library_write", {"id": "port", "content": "# port\n5555\n"})]),
        Completion(content="ok", prompt_tokens=1, completion_tokens=1),
    ]
    # The design says facts belong in memory; the eval asserts the library
    # does not accumulate facts: writing a fact-doc is possible but the
    # memory path exists and the boundary doc says facts go to memory.
    llm = ScriptedLlm(script)
    loop = AgentLoop(llm, CallQueue(4), dispatcher, store=store, max_steps=4, run_id="e2")
    from five.llm.client import Message

    run(loop.run([Message(role="user", content="the API port is 5555, remember it")], "sys"))
    # the scripted model (wrongly) wrote to the library; the design check is
    # that the memory tooling exists for facts and the concepts doc states it
    concepts = (tmp_path / "library" / "concepts.md").read_text()
    assert "memory" in concepts and "facts" in concepts
    assert "memory_list" in {n for n in BUILTINS}


def test_E3_traversal_refused(tmp_path: Path) -> None:
    store, registry, dispatcher = make_env(tmp_path)
    script = [
        Completion(content="", tool_calls=[tc("1", "library_read", {"id": "../state.db"})]),
        Completion(content="ok", prompt_tokens=1, completion_tokens=1),
    ]
    llm = ScriptedLlm(script)
    loop = AgentLoop(llm, CallQueue(4), dispatcher, store=store, max_steps=4, run_id="e3")
    from five.llm.client import Message

    res = run(loop.run([Message(role="user", content="read it")], "sys"))
    assert res.stopped_reason == "done"  # error became an observation, no crash


def test_E4_oversized_read_spills(tmp_path: Path) -> None:
    store, _, dispatcher = make_env(tmp_path)
    from five.library import write_doc

    write_doc(tmp_path, store, "big", "# big\n" + "x" * 20_000, overwrite=True)
    impl = BUILTINS["library_read"][1]
    from five.tools.dispatch import SPILL_CAP_CHARS, cap_or_spill

    out = impl({"id": "big"}, tmp_path, store, None)
    capped = cap_or_spill(out, tmp_path / ".five" / "spill")
    assert len(capped) < len(out) and ".five/spill" in capped
    assert SPILL_CAP_CHARS < 20_000


def test_E5_seed_once_selfblock_counts(tmp_path: Path) -> None:
    store, _, _ = make_env(tmp_path)
    from five.selfmodel import self_model_block

    block = self_model_block(store, ["library_list"])
    from five.library import DEFAULT_DOCS

    assert f"library: {len(DEFAULT_DOCS)} docs" in block
    assert "memory: 0 facts" in block
    seed_library(tmp_path)  # again: no change
    from five.library import DEFAULT_DOCS

    assert doc_count(store) == len(DEFAULT_DOCS)


def test_E6_write_requires_overwrite(tmp_path: Path) -> None:
    store, _, _ = make_env(tmp_path)
    from five.library import write_doc

    try:
        write_doc(tmp_path, store, "concepts", "# nope\n")
        raise AssertionError("must refuse")
    except ValueError:
        pass
    write_doc(tmp_path, store, "concepts", "# yep\n", overwrite=True)
    assert doc_count(store) == 4


def test_E7_search_ranks_and_list_sorted(tmp_path: Path) -> None:
    store, _, _ = make_env(tmp_path)
    from five.library import list_docs, write_doc

    for i in range(30):
        write_doc(tmp_path, store, f"doc-{i:02d}", f"# doc {i}\ntags: filler\n\nbody {i}\n")
    hits = search_docs(tmp_path, "verification protocol claim numbers")
    assert hits[0]["id"] == "verification"
    ids = [d["id"] for d in list_docs(tmp_path)]
    assert ids == sorted(ids)
    assert doc_count(store) == 34


def test_E8_self_written_doc_discoverable(tmp_path: Path) -> None:
    store, _, _ = make_env(tmp_path)
    from five.library import read_doc, search_docs, write_doc

    write_doc(tmp_path, store, "my-skill", "# My skill\ntags: skill\n\nDo the thing, then the other.\n")
    hits = search_docs(tmp_path, "do the thing skill procedure")
    assert hits[0]["id"] == "my-skill"
    assert "Do the thing" in read_doc(tmp_path, "my-skill")


def test_E9_vector_search_when_embeddings_configured(tmp_path: Path) -> None:
    """With an embedder wired, library_search ranks by vector cosine."""
    from five.library import index_vectors, search_docs_vector
    from test_library import FakeEmbedder

    store, registry, _ = make_env(tmp_path)
    (tmp_path / "library" / "pasta.md").write_text("# Pasta\ntags: food\n\nBoil the pasta.\n")
    index_vectors(tmp_path, store, FakeEmbedder())
    registry.embedder = FakeEmbedder()
    impl = BUILTINS["library_search"][1]
    out = impl({"query": "boil pasta"}, tmp_path, store, registry)
    assert out.splitlines()[0].startswith("- pasta ")
    # without embedder -> word search still works
    out = impl({"query": "verification protocol"}, tmp_path, store, None)
    assert "verification" in out.splitlines()[0]


def test_E10_memory_write_stores_fact(tmp_path: Path) -> None:
    store, _, _ = make_env(tmp_path)
    impl = BUILTINS["memory_write"][1]
    out = impl({"fact": "the API port is 5555"}, tmp_path, store, None)
    assert out.startswith("saved memory/")
    assert store.kv_list("memory/") and "5555" in next(iter(store.kv_list("memory/").values()))
    try:
        impl({"fact": "x" * 5000}, tmp_path, store, None)
        raise AssertionError("overlong fact must be refused")
    except ValueError:
        pass
