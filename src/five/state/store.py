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

    def kv_delete_prefix(self, prefix: str) -> None:
        with self._write:
            self.conn.execute("DELETE FROM kv WHERE key LIKE ?", (prefix + "%",))
            self.conn.commit()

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



    # -- processes / goals / jobs / queued messages --

    def process_upsert(self, pid: str, definition: dict) -> None:
        import json as _json

        with self._write:
            self.conn.execute(
                "INSERT INTO processes (id, definition, state, next_at) VALUES (?, ?, 'stopped', ?)"
                " ON CONFLICT(id) DO UPDATE SET definition=excluded.definition",
                (pid, _json.dumps(definition), _now()),
            )
            self.conn.commit()

    def process_start(self, pid: str, next_at: str) -> None:
        with self._write:
            self.conn.execute("UPDATE processes SET state='running', next_at=? WHERE id=?", (next_at, pid))
            self.conn.commit()

    def process_finish(self, pid: str, ok: bool, next_at: str, failures: int = 0) -> None:
        """`failures` is the caller-computed streak (e.g. consecutive read-only
        pursue turns); it is stored as-is, not derived here."""
        with self._write:
            self.conn.execute(
                "UPDATE processes SET state=?, next_at=?, failures=? WHERE id=?",
                ("done" if ok else "failed", next_at, failures, pid),
            )
            self.conn.commit()

    def processes_due(self) -> list[dict]:
        import json as _json

        rows = self.conn.execute(
            "SELECT id, definition, state, next_at FROM processes WHERE state != 'stopped' AND next_at <= ?",
            (_now(),),
        ).fetchall()
        return [{"id": r[0], **_json.loads(r[1]), "state": r[2], "next_at": r[3]} for r in rows]

    def processes_list(self) -> list[dict]:
        import json as _json

        rows = self.conn.execute("SELECT id, definition, state, next_at, failures FROM processes").fetchall()
        return [{"id": r[0], **_json.loads(r[1]), "state": r[2], "next_at": r[3], "failures": r[4]} for r in rows]

    def process_set_stopped(self, pid: str) -> None:
        with self._write:
            self.conn.execute("UPDATE processes SET state='stopped' WHERE id=?", (pid,))
            self.conn.commit()

    def goal_create(self, gid: str, description: str, parent_id: str | None = None) -> dict:
        with self._write:
            # Idempotent: re-creating an existing goal is a no-op.
            self.conn.execute(
                "INSERT INTO goals (id, description, status, parent_id) VALUES (?, ?, 'active', ?)"
                " ON CONFLICT(id) DO NOTHING",
                (gid, description, parent_id),
            )
            self.conn.commit()
        return {"id": gid, "description": description, "status": "active"}

    def goals_list(self) -> list[dict]:
        rows = self.conn.execute("SELECT id, description, status, parent_id FROM goals ORDER BY rowid").fetchall()
        return [dict(r) for r in rows]

    def goal_set_status(self, gid: str, status: str) -> None:
        with self._write:
            self.conn.execute("UPDATE goals SET status=? WHERE id=?", (status, gid))
            self.conn.commit()

    # queued chat messages (the single conversation row)

    def queued_add(self, text: str) -> None:
        import json as _json

        with self._write:
            row = self.conn.execute("SELECT queued_messages FROM conversations WHERE id='chat'").fetchone()
            q = _json.loads(row[0]) if row else []
            q.append({"at": _now(), "text": text})
            self.conn.execute(
                "INSERT INTO conversations (id, queued_messages) VALUES ('chat', ?)"
                " ON CONFLICT(id) DO UPDATE SET queued_messages=excluded.queued_messages",
                (_json.dumps(q),),
            )
            self.conn.commit()

    def queued_take(self) -> list[dict]:
        import json as _json

        with self._write:
            row = self.conn.execute("SELECT queued_messages FROM conversations WHERE id='chat'").fetchone()
            q = _json.loads(row[0]) if row else []
            self.conn.execute("UPDATE conversations SET queued_messages='[]' WHERE id='chat'")
            self.conn.commit()
        return q

    def queued_count(self) -> int:
        import json as _json

        row = self.conn.execute("SELECT queued_messages FROM conversations WHERE id='chat'").fetchone()
        return len(_json.loads(row[0])) if row else 0


def _now() -> str:
    from .journal import utcnow

    return utcnow()

