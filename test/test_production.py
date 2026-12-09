import copy
import json

import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.book import Problem
from backend.demo import EXAMPLES, MAGI
from backend.production import Profile, ScenePlan, checked_shots, prompt_markdown
from backend.store import Store


def test_sample_process_matches_recordings_and_displayed_screenplay(tmp_path):
    from backend.generate import screenplay
    from scripts.build_magi_sample import sample_workflow

    recording = json.loads((MAGI / "demo/magi-performance.json").read_text())
    with TestClient(create_app(tmp_path / "sample.sqlite", lambda _: pytest.fail("Sample contacted the model"))) as client:
        workflow = client.get("/studio-assets/magi-workflow.json").json()
    assert workflow == sample_workflow()
    assert workflow["screenplay"] == screenplay(recording["season"])
    assert workflow["episodes"] == 3
    assert [step["title"] for step in workflow["editorial"]][-4:] == [
        "Critic · Requested revision", "Writer · Rewrote the scene", "Critic · Trace Della's hat", "Critic · Approved draft"]
    assert [item["title"] for item in workflow["shot_review"]] == [r["scene"] for r in recording["review_repairs"]]
    assert all(any(line.startswith("Final shot") for line in item["details"]) for item in workflow["shot_review"])


@pytest.mark.parametrize("target", ["generic", "minimax-h3"])
def test_sample_export_and_screen_contract(tmp_path, target):
    def unexpected_call(packet):
        pytest.fail("Recorded sample contacted the model")
    with TestClient(create_app(tmp_path / "test.sqlite", unexpected_call)) as client:
        assert "Open sample episode" in client.get("/").text
        assert client.get("/studio.js").status_code == 200
        response = client.get("/sample/video-prompts", params={"target": target, "aspect": "9:16"})
        assert response.status_code == 200
        assert client.get("/sample/video-prompts?target=typo").status_code == 422
        assert client.post("/projects/missing/versions/1/episodes/1/video-prompts", json={}).status_code == 404
    pack = response.json()["pack"]
    shots = [shot for scene in pack["scenes"] for shot in scene["shots"]]
    assert len(shots) == 30 and sum(s["seconds"] for s in shots) == pack["seconds"] == 60
    opening = pack["scenes"][0]
    assert pack["version"] == 1 and opening["seconds"] == 14
    assert "wedding portrait" in opening["shots"][0]["first_frame_prompt"].lower()
    assert [cue["text"] for shot in opening["shots"] for cue in shot["cues"] if cue["speaker"]] == [
        "One dollar, eighty-seven cents.", "Christmas tomorrow. Nothing for Jim."]
    assert all("9:16" in s["first_frame_prompt"] for s in shots)
    assert [s["id"] for s in shots] == list(dict.fromkeys(s["id"] for s in shots))
    assert all(s["video_prompt"] in response.json()["markdown"] for s in shots)
    choice, = [s for s in shots if "Cut it." in s["video_prompt"]]
    assert choice["cues"][0]["speaker"] == "Della"
    assert choice["cues"][0]["end"] <= choice["seconds"]
    assert all(s["performance"][-1]["until"] == s["seconds"] for s in shots)
    assert all("<Picture " not in s["standalone_prompt"] for s in shots)
    assert any(r["asset"] == "short" for r in shots[-1]["reference_plan"])
    if target == "minimax-h3":
        assert all(4 <= s["generation_seconds"] <= 15 for s in shots)
        assert "<d>[English] Cut it.</d>" in choice["video_prompt"]
        assert "<Picture 1>" in choice["video_prompt"]


def test_invalid_directions_rejected():
    ref = json.loads((MAGI / "evaluation" / "magi-production-ep01.json").read_text())
    approved = json.loads((MAGI / "outputs" / "season.json").read_text())
    scene = approved["season"]["episodes"][0]["scenes"][2]
    assets = {a["id"]: a for a in ref["assets"] if scene["id"] in a["scenes"]}
    speakers = {name: i for i, name in enumerate(approved["season"]["characters"], 1)}
    mutations = [
        (0, "seconds", 2, "total"),
        (0, "references", ["invented"], "asset"),
        (0, "references", ["della-long", "della-cropped"], "two visual states"),
        (0, "cues", [], "every approved"),
        (0, "opening", "Two ten-dollar bills lie open in her palm.", "too early"),
        (0, "cues", [{"beat": 2, "start": 1, "end": 1.3, "delivery": "Quietly."}], "too short"),
        (0, "cues", [{"beat": 2, "start": 1, "end": 4, "delivery": "Quietly.", "fragment": "Buy it?"}], "exactly"),
    ]
    for n, field, value, error in mutations:
        plan = copy.deepcopy(ref["scenes"][scene["id"]])
        plan["shots"][n][field] = value
        with pytest.raises(ValueError, match=error):
            checked_shots(ScenePlan.model_validate(plan), scene, assets, Profile(), speakers, 1, approved["reveals"])


