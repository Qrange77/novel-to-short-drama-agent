import copy
import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from novel_to_drama.api import create_app
from novel_to_drama.book import Problem, read_book
from novel_to_drama.demo import MAGI, MAGI_SOURCE
from novel_to_drama.evaluate import assess
from novel_to_drama.models import Beat, Review
from novel_to_drama.store import default_db_path


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(tmp_path / "stories.sqlite")) as client:
        yield client


@pytest.fixture
def demo(c):
    run = c.post("/demo").json()
    assert run["status"] == "done"
    return run["project"], c.get(f"/projects/{run['project']}/versions/1").json()["season"]


def start(c, project, base=1, **kwargs):
    res = c.post(f"/projects/{project}/runs", json={"base_version": base, **kwargs})
    assert res.status_code == 201, res.text
    return "/runs/" + res.json()["id"]


def step(c, run, turn, action, **args):
    return c.post(run + "/steps", json={"turn": turn, "reply": {"action": action, **args}})


def approve(c, run, turn):
    packet = c.get(run + "/packet").json()
    candidate = packet.get("candidate")
    readings = []
    audits = []
    if candidate:
        scene = candidate["episodes"][0]["scenes"][0]
        ref = {"scene": scene["id"], "beat": 1, "quote": scene["beats"][0]["text"]}
        audits = [{"category": cat, "assessment": "Test fixture decision.", "evidence": [ref]}
                  for cat in ("continuity", "dialogue", "pacing", "request")]
        for ep in candidate["episodes"]:
            for sc in ep["scenes"]:
                for i, b in enumerate(sc["beats"], 1):
                    if b["speaker"] and not readings:
                        readings.append(dict(at=dict(scene=sc["id"], beat=i, quote=b["text"]), listener="Listener",
                                             intention="Test intention", effect_if_cut="Test effect", decision="keep"))
    return step(c, run, turn, "review", decision="accept", findings=[], line_readings=readings, audits=audits, rationale="Checked the source and the staged beats.")


def test_public_imports_share_the_backend_modules():
    import backend.api
    import backend.models
    import novel_to_drama.api
    import novel_to_drama.models

    assert novel_to_drama.api is backend.api
    assert novel_to_drama.models is backend.models


def test_renamed_project_reopens_existing_database(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NOVEL_TO_DRAMA_DB", raising=False)
    monkeypatch.delenv("MAGI_DB", raising=False)
    assert default_db_path() == Path(".novel-to-drama/local.sqlite")
    with TestClient(create_app(".magi/local.sqlite")) as old_client:
        story = b"She frames the last letter her father left in the pocket of his coat."
        response = old_client.post("/projects", files={"file": ("story.txt", story)})
        assert response.status_code == 201, response.text
        project = response.json()["id"]
    with TestClient(create_app()) as client:
        client.cookies.update(old_client.cookies)
        assert client.get(f"/projects/{project}").json()["source"] == "story.txt"
    monkeypatch.setenv("MAGI_DB", "legacy-config.sqlite")
    assert default_db_path() == Path("legacy-config.sqlite")
    monkeypatch.setenv("NOVEL_TO_DRAMA_DB", "chosen.sqlite")
    assert default_db_path() == Path("chosen.sqlite")


def test_pdf_complete_and_stable():
    pdf = MAGI_SOURCE
    source = read_book(pdf.read_bytes(), pdf.name)
    items = source["passages"]
    assert len(items) == 51 and items[-1]["page"] == 5
    assert items[2]["text"].startswith("One dollar") and items[-1]["text"].endswith("They are the magi.")
    assert source["sha256"] == json.loads((MAGI / "demo" / "magi-session.json").read_text())["source_sha256"]


def test_invalid_inputs(c):
    for filename, data, status in [("x.pdf", b"broken", 415), ("x.pdf", b"%PDF-1.7\ninvalid", 422),
                                   ("x.txt", b" ", 422), ("x.txt", b"\xff\xfe", 422)]:
        assert c.post("/projects", files={"file": (filename, data)}).status_code == status
    with pymupdf.open() as doc:
        doc.new_page()
        encrypted = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
    assert "unlocked" in c.post("/projects", files={"file": ("x.pdf", encrypted)}).json()["detail"]


def test_scanned_page_does_not_silently_disappear():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 50), "A long first page with characters that can be extracted.")
        pix = page.get_pixmap()
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
        data = doc.tobytes()
    with pytest.raises(Problem, match="Page 2"):
        read_book(data, "scanned.pdf")


