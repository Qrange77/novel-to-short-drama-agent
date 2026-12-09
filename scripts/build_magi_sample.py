"""Rebuild the studio preview with python -m scripts.build_magi_sample."""
import json
import re
from pathlib import Path

from backend.demo import MAGI
from backend.generate import screenplay


def sample_workflow():
    production = json.loads((MAGI / "demo/magi-performance.json").read_text(encoding="utf-8"))
    session = json.loads((MAGI / "demo/magi-session.json").read_text(encoding="utf-8"))
    actions = session["actions"]
    plan = next(a for a in actions if a["action"] == "plan_season")
    stages = [{"title": "Writer · Episode plan", "details": [
        f"Episode {ep['number']} — {ep['goal']}" for ep in plan["episodes"]]}]
    for action in actions:
        if action["action"] == "trace_prop":
            stages.append({"title": f"Critic · Trace {action['prop']}", "details": [
                f"{e['at']['scene']} · beat {e['at']['beat']} — {e['at']['quote']}" for e in action["events"]]})
        elif action["action"] == "review":
            verdict = "Requested revision" if action["decision"] == "revise" else "Approved draft"
            stages.append({"title": f"Critic · {verdict}", "details": [action["rationale"],
                           *(f"{f['problem']} {f['repair']}" for f in action["findings"])]})
        elif action["action"] == "rewrite_scenes":
            stages.append({"title": "Writer · Rewrote the scene", "details": [
                f"{s['id']} · opening beat — {s['beats'][0]['text']}" for s in action["scenes"]]})
        elif action["action"] == "propose":
            stages.append({"title": "Writer · Submitted draft", "details": [
                f"Episode {ep['number']} — {ep['title']}" for ep in action["season"]["episodes"]]})
    repairs = []
    for repair in production["review_repairs"]:
        shots = production["plans"][repair["scene"]]["shots"]
        numbers = sorted({int(n) for note in repair["notes"] for n in re.findall(r"\bSH(\d+)\b", note)})
        repairs.append({"title": repair["scene"], "details": [*repair["notes"], *(
            f"Final shot {n} · {shots[n-1]['seconds']}s — {shots[n-1]['movement']}" for n in numbers)]})
    season = production["season"]
    return {"screenplay": screenplay(season), "episodes": len(season["episodes"]), "title": season["title"],
            "version": production["version"], "brief": session["instruction"], "editorial": stages, "shot_review": repairs}


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "frontend/assets/magi-workflow.json"
    path.write_text(json.dumps(sample_workflow(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