def ferry_model(packet):
    role = packet["role"]
    if role == "visual_design":
        return {"assets": [{"id": "mira", "kind": "character", "subject": "Mira", "state": "At the quay",
                            "appearance": "Dark coat with wet cuffs.", "scenes": ["E01-S01", "E01-S02"]}]}
    if role == "review_shots":
        return {"repairs": [], "readings": [dict(shot=s["id"], evidence=s["performance"][0]["visible"])
                                           for s in packet["shots"]]}
    scene = packet["scene"]
    quay = scene["id"] == "E01-S01"
    actions = [("Mira waits at the quay, a ticket between her fingers.", "She tears the ticket and hurries to the gate.",
                "Half a ticket in each hand.")] if quay else [
        ("The two edges lie apart on the counter.", "Mira joins the halves and points to the stamp.",
         "The two purple arcs meet."), ("The stamp is aligned.", "The clerk traces the stamp and opens the gate.",
                                       "Mira steps aboard.")]
    shots = []
    for i, (opening, movement, ending) in enumerate(actions):
        cues = []
        if i == 0:
            cues = [{"beat": 1 if quay else 2, "start": 1, "end": 4, "delivery": "Brief and clear."}]
        duration = 10 if quay or i == 0 else 15
        beats = [1, 2] if i == 0 else [3]
        shots.append(dict(seconds=duration, beats=beats, sustained_reason="Follow the ticket to the gate in one take.",
                          performance=[dict(until=duration / 2, visible=movement, script_beats=beats),
                                       dict(until=duration, visible=ending, script_beats=beats)],
                          references=["mira"], cut_reason="Follow the stamp.", opening=opening, movement=movement,
                          framing="Medium view across the gate.", camera="Hold at hand height.", ending=ending, room_tone="Water laps.", cues=cues))
    return {"shots": shots}


def publish_ferry(client):
    project = client.post("/projects", files={"file": ("ferry.txt", (EXAMPLES / "the-last-ferry.txt").read_bytes())},
                          data={"episodes": 1, "seconds": 35}).json()["id"]
    run = client.post(f"/projects/{project}/runs", json={"base_version": 0}).json()["id"]
    def beat(kind, text, speaker=""):
        return {"kind": kind, "text": text, "speaker": speaker}
    def scene(n, seconds, setting, beats):
        return dict(id=f"E01-S0{n}", seconds=seconds, setting=setting, sources=["P001"],
                    requires=[], learns=[], takeaway="Mira needs to board.", beats=beats)
    quay = scene(1, 10, "EXT. QUAY — DUSK", [beat("sfx", "One short blast from the ferry."),
                 beat("action", "Mira tears her stamped ticket and hurries to the gate.")])
    gate = scene(2, 25, "EXT. GATE — DUSK", [beat("action", "Mira lays the halves together."),
                 beat("dialogue", "Look at the stamp.", "Mira"), beat("action", "The clerk opens the gate. Mira boards.")])
    season = dict(title="The Last Ferry", characters=["Mira", "Clerk"], opening_knowledge=[],
                  facts=[dict(id="stamp", meaning="The stamp is valid.", sources=["P001"])],
                  episodes=[dict(number=1, title="The Stamp", conflict="Can she board?", ending="She boards.",
                                 scenes=[quay, gate])])
    def submit(turn, action):
        r = client.post(f"/runs/{run}/steps", json={"turn": turn, "reply": action})
        assert r.status_code == 200, r.text
        return r.json()
    submit(0, {"action": "propose", "season": season})
    line = dict(scene="E01-S02", beat=2, quote="Look at the stamp.")
    approved = submit(1, dict(action="review", decision="accept", rationale="Test fixture.", findings=[],
        line_readings=[dict(at=line, listener="Clerk", intention="Show proof.", effect_if_cut="Unclear proof.", decision="keep")],
        audits=[dict(category=c, assessment="The evidence aligns.", evidence=[line])
                for c in ("continuity", "request", "dialogue", "pacing")]))
    assert approved["version"] == 1
    return project