def test_new_uploaded_story_can_finish_without_reference_fixture(c):
    contents = ("A young courier returns the last letter to its writer, who has been waiting all winter."
                "\n\nThe writer opens the stamp box and recognizes his own handwriting.")
    res = c.post("/projects", files={"file": ("letter.txt", contents.encode())}, data={"episodes": 1, "seconds": 20})
    assert res.status_code == 201
    project = res.json()["id"]
    run = start(c, project, base=0)
    packet = c.get(run + "/packet").json()
    assert [p["text"] for p in packet["source"]] == contents.split("\n\n")
    assert c.get(f"/projects/{project}/passages/P002").json()["page"] == 1
    reply = {"title": "Return Letter", "characters": ["Sender"], "opening_knowledge": [],
             "facts": [{"id": "letter", "meaning": "Recognizes the handwriting.", "sources": ["P002"]}],
             "episodes": [{"number": 1, "title": "Return Letter", "conflict": "Who sent the letter?", "ending": "Recognizes the handwriting.",
                           "scenes": [{"id": "E01-S01", "setting": "INT. DOORWAY — MORNING", "seconds": 20,
                                       "sources": ["P001", "P002"], "requires": [],
                                       "learns": [{"who": "Audience", "fact": "letter"}],
                                       "beats": [{"kind": "dialogue", "speaker": "Sender", "text": "That's my writing."}],
                                       "takeaway": "The recipient recognizes the handwriting."}]}]}
    assert step(c, run, 0, "propose", season=reply).json()["status"] == "reviewing"
    assert approve(c, run, 1).json()["version"] == 1
    assert c.get(f"/projects/{project}/versions/1/episodes/1").json()["title"] == "Return Letter"


def test_replay_review_and_exports(c, demo):
    project, season = demo
    ver = f"/projects/{project}/versions/1"
    meta = c.get(ver).json()
    trace = c.get("/runs/" + meta["run"]).json()["trace"]
    assert [t["action"] for t in trace] == ["read_source", "plan_season", "propose", "trace_prop", "review", "rewrite_scenes", "trace_prop", "review"]
    assert trace[4]["decision"] == "revise"
    assert meta["model_sources"] == ["reference_replay"]
    script = c.get(ver + "/export/script.md").text
    assert script == (MAGI / "evaluation" / "magi-script-en.md").read_text()
    assert [e["seconds"] for e in c.get(ver + "/export/outline.json").json()] == [60, 60, 60]
    voice = c.get(ver + "/export/voice.json").json()
    actual = [b["text"] for e in season["episodes"] for s in e["scenes"] for b in s["beats"] if b["speaker"]]
    assert [b["text"] for b in voice] == actual
    assert {b["mode"] for b in voice} <= {"inner_voice", "dialogue", "offscreen"}
    assert "sale_watch" not in meta["knowledge_after_episode"]["2"]["Audience"]
    assert "sale_watch" in meta["knowledge_after_episode"]["3"]["Della"]
    assert c.get(ver + "/episodes/5").status_code == 404


def test_missing_knowledge_and_wrong_source_are_repairable(c, demo):
    project, original = demo
    bad = copy.deepcopy(original)
    s = bad["episodes"][0]["scenes"][0]
    s["requires"].append({"who": "Della", "fact": "sale_watch"})
    s["sources"].append("P999")
    run = start(c, project)
    state = step(c, run, 0, "propose", season=bad).json()
    assert state["status"] == "writing"
    assert "P999" in str(state["feedback"]) and "Della/sale_watch" in str(state["feedback"])
    assert c.get(f"/projects/{project}").json()["head"] == 1
    assert step(c, run, 1, "propose", season=original).json()["status"] == "reviewing"
    assert approve(c, run, 2).json()["version"] == 2


def test_lock_rejects_content_and_fact_drift(c, demo):
    project, season = demo
    run = start(c, project, locked_scenes=["E03-S03"])
    changed = copy.deepcopy(season)
    changed["episodes"][-1]["scenes"][-1]["beats"][0]["text"] = "Say something else."
    assert "locked" in str(step(c, run, 0, "propose", season=changed).json()["feedback"])
    changed = copy.deepcopy(season)
    changed["facts"][-1]["meaning"] = "The watch is still here."
    assert "linked fact" in str(step(c, run, 1, "propose", season=changed).json()["feedback"])
    assert c.get(f"/projects/{project}/versions/2").status_code == 404


