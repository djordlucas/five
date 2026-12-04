"""Self-modification: define_tool stages + trials, human approves, tool goes live."""

import asyncio
import json

from five.state.journal import Journal
from five.state.store import Store
from five.tools.dispatch import Dispatcher
from five.tools.executor import LocalExecutor
from five.tools.registry import ToolRegistry
from five.tools.selfmod import SelfModification
import sqlite3


def make(tmp_path):
    store = Store(tmp_path / "state.db")
    journal = Journal(sqlite3.connect(tmp_path / "journal.db", check_same_thread=False))
    registry = ToolRegistry(tmp_path, store=store)
    executor = LocalExecutor()
    dispatcher = Dispatcher(registry, tmp_path, 4, executor)
    selfmod = SelfModification(tmp_path, store, journal, executor, registry)
    registry.selfmod = selfmod
    return store, journal, registry, dispatcher, selfmod


def run(coro):
    return asyncio.run(coro)


GOOD_TOOL = "import json,sys; args=json.load(sys.stdin); print('shout:'+args['text'].upper())"
BAD_TOOL = "raise RuntimeError('boom')"


def test_define_trial_approve_activate(tmp_path) -> None:
    store, journal, registry, dispatcher, selfmod = make(tmp_path)
    out = run(selfmod.define_tool({"name": "shout", "source": GOOD_TOOL, "test_input": {"text": "hi"}}))
    assert "approval" in out.lower()
    pending = selfmod.pending()
    assert len(pending) == 1 and pending[0]["tool"] == "shout"
    assert registry.get("shout") is None  # not live before approval

    run(selfmod.decide(pending[0]["id"], "approved"))
    assert registry.get("shout") is not None  # hot-loaded
    # and callable through the dispatcher
    call = type("C", (), {})()
    from five.llm.client import ToolCall
    result = run(dispatcher.dispatch_many([ToolCall("c1", "shout", json.dumps({"text": "hey"}))]))
    assert "shout:HEY" in result[0][1]
    ev_types = [e["type"] for e in journal.after(0)]
    assert "tool_trial" in ev_types and "approval_decided" in ev_types


def test_failed_trial_is_refused_and_no_approval(tmp_path) -> None:
    store, journal, registry, dispatcher, selfmod = make(tmp_path)
    try:
        run(selfmod.define_tool({"name": "bad", "source": BAD_TOOL, "test_input": {}}))
        raise AssertionError("expected ToolError")
    except Exception as e:
        assert "boom" in str(e)
    assert selfmod.pending() == []
    assert registry.get("bad") is None


def test_refused_approval_does_not_activate(tmp_path) -> None:
    store, journal, registry, dispatcher, selfmod = make(tmp_path)
    run(selfmod.define_tool({"name": "shout", "source": GOOD_TOOL, "test_input": {"text": "hi"}}))
    aid = selfmod.pending()[0]["id"]
    run(selfmod.decide(aid, "refused"))
    assert registry.get("shout") is None
    assert store.approvals_get(aid)["status"] == "refused"