def test_two_scene_generation_review_repair_resume_and_download(tmp_path):
    calls = []
    fail = True
    flagged = False
    def model(packet):
        nonlocal flagged
        role = packet["role"]
        scene = packet.get("scene", {}).get("id")
        calls.append((role, scene))
        result = ferry_model(packet)
        if role == "review_shots" and scene == "E01-S01" and not flagged:
            flagged = True
            return json.dumps({"repairs": ["Hold on the torn edges before leaving the counter."]})
        if role == "direct_scene" and scene == "E01-S02" and fail:
            assert packet["previous_shot_ending"] == "Half a ticket in each hand."
            raise Problem("Provider temporarily unavailable.", 503)
        return json.dumps(result)
    db = tmp_path / "ferry.sqlite"
    with TestClient(create_app(db, model)) as client:
        project = publish_ferry(client)
        base = f"/projects/{project}/versions/1"
        url = base + "/episodes/1/video-prompts"
        assert client.post(url, json={}).status_code == 503
        fail = False
        r = client.post(url, json={})
        assert r.status_code == 200, r.text
        pack = r.json()["pack"]
        assert pack["seconds"] == 35 and len(pack["scenes"]) == 2
        assert r.json()["markdown"].count("Look at the stamp.") == 1
        assert calls.count(("visual_design", None)) == 1
        assert calls.count(("direct_scene", "E01-S01")) == 2
        count = len(calls)
        assert client.post(url, json={}).json() == r.json()
        assert len(calls) == count
        assert client.post(base + "/episodes/2/video-prompts", json={}).status_code == 404
        assert client.post(url, json={"target": "minimax-h3"}).status_code == 200
        assert calls.count(("visual_design", None)) == 1
    # A new process uses the immutable version's finished stage (including the CLI).
    from backend.__main__ import main
    from unittest.mock import patch
    out = tmp_path / "export"
    with patch("sys.argv", ["cli", "--db", str(db), "video-prompts", project, "--version", "1",
                            "--episode", "1", "--out", str(out)]):
        main()
    assert json.loads(next(out.glob("*.json")).read_text()) == pack
    assert next(out.glob("*.md")).read_text() == prompt_markdown(pack)


def test_split_dialogue_in_order():
    scene = dict(id="E01-S01", setting="PIER", seconds=8, beats=[dict(kind="dialogue", speaker="Mira", text="Look at the stamp.")])
    base = dict(seconds=4, references=[], beats=[1], cut_reason="Listen.", opening="A torn ticket.",
                movement="A finger traces the edge.", framing="Close insert from above.", camera="Fixed.", ending="The stamp.", room_tone="Waves.")
    def shot(fragment):
        return {**base, "cues": [dict(beat=1, start=0, end=3, delivery="Softly.", fragment=fragment)]}
    plan = ScenePlan(shots=[shot("Look at"), shot("the stamp.")])
    shots = checked_shots(plan, scene, {}, Profile(target="minimax-h3"), {"Mira": 1}, 1, [])
    assert all(s["generation_mode"] == "text" for s in shots)
    assert [s["cues"][0]["text"] for s in shots] == ["Look at", "the stamp."]
    plan.shots.reverse()
    with pytest.raises(ValueError, match="exactly"):
        checked_shots(plan, scene, {}, Profile(), {"Mira": 1}, 1, [])


def test_stage_owner_and_version_isolation(tmp_path):
    db = tmp_path / "versioned.sqlite"
    with TestClient(create_app(db)) as c:
        project = c.post("/demo?with_revision=true").json()["project"]
    store = Store(db)
    def race():
        with pytest.raises(Problem, match="being prepared"):
            store.production_stage(project, 1, "visuals", lambda: pytest.fail("Duplicate call"))
        return {"source": 1}
    assert store.production_stage(project, 1, "visuals", race) == {"source": 1}
    assert store.production_stage(project, 2, "visuals", lambda: {"source": 2}) == {"source": 2}


