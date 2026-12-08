"""Public progress for browser-initiated screenplay runs."""
import logging
import os
import socket
from datetime import datetime, timezone

from .book import Problem
from .generate import drive
from .model_calls import ChatModel
from .store import encode
from .studio_trace import events, record


def run_writer(harness, run_id, model):
    try:
        with record(harness.store, run_id):
            drive(harness, run_id, model if model is not None else ChatModel())
    except Exception as exc:
        if not isinstance(exc, Problem):
            logging.getLogger(__name__).exception("Screenplay run failed: %s", run_id)
        def fail(db):
            state = harness.store.run(db, run_id)
            if state["status"] != "done":
                state.update(status="failed", finished_at=datetime.now(timezone.utc).isoformat(),
                             error=str(exc) if isinstance(exc, Problem) else "The screenplay run failed.")
                db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run_id))
        harness.store.update(fail, run=run_id)


def retry_role(state):
    role = state["trace"][-1]["to"] if state["trace"] else "writing"
    if state["origin"] == "studio" and state["status"] == "failed" and role in ("writing", "reviewing"):
        return role


def resume(store, run_id):
    def restart(db):
        state = store.run(db, run_id)
        role = retry_role(state)
        if not role or store.project(db, state["project"])["head"] != state["base_version"]:
            raise Problem("This run cannot resume from its last action.", 409)
        if state["base_version"] == 0 and not state["instruction"].strip():
            # Older writers could add unsolicited rules to a first draft with no timed request.
            state["reveals"] = [r for r in state.get("reveals", []) if r["name"] in state.get("explicit_reveals", [])]
            if state.get("editorial_review"):
                state["editorial_review"]["reveal_checks"] = [
                    r for r in state["editorial_review"].get("reveal_checks", [])
                    if r["name"] in state.get("explicit_reveals", [])]
        state.update(status=role, worker={"host": socket.gethostname(), "pid": os.getpid()})
        state.pop("finished_at", None)
        state.pop("error", None)
        db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run_id))
    store.update(restart, run=run_id)


def describe(event):
    action = event["action"]
    args = event.get("arguments", {})
    details = []
    if action == "plan_season":
        label = "Planned the episode arc"
        details = event.get("goals", [])
    elif action in ("propose", "rewrite_scenes"):
        label = "Submitted a draft" if action == "propose" else "Rewrote scenes"
        details = event.get("scenes", []) + event.get("checks", [])
        checks = event.get("editorial_checks")
        if checks:
            details.append(f"Checked {checks['scenes']} scenes and {checks['bridges']} episode transitions.")
    elif action == "review":
        label = "Approved screenplay" if event.get("decision") == "accept" else "Requested revisions"
        details = [f"{f['scene']} · {f['problem']} Suggested change: {f['repair']}" for f in event.get("findings", [])]
        details.extend(event.get("audit_summaries", []))
    elif action == "read_source":
        label, details = "Read source passages", event.get("passages", [])
    elif action == "trace_prop":
        label = "Checked prop continuity"
        details = [event.get("prop", ""), f"{len(event.get('conflicts', []))} conflicts found."]
    else:
        label = {"review_dialogue": "Checked dialogue", "stage_scene": "Rehearsed scene blocking",
                 "estimate_scene_time": "Estimated scene timing", "check_episode_bridge": "Checked episode transition"}.get(action, action)
        details = [str(args[k]) for k in ("scene_id", "scene") if k in args]
        if "after_episode" in args:
            details.append(f"After episode {args['after_episode']}")
    return {"turn": event["turn"], "role": event["from"], "time": event["time"], "label": label,
            "details": [d for d in details if d]}


def progress(store, run_id):
    with store.session(run=run_id) as db:
        state = store.run(db, run_id)
        worker = state.get("worker", {})
        if state["status"] in ("writing", "reviewing") and worker.get("host") == socket.gethostname():
            try:
                os.kill(worker["pid"], 0)
            except ProcessLookupError:
                state.update(status="interrupted", error="The worker stopped. Start a new adaptation to retry.")
            except PermissionError:
                pass
        actual = None
        if state["status"] == "done" and state.get("runtime_estimate"):
            season = store.version(db, state["project"], state["version"])["season"]
            actual = sum(s["seconds"] for e in season["episodes"] for s in e["scenes"])
        # The document metadata was captured once when this upload was parsed.
        return {"id": run_id, "project": state["project"], "status": state["status"],
                "version": state["version"], "source": state.get("source_info"), "can_retry": bool(retry_role(state)),
                "started_at": state.get("started_at"), "finished_at": state.get("finished_at"), "error": state.get("error"),
                "operations": events(db, run_id), "runtime_estimate": state.get("runtime_estimate"), "actual_seconds": actual,
                "events": [describe(event) for event in state["trace"]]}
