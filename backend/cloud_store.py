"""Private GCS project snapshots for the course deployment.

Each object is one atomic project transaction. Only the short SQL callback is
retried on contention. Model calls happen outside these transactions.
"""
import gzip
import json
import re
import sqlite3
from contextlib import closing, contextmanager

from google.api_core.exceptions import NotFound, PreconditionFailed

from .book import Problem
from .store import SCHEMA, Store, new_id

PREFIX = "studio/v1/projects/"


class CloudStore(Store):
    def __init__(self, bucket):
        self.bucket = bucket

    def run_id(self, project):
        # A polling request carries only the run ID, possibly to a fresh instance.
        return project + "-" + new_id()

    def _key(self, project, run):
        if run is not None:
            if not re.fullmatch(r"[0-9a-f]{32}-[0-9a-f]{32}", run):
                raise Problem("Run not found.", 404)
            project = run.split("-", 1)[0]
        if not project or not re.fullmatch(r"[0-9a-f]{32}", project):
            raise Problem("Project not found.", 404)
        return PREFIX + project + ".sqlite.gz"

    @contextmanager
    def _snapshot(self, key):
        blob = self.bucket.blob(key)
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            try:
                data = blob.download_as_bytes()
            except NotFound:
                generation = 0
            else:
                generation = int(blob.generation)
                db.deserialize(gzip.decompress(data))
            db.executescript(SCHEMA)
            db.execute("PRAGMA foreign_keys = ON")
            yield db, generation

    @contextmanager
    def session(self, *, project=None, run=None):
        with self._snapshot(self._key(project, run)) as (db, _):
            db.execute("PRAGMA query_only = ON")
            yield db

    def update(self, callback, *, project=None, run=None):
        key = self._key(project, run)
        for _ in range(8):
            with self._snapshot(key) as (db, generation):
                result = callback(db)
                if not db.total_changes:
                    return result
                db.commit()
                blob = self.bucket.blob(key)
                # List history without fetching screenplay bodies. A project with
                # a long revision history falls back to querying its snapshot.
                ownership = db.execute("SELECT owner FROM project_owners").fetchone()
                metadata = {}
                if ownership:
                    owner = ownership["owner"]
                    metadata["owner"] = owner
                    history = json.dumps(self.history_rows(db, owner), separators=(",", ":"))
                    if len(history) <= 4000:
                        metadata["history"] = history
                blob.metadata = metadata
                try:
                    blob.upload_from_string(gzip.compress(db.serialize(), compresslevel=1),
                                            content_type="application/gzip",
                                            if_generation_match=generation)
                except PreconditionFailed:
                    continue
                return result
        raise Problem("This project was updated concurrently. Please retry.", 409)

    def owns(self, owner, *, project=None, run=None, video_run=None):
        key = self._key(project, run if run is not None else video_run)
        blob = self.bucket.get_blob(key)
        return blob is not None and (blob.metadata or {}).get("owner") == owner

    def history(self, owner):
        rows = []
        for blob in self.bucket.list_blobs(prefix=PREFIX):
            if not blob.name.endswith(".sqlite.gz") or (blob.metadata or {}).get("owner") != owner:
                continue
            history = (blob.metadata or {}).get("history")
            if history is None:
                with self._snapshot(blob.name) as (db, _):
                    rows.extend(self.history_rows(db, owner))
            else:
                rows.extend(json.loads(history))
        return sorted(rows, key=lambda row: row["started"] or "", reverse=True)