@pytest.mark.parametrize("mutation, message", [
    ("emotion", "visible physical change"), ("tail", "unused tail"), ("idle", "cut sooner"),
    ("coverage", "lacks timed visible coverage"), ("voice", "natural speaking time"),
])
def test_timed_direction_repair_reasons(mutation, message):
    from backend.production import TimedShot, check_performance
    scene = {"beats": [{"kind": "action", "speaker": "", "text": "Mira raises the ticket."},
                       {"kind": "dialogue", "speaker": "Mira", "text": "Look at the stamp."}]}
    row = dict(seconds=2, beats=[1, 2], references=[], cut_reason="Cut on the stamp.", opening="Hand at her side.",
               framing="Waist-up at the gate.", movement="She raises the ticket.", camera="Fixed.",
               ending="Ticket at eye height.", room_tone="Water laps.", cues=[],
               performance=[dict(until=2, script_beats=[1], visible="She raises the ticket.")])
    if mutation == "emotion":
        row["performance"][0]["visible"] = "Mira feels worried."
    elif mutation == "tail":
        row["performance"][0]["until"] = 1
    elif mutation == "idle":
        row["seconds"] = row["performance"][0]["until"] = 3.5
        row["sustained_reason"] = "Hold for the stamp."
    elif mutation == "coverage":
        row["performance"][0]["script_beats"] = [2]
    else:
        row["cues"] = [dict(beat=2, start=0, end=1.45, delivery="Gently.")]
    with pytest.raises(ValueError, match=message):
        check_performance(TimedShot.model_validate(row), scene, 1)


def test_shot_review_requires_evidence_from_each_shot():
    from backend.production import ReviewNotes, check_readings
    shots = [{"id": "A", "performance": [{"visible": "Her hand opens."}]},
             {"id": "B", "performance": [{"visible": "The bell rings."}]}]
    for readings in ([], [dict(shot="A", evidence="Her hand opens.")] * 2,
                     [dict(shot="A", evidence=2), dict(shot="B", evidence=1)],
                     [dict(shot="A", evidence="She smiles."), dict(shot="B", evidence="The bell rings.")]):
        with pytest.raises(ValueError):
            check_readings(ReviewNotes(repairs=[], readings=readings), shots)
    review = ReviewNotes(repairs=[], readings=[dict(shot=s["id"], evidence=1) for s in shots])
    check_readings(review, shots)
    assert [r.evidence for r in review.readings] == ["Her hand opens.", "The bell rings."]


@pytest.mark.parametrize("target", ["generic", "minimax-h3"])
def test_complete_recording_has_timed_action_and_exact_dialogue(target, tmp_path):
    data = json.loads((MAGI / "demo" / "magi-performance.json").read_text())
    with TestClient(create_app(tmp_path / "sample.sqlite")) as client:
        for number, script in enumerate(data["season"]["episodes"], 1):
            response = client.get("/sample/video-prompts", params={"number": number, "target": target})
            assert response.status_code == 200
            result = response.json()
            pack = result["pack"]
            for scene, source in zip(pack["scenes"], script["scenes"], strict=True):
                shots = scene["shots"]
                assert sum(s["seconds"] for s in shots) == source["seconds"]
                for i, b in enumerate(source["beats"], 1):
                    if b["kind"] == "action":
                        assert any(i in event["script_beats"] for s in shots for event in s["performance"])
                    else:
                        assert " ".join(c["text"] for s in shots for c in s["cues"] if c["beat"] == i) == b["text"]
                assert all(s["standalone_prompt"] in result["standalone_markdown"] for s in shots)
                assert all("<Picture" not in s["standalone_prompt"] for s in shots)
            if number == 1:
                earlier = pack["scenes"][1]["shots"][1]
                assert "earlier evening" in earlier["video_prompt"] and "MIRROR / SUPPER" not in earlier["video_prompt"]
        assert client.get("/sample/video-prompts?number=4").status_code == 404


def test_edit_windows_fit_dialogue_without_losing_words_or_episode_time():
    from backend.shot_timing import edit_budgets, edit_windows

    line = "Will you still recognize me when you open the door?"
    speech = {"kind":"dialogue", "speaker":"Della", "text":line}
    action = {"kind":"action", "speaker":"", "text":"Della turns the key."}
    scenes = [{"id":"E01-S01", "seconds":3, "beats":[speech, action]},
              {"id":"E01-S02", "seconds":17, "beats":[action]}]
    first, second = edit_budgets(scenes)
    assert first > 3 and first + second == 20
    windows = edit_windows({**scenes[0], "seconds":first})
    assert round(sum(w["seconds"] for w in windows), 3) == first
    assert " ".join(w["speech"] for w in windows if w["speech"]) == line