def test_version_conflict_and_duplicate_submission(c, demo):
    project, season = demo
    a, b = start(c, project), start(c, project)
    for run in (a, b):
        assert step(c, run, 0, "propose", season=season).json()["status"] == "reviewing"
    assert approve(c, a, 1).json()["version"] == 2
    assert approve(c, a, 1).status_code == 409
    assert approve(c, b, 1).json()["status"] == "stale"
    assert c.get(f"/projects/{project}").json()["head"] == 2


def test_three_bad_drafts_stop_without_publishing(c, demo):
    project, season = demo
    run = start(c, project)
    season["episodes"][0]["scenes"][0]["seconds"] = 1
    for turn in range(3):
        result = step(c, run, turn, "propose", season=season).json()
        assert result["feedback"]
    assert result["status"] == "stopped" and result["version"] is None
    assert c.get(f"/projects/{project}").json()["head"] == 1


def test_reviewer_must_identify_real_evidence(c, demo):
    project, season = demo
    run = start(c, project)
    assert approve(c, run, 0).status_code == 409
    step(c, run, 0, "propose", season=season)
    finding = {"scene": "E03-S03", "sources": ["P999"], "problem": "Check", "repair": "Cite the source"}
    assert step(c, run, 1, "review", decision="revise", rationale="Review", findings=[finding]).status_code == 422
    assert c.get(run).json()["turn"] == 1


def test_audio_and_reviews_require_consistent_fields():
    with pytest.raises(ValidationError):
        Beat(kind="action", speaker="Della", text="Turn the page.")
    with pytest.raises(ValidationError):
        Beat(kind="dialogue", speaker="", text="Hello")
    with pytest.raises(ValidationError):
        Review(action="review", decision="revise", findings=[], rationale="Missing setup")


def test_gold_uses_visible_script_independently_of_metadata(c, demo):
    _, season = demo
    assert assess(season)["passed"] == 6
    s = season["episodes"][0]["scenes"][0]
    s["beats"].append({"kind": "inner_voice", "speaker": "Della", "text": "He sold the watch."})
    report = assess(season)
    assert report["passed"] == 5 and report["cases"][-1]["first_scene"] == "E01-S01"


def test_source_lookup_and_doc_schema(c, demo):
    project, _ = demo
    run = start(c, project)
    assert step(c, run, 0, "read_source", passages=["P900"]).status_code == 422
    assert step(c, run, 0, "read_source", passages=["P043"]).json()["status"] == "writing"
    ctx = c.get(run + "/packet").json()["requested_context"]
    assert [p["id"] for p in ctx] == ["P042", "P043", "P044"]
    assert c.get("/openapi.json").status_code == 200


def test_recorded_edit_changes_two_scenes_and_repairs_missing_citation(c):
    run = c.post("/demo", params={"with_revision": True}).json()
    project = run["project"]
    base = f"/projects/{project}/versions"
    versions = [c.get(f"{base}/{n}").json() for n in (1, 2, 3)]
    assert [assess(v["season"])["passed"] for v in versions] == [6, 5, 6]
    assert set(s["scene"] for s in c.get(f"{base}/2/changes").json()["scenes"]) == {"E01-S03", "E02-S01"}
    assert [s["scene"] for s in c.get(f"{base}/3/changes").json()["scenes"]] == ["E02-S01"]
    assert versions[0]["season"]["episodes"][2] == versions[2]["season"]["episodes"][2]
    k = versions[2]["knowledge_after_episode"]
    assert "price" not in k["1"]["Audience"] and "price" in k["2"]["Audience"]
    trace = c.get("/runs/" + versions[2]["run"]).json()["trace"]
    assert [(t["action"], t["via"]) for t in trace] == [
        ("stage_scene", "editorial_example"), ("rewrite_scenes", "reference_replay"), ("review", "reference_replay")]
    boards = c.get(f"{base}/3/export/storyboard.json").json()
    shop = next(s for s in boards if s["scene"] == "E02-S01")
    assert shop["shots"][1]["direction"]["framing"] == "Close-up"


