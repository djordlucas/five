"""The API, with the model stubbed: a chat turn, the history, a reset."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from five.agent import Agent
from five.config import Config
from five.llm import Completion, Message, Mlx
from five.main import create_app


class StubMlx(Mlx):
    """Answers without a server: an echo of the last user message."""

    def __init__(self) -> None:
        pass

    def complete(self, messages: list[Message], max_tokens: int | None = None) -> Completion:
        last = [m for m in messages if m.role == "user"][-1].content
        return Completion(content=f"five heard: {last}", thinking=None, prompt_tokens=1, completion_tokens=1, duration_ms=5)


def make_client(tmp_path: Path) -> TestClient:
    cfg = Config(
        model="stub",
        endpoint="http://stub:8080",
        think=False,
        max_tokens=128,
        workspace=tmp_path,
        home=tmp_path / ".five",
        chat_db=tmp_path / ".five" / "chat.db",
        api_addr="127.0.0.1:5555",
        cors_origins="*",
    )
    return TestClient(create_app(cfg, Agent(cfg, StubMlx())))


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
    class DownMlx(StubMlx):
        def complete(self, messages: list[Message], max_tokens: int | None = None) -> Completion:
            raise APIConnectionError(request=httpx.Request("POST", "http://stub:8080/v1/chat/completions"))

    cfg = Config(
        model="stub",
        endpoint="http://stub:8080",
        think=False,
        max_tokens=128,
        workspace=tmp_path,
        home=tmp_path / ".five",
        chat_db=tmp_path / ".five" / "chat.db",
        api_addr="127.0.0.1:5555",
        cors_origins="*",
    )
    with TestClient(create_app(cfg, Agent(cfg, DownMlx()))) as c:
        r = c.post("/api/v1/chat", json={"text": "hello"})
        assert r.status_code == 502
        assert c.get("/api/v1/chat").json()["messages"] == []
