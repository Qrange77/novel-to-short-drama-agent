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


# Longer than four 40s provider attempts and their backoff. Inactivity makes
# recovery available to the user; polling never launches another worker.
STALL_SECONDS = 300


def run_writer(harness, run_id, model):
    try:
        with record(harness.store, run_id):
            drive(harness, run_id, model if model is not None else ChatModel())
    except Exception as exc:
        logger = logging.getLogger(__name__)
        if isinstance(exc, Problem):
            logger.warning("Screenplay run %s failed (%s): %s", run_id, exc.status, str(exc)[:450])
        else:
            logger.exception("Screenplay run failed: %s", run_id)
        def fail(db):
            state = harness.store.run(db, run_id)
            if state["status"] != "done" and not state.get("continued_as"):
                state.update(status="failed", finished_at=datetime.now(timezone.utc).isoformat(),
                             error=str(exc) if isinstance(exc, Problem) else "The screenplay run failed.")
                db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run_id))
        harness.store.update(fail, run=run_id)


def retry_role(state):
    role = state["trace"][-1]["to"] if state["trace"] else "writing"
    if state["origin"] == "studio" and not state.get("continued_as") and state["status"] == "failed" and role in ("writing", "reviewing"):
        return role


def stalled_since(db, state):
    if state["origin"] != "studio" or state["status"] not in ("writing", "reviewing"):
        return None
    worker = state.get("worker", {})
    if not os.getenv("K_SERVICE") and worker.get("host") == socket.gethostname():
        try:
            os.kill(worker["pid"], 0)
        except ProcessLookupError:
            return state["started_at"]
        except PermissionError:
            pass
    last_event = db.execute("SELECT MAX(COALESCE(ended,started)) FROM studio_events WHERE run=?",
                            (state["id"],)).fetchone()[0]
    last = max(filter(None, (last_event, state.get("started_at"), state.get("worker", {}).get("resumed_at"),
                             state["trace"][-1]["time"] if state["trace"] else None)), default=None)
    if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() >= STALL_SECONDS:
        return last
    return None


def resume(store, run_id):
    def restart(db):
        state = store.run(db, run_id)
        role = retry_role(state)
        if not role and stalled_since(db, state):
            role = state["status"]
        if not role or store.project(db, state["project"])["head"] != state["base_version"]:
            raise Problem("This run cannot resume from its last action.", 409)
        if state["base_version"] == 0 and not state["instruction"].strip():
            # Older writers could add unsolicited rules to a first draft with no timed request.
            state["reveals"] = [r for r in state.get("reveals", []) if r["name"] in state.get("explicit_reveals", [])]
            if state.get("editorial_review"):
                state["editorial_review"]["reveal_checks"] = [
                    r for r in state["editorial_review"].get("reveal_checks", [])
                    if r["name"] in state.get("explicit_reveals", [])]
        now = datetime.now(timezone.utc).isoformat()
        target = run_id
        if state["status"] in ("writing", "reviewing"):
            # A slow worker may still wake up, including workers from older
            # deployments. Give the continuation its own ID and retire the old
            # one in the same transaction that copies its last committed turn.
            target = store.run_id(state["project"])
            retired = {**state, "status": "interrupted", "continued_as": target, "finished_at": now,
                       "error": "Resumed in a new run from this checkpoint."}
            db.execute("UPDATE runs SET state=? WHERE id=?", (encode(retired), run_id))
            state.update(id=target, continued_from=run_id)
        db.execute("UPDATE studio_events SET ended=?,status='interrupted' WHERE run=? AND ended IS NULL",
                   (now, run_id))
        state.update(status=role, worker={"host": socket.gethostname(), "pid": os.getpid(), "resumed_at": now})
        state.pop("finished_at", None)
        state.pop("error", None)
        if target == run_id:
            db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), target))
        else:
            db.execute("INSERT INTO runs VALUES(?,?,?)", (target, state["project"], encode(state)))
        return target
    return store.update(restart, run=run_id)


def describe(event):
    action = event["action"]
    args = event.get("arguments", {})
    details = []
    if action == "plan_season":
        label = "Planned the episode arc"
        details = event.get("goals", [])
    elif action in ("propose", "rewrite_scenes", "patch_scenes"):
        label = {"propose": "Submitted a draft", "rewrite_scenes": "Rewrote scenes", "patch_scenes": "Edited beats or timing"}[action]
        details = event.get("scenes", []) + event.get("checks", [])
        checks = event.get("editorial_checks")
        if checks:
            details.append(f"Checked {checks['scenes']} scenes and {checks['bridges']} episode transitions.")
    elif action == "repair_choice_beats":
        label = "Checked planned choices"
        details = [f"{item['scene']} · beat {item['beat']}" for item in event["choices"]]
        if event.get("reason"):
            details.append(event["reason"])
    elif action == "review":
        label = "Approved screenplay" if event.get("decision") == "accept" else "Requested revisions"
        details = [f"{f['scene']} · {f['problem']} Suggested change: {f['repair']}" for f in event.get("findings", [])]
        details.extend(event.get("audit_summaries", []))
        if timing := event.get("runtime_revision"):
            details.insert(0, f"Requested {timing['direction']}: {timing['base_seconds']}s → {timing['candidate_seconds']}s.")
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
            **({"decision": event["decision"]} if action == "review" else {}),
            "details": [d for d in details if d]}


def progress(store, run_id):
    with store.session(run=run_id) as db:
        state = store.run(db, run_id)
        stale = stalled_since(db, state)
        may_resume = retry_role(state) or stale
        if may_resume:
            may_resume = store.project(db, state["project"])["head"] == state["base_version"]
        actual = None
        source = state.get("source_info")
        started = state.get("started_at")
        if state["origin"] == "reference_replay" and not source:
            project = store.project(db, state["project"])
            source = {"filename": project["book"]["filename"], "passages": len(project["book"]["passages"]),
                      "episodes": project["settings"]["episodes"]}
            started = state["trace"][0]["time"] if state["trace"] else None
        if state["status"] == "done" and state.get("runtime_estimate"):
            season = store.version(db, state["project"], state["version"])["season"]
            actual = sum(s["seconds"] for e in season["episodes"] for s in e["scenes"])
        # The document metadata was captured once when this upload was parsed.
        return {"id": run_id, "project": state["project"], "status": state["status"],
                "version": state["version"], "source": source, "origin": state["origin"], "can_retry": bool(may_resume),
                "stalled_since": stale, "continued_as": state.get("continued_as"),
                "started_at": started, "finished_at": state.get("finished_at"), "error": state.get("error"),
                "operations": events(db, run_id), "runtime_estimate": state.get("runtime_estimate"), "actual_seconds": actual,
                "events": [describe(event) for event in state["trace"]]}