def key_story(c):
    source = ("A night guard finds a blue key under the awning. He turns over the metal tag to read a locker number.\n\n"
              "At dawn the owner opens the locker with the blue key and finds a letter written years ago.")
    response = c.post("/projects", files={"file": ("blue-key.txt", source.encode())},
                      data={"episodes": 2, "seconds": 20})
    assert response.status_code == 201
    learns = [{"who": "Audience", "fact": "locker"}]
    first = {"id": "E01-S01", "setting": "AWNING — NIGHT", "seconds": 20, "sources": ["P001"],
             "requires": [], "learns": learns, "takeaway": "The tag shows a locker number.",
             "beats": [{"kind": "action", "speaker": "", "text": "The guard wipes the mud from the tag."},
                       {"kind": "dialogue", "speaker": "Guard", "text": "Locker three."},
                       {"kind": "dialogue", "speaker": "Guard", "text": "Locker three!"},
                       {"kind": "action", "speaker": "", "text": "He shines his light on the number."}]}
    last = {"id": "E02-S01", "setting": "LOCKERS — DAWN", "seconds": 20, "sources": ["P002"],
            "requires": learns, "learns": [], "takeaway": "The owner has the letter.",
            "beats": [{"kind": "action", "speaker": "", "text": "The blue key enters locker three."},
                      {"kind": "sfx", "speaker": "", "text": "A latch clicks."},
                      {"kind": "action", "speaker": "", "text": "The owner smooths the old postmark."}]}
    season = {"title": "Late Letter", "characters": ["Guard", "Owner"], "opening_knowledge": [],
              "facts": [{"id": "locker", "meaning": "The key opens locker three.", "sources": ["P001", "P002"]}],
              "episodes": [{"number": 1, "title": "The Number", "conflict": "Whose key is it?", "ending": "The number appears.",
                            "scenes": [first]},
                           {"number": 2, "title": "Late Letter", "conflict": "What is in the locker?", "ending": "The owner recognizes the letter.",
                            "scenes": [last]}]}
    return response.json()["id"], season


def action_names(packet):
    return {item["properties"]["action"]["const"] for item in packet["schemas"]}


def test_editorial_tools_from_new_story_through_critique_and_local_repair(c):
    project, season = key_story(c)
    run = start(c, project, base=0)
    packet = lambda: c.get(run + "/packet").json()
    assert action_names(packet()) == {"read_source", "plan_season", "stage_scene", "propose"}
    plan = [{"number": ep["number"], "goal": ep["conflict"], "choice": ep["scenes"][0]["beats"][0]["text"],
             "consequence": ep["scenes"][0]["takeaway"], "ending": ep["ending"], "sources": ep["scenes"][0]["sources"]}
            for ep in season["episodes"]]
    assert step(c, run, 0, "plan_season", episodes=plan[::-1]).status_code == 422
    wrong = copy.deepcopy(plan)
    wrong[0]["sources"] = ["P003"]
    assert step(c, run, 0, "plan_season", episodes=wrong).status_code == 422
    assert step(c, run, 0, "plan_season", episodes=plan).json()["attempts"] == 0
    assert packet()["season_plan"]["episodes"][0]["evidence"] == [{"id": "P001", "page": 1}]

    scene = season["episodes"][0]["scenes"][0]
    direction = {"shot": 2, "framing": "Close-up", "focus": "The metal tag in the flashlight beam", "performance": "A thumb pauses on the last digit."}
    preview = step(c, run, 1, "stage_scene", scene=scene, directions=[direction]).json()["tool_result"]["result"]
    assert [shot["visual"]["beat"] for shot in preview["shots"]] == [1, 4]
    assert [b["beat"] for b in preview["shots"][0]["audio"]] == [2, 3]
    assert preview["shots"][1]["direction"]["focus"] == direction["focus"]
    assert preview["timing"]["lines"][0]["speaker"] == "Guard" and packet()["candidate"] is None
    assert step(c, run, 2, "propose", season=season).json()["status"] == "reviewing"
    assert "rewrite_scenes" not in action_names(packet())
    assert step(c, run, 3, "stage_scene", scene=scene, directions=None).status_code == 409
    assert step(c, run, 3, "review_dialogue", scene_id="E01-S09").status_code == 422
    assert packet()["editorial_review"]["scenes"][0]["dialogue_notes"][0]["beat"] == 3
    assert packet()["editorial_review"]["scenes"][0]["directions"] == [direction]

    cues = step(c, run, 3, "review_dialogue", scene_id=scene["id"]).json()["tool_result"]["result"]["lines"]
    assert cues[1]["repeat_of_beat"] == 2 and cues[1]["after"]["text"] == "He shines his light on the number."
    assert cues[0]["before"]["kind"] == "action"
    assert step(c, run, 4, "check_episode_bridge", after_episode=2).status_code == 422
    bridge = step(c, run, 4, "check_episode_bridge", after_episode=1).json()["tool_result"]["result"]
    assert bridge["exit"]["beats"][-1]["text"] == "He shines his light on the number."
    assert bridge["entry"]["beats"][0]["text"] == "The blue key enters locker three."
    assert bridge["audience_knows_at_cut"] == bridge["entry"]["requires"] == ["locker"]
    timing = step(c, run, 5, "estimate_scene_time", scene_id="E02-S01").json()["tool_result"]["result"]
    assert timing["lines"] == [] and timing["action_allowance_seconds"] == 2.4

    issue = {"scene": scene["id"], "sources": ["P001"], "problem": "Beat three repeats the locker number.",
             "repair": "Keep beat two and let the light reveal the number."}
    assert step(c, run, 6, "review", decision="revise", findings=[issue], rationale="Leave room for the action.").json()["status"] == "writing"
    assert packet()["feedback"] == [issue] and packet()["tool_result"] is None
    fixed = copy.deepcopy(scene)
    del fixed["beats"][2]
    patch = step(c, run, 7, "rewrite_scenes", scenes=[fixed]).json()
    assert patch["status"] == "reviewing" and patch["trace"][-1]["editorial_checks"] == {"scenes": 2, "bridges": 1}
    assert not packet()["editorial_review"]["scenes"][0]["dialogue_notes"]
    assert "directions" not in packet()["editorial_review"]["scenes"][0]
    assert approve(c, run, 8).json()["status"] == "done"
    ver = f"/projects/{project}/versions/1"
    approved = c.get(ver).json()
    assert approved["season"]["episodes"][1] == season["episodes"][1]
    assert approved["season_plan"]["episodes"][0]["goal"] == plan[0]["goal"]
    assert len(approved["editorial_review"]["bridges"]) == 1
    boards = c.get(ver + "/export/storyboard.json").json()
    assert boards[1]["shots"][0]["audio"][0]["kind"] == "sfx"


