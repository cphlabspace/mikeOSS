"""Persistence for the web app: SQLite index + uploaded export files.

Layout of the data directory:

    planning.db              runs, settings, planner overrides, audit trail
    runs/<run_id>/input.txt  the uploaded NAV/BC export, byte-for-byte

Results are never stored: a run is (input file + frozen config), and the
engine is deterministic, so results are recomputed on demand and cached
in memory by the service layer.
"""

from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id           TEXT PRIMARY KEY,
    created_at   TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    filename     TEXT NOT NULL,
    label        TEXT NOT NULL DEFAULT '',
    config_json  TEXT NOT NULL,
    summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS overrides (
    item_no    TEXT PRIMARY KEY,
    rop        INTEGER NOT NULL,
    roq        INTEGER NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    user   TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.runs_dir = self.data_dir / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.data_dir / "planning.db",
                                   check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()
        # Bumped whenever an override changes, so cached rows can be dropped.
        self.overrides_version = 0

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- runs ----------------------------------------------------------------

    def new_run_id(self) -> str:
        return secrets.token_hex(6)

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def input_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "input.txt"

    def add_run(self, run_id: str, *, user: str, filename: str, label: str,
                config_json: str, summary: dict) -> dict:
        with self._lock:
            self._db.execute(
                "INSERT INTO runs (id, created_at, created_by, filename, "
                "label, config_json, summary_json) VALUES (?,?,?,?,?,?,?)",
                (run_id, now_iso(), user, filename, label, config_json,
                 json.dumps(summary)))
            self._db.commit()
        return self.get_run(run_id)

    @staticmethod
    def _run_row(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "created_at": row["created_at"],
            "created_by": row["created_by"], "filename": row["filename"],
            "label": row["label"],
            "config": json.loads(row["config_json"]),
            "summary": json.loads(row["summary_json"]),
        }

    def get_run(self, run_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._run_row(row) if row else None

    def list_runs(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [self._run_row(r) for r in rows]

    def delete_run(self, run_id: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            self._db.commit()
        if cur.rowcount:
            shutil.rmtree(self.run_dir(run_id), ignore_errors=True)
        return bool(cur.rowcount)

    # -- settings --------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute(
                "SELECT value_json FROM settings WHERE key = ?",
                (key,)).fetchone()
        return json.loads(row["value_json"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO settings (key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (key, json.dumps(value)))
            self._db.commit()

    # -- planner overrides -------------------------------------------------------

    def overrides(self) -> dict[str, dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM overrides").fetchall()
        return {r["item_no"]: dict(r) for r in rows}

    def set_override(self, item_no: str, rop: int, roq: int, note: str,
                     user: str) -> dict:
        with self._lock:
            self._db.execute(
                "INSERT INTO overrides (item_no, rop, roq, note, updated_by, "
                "updated_at) VALUES (?,?,?,?,?,?) ON CONFLICT(item_no) DO "
                "UPDATE SET rop = excluded.rop, roq = excluded.roq, "
                "note = excluded.note, updated_by = excluded.updated_by, "
                "updated_at = excluded.updated_at",
                (item_no, rop, roq, note, user, now_iso()))
            self._db.commit()
            self.overrides_version += 1
        return self.overrides()[item_no]

    def clear_override(self, item_no: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM overrides WHERE item_no = ?", (item_no,))
            self._db.commit()
            self.overrides_version += 1
        return bool(cur.rowcount)

    # -- audit trail ---------------------------------------------------------------

    def audit(self, user: str, action: str, detail: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO audit (at, user, action, detail) VALUES (?,?,?,?)",
                (now_iso(), user, action, detail))
            self._db.commit()

    def audit_log(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT at, user, action, detail FROM audit "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
