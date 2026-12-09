import json
import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .coach import AppError, DEFAULT_ENDPOINT, DEFAULT_MODEL, LEVELS, LANGUAGES, clean_text, completion_url


def default_data_dir():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Keigo Coach JP"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Keigo Coach JP"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "keigo-coach-jp"


class Store:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "coach.sqlite3"
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        os.close(os.open(self.path, flags, 0o600))
        if os.name == "posix":
            os.chmod(directory, 0o700)
            os.chmod(self.path, 0o600)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(f"{self.path}{suffix}")
                if sidecar.exists():
                    os.chmod(sidecar, 0o600)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS models (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    endpoint TEXT NOT NULL, api_key TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS preferences (
                    id INTEGER PRIMARY KEY CHECK(id=1), ui TEXT NOT NULL DEFAULT 'en',
                    explanation TEXT NOT NULL DEFAULT 'en', level TEXT NOT NULL DEFAULT 'customer',
                    active_model INTEGER REFERENCES models(id) ON DELETE SET NULL
                );
                CREATE TABLE IF NOT EXISTS corrections (
                    id TEXT PRIMARY KEY, created TEXT NOT NULL, model TEXT NOT NULL, level TEXT NOT NULL,
                    subject TEXT NOT NULL, original TEXT NOT NULL, corrected TEXT NOT NULL,
                    changes TEXT NOT NULL, advice TEXT NOT NULL
                );
            """)
            # Seed only a fresh installation. Removing the last profile is persistent.
            if db.execute("INSERT OR IGNORE INTO preferences(id) VALUES (1)").rowcount:
                mid = db.execute("INSERT INTO models(name,endpoint) VALUES (?,?)",
                                 (DEFAULT_MODEL, DEFAULT_ENDPOINT)).lastrowid
                db.execute("UPDATE preferences SET active_model=?", (mid,))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def state(self):
        with self.connect() as db:
            prefs = db.execute("SELECT ui,explanation,level,active_model FROM preferences").fetchone()
            models = db.execute("SELECT id,name,endpoint,(api_key != '') AS has_key FROM models ORDER BY id")
            return {"preferences": dict(prefs), "models": [dict(m) for m in models]}

    def preferences(self, body):
        allowed = {"ui": LANGUAGES, "explanation": LANGUAGES, "level": LEVELS}
        with self.connect() as db:
            for field, value in body.items():
                if field == "active_model":
                    if type(value) is not int or not db.execute("SELECT 1 FROM models WHERE id=?", (value,)).fetchone():
                        raise AppError("no_model")
                elif field not in allowed or not isinstance(value, str) or value not in allowed[field]:
                    raise AppError("invalid_value")
                db.execute(f"UPDATE preferences SET {field}=? WHERE id=1", (value,))

    def model(self, mid):
        if type(mid) is not int:
            raise AppError("no_model")
        with self.connect() as db:
            row = db.execute("SELECT * FROM models WHERE id=?", (mid,)).fetchone()
            if not row:
                raise AppError("no_model", 404)
            return dict(row)

    def save_model(self, body, mid=None):
        name = clean_text(body.get("name"), 300, "invalid_model")
        endpoint = clean_text(body.get("endpoint"), 2048, "invalid_url")
        url = completion_url(endpoint)
        key = body.get("api_key")
        if key is not None:
            key = clean_text(key, 4096, "invalid_key", required=False)
            if any(not 33 <= ord(c) <= 126 for c in key):
                raise AppError("invalid_key")
        with self.connect() as db:
            if mid is None:
                mid = db.execute("INSERT INTO models(name,endpoint,api_key) VALUES (?,?,?)",
                                 (name, endpoint, key or "")).lastrowid
                db.execute("UPDATE preferences SET active_model=?", (mid,))
            else:
                # Retain an omitted key only for the same destination.
                db.execute("BEGIN IMMEDIATE")
                old = db.execute("SELECT endpoint,api_key FROM models WHERE id=?", (mid,)).fetchone()
                if old is None:
                    raise AppError("no_model", 404)
                if key is None:
                    key = old["api_key"] if completion_url(old["endpoint"]) == url else ""
                db.execute("UPDATE models SET name=?,endpoint=?,api_key=? WHERE id=?", (name, endpoint, key, mid))
        return mid

    def delete_model(self, mid):
        with self.connect() as db:
            if not db.execute("DELETE FROM models WHERE id=?", (mid,)).rowcount:
                raise AppError("no_model", 404)
            db.execute("UPDATE preferences SET active_model=(SELECT MIN(id) FROM models) WHERE active_model IS NULL")

    def save_correction(self, cid, model, level, subject, original, result):
        with self.connect() as db:
            db.execute("INSERT INTO corrections VALUES (?,?,?,?,?,?,?,?,?)",
                       (cid, datetime.now(timezone.utc).isoformat(), model, level, subject, original,
                        result["corrected"], json.dumps(result["changes"], ensure_ascii=False),
                        json.dumps(result["advice"], ensure_ascii=False)))

    def entry(self, cid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM corrections WHERE id=?", (cid,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        for key in ("changes", "advice"):
            item[key] = json.loads(item[key])
        return item

    def history(self, query, recent=False):
        with self.connect() as db:
            rows = db.execute("""
                SELECT id,created,model,level,subject,substr(original,1,140) AS preview
                FROM corrections WHERE instr(lower(subject || char(10) || original || char(10) || corrected),lower(?)) > 0
                ORDER BY created DESC, rowid DESC LIMIT ?
            """, (query, 3 if recent else -1))
            return [dict(r) for r in rows]

    def delete_entry(self, cid):
        with self.connect() as db:
            if not db.execute("DELETE FROM corrections WHERE id=?", (cid,)).rowcount:
                raise AppError("missing_entry", 404)
