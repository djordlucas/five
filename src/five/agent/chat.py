"""Five: one agent, one conversation with the person. The conversation lives in
<workspace>/.five/chat.db, so it survives restarts; one turn at a time."""

import asyncio
import sqlite3
import threading
from datetime import datetime, timezone

from ..config import Config
from ..llm.client import Completion, Llm, Message
from ..state.journal import Journal, utcnow as journal_now
from ..llm.queue import CallQueue
from .loop import AgentLoop

SYSTEM = (
    "You are Five, an agent in a workspace on someone's machine. "
    "Answer plainly and briefly; markdown is fine."
)

# The longest message the person can send: it goes into a prompt.
MAX_MESSAGE_CHARS = 4000


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ChatMessage:
    """One message of the conversation, as the API serves it."""

    def __init__(
        self,
        id: int,
        at: str,
        role: str,
        content: str,
        thinking: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        self.id = id
        self.at = at
        self.role = role  # "user" | "assistant"
        self.content = content
        self.thinking = thinking
        self.duration_ms = duration_ms

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "at": self.at,
            "role": self.role,
            "content": self.content,
            **({"thinking": self.thinking} if self.thinking is not None else {}),
            **({"durationMs": self.duration_ms} if self.duration_ms is not None else {}),
        }


class Agent:
    """The single agent: appends to the conversation and calls the model."""

    def __init__(self, cfg: Config, llm: Llm | None = None, queue: CallQueue | None = None,
                 journal: Journal | None = None, loop: AgentLoop | None = None, system: str = SYSTEM) -> None:
        self.cfg = cfg
        self.system = system
        self.llm = llm or Llm(cfg)
        self.queue = queue
        self.journal = journal
        self.loop = loop
        self._turn_no = 0
        cfg.home.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(cfg.db, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS messages ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " at TEXT NOT NULL,"
            " role TEXT NOT NULL,"
            " content TEXT NOT NULL,"
            " thinking TEXT,"
            " duration_ms INTEGER)"
        )
        self._db.commit()
        self._write = threading.Lock()
        self._turn = asyncio.Lock()
        self.busy = False

    def history(self) -> list[ChatMessage]:
        rows = self._db.execute("SELECT * FROM messages ORDER BY id").fetchall()
        return [ChatMessage(**dict(r)) for r in rows]

    def reset(self) -> None:
        with self._write:
            self._db.execute("DELETE FROM messages")
            self._db.commit()

    def say(self, text: str) -> ChatMessage:
        """One turn: the person's message in, the model's reply in, both saved."""
        text = text.strip()
        if not text:
            raise ValueError("text must be a non-empty string")
        if len(text) > MAX_MESSAGE_CHARS:
            raise ValueError(f"a message is at most {MAX_MESSAGE_CHARS} characters")
        with self._write:
            cur = self._db.execute(
                "INSERT INTO messages (at, role, content) VALUES (?, 'user', ?)", (utcnow(), text)
            )
            self._db.commit()
            messages = [
                Message(role="system", content=self.system),
                *(Message(role=m.role, content=m.content) for m in self.history()),
            ]
        try:
            reply = self.llm.complete(messages)
        except Exception:
            # The model did not answer: the message is not part of the conversation.
            with self._write:
                self._db.execute("DELETE FROM messages WHERE id = ?", (cur.lastrowid,))
                self._db.commit()
            raise
        return self._save_reply(reply)

    async def say_async(self, text: str) -> ChatMessage:
        """One turn, serialized, through the call queue (chat first):
        the API marks five busy while it runs."""
        async with self._turn:
            self.busy = True
            try:
                text = text.strip()
                if not text:
                    raise ValueError("text must be a non-empty string")
                if len(text) > MAX_MESSAGE_CHARS:
                    raise ValueError(f"a message is at most {MAX_MESSAGE_CHARS} characters")
                with self._write:
                    cur = self._db.execute(
                        "INSERT INTO messages (at, role, content) VALUES (?, 'user', ?)", (utcnow(), text)
                    )
                    self._db.commit()
                    # The loop prepends the system prompt itself; the direct paths need it here.
                    history = [Message(role=m.role, content=m.content) for m in self.history()]
                    messages = history if self.loop is not None else [Message(role="system", content=self.system), *history]
                self._turn_no += 1
                turn = self._turn_no
                span = f"turn-{turn}"
                if self.journal:
                    self.journal.append("five", turn, span, "turn_start", {"text": text})
                try:
                    if self.loop is not None:
                        self.loop.run_id = f"turn-{turn}"
                        result = await self.loop.run(messages, self.system)
                        reply = Completion(content=result.answer, thinking=result.thinking,
                                           prompt_tokens=0, completion_tokens=0)
                    elif self.queue is not None:
                        reply = await self.queue.submit(
                            f"turn-{turn}", lambda: asyncio.to_thread(self.llm.complete, messages)
                        )
                    else:
                        reply = self.llm.complete(messages)
                    if self.journal:
                        self.journal.append("five", turn, f"{span}:llm", "llm_response",
                                            {"promptTokens": reply.prompt_tokens,
                                             "completionTokens": reply.completion_tokens,
                                             "durationMs": reply.duration_ms},
                                            parent_span_id=span)
                except Exception as err:
                    if self.journal:
                        self.journal.append("five", turn, span, "turn_end", {"reason": "failed", "error": str(err)})
                    # The model did not answer: the message is not part of the conversation.
                    with self._write:
                        self._db.execute("DELETE FROM messages WHERE id = ?", (cur.lastrowid,))
                        self._db.commit()
                    raise
                    # The model did not answer: the message is not part of the conversation.
                    with self._write:
                        self._db.execute("DELETE FROM messages WHERE id = ?", (cur.lastrowid,))
                        self._db.commit()
                    raise
                saved = self._save_reply(reply)
                if self.journal:
                    self.journal.append("five", turn, span, "turn_end",
                                        {"reason": "done", "replyId": saved.id})
                return saved
            finally:
                self.busy = False


    def _save_reply(self, reply: Completion) -> ChatMessage:
        with self._write:
            cur = self._db.execute(
                "INSERT INTO messages (at, role, content, thinking, duration_ms)"
                " VALUES (?, 'assistant', ?, ?, ?)",
                (utcnow(), reply.content, reply.thinking, reply.duration_ms),
            )
            self._db.commit()
            row = self._db.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        return ChatMessage(**dict(row))

