"""The API, with the model stubbed: a chat turn, the history, a reset."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from five.agent.chat import Agent
from five.config import Config
from five.llm.client import Completion, Llm, Message
from five.api.app import create_app


class StubLlm(Llm):
    """Answers without a server: an echo of the last user message."""

    def __init__(self) -> None:
        pass

    def complete(self, messages: list[Message], max_tokens: int | None = None, tools: list | None = None) -> Completion:
        last = [m for m in messages if m.role == "user"][-1].content
        return Completion(content=f"five heard: {last}", thinking=None, prompt_tokens=1, completion_tokens=1, duration_ms=5)


def make_config(tmp_path: Path) -> Config:
    return Config(
        backend="mlx",
        model="stub",
        mlx_endpoint="http://stub:8080",
        mistral_endpoint="https://api.mistral.ai/v1",
        mistral_api_key="",
        think=False,
        max_tokens=128,
        context_tokens=16384,
        llm_slots=4,
        tool_slots=4,
        max_steps=12,
        tick_ms=1000,
        token_budget_per_run=0,
        tool_executor="local",
        workspace=tmp_path,
        home=tmp_path / ".five",
        db=tmp_path / ".five" / "journal.db",
        state_db=tmp_path / ".five" / "state.db",
        api_addr="127.0.0.1:5555",
        cors_origins="http://localhost:5173",
        embed_endpoint="", embed_model="", memory_cap=5000,
    )


def make_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(make_config(tmp_path), Agent(make_config(tmp_path), StubLlm())))


def test_status(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        s = c.get("/api/v1/status").json()
        assert s["model"] == "stub"
        assert s["busy"] is False
        assert s["workspace"] == str(tmp_path)


def test_chat_roundtrip_and_history(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        assert c.get("/api/v1/chat").json()["messages"] == []
        page = c.post("/api/v1/chat", json={"text": "hello"}).json()
        roles = [(m["role"], m["content"]) for m in page["messages"]]
        assert roles == [("user", "hello"), ("assistant", "five heard: hello")]
        # The conversation is kept, and the next turn sees it.
        page = c.post("/api/v1/chat", json={"text": "again"}).json()
        assert [m["role"] for m in page["messages"]] == ["user", "assistant", "user", "assistant"]
        assert page["messages"][-1]["content"] == "five heard: again"
        assert c.get("/api/v1/chat").json() == page


def test_empty_message_refused(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        r = c.post("/api/v1/chat", json={"text": "   "})
        assert r.status_code == 400
        assert "error" in r.json()


def test_reset(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        c.post("/api/v1/chat", json={"text": "hello"})
        assert c.post("/api/v1/reset").json()["messages"] == []
        assert c.get("/api/v1/chat").json()["messages"] == []


def test_history_survives_a_new_agent(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        c.post("/api/v1/chat", json={"text": "remember me"})
    with make_client(tmp_path) as c:
        assert [m["content"] for m in c.get("/api/v1/chat").json()["messages"]] == [
            "remember me",
            "five heard: remember me",
        ]


@pytest.mark.parametrize("text", ["", "x" * 4001])
def test_message_length_limits(tmp_path: Path, text: str) -> None:
    with make_client(tmp_path) as c:
        assert c.post("/api/v1/chat", json={"text": text}).status_code in (400, 422)


def test_failed_model_call_leaves_no_message(tmp_path: Path) -> None:
    class DownLlm(StubLlm):
        def complete(self, messages: list[Message], max_tokens: int | None = None) -> Completion:
            raise APIConnectionError(request=httpx.Request("POST", "http://stub:8080/v1/chat/completions"))

    cfg = make_config(tmp_path)
    with TestClient(create_app(cfg, Agent(cfg, DownLlm()))) as c:
        r = c.post("/api/v1/chat", json={"text": "hello"})
        assert r.status_code == 502
        assert c.get("/api/v1/chat").json()["messages"] == []


def test_config_backends_and_defaults(tmp_path: Path) -> None:
    from five.config import load_config

    c = load_config({"FIVE_WORKSPACE": str(tmp_path)})
    assert c.backend == "mlx"
    assert c.endpoint == "http://localhost:8080"
    assert c.llm_slots == 4 and c.tool_slots == 4 and c.max_steps == 12 and c.tick_ms == 1000
    assert c.token_budget_per_run == 0
    assert c.db == tmp_path / ".five" / "journal.db"
    assert "*" not in c.cors_origins

    m = load_config({"FIVE_BACKEND": "mistral", "MISTRAL_API_KEY": "k", "FIVE_MODEL": "mistral-small"})
    assert m.backend == "mistral" and m.endpoint == "https://api.mistral.ai/v1"

    for env, msg in [
        ({"FIVE_BACKEND": "mistral"}, "MISTRAL_API_KEY"),
        ({"FIVE_BACKEND": "ollama"}, "FIVE_BACKEND"),
        ({"FIVE_TOOL_EXECUTOR": "local", "FIVE_API_ADDR": "0.0.0.0:5555"}, "loopback"),
        ({"FIVE_TOOL_EXECUTOR": "vm"}, "FIVE_TOOL_EXECUTOR"),
        ({"FIVE_MAX_STEPS": "0"}, "FIVE_MAX_STEPS"),
    ]:
        try:
            load_config(env)
            raise AssertionError(f"expected ValueError for {env}")
        except ValueError as e:
            assert msg in str(e)


def test_cors_refuses_foreign_origin(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        r = c.post(
            "/api/v1/chat",
            json={"text": "hi"},
            headers={"Origin": "http://evil.example", "content-type": "application/json"},
        )
        assert r.status_code == 403  # a foreign origin's write is refused
        ok = c.options(
            "/api/v1/chat",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert ok.status_code == 200
        assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_journal_events_and_reset(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        assert c.get("/api/v1/status").json()["lastSeq"] == 0
        c.post("/api/v1/chat", json={"text": "hello"})
        s = c.get("/api/v1/status").json()
        assert s["lastSeq"] > 0 and s["state"] == "idle"
        ev = c.get(f"/api/v1/events?after=0").json()
        types = [e["type"] for e in ev["events"]]
        assert "turn_start" in types and "llm_response" in types and "turn_end" in types
        assert ev["last"] == s["lastSeq"]
        # incremental read
        assert c.get(f"/api/v1/events?after={ev['last']}").json()["events"] == []
        # reset is an event; seq never rolls back
        c.post("/api/v1/reset")
        ev2 = c.get("/api/v1/events?after=0").json()
        assert [e["type"] for e in ev2["events"]][-1] == "reset"
        assert ev2["last"] > ev["last"]


def test_pause_resume_and_state(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        assert c.get("/api/v1/status").json()["state"] == "idle"
        assert c.post("/api/v1/pause").json()["state"] == "paused"
        assert c.get("/api/v1/status").json()["state"] == "paused"
        # The chat keeps answering while paused (old five's pause semantics).
        page = c.post("/api/v1/chat", json={"text": "hi"}).json()
        assert page["messages"][-1]["content"] == "five heard: hi"
        assert c.post("/api/v1/resume").json()["state"] == "idle"


def test_goals_and_processes_endpoints(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        assert c.get("/api/v1/goals").json()["goals"] == []
        r = c.post("/api/v1/goals", json={"description": "cover the news desk", "id": "g1"})
        assert r.status_code == 200 and r.json()["id"] == "g1"
        assert [g["id"] for g in c.get("/api/v1/goals").json()["goals"]] == ["g1"]
        assert c.post("/api/v1/goals", json={"description": "  "}).status_code == 400
        assert c.get("/api/v1/processes").json()["processes"] == []


def test_chat_queues_while_agent_busy(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        agent = c.app.state.ticker.agent
        agent.busy = True
        page = c.post("/api/v1/chat", json={"text": "later"}).json()
        assert page["messages"] == []  # queued, not answered yet
        agent.busy = False


def test_events_stream_sse(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        c.post("/api/v1/chat", json={"text": "hello"})  # journal events to stream
        with c.stream("GET", "/api/v1/events/stream?after=0") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            # The stream is endless; read until the first data frame.
            frame = next(f for f in r.iter_text() if f.startswith("data: "))
            assert '"turn_start"' in frame


def test_same_origin_write_allowed_foreign_refused(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        # Same-host write (the UI's origin has its own port, e.g. LAN IP:5173):
        r = c.post("/api/v1/chat", json={"text": "hi"},
                   headers={"Origin": "http://testserver:5173", "Host": "testserver:5555"})
        assert r.status_code == 200
        # Foreign origin: refused even though CORS would allow the read.
        r = c.post("/api/v1/chat", json={"text": "hi"}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403
        assert "cross-origin" in r.json()["error"]["message"]


def test_library_endpoints(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        docs = c.get("/api/v1/library").json()["docs"]
        ids = [d["id"] for d in docs]
        assert "define-tool" in ids
        doc = c.get("/api/v1/library/define-tool").json()
        assert "stdin" in doc["content"]
        assert c.get("/api/v1/library/../state.db").status_code in (400, 404)


def test_library_write_delete_endpoints(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        r = c.post("/api/v1/library/notes", json={"content": "# Notes\n\nhello\n"})
        assert r.status_code == 200
        assert "hello" in c.get("/api/v1/library/notes").json()["content"]
        # no overwrite -> 400
        assert c.post("/api/v1/library/notes", json={"content": "# x\n"}).status_code == 400
        assert c.post("/api/v1/library/notes", json={"content": "# x\n", "overwrite": True}).status_code == 200
        assert c.request("DELETE", "/api/v1/library/notes").status_code == 200
        assert c.get("/api/v1/library/notes").status_code == 400


def test_library_search_query_param(tmp_path: Path) -> None:
    with make_client(tmp_path) as c:
        r = c.get("/api/v1/library?query=verification protocol").json()["docs"]
        assert r and r[0]["id"] == "verification"
        r = c.get("/api/v1/library?query=zzzqqq").json()["docs"]
        assert r == []