def test_scene_patch_rejects_missing_duplicate_and_locked_targets_without_publishing(c, demo):
    project, original = demo
    locked = original["episodes"][2]["scenes"][2]
    run = start(c, project, locked_scenes=[locked["id"]])
    changed = copy.deepcopy(locked)
    changed["beats"][0]["text"] = "Change the locked scene."
    assert step(c, run, 0, "rewrite_scenes", scenes=[changed]).status_code == 422
    assert step(c, run, 0, "stage_scene", scene=changed, directions=None).status_code == 422
    editable = original["episodes"][0]["scenes"][0]
    assert step(c, run, 0, "rewrite_scenes", scenes=[editable, editable]).status_code == 422
    assert step(c, run, 0, "rewrite_scenes", scenes=[{**editable, "id": "E03-S12"}]).status_code == 422
    assert step(c, run, 0, "rewrite_scenes", scenes=[{**editable, "sources": ["P999"]}]).json()["status"] == "writing"
    assert c.get(f"/projects/{project}").json()["head"] == 1
    assert step(c, run, 1, "rewrite_scenes", scenes=[editable]).json()["status"] == "reviewing"
    assert approve(c, run, 2).json()["version"] == 2
    assert c.get(f"/projects/{project}/versions/2").json()["season"] == original


def test_timing_estimate_is_advisory_and_preserves_spoken_modes(c):
    project, season = key_story(c)
    scene = season["episodes"][0]["scenes"][0]
    scene["beats"] = [{"kind": "inner_voice", "speaker": "Guard", "text": "Wait..." + "word " * 46},
                      {"kind": "offscreen", "speaker": "Owner", "text": "Wait, please!"}]
    run = start(c, project, base=0)
    assert step(c, run, 0, "propose", season=season).json()["status"] == "reviewing"
    notes = c.get(run + "/packet").json()["editorial_review"]["scenes"][0]
    t = notes["timing"]
    assert t["over_budget"] and t["remaining_seconds"] < 0
    assert t["speaker_change_seconds"] == 0.25 and t["pause_seconds"] == 0.94
    assert notes["opens_without_visual"] and notes["visual_beats"] == []
    assert notes["dialogue_notes"][0]["beat"] == 1
    assert approve(c, run, 1).json()["status"] == "done"


