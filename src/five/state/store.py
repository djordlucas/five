"""The state store: mutable state in its own database, `<workspace>/.five/state.db`,
separate from the append-only journal (`journal.db`). Chat messages, kv
(memories/self-model), approvals, and the future conversations/processes/
goals/jobs tables live here. WAL mode, busy_timeout for concurrent writers.
"""

import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  thinking TEXT,
  duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  tool TEXT NOT NULL,
  source TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  requested_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  history TEXT NOT NULL DEFAULT '[]',
  scratchpad TEXT NOT NULL DEFAULT '[]',
  queued_messages TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS processes (
  id TEXT PRIMARY KEY,
  definition TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'stopped',
  cursor TEXT,
  next_at TEXT,
  failures INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS goals (
  id TEXT PRIMARY KEY,
  description TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  parent_id TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
  handle TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued',
  progress TEXT,
  output TEXT,
  spill_path TEXT,
  cursor TEXT,
  next_at TEXT
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._write = threading.Lock()
        with self._write:
            self.conn.executescript(SCHEMA)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.commit()

    # -- kv (memories, self-model keys) --

    def kv_set(self, key: str, value: str) -> None:
        with self._write:
            self.conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.conn.commit()

    def kv_get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def kv_list(self, prefix: str = "") -> dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM kv WHERE key LIKE ?", (prefix + "%",)).fetchall()
        return {r[0]: r[1] for r in rows}

    # -- approvals --

    def approvals_create(self, approval_id: str, tool: str, source: str, manifest: dict) -> None:
        import json as _json

        with self._write:
            self.conn.execute(
                "INSERT INTO approvals (id, tool, source, status, requested_at) VALUES (?, ?, ?, 'pending', ?)",
                (approval_id, tool, _json.dumps({"source": source, "manifest": manifest}), _now()),
            )
            self.conn.commit()

    def approvals_get(self, approval_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return dict(row) if row else None

    def approvals_list(self, status: str = "pending") -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, tool, status, requested_at, decided_at, decided_by FROM approvals WHERE status = ? ORDER BY requested_at",
            (status,),
        ).fetchall()
        return [dict(r) for r in rows]

    def approvals_decide(self, approval_id: str, decision: str, by: str, at: str) -> None:
        with self._write:
            self.conn.execute(
                "UPDATE approvals SET status = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = 'pending'",
                (decision, at, by, approval_id),
            )
            self.conn.commit()


def _now() -> str:
    from .journal import utcnow

    return utcnow()
