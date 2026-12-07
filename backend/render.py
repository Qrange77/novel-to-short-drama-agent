"""Exports from approved versions. Only typed voice cues enter the voice sheet."""
import json
from pathlib import Path

from .editorial import current_staging, stage_scene
from .models import Scene

LABELS = {"action": "Action", "sfx": "Sound", "inner_voice": "Inner voice", "offscreen": "Offscreen", "dialogue": "Dialogue"}


def exports(result, book):
    season = result["season"]
    pages = {p["id"]: p["page"] for p in book["passages"]}
    lines = [f"# {season['title']}", "", "## Episode outline", ""]
    voice = []
    outline = []
    storyboard = []
    for ep in season["episodes"]:
        duration = sum(s["seconds"] for s in ep["scenes"])
        outline.append({"episode": ep["number"], "title": ep["title"], "seconds": duration,
                        "conflict": ep["conflict"], "ending": ep["ending"]})
        lines.append(f"- Episode {ep['number']} — {ep['title']} · {duration} seconds. {ep['conflict']} {ep['ending']}")
    for ep in season["episodes"]:
        lines.extend(["", f"## Episode {ep['number']} {ep['title']}"])
        for scene in ep["scenes"]:
            typed = Scene.model_validate(scene)
            directions = current_staging(typed, result.get("staging", {})).get("directions", [])
            storyboard.append({"episode": ep["number"], **stage_scene(typed, directions)})
            refs = ", ".join(f"{ref} (p. {pages[ref]})" for ref in scene["sources"])
            lines.extend(["", f"### {scene['id']} {scene['setting']} · {scene['seconds']} seconds", ""])
            for index, b in enumerate(scene["beats"], 1):
                if b["speaker"]:
                    voice.append({"episode": ep["number"], "scene": scene["id"], "cue": index,
                                  "mode": b["kind"], "speaker": b["speaker"], "text": b["text"]})
                    lines.append(f"- {b['speaker']} ({LABELS[b['kind']]}) “{b['text']}”")
                else:
                    lines.append(f"- {LABELS[b['kind']]} {b['text']}")
            lines.extend(["", f"Audience takeaway: {scene['takeaway']}", "", f"Source passages: {refs}"])
    return {"script.md": "\n".join(lines) + "\n", "voice.json": voice, "outline.json": outline,
            "season.json": result, "storyboard.json": storyboard}


def write_exports(output, result, book):
    folder = Path(output)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in exports(result, book).items():
        data = content if isinstance(content, str) else json.dumps(content, indent=2, ensure_ascii=False) + "\n"
        (folder / name).write_text(data, encoding="utf-8")
