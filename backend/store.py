import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .book import Problem


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def new_id():
    return uuid4().hex


def default_db_path():
    configured = os.getenv("NOVEL_TO_DRAMA_DB") or os.getenv("MAGI_DB")
    if configured:
        return Path(configured)
    current = Path(".novel-to-drama/local.sqlite")
    legacy = Path(".magi/local.sqlite")
    if legacy.is_file() and not current.exists():
        return legacy
    return current


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, book TEXT NOT NULL,
                    settings TEXT NOT NULL, head INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
                    state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS versions (
                    project TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL,
                    run TEXT NOT NULL UNIQUE REFERENCES runs(id), result TEXT NOT NULL,
                    PRIMARY KEY(project, version));
                CREATE TABLE IF NOT EXISTS studio_events (
                    id TEXT PRIMARY KEY, run TEXT NOT NULL, parent TEXT, agent TEXT, name TEXT,
                    started TEXT, ended TEXT, status TEXT DEFAULT 'running', args TEXT, result TEXT DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS studio_events_run ON studio_events(run);
                CREATE TABLE IF NOT EXISTS video_runs (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, version INTEGER NOT NULL, episode INTEGER NOT NULL,
                    profile TEXT, started TEXT, host TEXT, pid INTEGER, ended TEXT, error TEXT,
                    status TEXT DEFAULT 'running', result TEXT,
                    FOREIGN KEY(project, version) REFERENCES versions(project, version));
                CREATE TABLE IF NOT EXISTS production_stages (
                    project TEXT NOT NULL, version INTEGER NOT NULL, stage TEXT NOT NULL,
                    owner TEXT, claimed_at REAL, result TEXT,
                    PRIMARY KEY(project, version, stage),
                    FOREIGN KEY(project, version) REFERENCES versions(project, version));
            """)

    @contextmanager
    def session(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def project(db, project):
        row = db.execute("SELECT * FROM projects WHERE id=?", (project,)).fetchone()
        if row is None:
            raise Problem("Project not found.", 404)
        return {"id": project, "head": row["head"], "book": json.loads(row["book"]),
                "settings": json.loads(row["settings"])}

    @staticmethod
    def run(db, run_id):
        row = db.execute("SELECT state FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise Problem("Run not found.", 404)
        return json.loads(row["state"])

    @staticmethod
    def version(db, project, n):
        row = db.execute("SELECT result FROM versions WHERE project=? AND version=?", (project, n)).fetchone()
        if row is None:
            raise Problem("Approved version not found.", 404)
        return json.loads(row["result"])

    def add(self, book, settings):
        project = new_id()
        with self.session(write=True) as db:
            db.execute("INSERT INTO projects(id,book,settings) VALUES (?,?,?)",
                       (project, encode(book), encode(settings.model_dump())))
        return project

    def production_stage(self, project, version, stage, build):
        """Commit one reusable stage. No DB transaction stays open during Vertex calls."""
        key = (project, version, stage)
        owner = new_id()
        where = "project=? AND version=? AND stage=?"
        with self.session(write=True) as db:
            row = db.execute("SELECT * FROM production_stages WHERE " + where, key).fetchone()
            if row and row["result"] is not None:
                return json.loads(row["result"])
            now = time.time()
            if row and now - row["claimed_at"] < 1800:
                raise Problem("These prompts are being prepared. Retry after the active request finishes.", 409)
            db.execute("INSERT OR REPLACE INTO production_stages VALUES (?,?,?,?,?,NULL)", (*key, owner, now))
        try:
            value = build()
            with self.session(write=True) as db:
                changed = db.execute("UPDATE production_stages SET result=?,owner=NULL WHERE " + where +
                                     " AND owner=?", (encode(value), *key, owner))
                if not changed.rowcount:
                    raise Problem("Another request recovered this stage. Retry to use its result.", 409)
            return value
        except Exception:
            with self.session(write=True) as db:
                db.execute("DELETE FROM production_stages WHERE " + where + " AND owner=?", (*key, owner))
            raise
