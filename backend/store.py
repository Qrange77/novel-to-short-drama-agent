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


SCHEMA = """
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY, book TEXT NOT NULL,
        settings TEXT NOT NULL, head INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS project_owners (
        project TEXT PRIMARY KEY REFERENCES projects(id), owner TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS projects_by_owner ON project_owners(owner);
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
"""


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def session(self, write=False, *, project=None, run=None):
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

    def update(self, callback, *, project=None, run=None):
        with self.session(write=True, project=project, run=run) as db:
            return callback(db)

    def run_id(self, project):
        return new_id()

    def owns(self, owner, *, project=None, run=None, video_run=None):
        with self.session() as db:
            if run is not None:
                row = db.execute("SELECT project FROM runs WHERE id=?", (run,)).fetchone()
                project = row["project"] if row else None
            elif video_run is not None:
                row = db.execute("SELECT project FROM video_runs WHERE id=?", (video_run,)).fetchone()
                project = row["project"] if row else None
            return db.execute("SELECT 1 FROM project_owners WHERE project=? AND owner=?",
                              (project, owner)).fetchone() is not None

    def history(self, owner):
        with self.session() as db:
            return self.history_rows(db, owner)

    @staticmethod
    def history_rows(db, owner):
        return [dict(r) for r in db.execute("""
            SELECT r.id, r.project, json_extract(r.state,'$.started_at') AS started,
                   json_extract(r.state,'$.status') AS status,
                   coalesce(json_extract(v.result,'$.season.title'),json_extract(p.book,'$.filename')) AS title
            FROM runs r JOIN projects p ON p.id=r.project LEFT JOIN versions v ON v.run=r.id
            JOIN project_owners o ON o.project=p.id
            WHERE o.owner=? AND json_extract(r.state,'$.origin')='studio'
            ORDER BY r.rowid DESC""", (owner,))]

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

    def add(self, book, settings, *, owner=None):
        project = new_id()
        def insert(db):
            db.execute("INSERT INTO projects(id,book,settings) VALUES (?,?,?)",
                       (project, encode(book), encode(settings.model_dump())))
            if owner is not None:
                db.execute("INSERT INTO project_owners(project,owner) VALUES (?,?)", (project, owner))
        self.update(insert, project=project)
        return project

    def production_stage(self, project, version, stage, build):
        """Commit one reusable stage. No DB transaction stays open during Vertex calls."""
        key = (project, version, stage)
        owner = new_id()
        where = "project=? AND version=? AND stage=?"
        def claim(db):
            row = db.execute("SELECT * FROM production_stages WHERE " + where, key).fetchone()
            if row and row["result"] is not None:
                return json.loads(row["result"])
            now = time.time()
            if row and now - row["claimed_at"] < 1800:
                raise Problem("These prompts are being prepared. Retry after the active request finishes.", 409)
            db.execute("INSERT OR REPLACE INTO production_stages VALUES (?,?,?,?,?,NULL)", (*key, owner, now))
        cached = self.update(claim, project=project)
        if cached is not None:
            return cached
        try:
            value = build()
            def finish(db):
                changed = db.execute("UPDATE production_stages SET result=?,owner=NULL WHERE " + where +
                                     " AND owner=?", (encode(value), *key, owner))
                if not changed.rowcount:
                    raise Problem("Another request recovered this stage. Retry to use its result.", 409)
            self.update(finish, project=project)
            return value
        except Exception:
            self.update(lambda db: db.execute("DELETE FROM production_stages WHERE " + where + " AND owner=?",
                                              (*key, owner)), project=project)
            raise


def open_store(path=None):
    bucket = os.getenv("DRAMA_GCS_BUCKET")
    if bucket and path is None:
        from google.cloud import storage
        from .cloud_store import CloudStore
        return CloudStore(storage.Client().bucket(bucket))
    return Store(path)
