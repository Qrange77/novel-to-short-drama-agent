import json

import pytest
from fastapi.testclient import TestClient
from backend.api import create_app
from backend.activity import progress
from backend.harness import Harness
from test_production import ferry_model, publish_ferry

LIVE = {"Accept": "application/vnd.drama.run+json"}


@pytest.mark.parametrize("review_fault", ["", "missing_turn", "wrong_evidence", "repair_missing"])
def test_continuous_film_uses_source_estimate_and_independent_scene_lengths(tmp_path, review_fault, monkeypatch):
    text = "She folds the letter. As the train leaves she drops it in the box."
    line = "She drops the folded letter into the box."
    cite = {"scene": "E01-S02", "beat": 1, "quote": line}
    calls = []
    approval_snapshots = []
    original_step = Harness.step

    def observe_commit(harness, run_id, *args, **kwargs):
        result = original_step(harness, run_id, *args, **kwargs)
        if result["status"] == "done":
            # Poll before drive() leaves the Critic's operation context.
            approval_snapshots.append(progress(harness.store, run_id))
        return result

    monkeypatch.setattr(Harness, "step", observe_commit)

    def respond(packet):
        calls.append(packet["role"])
        if packet["role"] == "estimate_runtime":
            assert packet["source"][0]["text"] == text
            answer = {"sections": [{"event": "Send the letter", "sources": ["P001"], "spoken_words": 10,
                                     "action_seconds": 200, "pause_seconds": 5, "timing_basis": "Fold, wait, then send."}],
                      "uncertainty": "The wait can be shorter."}
            if review_fault == "repair_missing":
                answer["sections"][0].update(event="Fold the letter", action_seconds=100)
                answer["sections"].append({**answer["sections"][0], "event": "Mail the letter",
                                           "spoken_words": 0, "pause_seconds": 0})
        elif packet["role"] == "reviewing":
            if packet.get("review_repair") and review_fault == "repair_missing":
                assert packet["review_repair"] == {"field": "story_turns", "targets": [{"number": 2, "event": "Mail the letter"}]}
                return json.dumps({"action": "repair_review", "items": [
                    {"number": 2, "change": "She sends the letter.", "evidence": [{"scene": "E01-S02", "beat": 1}]}]})
            answer = {"action": "review", "decision": "accept", "rationale": "The handoff is visible.", "findings": [],
                      "story_turns": [{"section": 1, "change": "She mails the letter.", "evidence": [cite]}],
                      "audits": [{"category": c, "assessment": "Checked the source and the handoff.", "evidence": [cite]}
                                 for c in ("request", "continuity", "dialogue", "pacing")]}
            if review_fault == "missing_turn":
                answer["story_turns"] = []
            elif review_fault == "wrong_evidence":
                answer["story_turns"][0]["evidence"] = [{**cite, "quote": "She considers it."}]
            elif review_fault == "repair_missing":
                answer["story_turns"][0].update(change="She folds the letter.", evidence=[
                    {"scene": "E01-S01", "beat": 1, "quote": "She folds the letter."}])
        else:
            assert packet["runtime_estimate"]["seconds"] == 209 and packet["settings"]["seconds"] is None
            if packet["turn"] == 0:
                answer = {"action": "plan_season", "episodes": [{"number": 1, "goal": "Send the letter.",
                          "choice": "Let the letter go.", "consequence": "It is mailed.", "ending": "Train leaves.", "sources": ["P001"]}]}
            else:
                scenes = [{"id": f"E01-S0{i}", "setting": "EXT. STATION", "seconds": seconds, "sources": ["P001"],
                           "requires": [], "learns": [], "takeaway": "She commits.",
                           "beats": [{"kind": "action", "speaker": "", "text": action}]}
                          for i, seconds, action in [(1, 130, "She folds the letter."), (2, 100, line)]]
                answer = {"action": "propose", "season": {"title": "Letter", "characters": ["Lena"],
                          "facts": [{"id": "mail", "meaning": "The letter is sent.", "sources": ["P001"]}],
                          "opening_knowledge": [], "episodes": [{"number": 1, "title": "Letter", "conflict": "Send it?",
                          "ending": "She lets go.", "scenes": scenes}]}}
        return json.dumps(answer)

    with TestClient(create_app(tmp_path / "db", respond)) as client:
        run = client.post("/screenplay?format=film", content=text, headers={**LIVE, "Content-Type": "text/plain"}).json()
        state = client.get(f"/runs/{run['id']}/activity").json()
        if review_fault in ("missing_turn", "wrong_evidence"):
            assert state["status"] == "failed", state
            message = {"missing_turn": "story_turns", "wrong_evidence": "Evidence does not match"}[review_fault]
            assert message in state["error"]
            return
        assert state["status"] == "done", state
        committed, = approval_snapshots
        review = committed["operations"][-1]
        assert review["name"] == "review" and review["status"] == "completed"
        assert review["ended"] == committed["events"][-1]["time"]
        assert review["result"]["decision"] == "accept"
        assert state["operations"][-1] == review
        expected = ["estimate_runtime", "writing", "writing", "reviewing"]
        assert calls == (expected + ["reviewing"] if review_fault == "repair_missing" else expected)
        if review_fault == "repair_missing":
            turns = client.get(f"/projects/{run['project']}/versions/1").json()["review"]["story_turns"]
            assert [t["section"] for t in turns] == [1, 2] and turns[1]["evidence"] == [cite]
        assert state["runtime_estimate"]["seconds"] == 209 and state["actual_seconds"] == 230
        assert state["operations"][1]["parent"] == state["operations"][0]["id"]
        assert client.get(f"/projects/{run['project']}/versions/1/screenplay").text.startswith("Letter\n\nEXT.")
        assert client.get("/studio/history").json()[0]["id"] == run["id"]


