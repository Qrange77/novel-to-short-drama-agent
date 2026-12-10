import json

import pymupdf
import pytest
import litellm
from litellm import ModelResponse
from fastapi.testclient import TestClient

from novel_to_drama.api import create_app


def test_magi_writer_repairs_plan_and_critic_checks_the_original_choice(tmp_path):
    from backend.book import read_book
    from backend.demo import MAGI, MAGI_SOURCE
    from backend.generate import drive
    from backend.harness import Harness
    from backend.models import Settings, RunRequest
    from backend.store import Store

    sample = json.loads((MAGI / "demo/magi-session.json").read_text())
    store = Store(tmp_path / "magi.sqlite")
    project = store.add(read_book(MAGI_SOURCE.read_bytes(), MAGI_SOURCE.name), Settings(**sample["settings"]))
    harness = Harness(store)
    run = harness.start(project, RunRequest(base_version=0, instruction=sample["instruction"]), "studio")
    plan = sample["actions"][1]["episodes"][0]
    correct = {"episode": 1, "scene": plan["choice_scene"], "beat": plan["choice_beat"]}
    plan.update(choice_scene="E01-S02", choice_beat=40)
    actions = iter(sample["actions"])
    def recorded_model(packet):
        if packet["role"] == "writing" and packet["editorial_review"]:
            row = packet["editorial_review"]["pacing"][0]
            if row["missing_planned_beat"]:
                return json.dumps({"action": "repair_choice_beats", "choices": [correct]})
        return json.dumps(next(actions))

    result = drive(harness, run["id"], recorded_model)
    assert result["status"] == "done" and result["attempts"] == 2
    trace = result["trace"]
    assert [event["decision"] for event in trace if event["action"] == "review"] == ["revise", "accept"]
    assert sum(event["action"] == "repair_choice_beats" for event in trace) == 1


def test_critic_citation_index_repair_requires_unique_verbatim_text_in_same_scene():
    from backend.generate import resolve_model_references
    from backend.models import Review

    quotes = ["He opens the door.", "Knock.", "Knock."]
    evidence = [{"scene": scene, "beat": 5, "quote": text} for scene, text in
                [("E01-S01", quotes[0]), ("E01-S01", quotes[1]), ("E01-S02", quotes[0]), ("E01-S01", "He opens it.")]]
    review = Review(action="review", decision="revise", rationale="Check the action.",
                    findings=[{"scene": "E01-S01", "sources": ["P001"], "problem": "Check continuity.",
                               "repair": "Restore the action.", "evidence": evidence}])
    scene = {"id": "E01-S01", "beats": [{"text": q} for q in quotes]}
    resolve_model_references(review, {"source": [], "candidate": {"episodes": [{"scenes": [scene]}]}})
    assert [ref.beat for ref in review.findings[0].evidence] == [1, 5, 5, 5]


