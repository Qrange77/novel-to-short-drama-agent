import json
from pathlib import Path

from .book import Problem, read_book
from .models import RunRequest, Settings, Step


DATA = Path(__file__).resolve().parents[1] / "data"
EXAMPLES = DATA / "examples"
MAGI = DATA / "the-gift-of-the-magi"
MAGI_SOURCE = MAGI / "the-gift-of-the-magi.pdf"


def replay(harness, with_revision=False, with_opening=False, *, owner=None):
    recording = json.loads((MAGI / "demo" / "magi-session.json").read_text(encoding="utf-8"))
    pdf = MAGI_SOURCE
    book = read_book(pdf.read_bytes(), pdf.name)
    if recording["source_sha256"] != book["sha256"]:
        raise Problem("The replay does not match the bundled source.", 409)
    project = harness.store.add(book, Settings(**recording["settings"]), owner=owner)
    run = harness.start(project, RunRequest(base_version=0, instruction=recording["instruction"]), "reference_replay")
    for action in recording["actions"]:
        run = harness.step(run["id"], Step(turn=run["turn"], reply=action), via="reference_replay")
    if run["status"] != "done":
        raise RuntimeError("Reference replay did not reach a published version")
    if with_revision or with_opening:
        edits = json.loads((MAGI / "demo" / "magi-revisions.json").read_text(encoding="utf-8"))
        if with_opening:
            edits.append(json.loads((MAGI / "demo" / "magi-opening-revision.json").read_text(encoding="utf-8")))
        for edit in edits:
            n = run["version"]
            draft = {"action": "rewrite_scenes", "scenes": edit["replace_scenes"]}
            if edit["episode_fields"]:
                with harness.store.session(project=project) as db:
                    season = harness.store.version(db, project, n)["season"]
                replacements = {s["id"]: s for s in edit["replace_scenes"]}
                for ep in season["episodes"]:
                    ep["scenes"] = [replacements.get(s["id"], s) for s in ep["scenes"]]
                for update in edit["episode_fields"]:
                    season["episodes"][update["number"] - 1].update(update["fields"])
                draft = {"action": "propose", "season": season}
            req = RunRequest(base_version=n, instruction=edit["instruction"], reveals=edit.get("reveals", []), locked_scenes=edit["locked_scenes"])
            run = harness.start(project, req, "reference_replay")
            if edit.get("plan"):
                run = harness.step(run["id"], Step(turn=run["turn"], reply={"action": "plan_season", "episodes": edit["plan"]}), via="reference_replay")
            for scene in edit["replace_scenes"]:
                if scene["id"] in edit.get("rehearsals", {}):
                    stage = {"action": "stage_scene", "scene": scene, "directions": edit["rehearsals"][scene["id"]]}
                    run = harness.step(run["id"], Step(turn=run["turn"], reply=stage), via="editorial_example")
            for reply in (draft, edit["review"]):
                run = harness.step(run["id"], Step(turn=run["turn"], reply=reply), via="reference_replay")
            if run["status"] != "done":
                raise RuntimeError("Reference edit did not reach a published version")
    return run
