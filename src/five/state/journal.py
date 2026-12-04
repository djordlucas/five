"""The event journal: one append-only table in five.db. Everything that
happens is an event — turn boundaries, model calls (with usage), tool calls,
state changes — readable by the UI (`/api/v1/events?after=`) and later by the
model through tools.

`seq` is AUTOINCREMENT on purpose: the boot-time scrub deletes rows, and a
plain rowid would reuse seqs, silently skipping delivery to followers holding
a cursor. `last_seq()` is a high-water mark and never goes backwards; a reset
is a `reset` event, not a seq rollback.
"""

import json
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS session_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  agent_id TEXT NOT NULL,
  turn INTEGER NOT NULL,
  span_id TEXT NOT NULL,
  parent_span_id TEXT,
  type TEXT NOT NULL,
  ts TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  history TEXT NOT NULL DEFAULT '[]',
  scratchpad TEXT NOT NULL DEFAULT '[]',
  queued_messages TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  tool TEXT NOT NULL,
  source TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | refused
  requested_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT
);
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

# Boot-time retention: keep the last N turns per agent.
SCRUB_KEEP_TURNS = 200


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Journal:
    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db
        self._write = threading.Lock()
        with self._write:
            self._db.executescript(SCHEMA)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._scrub()
            self._db.commit()

    def append(self, agent_id: str, turn: int, span_id: str, type: str, payload: dict | None = None,
               parent_span_id: str | None = None, ts: str | None = None) -> int:
        """One event; returns its seq."""
        with self._write:
            cur = self._db.execute(
                "INSERT INTO session_events (agent_id, turn, span_id, parent_span_id, type, ts, payload)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (agent_id, turn, span_id, parent_span_id, type, ts or utcnow(), json.dumps(payload or {})),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def after(self, seq: int, limit: int = 500) -> list[dict]:
        rows = self._db.execute(
            "SELECT seq, agent_id, turn, span_id, parent_span_id, type, ts, payload FROM session_events"
            " WHERE seq > ? ORDER BY seq LIMIT ?",
            (seq, limit),
        ).fetchall()
        return [
            {"seq": r[0], "agent": r[1], "turn": r[2], "span": r[3], "parentSpan": r[4],
             "type": r[5], "at": r[6], **json.loads(r[7])}
            for r in rows
        ]

    def last_seq(self) -> int:
        row = self._db.execute(
            "SELECT COALESCE((SELECT MAX(seq) FROM session_events), 0)"
        ).fetchone()
        return int(row[0])

    def kv_set(self, key: str, value: str) -> None:
        with self._write:
            self._db.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            self._db.commit()

    def kv_get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def kv_list(self, prefix: str = "") -> dict[str, str]:
        rows = self._db.execute("SELECT key, value FROM kv WHERE key LIKE ?", (prefix + "%",)).fetchall()
        return {r[0]: r[1] for r in rows}

    def _scrub(self) -> None:
        self._db.execute(
            "DELETE FROM session_events WHERE turn < COALESCE((SELECT MAX(turn) FROM session_events), 0) - ?",
            (SCRUB_KEEP_TURNS,),
        )