def test_model_citations_resolve_only_unique_source_text():
    from backend.generate import resolve_model_references
    from backend.models import ReadSource

    packet = {"source": [{"id":"P001","text":"The Gift of the Magi"},
                         {"id":"P002","text":"One dollar and eighty-seven cents. That was all."},
                         {"id":"P003","text":"That was all."}]}
    action = ReadSource(action="read_source", passages=[
        "The Gift of the Magi", "One dollar and eighty-seven cents.", "That was all.", "P099"])
    resolve_model_references(action, packet)
    assert action.passages == ["P001", "P002", "P003", "P099"]
    packet["source"].append({"id":"P004","text":"One dollar and eighty-seven cents. She counted again."})
    action.passages = ["One dollar and eighty-seven cents."]
    resolve_model_references(action, packet)
    assert action.passages == ["One dollar and eighty-seven cents."]


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("kind", ["paste", "txt", "pdf"])
def test_source_to_reviewed_screenplay(tmp_path, monkeypatch, kind, live):
    source = "Mira found the forgotten blue ticket under the waiting-room bench. She gave it back to the conductor."
    calls = []
    attempts = 0

    def completion(**kwargs):
        nonlocal attempts
        assert kwargs["model"] == "vertex_ai/test-model"
        assert kwargs["vertex_location"] == "global"
        assert kwargs["num_retries"] == 0 and kwargs["timeout"] == 40
        assert kwargs["response_format"] == {"type":"json_object"}
        assert "api_key" not in kwargs and "api_base" not in kwargs
        packet = json.loads(kwargs["messages"][1]["content"])
        assert packet["source"][0]["text"] == source
        calls.append(packet["role"])
        if len(calls) == 1:
            assert [s["properties"]["action"]["const"] for s in packet["schemas"]] == ["plan_season"]
            content = "invalid"
        elif packet["turn"] == 0:
            locations = [1, "S01", "E3-S1"]
            if len(calls) == 2:
                locations[1] = "E01-S01"
            else:
                assert "Episode 2: choice_scene='E01-S01'" in packet["correction"]
            content = json.dumps({"action":"plan_season", "episodes":[
                {"number":n, "goal":"Find the owner", "choice":"Reach for the ticket",
                 "choice_scene":location, "choice_beat":1, "consequence":"A hand opens",
                 "ending":"The conductor waits", "sources":["P001"]}
                for n, location in enumerate(locations, 1)]})
        elif packet["role"] == "writing":
            assert [ep["choice_scene"] for ep in packet["season_plan"]["episodes"]] == [
                "E01-S01", "E02-S01", "E03-S01"]
            attempts += 1
            episodes = []
            for n in range(1, 4):
                scene = {"id": f"E{n:02d}-S01", "seconds": 60, "setting": "INT. WAITING ROOM", "sources": ["P001"],
                         "requires": [], "learns": [], "takeaway": "The ticket changes hands.",
                         "beats": [{"kind": "action", "speaker": "", "text": "Mira holds the ticket."}]}
                episodes.append({"number": n, "title": f"The Ticket {n}", "conflict": "Who owns it?",
                                 "ending": "A hand reaches out.", "scenes": [scene]})
            if attempts == 1:
                action = {"action": "propose", "season": {"title": "The Blue Ticket", "characters": ["Mira"],
                          "opening_knowledge": [], "facts": [{"id":"ticket","meaning":"The ticket was lost.","sources":["P001"]}],
                          "episodes": episodes}}
            else:
                scene["beats"][0]["text"] = "Mira returns the blue ticket to the conductor."
                action = {"action":"rewrite_scenes","scenes":[scene]}
            content = "```json\n" + json.dumps(action) + "\n```"
        elif attempts == 1:
            content = json.dumps({"action":"review","decision":"revise","rationale":"Restore the ending.",
                                   "findings":[{"scene":"E03-S01","sources":["P001"],"problem":"The ticket never returns.",
                                                "repair":"Show the handoff."}]})
        else:
            ref = {"scene":"E03-S01","beat":1,"quote":"Mira returns the blue ticket to the conductor."}
            content = json.dumps({"action":"review","decision":"accept","rationale":"The handoff completes the story.",
                                   "findings":[],"audits":[{"category":c,"assessment":"Checked against the ending.","evidence":[ref]}
                                   for c in ("request","continuity","dialogue","pacing")]})
        return ModelResponse(choices=[{"message":{"role":"assistant","content":content}}])

    monkeypatch.setenv("NBA_RESEARCH_MODEL","vertex_ai/test-model")
    monkeypatch.delenv("DRAMA_MODEL",raising=False)
    monkeypatch.setattr(litellm,"completion",completion)
    with TestClient(create_app(tmp_path/"test.sqlite")) as client:
        assert "Generate screenplay" in client.get("/").text
        headers = {"Accept": "application/vnd.drama.run+json"} if live else {}
        if kind == "paste":
            result = client.post("/screenplay",content=source,headers={**headers, "Content-Type":"text/plain"})
        else:
            payload = source.encode()
            if kind == "pdf":
                with pymupdf.open() as doc:
                    doc.new_page().insert_textbox((50, 50, 540, 300), source)
                    payload = doc.tobytes()
            result = client.post("/screenplay/upload", files={"file": ("book." + kind, payload)}, headers=headers)
        if live:
            assert result.status_code == 202
            run = result.json()
            assert run["status"] == "writing" and run["events"] == []
            url = "/runs/" + run["id"] + "/activity"
            record = client.get(url).json()
            assert record["status"] == "done" and record["source"]["passages"] == 1
            assert [e["label"] for e in record["events"]] == ["Planned the episode arc", "Submitted a draft", "Requested revisions",
                                                             "Rewrote scenes", "Approved screenplay"]
            assert "E03-S01" in record["events"][2]["details"][0]
            assert client.get(url).json() == record
            result = client.get(f"/projects/{run['project']}/versions/{record['version']}/screenplay")
        else:
            project = result.headers["X-Project-Id"]
            version = result.headers["X-Screenplay-Version"]
            assert result.headers["X-Episodes"] == "3"
            assert client.get(f"/projects/{project}/versions/{version}/screenplay").text == result.text
        assert result.status_code == 200, result.text
    assert calls == ["writing","writing","writing","writing","reviewing","writing","reviewing"]
    assert result.status_code == 200 and result.headers["content-type"].startswith("text/plain")
    assert result.text.startswith("The Blue Ticket\n") and "EPISODE 3" in result.text
    assert result.text.endswith("Mira returns the blue ticket to the conductor.\n")
    assert all(s not in result.text for s in ("P001","audits","Audience takeaway","findings"))