def test_video_workflow_records_calls_and_cache_replay(tmp_path):
    with TestClient(create_app(tmp_path / "db", lambda packet: json.dumps(ferry_model(packet)))) as client:
        project = publish_ferry(client)
        endpoint = f"/projects/{project}/versions/1/episodes/1/video-prompts"
        def shoot():
            start = client.post(endpoint, json={}, headers=LIVE)
            assert start.status_code == 202
            route = "/video-runs/" + start.json()["id"]
            state = client.get(route).json()
            assert state["status"] == "done", state
            pack = client.get(route+"/result").json()["pack"]
            assert sum(len(scene["shots"]) for scene in pack["scenes"]) == 3
            return state["operations"]
        operations = shoot()
        assert {"visual_design","direct_scene","review_shots","validate_and_render_shots"} <= {op["name"] for op in operations}
        assert all(op["ended"] and op["status"] == "completed" for op in operations)
        assert all(op["parent"] for op in operations if op["name"] == "review_shots")
        assert all(op["result"]["source"] == "cached" for op in shoot())


def test_operation_cleanup_preserves_recorded_interruption(tmp_path):
    from backend.store import Store
    from backend.studio_trace import events, now, operation, record

    store = Store(tmp_path / "db")
    with record(store, "run"), operation("Critic", "review", {}):
        with store.session(write=True) as db:
            db.execute("UPDATE studio_events SET status='interrupted', ended=? WHERE run=?", (now(), "run"))
    with store.session() as db:
        review, = events(db, "run")
    assert review["status"] == "interrupted" and review["ended"]


def test_auto_film_coin_action_and_complete_spoken_line():
    from backend.shot_timing import edit_budgets, edit_windows

    line = "My hair grows so fast, Jim!"
    scene = {"id": "E01-S01", "seconds": 25, "beats": [
        {"kind": "action", "speaker": "", "text": "Della drops the penny on the counter."},
        {"kind": "sfx", "speaker": "", "text": "The penny clicks against the wood."},
        {"kind": "dialogue", "speaker": "Della", "text": line}]}
    assert edit_budgets([scene]) == [25]
    windows = edit_windows(scene)
    assert max(w["seconds"] for w in windows) <= 3.2
    contact, = [w for w in windows if w.get("sound_beat") == 2]
    assert contact["beat"] == 1 and 0 < contact["sound_start"] < contact["seconds"]
    assert [w["speech"] for w in windows if w["speech"]] == [line]
    assert abs(sum(w["seconds"] for w in windows) - 25) < .001