def test_legacy_reviewing_run_and_approved_version_remain_readable(tmp_path):
    import sqlite3
    path = tmp_path / "historical.sqlite"
    with TestClient(create_app(path)) as client:
        project, season = key_story(client)
        run = start(client, project, base=0)
        step(client, run, 0, "propose", season=season)
        with sqlite3.connect(path) as db:
            data = json.loads(db.execute("SELECT state FROM runs").fetchone()[0])
            for key in ("plan", "editorial_review", "tool_result", "editorial_calls", "staging"):
                data.pop(key)
            db.execute("UPDATE runs SET state=?", (json.dumps(data),))
        assert client.get(run + "/packet").json()["editorial_review"]["bridges"][0]["after_episode"] == 1
        assert approve(client, run, 1).json()["version"] == 1
        with sqlite3.connect(path) as db:
            data = json.loads(db.execute("SELECT result FROM versions").fetchone()[0])
            del data["season_plan"], data["editorial_review"], data["staging"]
            db.execute("UPDATE versions SET result=?", (json.dumps(data),))
        assert client.get(f"/projects/{project}/versions/1/export/storyboard.json").json()[0]["scene"] == "E01-S01"


def test_shot_directions_follow_exact_scene_across_versions_and_obey_lock(c):
    project, season = key_story(c)
    scene = season["episodes"][0]["scenes"][0]
    note = {"shot": 2, "framing": "Close-up", "focus": "The number on the tag", "performance": "The guard rubs away the last bit of mud."}
    run = start(c, project, base=0)
    assert step(c, run, 0, "stage_scene", scene=scene, directions=[{**note, "shot": 3}]).status_code == 422
    assert step(c, run, 0, "stage_scene", scene=scene, directions=[note, note]).status_code == 422
    assert step(c, run, 0, "stage_scene", scene=scene, directions=[note]).status_code == 200
    assert step(c, run, 1, "propose", season=season).json()["status"] == "reviewing"
    assert approve(c, run, 2).json()["version"] == 1
    run = start(c, project, locked_scenes=[scene["id"]])
    assert step(c, run, 0, "stage_scene", scene=scene, directions=[]).status_code == 422
    preview = step(c, run, 0, "stage_scene", scene=scene, directions=None).json()
    assert preview["tool_result"]["result"]["shots"][1]["direction"]["framing"] == "Close-up"
    assert step(c, run, 1, "propose", season=season).json()["status"] == "reviewing"
    assert approve(c, run, 2).json()["version"] == 2
    boards = c.get(f"/projects/{project}/versions/2/export/storyboard.json").json()
    assert boards[0]["shots"][1]["direction"]["focus"] == note["focus"]
    run = start(c, project, base=2)
    assert step(c, run, 0, "stage_scene", scene=scene, directions=[]).status_code == 200
    assert step(c, run, 1, "propose", season=season).json()["status"] == "reviewing"
    assert approve(c, run, 2).json()["version"] == 3
    boards = c.get(f"/projects/{project}/versions/3/export/storyboard.json").json()
    assert "direction" not in boards[0]["shots"][1]


def test_ticket_evidence_local_repair_and_recheck(c):
    project, season = key_story(c)
    first, last = [ep["scenes"][0] for ep in season["episodes"]]
    first["beats"][0]["text"] = "The guard tears the ticket in half."
    last["beats"][0]["text"] = "The owner hands over the same intact ticket."
    run = start(c, project, base=0)
    assert step(c, run, 0, "propose", season=season).json()["status"] == "reviewing"

    def event(scene, prior, after):
        return {"at": {"scene": scene["id"], "beat": 1, "quote": scene["beats"][0]["text"]},
                "requires": prior, "leaves": after}

    earlier = event(first, "intact", "torn")
    later = event(last, "intact", "intact")
    fabricated = copy.deepcopy(later)
    fabricated["at"]["quote"] = "Someone repairs the ticket."
    assert step(c, run, 1, "trace_prop", prop="ticket", events=[earlier, fabricated]).status_code == 422
    trace = step(c, run, 1, "trace_prop", prop="ticket", events=[earlier, later]).json()
    issue, = trace["tool_result"]["result"]["conflicts"]
    assert issue["evidence"] == [earlier["at"], later["at"]]
    assert approve(c, run, 2).status_code == 422
    assert step(c, run, 2, "review", decision="revise", findings=[issue], rationale=issue["problem"]).status_code == 200
    # An unrelated edit must not erase the contradiction.
    assert step(c, run, 3, "rewrite_scenes", scenes=[first]).json()["status"] == "reviewing"
    assert approve(c, run, 4).status_code == 422
    step(c, run, 4, "review", decision="revise", findings=[issue], rationale=issue["problem"])
    last["beats"][0]["text"] = "The owner lines up the two torn halves."
    step(c, run, 5, "rewrite_scenes", scenes=[last])
    assert approve(c, run, 6).status_code == 422
    repaired = step(c, run, 6, "trace_prop", prop="ticket", events=[earlier, event(last, "torn", "torn")])
    assert repaired.json()["tool_result"]["result"]["conflicts"] == []
    assert approve(c, run, 7).json()["status"] == "done"
    assert c.get(f"/projects/{project}/versions/1").json()["season"]["episodes"][0]["scenes"][0] == first