def test_no_model_config_or_invalid_story(tmp_path, monkeypatch):
    def missing_credentials(**kwargs):
        raise litellm.AuthenticationError("test", "vertex_ai", kwargs["model"])
    monkeypatch.setattr(litellm,"completion",missing_credentials)
    with TestClient(create_app(tmp_path/"test.sqlite")) as client:
        assert client.post("/screenplay",content="  ",headers={"Content-Type":"text/plain"}).status_code == 422
        r = client.post("/screenplay",content="An old sailor is waiting for the last ship home at the quay.",
                        headers={"Content-Type":"text/plain"})
        assert r.status_code == 503 and "credentials" in r.json()["detail"]


def test_live_validation_reports_the_field_that_failed(tmp_path):
    corrections = []
    def incomplete_plan(packet):
        corrections.append(packet.get("correction"))
        return '{"action":"plan_season","episodes":[{"number":1}]}'

    with TestClient(create_app(tmp_path/"test.sqlite", incomplete_plan)) as client:
        result = client.post("/screenplay", content="Mira races to the wharf to return the last ferry ticket.",
                             headers={"Content-Type":"text/plain", "Accept":"application/vnd.drama.run+json"})
        progress = client.get("/runs/" + result.json()["id"] + "/activity").json()
    assert len(corrections) == 3 and corrections[0] is None
    assert "episodes.0.goal" in corrections[1] and progress["status"] == "failed"
    assert "writing" in progress["error"] and "episodes.0.goal" in progress["error"]
    assert [op["status"] for op in progress["operations"]] == ["failed"] * 3


