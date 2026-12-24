"""SQLite-Speicher der Web-App: Projekte, Clips, Versionen und Aufträge.

Nur Standardbibliothek. Eine Verbindung pro Aufruf (SQLite im WAL-Modus), damit Server-Threads
und der Auftrags-Worker sich nicht in die Quere kommen.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  format TEXT NOT NULL DEFAULT 'long',
  wishes TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  original_name TEXT NOT NULL,
  size INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  duration REAL NOT NULL DEFAULT 0,
  width INTEGER NOT NULL DEFAULT 0,
  height INTEGER NOT NULL DEFAULT 0,
  recorded_at TEXT NOT NULL,
  time_source TEXT NOT NULL,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  number INTEGER NOT NULL,
  video TEXT,
  regie TEXT,
  transcript TEXT,
  antwort TEXT NOT NULL DEFAULT '',
  fragen TEXT NOT NULL DEFAULT '[]',
  feedback TEXT NOT NULL DEFAULT '',
  duration REAL NOT NULL DEFAULT 0,
  created TEXT NOT NULL,
  UNIQUE(project_id, number)
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  params TEXT NOT NULL DEFAULT '{}',
  step TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  version INTEGER,
  created TEXT NOT NULL,
  started TEXT,
  finished TEXT
);
CREATE TABLE IF NOT EXISTS shorts (
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  batch INTEGER NOT NULL,
  antwort TEXT NOT NULL DEFAULT '',
  wishes TEXT NOT NULL DEFAULT '',
  items TEXT NOT NULL DEFAULT '[]',
  created TEXT NOT NULL,
  PRIMARY KEY (project_id, batch)
);
CREATE INDEX IF NOT EXISTS idx_clips_project ON clips(project_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = data_dir / "rashid.db"
        with self.conn() as c:
            c.executescript(SCHEMA)
            # Aufträge, die beim letzten Beenden noch liefen, sind abgebrochen
            c.execute("UPDATE jobs SET status='failed', error='Unterbrochen (App wurde neu gestartet)', "
                      "finished=? WHERE status='running'", (now(),))

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.db_path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # -- Pfade ---------------------------------------------------------------
    def project_dir(self, pid: str) -> Path:
        return self.data_dir / "projects" / pid

    # -- Projekte --------------------------------------------------------------
    def create_project(self, name: str, wishes: str = "", fmt: str = "long") -> dict:
        pid = new_id()
        ts = now()
        with self.conn() as c:
            c.execute("INSERT INTO projects VALUES (?,?,?,?,?,?)", (pid, name.strip() or "Neues Video", fmt,
                                                                    wishes, ts, ts))
        for sub in ("clips", "output", "thumbs"):
            (self.project_dir(pid) / sub).mkdir(parents=True, exist_ok=True)
        return self.project(pid)

    def projects(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("""
              SELECT p.*, (SELECT COUNT(*) FROM clips WHERE project_id=p.id) AS clip_count,
                     (SELECT COALESCE(SUM(duration),0) FROM clips WHERE project_id=p.id) AS raw_duration,
                     (SELECT MAX(number) FROM versions WHERE project_id=p.id) AS last_version,
                     (SELECT status FROM jobs WHERE project_id=p.id ORDER BY created DESC LIMIT 1) AS job_status
              FROM projects p ORDER BY p.updated DESC""").fetchall()
        return [dict(r) for r in rows]

    def project(self, pid: str) -> dict:
        with self.conn() as c:
            row = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise KeyError(pid)
        return dict(row)

    def update_project(self, pid: str, **fields: Any) -> dict:
        allowed = {k: v for k, v in fields.items() if k in ("name", "wishes", "format") and v is not None}
        with self.conn() as c:
            for k, v in allowed.items():
                c.execute(f"UPDATE projects SET {k}=? WHERE id=?", (v, pid))
            c.execute("UPDATE projects SET updated=? WHERE id=?", (now(), pid))
        return self.project(pid)

    def delete_project(self, pid: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM projects WHERE id=?", (pid,))

    def touch(self, pid: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE projects SET updated=? WHERE id=?", (now(), pid))

    # -- Clips ---------------------------------------------------------------
    def add_clip(self, pid: str, **clip: Any) -> dict:
        cid = new_id()
        with self.conn() as c:
            c.execute("""INSERT INTO clips (id, project_id, filename, original_name, size, fingerprint, duration,
                         width, height, recorded_at, time_source, created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (cid, pid, clip["filename"], clip["original_name"], clip["size"], clip["fingerprint"],
                       clip.get("duration", 0), clip.get("width", 0), clip.get("height", 0),
                       clip["recorded_at"], clip["time_source"], now()))
        self.touch(pid)
        return self.clip(cid)

    def clip(self, cid: str) -> dict:
        with self.conn() as c:
            row = c.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
        if row is None:
            raise KeyError(cid)
        return dict(row)

    def clips(self, pid: str) -> list[dict]:
        """Clips in Aufnahme-Reihenfolge (nie in Upload-Reihenfolge)."""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM clips WHERE project_id=? ORDER BY recorded_at, original_name",
                             (pid,)).fetchall()
        return [dict(r) for r in rows]

    def find_duplicate(self, pid: str, fingerprint: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM clips WHERE project_id=? AND fingerprint=?", (pid, fingerprint)).fetchone()
        return dict(row) if row else None

    def delete_clip(self, cid: str) -> dict:
        clip = self.clip(cid)
        with self.conn() as c:
            c.execute("DELETE FROM clips WHERE id=?", (cid,))
        self.touch(clip["project_id"])
        return clip

    # -- Versionen ---------------------------------------------------------------
    def next_version(self, pid: str) -> int:
        with self.conn() as c:
            row = c.execute("SELECT MAX(number) AS n FROM versions WHERE project_id=?", (pid,)).fetchone()
            # Auch reservierte Nummern laufender Aufträge berücksichtigen
            job = c.execute("SELECT MAX(version) AS n FROM jobs WHERE project_id=? AND status IN ('queued','running')",
                            (pid,)).fetchone()
        return max(row["n"] or 0, job["n"] or 0) + 1

    def add_version(self, pid: str, number: int, **fields: Any) -> dict:
        with self.conn() as c:
            c.execute("""INSERT OR REPLACE INTO versions (id, project_id, number, video, regie, transcript, antwort,
                         fragen, duration, created) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                      (new_id(), pid, number, fields.get("video"), fields.get("regie"), fields.get("transcript"),
                       fields.get("antwort", ""), json.dumps(fields.get("fragen", []), ensure_ascii=False),
                       fields.get("duration", 0), now()))
        self.touch(pid)
        return self.version(pid, number)

    def version(self, pid: str, number: int) -> dict:
        with self.conn() as c:
            row = c.execute("SELECT * FROM versions WHERE project_id=? AND number=?", (pid, number)).fetchone()
        if row is None:
            raise KeyError(f"{pid} v{number}")
        out = dict(row)
        out["fragen"] = json.loads(out["fragen"] or "[]")
        return out

    def versions(self, pid: str) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT number FROM versions WHERE project_id=? ORDER BY number DESC", (pid,)).fetchall()
        return [self.version(pid, r["number"]) for r in rows]

    def set_feedback(self, pid: str, number: int, feedback: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE versions SET feedback=? WHERE project_id=? AND number=?", (feedback, pid, number))

    def feedback_history(self, pid: str) -> list[str]:
        with self.conn() as c:
            rows = c.execute("SELECT number, feedback FROM versions WHERE project_id=? AND feedback!='' "
                             "ORDER BY number", (pid,)).fetchall()
        return [f"v{r['number']}: {r['feedback']}" for r in rows]

    # -- Shorts ---------------------------------------------------------------
    def next_shorts_batch(self, pid: str) -> int:
        with self.conn() as c:
            row = c.execute("SELECT MAX(batch) AS n FROM shorts WHERE project_id=?", (pid,)).fetchone()
        return (row["n"] or 0) + 1

    def add_shorts(self, pid: str, batch: int, items: list[dict], antwort: str = "", wishes: str = "") -> None:
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO shorts (project_id, batch, antwort, wishes, items, created) "
                      "VALUES (?,?,?,?,?,?)", (pid, batch, antwort, wishes, json.dumps(items, ensure_ascii=False), now()))
        self.touch(pid)

    def shorts(self, pid: str) -> list[dict]:
        """Alle Shorts-Runden, neueste zuerst."""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM shorts WHERE project_id=? ORDER BY batch DESC", (pid,)).fetchall()
        return [{**dict(r), "items": json.loads(r["items"])} for r in rows]

    # -- Aufträge ---------------------------------------------------------------
    def add_job(self, pid: str | None, kind: str, params: dict, version: int | None = None) -> dict:
        jid = new_id()
        with self.conn() as c:
            c.execute("INSERT INTO jobs (id, project_id, kind, status, params, version, created) "
                      "VALUES (?,?,?,?,?,?,?)", (jid, pid, kind, "queued", json.dumps(params, ensure_ascii=False),
                                                 version, now()))
        return self.job(jid)

    def job(self, jid: str) -> dict:
        with self.conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if row is None:
            raise KeyError(jid)
        out = dict(row)
        out["params"] = json.loads(out["params"] or "{}")
        return out

    def jobs(self, pid: str | None = None, limit: int = 20) -> list[dict]:
        q, args = "SELECT id FROM jobs", []
        if pid:
            q += " WHERE project_id=?"
            args.append(pid)
        q += " ORDER BY created DESC LIMIT ?"
        args.append(limit)
        with self.conn() as c:
            ids = [r["id"] for r in c.execute(q, args).fetchall()]
        return [self.job(i) for i in ids]

    def next_queued_job(self) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
        return self.job(row["id"]) if row else None

    def update_job(self, jid: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("status", "step", "error", "started", "finished", "version")}
        with self.conn() as c:
            for k, v in allowed.items():
                c.execute(f"UPDATE jobs SET {k}=? WHERE id=?", (v, jid))

    def active_job(self, pid: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') "
                            "ORDER BY created LIMIT 1", (pid,)).fetchone()
        return self.job(row["id"]) if row else None