def test_revision_rule_survives_versions_and_blocks_early_visual(c):
    project = c.post("/demo?with_revision=true").json()["project"]
    version = c.get(f"/projects/{project}/versions/3").json()
    run = start(c, project, base=3)
    changed = copy.deepcopy(version["season"]["episodes"][0]["scenes"][-1])
    changed["beats"][-1]["text"] += " Two ten-dollar bills are visible."
    step(c, run, 0, "rewrite_scenes", scenes=[changed])
    packet = c.get(run + "/packet").json()
    check, = packet["editorial_review"]["reveal_checks"]
    assert not check["passed"] and check["first"]["scene"] == "E01-S03"
    assert approve(c, run, 1).status_code == 422
    assert c.get(f"/projects/{project}").json()["head"] == 3
    actual, = version["editorial_review"]["reveal_checks"]
    assert actual["passed"] and actual["first"]["scene"] == "E02-S01"
    against_plan = version["editorial_review"]["pacing"]
    assert against_plan[0]["located_choice"]["quote"] == "Please cut it."
    assert [(s["start_budget"], s["end_budget"]) for s in against_plan[0]["scene_windows"]] == [(0,12),(12,29),(29,60)]
    assert against_plan[1]["located_choice"]["quote"].startswith("This one.")


def test_critic_must_justify_dialogue_and_cite_actual_speech(c):
    project, season = key_story(c)
    run = start(c, project, base=0)
    step(c, run, 0, "propose", season=season)
    sc = season["episodes"][0]["scenes"][0]
    cited = {"scene": sc["id"], "beat": 2, "quote": sc["beats"][1]["text"]}
    reading = {"at": cited, "listener": "Guard himself", "intention": "Memorize the number",
               "effect_if_cut": "The next beat still gives the same number.", "decision": "cut"}
    assert step(c, run, 1, "review", decision="accept", findings=[], line_readings=[reading],
                rationale="Cut the repetition.").status_code == 422
    issue = {"scene": sc["id"], "category": "dialogue", "evidence": [cited],
             "problem": "Two identical readings of the locker number.", "repair": "Cut the first line."}
    assert step(c, run, 1, "review", decision="revise", findings=[issue], line_readings=[reading],
                rationale="Leave room for the light to find the number.").json()["status"] == "writing"
    del sc["beats"][1]
    step(c, run, 2, "rewrite_scenes", scenes=[sc])
    assert approve(c, run, 3).json()["version"] == 1


@pytest.mark.parametrize("text, target, equivalent", [
    ("She lays two ten-dollar banknotes on the counter.", "$20", True),
    ("She holds five $10 bills.", "fifty dollars", True),
    ("He pays twenty-one dollars.", "$20", False),
    ("He pays $20.50.", "$20", False),
    ("The price is two hundred dollars.", "$20", False),
])
def test_reveal_equivalents(text, target, equivalent):
    from novel_to_drama.review import matches
    assert matches(text, target) is equivalent