def test_live_progress_visible_while_model_waits_and_after_failure(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from backend.book import Problem
    from backend.store import Store

    entered, release = Event(), Event()
    db = tmp_path / "live.sqlite"
    def wait_for_model(packet):
        entered.set()
        assert release.wait(10)
        raise Problem("Vertex AI is unavailable.", 503)

    with TestClient(create_app(db, wait_for_model)) as client, ThreadPoolExecutor(1) as pool:
        client.get("/")
        request = pool.submit(client.post, "/screenplay", content="Mira carries a torn ticket to the old ferry gate.",
                              headers={"Content-Type": "text/plain", "Accept": "application/vnd.drama.run+json"})
        try:
            assert entered.wait(10)
            with Store(db).session() as conn:
                run = conn.execute("SELECT id FROM runs").fetchone()[0]
            live = client.get(f"/runs/{run}/activity").json()
            assert live["status"] == "writing" and live["source"]["filename"] == "story.txt"
        finally:
            release.set()
        assert request.result(timeout=10).status_code == 202
        failed = client.get(f"/runs/{run}/activity").json()
        assert failed["status"] == "failed" and "Vertex" in failed["error"]
        assert failed["can_retry"]
        retried = client.post(f"/runs/{run}/retry")
        assert retried.status_code == 202 and retried.json()["id"] == run


@pytest.mark.parametrize("outcome", ["already_revealed", "writer_repairs", "still_invalid"])
def test_audience_opening_facts_in_studio(tmp_path, outcome):
    line = "Mira holds up the two halves of the ticket."
    audience = {"who": "Audience", "fact": "torn"}
    character = {"who": "Mira", "fact": "torn"}
    drafts = 0

    def respond(packet):
        nonlocal drafts
        if packet["role"] == "reviewing":
            assert packet["candidate"]["opening_knowledge"] == [character]
            scene = packet["candidate"]["episodes"][0]["scenes"][0]
            assert scene["learns"] == [audience]
            evidence = [{"scene": scene["id"], "beat": 1, "quote": line}]
            return json.dumps({"action": "review", "decision": "accept", "findings": [],
                               "rationale": "The ticket is visibly torn.",
                               "audits": [{"category": c, "assessment": "Checked the reveal.", "evidence": evidence}
                                         for c in ("continuity", "dialogue", "pacing", "request")]})
        if drafts:
            assert "opening_knowledge[1]" in packet["feedback"][0]
            assert "'torn'" in packet["feedback"][0] and "learns" in packet["feedback"][0]
        drafts += 1
        repaired = outcome == "writer_repairs" and drafts > 1
        scene = {"id": "E01-S01", "setting": "EXT. PIER", "seconds": 30, "sources": ["P001"],
                 "requires": [], "learns": [audience] if repaired or outcome == "already_revealed" else [],
                 "beats": [{"kind": "action", "speaker": "", "text": line}], "takeaway": "The ticket is torn."}
        return json.dumps({"action": "propose", "season": {"title": "Ticket", "characters": ["Mira"],
                           "facts": [{"id": "torn", "meaning": "The ticket is torn.", "sources": ["P001"]}],
                           "opening_knowledge": [character] if repaired else [character, audience],
                           "episodes": [{"number": 1, "title": "Ticket", "conflict": "Can she board?",
                                         "ending": "The clerk sees the tear.", "scenes": [scene]}]}})

    with TestClient(create_app(tmp_path / "test.sqlite", respond)) as client:
        run = client.post("/screenplay?episodes=1&seconds=30", content=line,
                          headers={"Content-Type": "text/plain", "Accept": "application/vnd.drama.run+json"}).json()
        state = client.get(f"/runs/{run['id']}/activity").json()
        if outcome == "still_invalid":
            assert drafts == 3 and state["status"] == "failed" and state["version"] is None
            assert "Draft 3 failed validation" in state["error"] and "'torn'" in state["error"]
        else:
            assert drafts == (2 if outcome == "writer_repairs" else 1)
            assert state["status"] == "done" and state["version"] == 1


def test_json_repairs_only_a_single_missing_separator():
    from backend.book import Problem
    from backend.generate import parse_action
    action, repaired = parse_action('{"action":"read_source" "passages":["P001"]}')
    assert repaired and action.passages == ["P001"]
    with pytest.raises(Problem, match="Invalid JSON"):
        parse_action('{"action":"read_source","passages":["P001"]')


@pytest.mark.parametrize("fields", [
    '"passages":["P001"]," passages":["P002"]',
    '"passages":["P001"],"passages":["P002"]',
    '" passagez":["P001"]',
    '"passages":["P001" "P002"]',
])
def test_format_repair_rejects_ambiguous_or_unknown_fields(fields):
    from backend.generate import ActionFormatError, parse_action
    with pytest.raises(ActionFormatError):
        parse_action('{"action":"read_source",' + fields + '}')


def test_writer_recovers_long_proposal_and_validates_relocated_rules(tmp_path, monkeypatch):
    from backend.activity import progress, run_writer
    from backend.book import read_book
    from backend.demo import MAGI, MAGI_SOURCE
    from backend.generate import ActionFormatError, parse_action
    from backend.harness import Harness
    from backend.model_calls import ChatModel, DEFAULT_MODEL
    from backend.models import Propose, RunRequest, Settings, Step
    from backend.store import Store

    sample = json.loads((MAGI / "demo" / "magi-session.json").read_text())
    source = MAGI_SOURCE
    store = Store(tmp_path / "writer.sqlite")
    project = store.add(read_book(source.read_bytes(), source.name), Settings(**sample["settings"]))
    harness = Harness(store)
    run = harness.start(project, RunRequest(base_version=0, instruction=sample["instruction"]), "studio")
    # Resume with the existing source lookup and episode plan already committed.
    for turn, action in enumerate(sample["actions"][:2]):
        harness.step(run["id"], Step(turn=turn, reply=action))
    formats = []

    def completion(**kwargs):
        packet = json.loads(kwargs["messages"][1]["content"])
        action = sample["actions"][packet["turn"]]
        content = json.dumps(action)
        if action["action"] == "propose":
            formats.append(kwargs["response_format"])
            if len(formats) == 1:
                content = content[:-1]
            else:
                assert packet["schemas"] == [Propose.model_json_schema()] and "retry_action" not in packet
                assert len(content) > 10000
                action["season"]["reveals"] = []
                content = json.dumps(action)
        return ModelResponse(choices=[{"message": {"role": "assistant", "content": content}}])

    monkeypatch.setenv("DRAMA_MODEL", DEFAULT_MODEL)
    monkeypatch.setattr(litellm, "completion", completion)
    run_writer(harness, run["id"], ChatModel())
    state = progress(store, run["id"])
    assert state["status"] == "done" and state["version"] == 1
    assert formats == [{"type": "json_object"}] * 2
    assert any("Moved season.reveals" in op["result"].get("format_repair", "") for op in state["operations"])

    proposal = sample["actions"][2]
    rule = {"name": "the gift", "episode": 2, "forms": ["the watch chain"]}
    proposal["season"]["reveals"] = [rule]
    assert parse_action(json.dumps(proposal))[0].reveals[0].model_dump() == rule
    proposal["reveals"] = []
    with pytest.raises(ActionFormatError, match="exactly once"):
        parse_action(json.dumps(proposal))
    del proposal["reveals"]
    proposal["season"]["reveals"] = [{"episode": 0}]
    with pytest.raises(ActionFormatError, match="reveals"):
        parse_action(json.dumps(proposal))
    proposal["season"]["reveals"] = [{**rule, "name": "x" * 81}]
    draft, repair = parse_action(json.dumps(proposal), ignore_unrequested_reveals=True)
    assert draft.reveals == [] and "unrequested" in repair
    with pytest.raises(ActionFormatError, match="reveals"):
        parse_action(json.dumps(proposal))


def test_writer_regenerates_bad_json_then_repairs_nested_key_without_another_call(tmp_path):
    from backend.activity import progress, run_writer
    from backend.book import read_book
    from backend.demo import MAGI, MAGI_SOURCE
    from backend.harness import Harness
    from backend.models import RunRequest, Settings
    from backend.store import Store

    sample = json.loads((MAGI / "demo" / "magi-session.json").read_text())
    source = MAGI_SOURCE
    store = Store(tmp_path / "review.sqlite")
    project = store.add(read_book(source.read_bytes(), source.name), Settings(**sample["settings"]))
    harness = Harness(store)
    run = harness.start(project, RunRequest(base_version=0, instruction=sample["instruction"]), "studio")
    prompts = []

    def respond(packet):
        action = sample["actions"][packet["turn"]]
        raw = json.dumps(action)
        if action["action"] == "propose":
            assert "last_rejected_action" not in packet
            prompts.append(packet.get("correction", ""))
            if len(prompts) < 3:
                return raw[:-1]
            return raw.replace('"meaning":', '" meaning":')
        return raw

    run_writer(harness, run["id"], respond)
    state = progress(store, run["id"])
    assert state["status"] == "done" and state["version"] == 1
    assert len(prompts) == 3 and "same error recurred" in prompts[-1]
    assert any("Trimmed whitespace" in op["result"].get("format_repair", "") for op in state["operations"])


def test_stalled_checkpoint_can_resume_once_without_racing_the_old_worker(tmp_path):
    from backend.activity import progress, resume, run_writer
    from backend.book import Problem, read_book
    from backend.harness import Harness
    from backend.models import RunRequest, Settings, Step
    from backend.store import Store, encode

    store = Store(tmp_path / "checkpoint.sqlite")
    harness = Harness(store)
    project = store.add(read_book(b"A clerk checks the ticket and waves the last passenger aboard.", "ferry.txt"), Settings())
    old = harness.start(project, RunRequest(base_version=0), "studio")["id"]
    first = Step(turn=0, reply={"action": "read_source", "passages": ["P001"]})
    harness.step(old, first)

    def age(db):
        state = store.run(db, old)
        state["started_at"] = state["trace"][-1]["time"] = "2020-01-01T00:00:00+00:00"
        db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), old))
    store.update(age, run=old)
    assert progress(store, old)["can_retry"]
    target = resume(store, old)
    assert target != old and progress(store, old)["continued_as"] == target
    assert harness.packet(target)["turn"] == 1
    assert harness.packet(target)["requested_context"]
    assert not progress(store, target)["can_retry"]
    with pytest.raises(Problem):
        resume(store, old)
    with pytest.raises(Problem):
        harness.step(old, first.model_copy(update={"turn": 1}))
    run_writer(harness, old, lambda packet: pytest.fail("Retired worker called the model"))
    assert progress(store, old)["status"] == "interrupted"
    assert progress(store, target)["status"] == "writing"


