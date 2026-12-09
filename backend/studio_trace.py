"""Persist the observable operations of a studio run, outside model transactions."""
import json
import os
import socket
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from .book import Problem
from .store import encode, new_id
from .vertex_errors import VertexBadRequest

_current = ContextVar("studio_trace", default=None)


def now():
    return datetime.now(timezone.utc).isoformat()


def preview(value):
    if isinstance(value, dict):
        return {k: preview(v) for k, v in list(value.items())[:16]}
    if isinstance(value, list):
        items = [preview(v) for v in value[:5]]
        return items if len(value) <= 5 else items + [f"… {len(value) - 5} more"]
    return value[:320] if isinstance(value, str) else value


@contextmanager
def record(store, run):
    token = _current.set((store, run, None))
    try:
        yield
    finally:
        _current.reset(token)


def finish_approved_review(db, run, event):
    """Publish the active Critic operation in the screenplay approval transaction."""
    context = _current.get()
    if context is not None and context[1] == run:
        db.execute("""UPDATE studio_events SET ended=?, status='completed', result=?
                      WHERE run=? AND id=? AND agent='Critic' AND name='review' AND ended IS NULL""",
                   (event["time"], encode(preview(event)), run, context[2]))


@contextmanager
def operation(agent, name, args):
    """Nested operations attach their actual input and output previews to the parent task."""
    context = _current.get()
    output = {}
    if context is None:
        yield output
        return
    store, run, parent = context
    key = new_id()
    def start(db):
        db.execute("INSERT INTO studio_events(id,run,parent,agent,name,started,args) VALUES(?,?,?,?,?,?,?)",
                   (key, run, parent, agent, name, now(), encode(preview(args))))
    store.update(start, run=run)
    token = _current.set((store, run, key))
    status = "completed"
    provider_error = None
    try:
        yield output
    except Exception as exc:
        status = "failed"
        output["error"] = str(exc) if isinstance(exc, (Problem, ValueError)) else type(exc).__name__
        if isinstance(exc, VertexBadRequest):
            provider_error = exc.diagnostic
        raise
    finally:
        _current.reset(token)
        def finish(db):
            result = preview(output)
            if provider_error is not None:
                result["vertex_error"] = provider_error
            db.execute("UPDATE studio_events SET ended=?,status=?,result=? WHERE id=? AND ended IS NULL",
                       (now(), status, encode(result), key))
        store.update(finish, run=run)


def events(db, run):
    rows = db.execute("SELECT * FROM studio_events WHERE run=? ORDER BY rowid", (run,))
    return [{**dict(r), "args": json.loads(r["args"]), "result": json.loads(r["result"])} for r in rows]


def start_production(store, project, version, number, profile):
    run = store.run_id(project)

    def start(db):
        approved = store.version(db, project, version)
        if number < 1 or number > len(approved["season"]["episodes"]):
            raise Problem("Episode not found in this version.", 404)
        db.execute("INSERT INTO video_runs(id,project,version,episode,profile,started,host,pid) VALUES(?,?,?,?,?,?,?,?)",
                   (run, project, version, number, encode(profile.model_dump()), now(), socket.gethostname(), os.getpid()))
    store.update(start, project=project)
    return run


def video_state(store, run, *, include_result=False):
    with store.session(run=run) as db:
        row = db.execute("SELECT id,project,version,episode,profile,started,ended,status,error,host,pid FROM video_runs WHERE id=?", (run,)).fetchone()
        if row is None:
            raise Problem("Video prompt run not found.", 404)
        state = dict(row)
        if state["status"] == "running" and state["host"] == socket.gethostname():
            try:
                os.kill(state["pid"], 0)
            except ProcessLookupError:
                state.update(status="interrupted", error="Worker stopped. Generate again to reuse completed scenes.")
            except PermissionError:
                pass
        del state["host"], state["pid"]
        state["profile"] = json.loads(state["profile"])
        if include_result:
            if state["status"] != "done":
                raise Problem("Video prompts are not complete.", 409)
            return json.loads(db.execute("SELECT result FROM video_runs WHERE id=?", (run,)).fetchone()[0])
        return {**state, "operations": events(db, run)}


def run_production(store, run, project, version, number, profile, model):
    from .production import build_episode
    pack, error = None, None
    try:
        with record(store, run):
            pack = build_episode(store, project, version, number, profile, model)
    except Exception as exc:
        error = str(exc) if isinstance(exc, Problem) else type(exc).__name__
    def finish(db):
        db.execute("UPDATE video_runs SET status=?,ended=?,error=?,result=? WHERE id=?",
                   ("failed" if error else "done", now(), error, encode(pack) if pack else None, run))
    store.update(finish, run=run)