@pytest.mark.parametrize("choice_is_shown", [True, False])
def test_final_draft_choice_repair_preserves_budget_and_requires_review(c, choice_is_shown):
    project, season = key_story(c)
    run = start(c, project, base=0)
    plans = [dict(number=e["number"], goal=e["conflict"], choice="Use the key", consequence=e["ending"],
                  ending=e["ending"], sources=e["scenes"][0]["sources"], choice_scene=e["scenes"][0]["id"],
                  choice_beat=1) for e in season["episodes"]]
    plans[0]["choice_beat"] = 20
    assert step(c, run, 0, "plan_season", episodes=plans).status_code == 200
    invalid = copy.deepcopy(season)
    invalid["episodes"][0]["scenes"][0]["seconds"] -= 1
    for turn in (1, 2):
        assert step(c, run, turn, "propose", season=invalid).json()["status"] == "writing"
    assert step(c, run, 3, "propose", season=season).json()["status"] == "writing"
    packet = c.get(run + "/packet").json()
    pacing = packet["editorial_review"]["pacing"][0]
    assert pacing["missing_planned_beat"] and pacing["invalid_location"]["beat"] == 20
    assert pacing["available_beats"][0]["beats"][0]["text"] == season["episodes"][0]["scenes"][0]["beats"][0]["text"]
    assert action_names(packet) == {"repair_choice_beats"}
    from backend.model_calls import screenplay_payload
    model_view = screenplay_payload(packet)
    assert "source" not in model_view and "candidate" not in model_view
    assert model_view["editorial_review"]["pacing"] == [pacing]
    assert approve(c, run, 4).status_code == 409
    assert step(c, run, 4, "propose", season=season).status_code == 409
    good = {"episode": 1, "scene": "E01-S01", "beat": 1}
    for wrong in ([{**good, "scene": "E02-S01"}], [{**good, "beat": 20}], [good, good], []):
        assert step(c, run, 4, "repair_choice_beats", choices=wrong).status_code == 422
    if not choice_is_shown:
        stopped = step(c, run, 4, "repair_choice_beats", unshown_episodes=[1]).json()
        assert stopped["status"] == "stopped" and "decision is missing" in stopped["trace"][-1]["reason"]
        assert c.get(f"/projects/{project}").json()["head"] == 0
        return
    repaired = step(c, run, 4, "repair_choice_beats", choices=[good]).json()
    assert repaired["status"] == "reviewing" and repaired["attempts"] == 3
    assert c.get(run + "/packet").json()["candidate"] == season
    assert approve(c, run, 5).json()["status"] == "done"
    version = c.get(f"/projects/{project}/versions/1").json()
    assert version["season_plan"]["episodes"][0]["choice_beat"] == 1
    assert not version["editorial_review"]["pacing"][0]["missing_planned_beat"]


def test_patch_scenes_applies_only_selected_changes_and_rechecks_locks_and_duration(c):
    project, season = key_story(c)
    original = start(c, project, base=0)
    step(c, original, 0, "propose", season=season)
    assert approve(c, original, 1).json()["status"] == "done"
    run = start(c, project, locked_scenes=["E02-S01"])
    line = {"kind": "dialogue", "speaker": "Guard", "text": "Locker number three."}
    edit = {"scene": "E01-S01", "beats": [{"beat": 2, "replacement": line}]}
    for bad in ([edit, edit], [edit, {**edit, "scene": "E02-S01"}],
                [{**edit, "beats": [{"beat": 27, "replacement": line}]}]):
        assert step(c, run, 0, "patch_scenes", scenes=bad).status_code == 422
    assert c.get(run + "/packet").json()["candidate"] is None
    first = step(c, run, 0, "patch_scenes", scenes=[{**edit, "seconds": 18}]).json()
    assert first["status"] == "writing" and "20 seconds" in first["feedback"][0]
    assert step(c, run, 1, "patch_scenes", scenes=[{"scene": "E01-S01", "seconds": 20}]).json()["status"] == "reviewing"
    season["episodes"][0]["scenes"][0]["beats"][1] = line
    assert c.get(run + "/packet").json()["candidate"] == season
    assert approve(c, run, 2).json()["status"] == "done"


def test_purposeful_dialogue_can_be_kept_with_evidence(c):
    project, season = key_story(c)
    run = start(c, project, base=0)
    step(c, run, 0, "propose", season=season)
    sc = season["episodes"][0]["scenes"][0]
    ref = dict(scene=sc["id"], beat=3, quote=sc["beats"][2]["text"])
    reading = dict(at=ref, listener="Guard himself", intention="Recognition after sounding out the number.",
                   effect_if_cut="The shift from uncertainty to recognition would disappear.", decision="keep")
    audits = [dict(category=k, assessment=reason, evidence=[ref]) for k, reason in (
        ("continuity", "He continues reading the same tag."), ("request", "The locker is identified."),
        ("dialogue", "The exclamation changes the meaning of the repetition."),
        ("pacing", "The moment of recognition precedes the move to the locker."))]
    assert step(c, run, 1, "review", decision="accept", rationale="Keep the recognition beat.",
                line_readings=[reading], audits=audits, findings=[]).json()["status"] == "done"
    version = c.get(f"/projects/{project}/versions/1").json()
    assert version["review"]["line_readings"][0]["effect_if_cut"] == reading["effect_if_cut"]