@pytest.mark.parametrize("valid", [True, False])
def test_critic_patches_evidence_for_each_finding_on_current_draft(tmp_path, valid):
    from backend.activity import progress, run_writer
    from backend.book import read_book
    from backend.demo import MAGI, MAGI_SOURCE
    from backend.harness import Harness
    from backend.model_calls import screenplay_payload
    from backend.models import RunRequest, Settings
    from backend.store import Store

    sample = json.loads((MAGI / "demo" / "magi-session.json").read_text())
    source = MAGI_SOURCE
    store = Store(tmp_path / "db")
    project = store.add(read_book(source.read_bytes(), source.name), Settings(**sample["settings"]))
    harness = Harness(store)
    run = harness.start(project, RunRequest(base_version=0, instruction=sample["instruction"]), "studio")
    attempts = []

    def respond(packet):
        action = sample["actions"][packet["turn"]]
        if action.get("decision") == "revise":
            issue = action["findings"][0]
            attempts.append(packet.get("review_repair"))
            if not attempts[-1]:
                return json.dumps({**action, "findings": [
                    {**issue, "category": category, "evidence": []} for category in ("pacing", "dialogue")]})
            targets = attempts[-1]["targets"]
            assert [t["category"] for t in targets] == ["pacing", "dialogue"]
            assert {s["properties"]["action"]["const"] for s in screenplay_payload(packet)["schemas"]} == {"review", "repair_review"}
            return json.dumps({"action": "repair_review", "items": [
                {"number": t["number"], "evidence": [{"scene": t["scene"] if valid else "E01-S01", "beat": 1}]}
                for t in targets]})
        if action["action"] == "rewrite_scenes":
            assert [f["evidence"] for f in packet["feedback"]] == [[sample["actions"][4]["findings"][0]["evidence"][0]]] * 2
        return json.dumps(action)

    run_writer(harness, run["id"], respond)
    state = progress(store, run["id"])
    if valid:
        assert len(attempts) == 2 and state["status"] == "done", state["error"]
    else:
        assert len(attempts) == 3 and state["status"] == "failed" and state["version"] is None
        assert "needs evidence in E01-S03" in state["error"]
